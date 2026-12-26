//! Voz e IA: quem transcreve e quem revisa o texto.
use super::kit::*;
use super::{scaffold, short_device, Window};
use crate::engine::{self, State};
use crate::icons;
use crate::llm;
use crate::session::lock;
use crate::store::{AppKind, Cleanup, Style};
use crate::win;
use eframe::egui::*;
use std::collections::HashMap;
use std::sync::atomic::Ordering;
use std::time::Instant;

#[derive(Default)]
pub struct VoiceState {
    /// Chaves abertas na tela (no arquivo ficam cifradas).
    keys: HashMap<String, String>,
    show_key: bool,
    models: HashMap<String, Vec<String>>,
    listing: Task<(String, Result<Vec<String>, String>)>,
    list_msg: String,
    test: Task<Result<(String, u128), String>>,
    tested: Option<Result<(String, u128), String>>,
    asr_test: Task<Result<u128, String>>,
    asr_tested: Option<Result<u128, String>>,
    delete: Option<&'static str>,
    /// Busca de modelos de voz no Hugging Face.
    find_open: bool,
    query: String,
    finding: Task<Result<Vec<engine::Found>, String>>,
    found: Option<Result<Vec<engine::Found>, String>>,
    /// Como ordenar a lista achada, e qual repositório está aberto.
    sort: String,
    open_repo: Option<String>,
    /// Só modelos em português.
    pt_only: bool,
}

impl VoiceState {
    pub fn leave(&mut self) {
        self.keys.clear();
        self.show_key = false;
        self.tested = None;
        self.asr_tested = None;
        self.list_msg.clear();
    }
}

impl Window {
    pub fn voice(&mut self, ui: &mut Ui) {
        if let Some((id, r)) = self.voice.listing.take() {
            match r {
                Ok(l) => {
                    self.voice.list_msg = format!("{} modelos encontrados", l.len());
                    self.voice.models.insert(id, l);
                }
                Err(e) => self.voice.list_msg = e,
            }
        }
        if let Some(r) = self.voice.test.take() {
            self.voice.tested = Some(r);
        }
        if let Some(r) = self.voice.asr_test.take() {
            self.voice.asr_tested = Some(r);
        }
        if let Some(r) = self.voice.finding.take() {
            self.voice.found = Some(r);
            self.voice.open_repo = None;
        }
        scaffold(ui, "Voz e *IA*", "Escolha quem transcreve a sua fala e quem revisa o texto. Cada parte pode rodar aqui ou em um servidor.", |ui| {
            self.asr(ui);
            ui.add_space(20.0);
            self.llm_section(ui);
        });
        if let Some(id) = self.voice.delete {
            let m = engine::model(id);
            let mut yes = false;
            let open = modal(ui.ctx(), "apagar-modelo", 420.0, "Apagar este modelo?", |ui| {
                note(ui, format!("{} libera {}. Para usar de novo, é só baixar outra vez.", m.name, mb(m.bytes)));
                ui.add_space(10.0);
                yes = button(ui, Kind::Danger, "Apagar").clicked();
            });
            if yes {
                let _ = std::fs::remove_file(m.path());
                // os achados na busca saem da lista; os sugeridos continuam para baixar de novo
                if !m.repo.is_empty() {
                    self.s.custom_models.retain(|c| engine::register(c).id != m.id);
                }
                self.core.prepare();
            }
            if yes || !open {
                self.voice.delete = None;
            }
        }
    }

