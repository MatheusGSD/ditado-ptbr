//! Laboratório: compara os modelos de voz e as IAs de revisão neste computador, com a voz da própria pessoa.
use super::kit::*;
use super::{scaffold, short_device, Window};
use crate::session::Page;
use crate::store::{AppKind, Style};
use crate::{audio, engine, icons, llm, text};
use eframe::egui::*;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// Texto para ler em voz alta: frases comuns, dois nomes e nenhum número (que cada modelo escreve de um jeito).
const READ: &str = "Bom dia, pessoal. A reunião de quinta-feira mudou para depois do almoço. Por favor, tragam o relatório de vendas \
e as sugestões para o novo site. Se tiverem alguma dúvida, falem com a Juliana ou com o Ricardo.";
const MAX_SECS: f32 = 40.0;

/// Ideias para as próximas ondas (a lista completa, com o porquê, está no BACKLOG.md).
const NEXT: &[(&str, &str)] = &[
    ("Ditar já traduzido", "Fale em português e o texto sai em inglês ou outra língua onde está o cursor."),
    ("Transcrever um arquivo", "Arraste um áudio ou vídeo para a janela e receba o texto."),
    ("Quem falou o quê", "Nas reuniões, separar as outras pessoas e dar nome a cada voz, tudo guardado só aqui."),
    ("Legendas traduzidas ao vivo", "Numa reunião em outra língua, legenda em português enquanto as pessoas falam."),
];

pub struct Row {
    /// Como voltar a usar: (motor, modelo, placa de vídeo). Vazio para "só regras".
    use_it: Option<(String, String, bool)>,
    name: String,
    place: String,
    open_ms: u128,
    run_ms: u128,
    errors: usize,
    total: usize,
    text: String,
    fail: String,
}

#[derive(Default)]
pub struct LabState {
    reference: String,
    rec: Option<(audio::Capture, Instant)>,
    pcm: Vec<f32>,
    level: f32,
    mic_err: String,
    cpu_too: bool,
    step: Arc<Mutex<String>>,
    asr: Task<Vec<Row>>,
    asr_rows: Vec<Row>,
    ai: Task<Vec<Row>>,
    ai_rows: Vec<Row>,
}

impl LabState {
    pub fn leave(&mut self) {
        // o microfone não fica ligado fora desta tela
        if let Some((c, _)) = self.rec.take() {
            self.pcm.extend(c.take());
        }
    }
}

fn secs(ms: u128) -> String {
    format!("{:.1} s", ms as f32 / 1000.0).replace('.', ",")
}

/// Menos erros primeiro; entre os que ficam a até 1 palavra do melhor, o mais rápido.
fn best(rows: &[Row]) -> Option<usize> {
    let ok: Vec<usize> = (0..rows.len()).filter(|i| rows[*i].fail.is_empty() && rows[*i].use_it.is_some()).collect();
    let least = ok.iter().map(|i| rows[*i].errors).min()?;
    ok.into_iter().filter(|i| rows[*i].errors <= least + 1).min_by_key(|i| rows[*i].run_ms)
}

impl Window {
    pub fn lab(&mut self, ui: &mut Ui) {
        if self.lab.reference.is_empty() {
            self.lab.reference = READ.into();
        }
        if let Some(r) = self.lab.asr.take() {
            self.lab.asr_rows = r;
            self.lab.ai_rows.clear();
        }
        if let Some(r) = self.lab.ai.take() {
            self.lab.ai_rows = r;
        }
        if self.lab.asr.busy() || self.lab.ai.busy() {
            ui.ctx().request_repaint_after(Duration::from_millis(250));
        }
        scaffold(ui, "*Laboratório*", "Recursos em teste. Os resultados ficam só neste computador.", |ui| {
            self.bench_voice(ui);
            ui.add_space(20.0);
            self.bench_ai(ui);
            ui.add_space(20.0);
            self.next_waves(ui);
        });
    }