    fn asr(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        ui.horizontal(|ui| {
            say(ui, "Reconhecimento de voz", med(18.0), p.fg);
            let (s, bg, fg) = match lock(&self.core.engine.state).clone() {
                State::Ready(d) => (format!("Pronto · {}", short_device(&d)), p.pill, p.pill_fg),
                State::Loading => ("Abrindo…".into(), p.sec, p.fg),
                State::Error(_) => ("Com problema".into(), p.red, Color32::WHITE),
                _ => ("Falta baixar o modelo".into(), p.sec, p.fg),
            };
            chip(ui, &s, bg, fg);
        });
        ui.add_space(4.0);
        let cards = [
            ("local", icons::CPU, "Neste computador", "O áudio não sai daqui. Funciona sem internet."),
            ("server", icons::SERVER, "Em um servidor", "vLLM com Whisper, ou qualquer API de transcrição compatível."),
        ];
        pick(ui, &mut self.s.asr.engine, &cards);
        ui.add_space(8.0);
        if self.s.asr.engine == "server" {
            card(ui, 20, |ui| {
                label_field(ui, "Endereço", &mut self.s.asr.server_url, "http://localhost:8000/v1");
                label_field(ui, "Modelo", &mut self.s.asr.server_model, "openai/whisper-large-v3-turbo");
                let enc = self.s.asr.server_key.clone();
                let k = self.voice.keys.entry("asr".into()).or_insert_with(|| win::unprotect(&enc));
                if key_field(ui, k, &mut self.voice.show_key, "Só se o servidor pedir") {
                    self.s.asr.server_key = win::protect(k.trim());
                }
                ui.add_space(6.0);
                ui.horizontal(|ui| {
                    let busy = self.voice.asr_test.busy();
                    if ui.add_enabled_ui(!busy, |ui| button(ui, Kind::Soft, if busy { "Testando…" } else { "Testar servidor" })).inner.clicked() {
                        let cfg = self.s.asr.clone();
                        self.voice.asr_test.run(ui.ctx(), move || {
                            let t = Instant::now();
                            let pcm: Vec<f32> = (0..16_000).map(|i| (i as f32 * 0.17).sin() * 0.05).collect();
                            engine::server(&cfg, &["pt".into()], &pcm).map(|_| t.elapsed().as_millis())
                        });
                    }
                    match &self.voice.asr_tested {
                        Some(Ok(ms)) => ok(ui, &format!("Respondeu em {} ms", ms)),
                        Some(Err(e)) => bad(ui, e),
                        None => {}
                    }
                });
            });
            return;
        }
        card(ui, 8, |ui| {
            ui.spacing_mut().item_spacing.y = 0.0;
            let running = self.core.dl.running.load(Ordering::Relaxed);
            let mut list: Vec<&'static engine::ModelInfo> = engine::MODELS.iter().collect();
            list.extend(self.s.custom_models.iter().map(engine::register));
            for (i, m) in list.into_iter().enumerate() {
                if i > 0 {
                    line(ui);
                }
                let on = self.s.asr.model == m.id;
                let have = m.ready();
                let w = ui.available_width();
                ui.allocate_ui_with_layout(vec2(w, 60.0), Layout::right_to_left(Align::Center), |ui| {
                    ui.add_space(12.0);
                    if running && on {
                        if icon_button(ui, icons::PAUSE, "Pausar", false).clicked() {
                            self.core.dl.cancel.store(true, Ordering::Relaxed);
                        }
                        let d = self.core.dl.done.load(Ordering::Relaxed);
                        progress(ui, d as f32 / m.bytes as f32, 130.0);
                        say(ui, format!("{} de {}", mb(d), mb(m.bytes)), reg(13.0), p.mute);
                    } else if !have {
                        if ui.add_enabled_ui(!running, |ui| button_ic(ui, if on { Kind::Orange } else { Kind::Soft }, icons::DOWNLOAD, &format!("Baixar {}", mb(m.bytes)))).inner.clicked() {
                            self.s.asr.model = m.id.into();
                            self.core.start_download(m.id);
                        }
                    } else {
                        if icon_button(ui, icons::TRASH_2, "Apagar do computador", false).clicked() {
                            self.voice.delete = Some(m.id);
                        }
                        if on {
                            chip(ui, "Em uso", p.pill, p.pill_fg);
                        } else if button(ui, Kind::Soft, "Usar").clicked() {
                            self.s.asr.model = m.id.into();
                        }
                    }
                    ui.with_layout(Layout::top_down(Align::Min), |ui| {
                        let o = ui.max_rect();
                        ui.painter().text(pos2(o.left() + 12.0, o.center().y - 10.0), Align2::LEFT_CENTER, m.name, med(14.5), p.fg);
                        ui.painter().text(pos2(o.left() + 12.0, o.center().y + 11.0), Align2::LEFT_CENTER, m.about, reg(13.0), p.mute);
                    });
                });
            }
        });
        if let Some(e) = lock(&self.core.dl.error).clone() {
            bad(ui, &e);
        }
        self.find_models(ui);
        if let State::Error(e) = lock(&self.core.engine.state).clone() {
            bad(ui, &e);
        }
        ui.add_space(6.0);
        setting(ui, "Usar a placa de vídeo", "Muito mais rápido. Sem ela, uma frase leva vários segundos no processador.", |ui| {
            toggle(ui, &mut self.s.asr.gpu, "Usar a placa de vídeo")
        });
    }

    fn llm_section(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        setting(ui, "Revisar o texto com uma IA", "Corrige pontuação, tira hesitações e aplica o seu estilo. Desligada, valem só as regras simples do programa.", |ui| {
            toggle(ui, &mut self.s.llm_on, "Revisar o texto com uma IA")
        });
        ui.add_space(6.0);
        ui.scope(|ui| {
            for (local, head) in [(true, "Na sua máquina ou rede"), (false, "Por API externa")] {
                say(ui, head, med(13.0), p.mute);
                ui.horizontal_wrapped(|ui| {
                    for x in llm::PROVIDERS.iter().filter(|x| x.local == local) {
                        if choice(ui, x.name, self.s.llm_on && self.s.provider == x.id).clicked() {
                            self.s.llm_on = true;
                            self.s.provider = x.id.into();
                            self.voice.tested = None;
                            self.voice.list_msg.clear();
                        }
                    }
                });
                ui.add_space(2.0);
            }
            if !self.s.llm_on {
                return;
            }
            ui.add_space(6.0);
            let pr = llm::provider(&self.s.provider);
            let mut cfg = self.s.providers.get(pr.id).cloned().unwrap_or_default();
            card(ui, 20, |ui| {
                note(ui, pr.about);
                ui.add_space(6.0);
                label_field(ui, "Endereço", &mut cfg.url, if pr.url.is_empty() { "https://…/v1" } else { pr.url });
                ui.horizontal(|ui| {
                    caption(ui, "Modelo");
                    let hint = if pr.model.is_empty() { "vazio = o primeiro que o servidor oferecer" } else { pr.model };
                    field(ui, &mut cfg.model, hint, 330.0);
                    let mut list: Vec<String> = self.voice.models.get(pr.id).cloned().unwrap_or_default();
                    if list.is_empty() {
                        list = pr.suggestions.iter().map(|s| s.to_string()).collect();
                    }
                    if !list.is_empty() {
                        let b = icon_button(ui, icons::CHEVRON_DOWN, "Ver modelos", false);
                        Popup::menu(&b).width(330.0).show(|ui| {
                            ScrollArea::vertical().max_height(300.0).show(ui, |ui| {
                                for m in &list {
                                    if ui.selectable_label(cfg.model == *m, m).clicked() {
                                        cfg.model = m.clone();
                                        ui.close();
                                    }
                                }
                            });
                        });
                    }
                    let busy = self.voice.listing.busy();
                    if ui.add_enabled_ui(!busy, |ui| button(ui, Kind::Soft, if busy { "Buscando…" } else { "Buscar modelos" })).inner.clicked() {
                        let t = llm::target(&self.s);
                        self.voice.listing.run(ui.ctx(), move || (t.id.to_string(), llm::models(&t)));
                    }
                    if !self.voice.list_msg.is_empty() {
                        note(ui, &self.voice.list_msg);
                    }
                });
                let enc = cfg.key.clone();
                let k = self.voice.keys.entry(pr.id.into()).or_insert_with(|| win::unprotect(&enc));
                let hint = if pr.local { "Só se o servidor pedir" } else { "Cole a chave aqui" };
                if key_field(ui, k, &mut self.voice.show_key, hint) {
                    cfg.key = win::protect(k.trim());
                }
                if k.is_empty() && !pr.env.is_empty() && std::env::var(pr.env).is_ok_and(|v| !v.is_empty()) {
                    ui.horizontal(|ui| {
                        caption(ui, "");
                        ok(ui, "Vou usar a chave que já está configurada no seu Windows.");
                    });
                }
                ui.add_space(8.0);
                ui.horizontal(|ui| {
                    let busy = self.voice.test.busy();
                    if ui.add_enabled_ui(!busy, |ui| button(ui, Kind::Primary, if busy { "Testando…" } else { "Testar conexão" })).inner.clicked() {
                        let t = llm::target(&self.s);
                        self.voice.tested = None;
                        self.voice.test.run(ui.ctx(), move || {
                            let i = Instant::now();
                            let c = llm::Context { kind: AppKind::Other, app: "", words: &[] };
                            let raw = "hã então tipo a reunião ficou pra quinta não pra sexta às dez né";
                            llm::cleanup(&t, Cleanup::Light, Style::Formal, &c, raw).map(|s| (s, i.elapsed().as_millis()))
                        });
                    }
                    if let Some(Err(e)) = &self.voice.tested {
                        bad(ui, &format!("Não funcionou: {e}"));
                    }
                });
                if let Some(Ok((s, ms))) = &self.voice.tested {
                    ui.add_space(6.0);
                    tinted(ui, p.side, 14, |ui| {
                        ok(ui, &format!("Funcionou, em {:.1} s", *ms as f32 / 1000.0));
                        note(ui, "Falei: hã então tipo a reunião ficou pra quinta não pra sexta às dez né");
                        body(ui, format!("Ficou: {s}"));
                    });
                }
            });
            self.s.providers.insert(pr.id.into(), cfg);
            let t = llm::target(&self.s);
            ui.add_space(4.0);
            ui.horizontal(|ui| {
                let (i, s) = if t.local {
                    (icons::SHIELD, "Com este endereço, o texto fica na sua máquina ou na sua rede.".to_string())
                } else {
                    (icons::CLOUD, format!("O texto ditado vai para {}. O áudio não é enviado para a IA de revisão.", t.name))
                };
                let (r, _) = ui.allocate_exact_size(vec2(18.0, 18.0), Sense::hover());
                ui.painter().text(r.center(), Align2::CENTER_CENTER, i, ic(15.0), p.mute);
                note(ui, s);
            });
        });
    }
}