    fn bench_voice(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        title(ui, "Qual modelo de voz é melhor aqui?");
        card(ui, 20, |ui| {
            say(ui, "1. Leia este texto em voz alta, no seu ritmo normal", med(15.0), p.fg);
            note(ui, "Se preferir ler outra coisa, troque o texto abaixo pelo que você vai falar. É com ele que os erros são contados.");
            area(ui, &mut self.lab.reference, "O texto que você vai ler", 3);
            ui.add_space(6.0);
            ui.horizontal(|ui| {
                let recording = self.lab.rec.is_some();
                let busy = self.lab.asr.busy();
                let label = if recording { "Parar" } else if self.lab.pcm.is_empty() { "Gravar leitura" } else { "Gravar de novo" };
                let icon = if recording { icons::CIRCLE_STOP } else { icons::MIC };
                if ui.add_enabled_ui(!busy, |ui| button_ic(ui, Kind::Primary, icon, label)).inner.clicked() {
                    if recording {
                        self.lab.leave();
                    } else {
                        self.lab.pcm.clear();
                        self.lab.mic_err.clear();
                        match audio::microphone(&self.s.mic) {
                            Ok(c) => self.lab.rec = Some((c, Instant::now())),
                            Err(e) => self.lab.mic_err = e,
                        }
                    }
                }
                if ui.add_enabled_ui(!busy && !recording, |ui| button_ic(ui, Kind::Soft, icons::FOLDER_OPEN, "Usar um arquivo WAV")).inner.clicked() {
                    if let Some(f) = rfd::FileDialog::new().add_filter("Áudio WAV", &["wav"]).pick_file() {
                        match audio::load_wav(&f) {
                            Ok(pcm) => {
                                self.lab.pcm = pcm;
                                self.lab.mic_err.clear();
                            }
                            Err(e) => self.lab.mic_err = e,
                        }
                    }
                }
                if let Some((c, t)) = &self.lab.rec {
                    self.lab.pcm.extend(c.take());
                    let l = (c.shared.level().sqrt() * 2.2).min(1.0);
                    self.lab.level += (l - self.lab.level) * 0.3;
                    progress(ui, self.lab.level, 160.0);
                    let s = t.elapsed().as_secs_f32();
                    note(ui, format!("{:.0} s", s));
                    ui.ctx().request_repaint_after(Duration::from_millis(30));
                    if s >= MAX_SECS {
                        self.lab.leave();
                    }
                } else if !self.lab.pcm.is_empty() {
                    note(ui, format!("{:.0} s de áudio prontos", self.lab.pcm.len() as f32 / audio::RATE as f32));
                }
            });
            if !self.lab.mic_err.is_empty() {
                super::voice::bad(ui, &self.lab.mic_err);
            }

            ui.add_space(10.0);
            say(ui, "2. Compare", med(15.0), p.fg);
            let ready: Vec<&'static engine::ModelInfo> = engine::all().into_iter().filter(|m| m.ready()).collect();
            let server = self.s.asr.engine == "server";
            if ready.len() + server as usize <= 1 {
                ui.horizontal(|ui| {
                    note(ui, "Só há um modelo baixado. Baixe outro em Voz e IA para ter com o que comparar.");
                    if button(ui, Kind::Ghost, "Abrir Voz e IA").clicked() {
                        self.go(Page::Voice);
                    }
                });
            }
            ui.horizontal(|ui| {
                let can = !self.lab.pcm.is_empty() && self.lab.rec.is_none() && !self.lab.asr.busy() && (!ready.is_empty() || server);
                if ui.add_enabled_ui(can, |ui| button(ui, Kind::Orange, "Comparar modelos de voz")).inner.clicked() {
                    let (pcm, reference, cfg, langs) = (self.lab.pcm.clone(), self.lab.reference.clone(), self.s.asr.clone(), self.s.languages.clone());
                    let (gpu, cpu_too, step) = (self.s.asr.gpu, self.lab.cpu_too, self.lab.step.clone());
                    self.lab.asr.run(ui.ctx(), move || {
                        let mut rows = vec![];
                        let mut runs: Vec<(&'static engine::ModelInfo, bool)> = ready.iter().map(|m| (*m, gpu)).collect();
                        if cpu_too && gpu {
                            runs.extend(ready.iter().map(|m| (*m, false)));
                        }
                        for (m, g) in runs {
                            *step.lock().unwrap() = format!("Testando {}…", m.name);
                            rows.push(row(Some(("local".into(), m.id.into(), g)), engine::trial(m, g, &langs, &pcm), &reference, m.name));
                        }
                        if server {
                            *step.lock().unwrap() = "Testando o servidor…".into();
                            rows.push(row(Some(("server".into(), String::new(), false)), engine::trial_server(&cfg, &langs, &pcm), &reference, &cfg.server_model));
                        }
                        rows
                    });
                }
                if self.s.asr.gpu {
                    toggle(ui, &mut self.lab.cpu_too, "Também no processador");
                    note(ui, "Também no processador");
                }
                if self.lab.asr.busy() {
                    ui.spinner();
                    note(ui, self.lab.step.lock().unwrap().clone());
                }
            });
            if !self.lab.asr_rows.is_empty() {
                ui.add_space(8.0);
                if let Some(chosen) = results(ui, &self.lab.asr_rows, "Usar este", true) {
                    if let Some((eng, model, gpu)) = self.lab.asr_rows[chosen].use_it.clone() {
                        self.s.asr.engine = eng;
                        if !model.is_empty() {
                            self.s.asr.model = model;
                            self.s.asr.gpu = gpu;
                        }
                        self.tell("Pronto: o ditado passa a usar este modelo");
                    }
                }
            }
        });
    }

    fn bench_ai(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        title(ui, "Qual IA revisa melhor?");
        card(ui, 20, |ui| {
            let targets = llm::configured(&self.s);
            let heard = best(&self.lab.asr_rows).map(|i| self.lab.asr_rows[i].text.clone()).filter(|t| !t.trim().is_empty());
            note(
                ui,
                "O texto do melhor modelo de voz vai para cada IA configurada, com o nível de limpeza escolhido. \
                 As que rodam fora deste computador gastam um pouco da sua cota.",
            );
            if targets.is_empty() {
                ui.horizontal(|ui| {
                    note(ui, "Nenhuma IA configurada ainda.");
                    if button(ui, Kind::Ghost, "Escolher IA").clicked() {
                        self.go(Page::Voice);
                    }
                });
                return;
            }
            ui.horizontal(|ui| {
                let can = heard.is_some() && !self.lab.ai.busy();
                if ui.add_enabled_ui(can, |ui| button(ui, Kind::Orange, "Comparar IAs")).inner.clicked() {
                    let (raw, reference, level, step) = (heard.clone().unwrap_or_default(), self.lab.reference.clone(), self.s.cleanup, self.lab.step.clone());
                    self.lab.ai.run(ui.ctx(), move || {
                        let mut rows = vec![];
                        let plain = text::light_cleanup(&raw).0;
                        let (errors, total) = text::word_errors(&reference, &plain);
                        rows.push(Row { use_it: None, name: "Sem IA".into(), place: "Só regras".into(), open_ms: 0, run_ms: 0, errors, total, text: plain, fail: String::new() });
                        let c = llm::Context { kind: AppKind::Other, app: "", words: &[] };
                        for t in targets {
                            *step.lock().unwrap() = format!("Perguntando a {}…", t.name);
                            let start = Instant::now();
                            let r = llm::cleanup(&t, level, Style::Formal, &c, &raw).map(|text| engine::Trial {
                                device: String::new(),
                                open_ms: 0,
                                run_ms: start.elapsed().as_millis(),
                                text,
                            });
                            let name = if t.model.is_empty() { t.name.to_string() } else { format!("{} · {}", t.name, t.model) };
                            let mut r = row(Some(("llm".into(), t.id.into(), false)), r, &reference, &name);
                            r.place = if t.local { "Na sua rede".into() } else { "Na internet".into() };
                            rows.push(r);
                        }
                        rows
                    });
                }
                if heard.is_none() {
                    note(ui, "Primeiro compare os modelos de voz.");
                }
                if self.lab.ai.busy() {
                    ui.spinner();
                    note(ui, self.lab.step.lock().unwrap().clone());
                }
            });
            if !self.lab.ai_rows.is_empty() {
                ui.add_space(8.0);
                if let Some(chosen) = results(ui, &self.lab.ai_rows, "Usar esta", false) {
                    if let Some((_, id, _)) = self.lab.ai_rows[chosen].use_it.clone() {
                        self.s.provider = id;
                        self.s.llm_on = true;
                        self.tell("Pronto: a revisão passa a usar esta IA");
                    }
                }
            }
            let _ = p;
        });
    }

    fn next_waves(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        title(ui, "Nas próximas ondas");
        card(ui, 20, |ui| {
            for (head, about) in NEXT {
                ui.horizontal(|ui| {
                    chip(ui, "Em breve", p.sec, p.soft);
                    say(ui, *head, med(14.5), p.fg);
                });
                note(ui, *about);
                ui.add_space(6.0);
            }
        });
    }
}

fn row(use_it: Option<(String, String, bool)>, r: Result<engine::Trial, String>, reference: &str, name: &str) -> Row {
    match r {
        Ok(t) => {
            let (errors, total) = text::word_errors(reference, &t.text);
            Row { use_it, name: name.into(), place: short_device(&t.device), open_ms: t.open_ms, run_ms: t.run_ms, errors, total, text: t.text, fail: String::new() }
        }
        Err(e) => Row { use_it, name: name.into(), place: String::new(), open_ms: 0, run_ms: 0, errors: 0, total: 0, text: String::new(), fail: e },
    }
}

/// Uma linha por modelo, o recomendado em destaque. Devolve a linha escolhida pela pessoa.
fn results(ui: &mut Ui, rows: &[Row], use_label: &str, show_open: bool) -> Option<usize> {
    let p = pal(ui);
    let top = best(rows);
    let mut chosen = None;
    if let Some(i) = top {
        let r = &rows[i];
        let place = if r.place.is_empty() { String::new() } else { format!(", em {}", r.place) };
        super::voice::ok(ui, &format!("Recomendado neste computador: {}{place}", r.name));
    }
    for (i, r) in rows.iter().enumerate() {
        let fill = if Some(i) == top { p.pill } else { p.bg };
        tinted(ui, fill, 14, |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(|ui| {
                say(ui, &r.name, med(15.0), p.fg);
                if !r.place.is_empty() {
                    chip(ui, &r.place, p.sec, p.soft);
                }
                if r.fail.is_empty() {
                    let pct = if r.total == 0 { 0.0 } else { 100.0 * r.errors as f32 / r.total as f32 };
                    let errs = format!("{} de {} palavras diferentes ({:.0}%)", r.errors, r.total, pct);
                    say(ui, errs, reg(13.5), if r.errors == 0 { p.green } else { p.soft });
                    if r.use_it.is_some() {
                        let mut t = format!("levou {}", secs(r.run_ms));
                        if show_open && r.open_ms > 0 {
                            t.push_str(&format!(" · abriu em {}", secs(r.open_ms)));
                        }
                        note(ui, t);
                    }
                }
                if r.use_it.is_some() && r.fail.is_empty() {
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        if button(ui, Kind::Soft, use_label).clicked() {
                            chosen = Some(i);
                        }
                    });
                }
            });
            if r.fail.is_empty() {
                let shown = if r.text.trim().is_empty() { "(nada foi entendido)" } else { r.text.as_str() };
                say(ui, shown, reg(13.5), p.mute);
            } else {
                super::voice::bad(ui, &r.fail);
            }
        });
        ui.add_space(4.0);
    }
    chosen
}