fn caption(ui: &mut Ui, s: &str) {
    let p = pal(ui);
    let (r, _) = ui.allocate_exact_size(vec2(84.0, 36.0), Sense::hover());
    ui.painter().text(r.left_center(), Align2::LEFT_CENTER, s, med(14.0), p.fg);
}
impl Window {
    /// Procurar outros modelos do Whisper no Hugging Face (formato do whisper.cpp).
    fn find_models(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        ui.add_space(4.0);
        if !self.voice.find_open {
            if button_ic(ui, Kind::Ghost, icons::SEARCH, "Procurar outros modelos").clicked() {
                self.voice.find_open = true;
            }
            return;
        }
        card(ui, 18, |ui| {
            ui.horizontal(|ui| {
                say(ui, "Procurar outros modelos", med(15.0), p.fg);
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    if icon_button(ui, icons::X, "Fechar a busca", false).clicked() {
                        self.voice.find_open = false;
                    }
                });
            });
            note(
                ui,
                "Busca no Hugging Face modelos do Whisper no formato do whisper.cpp. Tente o idioma (portuguese, ptbr), o tamanho \
                 (small, large) ou deixe em branco para ver os mais baixados. São publicados por outras pessoas: o Ditado confere \
                 se o arquivo chegou inteiro, não a qualidade. Use o Laboratório para comparar.",
            );
            let busy = self.voice.finding.busy();
            let mut go = false;
            ui.horizontal(|ui| {
                let r = search(ui, &mut self.voice.query, "Por exemplo: portuguese, large-v3, turbo", 380.0);
                go = r.lost_focus() && ui.input(|i| i.key_pressed(Key::Enter));
                go |= ui.add_enabled_ui(!busy, |ui| button(ui, Kind::Soft, if busy { "Procurando…" } else { "Procurar" })).inner.clicked();
                ui.add_space(8.0);
                // mudar a caixinha já procura de novo
                go |= toggle(ui, &mut self.voice.pt_only, "Só em português").changed();
                note(ui, "Só em português (ptbr)");
            });
            if go && !busy {
                let (q, pt) = (self.voice.query.clone(), self.voice.pt_only);
                self.voice.finding.run(ui.ctx(), move || engine::search(&q, pt));
            }
            if busy {
                ui.horizontal(|ui| {
                    ui.spinner();
                    note(ui, "Procurando e medindo os arquivos de cada modelo…");
                });
            }
            let mut found = self.voice.found.clone();
            if let Some(Ok(l)) = found.as_mut() {
                if !l.is_empty() {
                    if self.voice.sort.is_empty() {
                        self.voice.sort = "popular".into();
                    }
                    let items: Vec<(String, String)> = SORTS.iter().map(|(a, b)| (a.to_string(), b.to_string())).collect();
                    ui.horizontal(|ui| {
                        note(ui, format!("{} modelos · ordenar por", l.len()));
                        select(ui, "ordem-modelos", &mut self.voice.sort, &items, 220.0);
                    });
                    sort_found(l, &self.voice.sort);
                }
            }
            match found {
                Some(Err(e)) => bad(ui, &e),
                Some(Ok(l)) if l.is_empty() => {
                    note(ui, "Nada encontrado. Tente outro termo, em inglês costuma dar mais resultados.");
                }
                Some(Ok(l)) => {
                    ui.add_space(4.0);
                    for f in l {
                        self.found_repo(ui, &f);
                    }
                }
                None => {}
            }
        });
    }

    fn found_repo(&mut self, ui: &mut Ui, f: &engine::Found) {
        let p = pal(ui);
        let open = self.voice.open_repo.as_deref() == Some(f.repo.as_str());
        line(ui);
        ui.horizontal(|ui| {
            say(ui, &f.repo, med(14.0), p.fg);
            for l in f.languages.iter().take(4) {
                chip(ui, &language(l), p.sec, p.soft);
            }
            if f.english_only() {
                chip(ui, "só inglês", p.sec, p.soft);
            }
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                let n = if f.files.len() == 1 { "Ver o arquivo".to_string() } else { format!("Ver {} arquivos", f.files.len()) };
                if !f.files.is_empty() && button(ui, Kind::Soft, if open { "Fechar" } else { &n }).clicked() {
                    self.voice.open_repo = if open { None } else { Some(f.repo.clone()) };
                }
                if button(ui, Kind::Ghost, "Página").on_hover_text("Abre a página do modelo no navegador").clicked() {
                    ui.ctx().open_url(OpenUrl::new_tab(format!("https://huggingface.co/{}", f.repo)));
                }
            });
        });
        note(ui, facts(f));
        if !open {
            return;
        }
        let running = self.core.dl.running.load(Ordering::Relaxed);
        for x in &f.files {
            let c = crate::store::CustomModel { repo: f.repo.clone(), file: x.file.clone(), bytes: x.bytes, sha256: x.sha256.clone() };
            let m = engine::register(&c);
            let added = self.s.custom_models.contains(&c);
            ui.horizontal(|ui| {
                ui.add_space(14.0);
                say(ui, &x.file, reg(13.5), p.fg);
                note(ui, size(x.bytes));
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    if m.ready() {
                        chip(ui, "Baixado", p.pill, p.pill_fg);
                    } else if added && running && self.s.asr.model == m.id {
                        note(ui, "Baixando, veja na lista acima");
                    } else if ui.add_enabled_ui(!running, |ui| button_ic(ui, Kind::Soft, icons::DOWNLOAD, "Adicionar e baixar")).inner.clicked() {
                        if !added {
                            self.s.custom_models.push(c.clone());
                        }
                        self.s.asr.model = m.id.into();
                        self.core.start_download(m.id);
                    }
                });
            });
        }
    }
}

const SORTS: &[(&str, &str)] = &[
    ("popular", "Mais baixados"),
    ("likes", "Mais curtidos"),
    ("new", "Mais novos"),
    ("updated", "Atualizados há menos tempo"),
    ("small", "Menor tamanho"),
    ("large", "Maior tamanho"),
    ("name", "Nome"),
];

fn sort_found(l: &mut [engine::Found], how: &str) {
    match how {
        "likes" => l.sort_by(|a, b| b.likes.cmp(&a.likes)),
        "new" => l.sort_by(|a, b| b.created.cmp(&a.created)),
        "updated" => l.sort_by(|a, b| b.updated.cmp(&a.updated)),
        // sem tamanho conhecido vai para o fim
        "small" => l.sort_by_key(|f| if f.files.is_empty() { u64::MAX } else { f.smallest() }),
        "large" => l.sort_by(|a, b| b.largest().cmp(&a.largest())),
        "name" => l.sort_by_key(|f| f.repo.to_lowercase()),
        _ => l.sort_by(|a, b| (b.downloads, b.downloads_ever, b.likes).cmp(&(a.downloads, a.downloads_ever, a.likes))),
    }
}

fn size(b: u64) -> String {
    if b >= 1_000_000_000 {
        format!("{:.1} GB", b as f64 / 1e9).replace('.', ",")
    } else {
        mb(b)
    }
}

/// "mar 2023" a partir de "2023-03-22".
fn month(d: &str) -> String {
    const M: [&str; 12] = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
    let (y, m) = (d.get(..4).unwrap_or(""), d.get(5..7).and_then(|m| m.parse::<usize>().ok()).unwrap_or(0));
    if m == 0 || m > 12 { String::new() } else { format!("{} {y}", M[m - 1]) }
}

fn language(code: &str) -> String {
    let name = match code {
        "pt" => "português",
        "en" => "inglês",
        "es" => "espanhol",
        "fr" => "francês",
        "de" => "alemão",
        "it" => "italiano",
        "ja" => "japonês",
        "ko" => "coreano",
        "zh" => "chinês",
        "ru" => "russo",
        "sv" => "sueco",
        "no" | "nb" => "norueguês",
        "fa" => "persa",
        "ar" => "árabe",
        "hi" => "hindi",
        "nl" => "holandês",
        "pl" => "polonês",
        _ => code,
    };
    name.to_string()
}

/// Uma linha com o que ajuda a escolher.
fn facts(f: &engine::Found) -> String {
    let mut v = vec![];
    match (f.smallest(), f.largest()) {
        (0, _) => {}
        (a, b) if a == b => v.push(size(a)),
        (a, b) => v.push(format!("{} a {}", size(a), size(b))),
    }
    if f.downloads > 0 {
        v.push(format!("{} downloads no mês", num(f.downloads)));
    } else if f.downloads_ever > 0 {
        v.push(format!("{} downloads no total", num(f.downloads_ever)));
    }
    v.push(if f.likes == 1 { "1 curtida".into() } else { format!("{} curtidas", num(f.likes)) });
    let (c, u) = (month(&f.created), month(&f.updated));
    if !c.is_empty() {
        v.push(format!("publicado em {c}"));
    }
    if !u.is_empty() && u != c {
        v.push(format!("atualizado em {u}"));
    }
    if !f.base.is_empty() {
        v.push(format!("baseado em {}", f.base));
    }
    if !f.license.is_empty() {
        v.push(format!("licença {}", f.license.to_uppercase()));
    }
    v.join(" · ")
}

fn label_field(ui: &mut Ui, name: &str, v: &mut String, hint: &str) {
    ui.horizontal(|ui| {
        caption(ui, name);
        field(ui, v, hint, 480.0);
    });
}
fn key_field(ui: &mut Ui, v: &mut String, show: &mut bool, hint: &str) -> bool {
    let p = pal(ui);
    let mut hit = false;
    ui.horizontal(|ui| {
        caption(ui, "Chave");
        let r = ui.add(
            TextEdit::singleline(v)
                .password(!*show)
                .hint_text(RichText::new(hint).color(p.mute))
                .desired_width(330.0)
                .align(Align2::LEFT_CENTER)
                .min_size(vec2(0.0, 36.0))
                .margin(Margin::symmetric(11, 8)),
        );
        edit_menu(&r);
        hit = r.changed();
        // troca a chave inteira pelo que foi copiado
        if button(ui, Kind::Soft, "Colar").clicked() {
            if let Some(t) = win::clipboard_text() {
                *v = t;
                hit = true;
            }
        }
        if icon_button(ui, if *show { icons::EYE_OFF } else { icons::EYE }, if *show { "Esconder" } else { "Mostrar" }, false).clicked() {
            *show = !*show;
        }
        note(ui, "Guardada cifrada pelo Windows");
    });
    hit
}

pub fn ok(ui: &mut Ui, s: &str) {
    let p = pal(ui);
    ui.horizontal(|ui| {
        let (r, _) = ui.allocate_exact_size(vec2(18.0, 18.0), Sense::hover());
        ui.painter().text(r.center(), Align2::CENTER_CENTER, icons::CIRCLE_CHECK, ic(15.0), p.green);
        say(ui, s, reg(13.5), p.green);
    });
}
pub fn bad(ui: &mut Ui, s: &str) {
    let p = pal(ui);
    ui.horizontal(|ui| {
        let (r, _) = ui.allocate_exact_size(vec2(18.0, 18.0), Sense::hover());
        ui.painter().text(r.center(), Align2::CENTER_CENTER, icons::CIRCLE_ALERT, ic(15.0), p.red);
        say(ui, s, reg(13.5), p.red);
    });
}

pub fn choice(ui: &mut Ui, s: &str, on: bool) -> Response {
    let p = pal(ui);
    let g = ui.painter().layout_no_wrap(s.into(), med(14.0), p.fg);
    let (r, resp) = ui.allocate_exact_size(vec2(g.size().x + 28.0, 36.0), Sense::click());
    let fill = if on { p.pill } else if resp.hovered() { p.hover } else { p.bg };
    ui.painter().rect(r, 9.0, fill, Stroke::new(1.0, if on { p.pill_fg } else { p.line }), StrokeKind::Inside);
    let c = if on { p.pill_fg } else { p.fg };
    ui.painter().galley_with_override_text_color(r.center() - g.size() / 2.0, g, c);
    resp.widget_info(|| WidgetInfo::selected(Role::RadioButton, true, on, s));
    resp.on_hover_cursor(CursorIcon::PointingHand)
}

/// Cartões grandes lado a lado, um escolhido.
pub fn pick(ui: &mut Ui, cur: &mut String, items: &[(&str, &str, &str, &str)]) {
    let p = pal(ui);
    let n = items.len() as f32;
    let w = (ui.available_width() - 12.0 * (n - 1.0)) / n;
    ui.horizontal(|ui| {
        ui.spacing_mut().item_spacing.x = 12.0;
        for (id, icon, name, about) in items {
            let on = cur == id;
            let (r, resp) = ui.allocate_exact_size(vec2(w, 78.0), Sense::click());
            let fill = if on { p.pill } else if resp.hovered() { p.hover } else { p.bg };
            ui.painter().rect(r, 14.0, fill, Stroke::new(1.0, if on { p.pill_fg } else { p.line }), StrokeKind::Inside);
            ui.painter().text(pos2(r.left() + 28.0, r.center().y), Align2::CENTER_CENTER, icon, ic(21.0), p.fg);
            ui.painter().text(pos2(r.left() + 54.0, r.top() + 25.0), Align2::LEFT_CENTER, name, med(15.0), p.fg);
            let g = ui.painter().layout(about.to_string(), reg(13.0), p.mute, w - 70.0);
            ui.painter().galley(pos2(r.left() + 54.0, r.top() + 37.0), g, p.mute);
            resp.widget_info(|| WidgetInfo::selected(Role::RadioButton, true, on, *name));
            if resp.on_hover_cursor(CursorIcon::PointingHand).clicked() {
                *cur = id.to_string();
            }
        }
    });
}
