//! Configurações e ajuda.
use super::kit::*;
use super::{scaffold, Window};
use crate::audio;
use crate::hook;
use crate::icons;
use crate::session::{lock, Page};
use crate::store::{self, Action, Entry};
use crate::win;
use crate::keys as kb;
use eframe::egui::*;
use std::time::Duration;

#[derive(Clone, Copy, PartialEq, Default)]
pub enum Tab {
    #[default]
    General,
    System,
    Experimental,
    Data,
}

#[derive(Default)]
pub struct OptState {
    pub tab: Tab,
    recording: Option<Action>,
    rec_err: String,
    mics: Task<Vec<String>>,
    mic_list: Option<Vec<String>>,
    mic_test: Option<Result<audio::Capture, String>>,
    level: f32,
    wipe: Option<bool>,
}

impl OptState {
    pub fn leave(&mut self) {
        self.mic_test = None;
        self.mic_list = None;
        if self.recording.take().is_some() {
            hook::stop_recording();
        }
    }
}

const LANGS: &[(&str, &str)] = &[
    ("pt", "Português"), ("en", "Inglês"), ("es", "Espanhol"), ("fr", "Francês"), ("it", "Italiano"), ("de", "Alemão"),
    ("ja", "Japonês"), ("zh", "Chinês"), ("ko", "Coreano"), ("ru", "Russo"), ("ar", "Árabe"), ("hi", "Híndi"),
    ("nl", "Holandês"), ("pl", "Polonês"), ("tr", "Turco"), ("uk", "Ucraniano"),
];

impl Window {
    pub fn options(&mut self, ui: &mut Ui) {
        scaffold(ui, "Configurações", "", |ui| {
            tabs(
                ui,
                &mut self.opt.tab,
                &[(Tab::General, "Geral"), (Tab::System, "Sistema"), (Tab::Experimental, "Experimental"), (Tab::Data, "Dados e privacidade")],
            );
            ui.add_space(14.0);
            match self.opt.tab {
                Tab::General => self.general(ui),
                Tab::System => self.system(ui),
                Tab::Experimental => self.experimental(ui),
                Tab::Data => self.data(ui),
            }
        });
        self.recorder(ui.ctx());
    }

    fn general(&mut self, ui: &mut Ui) {
        title(ui, "Atalhos do teclado");
        card(ui, 18, |ui| {
            for (i, a) in [Action::Ptt, Action::HandsFree, Action::Cancel, Action::PasteLast, Action::CopyLast, Action::Scratchpad].into_iter().enumerate() {
                if i > 0 {
                    line(ui);
                }
                self.shortcut_row(ui, a);
            }
            line(ui);
            if button_ic(ui, Kind::Ghost, icons::ROTATE_CCW, "Voltar aos atalhos originais").clicked() {
                self.s.shortcuts = store::default_shortcuts();
            }
        });
        if !hook::ALIVE.load(std::sync::atomic::Ordering::Relaxed) && self.shot.is_none() {
            super::voice::bad(ui, "O Windows não deixou ligar os atalhos. Feche e abra o Ditado de novo.");
        }
        ui.add_space(18.0);

        title(ui, "Microfone");
        if self.opt.mic_list.is_none() && !self.opt.mics.busy() {
            self.opt.mics.run(ui.ctx(), audio::microphones);
        }
        if let Some(l) = self.opt.mics.take() {
            self.opt.mic_list = Some(l);
        }
        card(ui, 18, |ui| {
            let mut items = vec![(String::new(), "Padrão do Windows".to_string())];
            items.extend(self.opt.mic_list.iter().flatten().map(|m| (m.clone(), m.clone())));
            if !self.s.mic.is_empty() && !items.iter().any(|i| i.0 == self.s.mic) {
                items.push((self.s.mic.clone(), format!("{} (desligado)", self.s.mic)));
            }
            let changed = setting(ui, "Qual microfone usar", "Se ele não estiver ligado, uso o padrão do Windows.", |ui| {
                select(ui, "mic", &mut self.s.mic, &items, 330.0)
            });
            line(ui);
            let testing = self.opt.mic_test.is_some();
            let mut click = false;
            setting(ui, "Testar", "Fale alguma coisa e veja a barra se mexer.", |ui| {
                click = button(ui, Kind::Soft, if testing { "Parar" } else { "Testar microfone" }).clicked();
                if let Some(Ok(c)) = &self.opt.mic_test {
                    c.take();
                    let l = (c.shared.level().sqrt() * 2.2).min(1.0);
                    self.opt.level += (l - self.opt.level) * 0.3;
                    progress(ui, self.opt.level, 200.0);
                    ui.ctx().request_repaint_after(Duration::from_millis(30));
                }
            });
            if let Some(Err(e)) = &self.opt.mic_test {
                super::voice::bad(ui, e);
            }
            if click || (changed && testing) {
                self.opt.mic_test = None;
                if !testing || changed {
                    self.opt.mic_test = Some(audio::microphone(&self.s.mic));
                }
            }
        });
        ui.add_space(18.0);

        title(ui, "Idiomas");
        card(ui, 18, |ui| {
            let pt = self.s.asr.engine == "local" && crate::engine::model(&self.s.asr.model).pt_only;
            note(
                ui,
                if pt {
                    "O modelo em uso só entende português. Para outros idiomas, baixe o Whisper Turbo em Voz e IA."
                } else {
                    "Marque os idiomas que você fala. Com um só, o reconhecimento erra menos."
                },
            );
            ui.add_space(4.0);
            ui.add_enabled_ui(!pt, |ui| {
                ui.horizontal_wrapped(|ui| {
                    for (id, name) in LANGS {
                        let on = if pt { *id == "pt" } else { self.s.languages.iter().any(|l| l == id) };
                        if super::voice::choice(ui, name, on).clicked() {
                            if on && self.s.languages.len() > 1 {
                                self.s.languages.retain(|l| l != id);
                            } else if !on {
                                self.s.languages.push(id.to_string());
                            }
                        }
                    }
                });
            });
        });
    }

    pub fn shortcut_row(&mut self, ui: &mut Ui, a: Action) {
        let (name, about) = a.label();
        let name = match a {
            Action::Transform(i) => self.s.transforms.get(i as usize).map(|t| t.name.clone()).unwrap_or_else(|| name.into()),
            _ => name.into(),
        };
        let combo = self.s.shortcut(a).map(|k| kb::combo_text(k));
        setting(ui, &name, about, |ui| {
            if icon_button(ui, icons::PENCIL, "Trocar", false).clicked() {
                self.opt.recording = Some(a);
                self.opt.rec_err.clear();
                hook::start_recording();
            }
            if combo.is_some() && !matches!(a, Action::Ptt) && icon_button(ui, icons::X, "Tirar o atalho", false).clicked() {
                self.s.shortcuts.retain(|(x, _)| *x != a);
            }
            match &combo {
                Some(c) => {
                    let w = ui.available_width();
                    ui.allocate_ui_with_layout(vec2(w.min(260.0), 28.0), Layout::right_to_left(Align::Center), |ui| {
                        ui.scope(|ui| keys_rtl(ui, c));
                    });
                }
                None => {
                    note(ui, "Sem atalho");
                }
            }
        });
    }

    /// Janela que escuta o novo atalho.
    pub fn recorder(&mut self, ctx: &Context) {
        let Some(a) = self.opt.recording else { return };
        let (now, done) = hook::recording();
        ctx.request_repaint_after(Duration::from_millis(30));
        if let Some(k) = done {
            let k = kb::sorted(&k);
            let used = self.s.shortcuts.iter().find(|(x, c)| *x != a && kb::sorted(c) == k).map(|(x, _)| x.label().0);
            if k == [kb::vk::ESC] && a != Action::Cancel {
                self.opt.recording = None;
                hook::stop_recording();
                return;
            }
            match (kb::check(&k, a == Action::Cancel), used) {
                (Err(e), _) => self.opt.rec_err = e.into(),
                (_, Some(u)) => self.opt.rec_err = format!("{} já é o atalho de “{u}”", kb::combo_text(&k)),
                _ => {
                    self.s.shortcuts.retain(|(x, _)| *x != a);
                    self.s.shortcuts.push((a, k));
                    self.opt.recording = None;
                    hook::stop_recording();
                    self.tell("Atalho trocado");
                    return;
                }
            }
            hook::start_recording();
        }
        let p = ctx.data(|d| d.get_temp::<Pal>(Id::unique("pal"))).unwrap_or(LIGHT);
        let err = self.opt.rec_err.clone();
        let open = modal(ctx, "gravar-atalho", 420.0, a.label().0, |ui| {
            note(ui, "Aperte as teclas juntas e solte. Botões extras do mouse também valem.");
            ui.add_space(10.0);
            tinted(ui, p.side, 18, |ui| {
                ui.vertical_centered(|ui| {
                    let s = if now.is_empty() { "Esperando as teclas…".to_string() } else { kb::combo_text(&now) };
                    say(ui, s, med(19.0), if now.is_empty() { p.mute } else { p.fg });
                });
            });
            if !err.is_empty() {
                super::voice::bad(ui, &err);
            }
        });
        if !open {
            self.opt.recording = None;
            hook::stop_recording();
        }
    }

    fn system(&mut self, ui: &mut Ui) {
        title(ui, "Aplicativo");
        card(ui, 18, |ui| {
            setting(ui, "Abrir junto com o Windows", "Começa escondido, perto do relógio.", |ui| toggle(ui, &mut self.s.autostart, "Abrir junto com o Windows"));
            line(ui);
            setting(ui, "Mostrar a barrinha sempre", "Desligada, ela só aparece enquanto você dita.", |ui| toggle(ui, &mut self.s.show_bar, "Mostrar a barrinha"));
            line(ui);
            setting(ui, "Posição da barrinha", "Arraste a barrinha para onde preferir.", |ui| {
                if button(ui, Kind::Soft, "Voltar para o centro").clicked() {
                    lock(&self.core.settings).bar_pos = None;
                    self.s.bar_pos = None;
                }
            });
            line(ui);
            setting(ui, "Avisar quando a IA falhar", "O texto é colado mesmo assim, com as regras simples.", |ui| toggle(ui, &mut self.s.notifications, "Avisar quando a IA falhar"));
        });
        ui.add_space(18.0);
        title(ui, "Som");
        card(ui, 18, |ui| {
            setting(ui, "Sons do ditado", "Toques curtos ao começar e ao terminar.", |ui| toggle(ui, &mut self.s.sounds, "Sons do ditado"));
            line(ui);
            setting(ui, "Silenciar o computador enquanto dito", "Músicas e vídeos ficam mudos até você terminar.", |ui| toggle(ui, &mut self.s.mute_audio, "Silenciar o computador"));
        });
        ui.add_space(18.0);
        title(ui, "Aparência");
        card(ui, 18, |ui| {
            setting(ui, "Tema", "", |ui| {
                select(ui, "tema", &mut self.s.theme, &[("light".into(), "Claro".into()), ("dark".into(), "Escuro".into()), ("system".into(), "Igual ao do Windows".into())], 200.0)
            });
            line(ui);
            setting(ui, "Tamanho do texto", "", |ui| {
                let mut z = format!("{:.2}", self.s.zoom);
                let items: Vec<(String, String)> = [0.9f32, 1.0, 1.1, 1.25, 1.5].iter().map(|v| (format!("{v:.2}"), format!("{:.0}%", v * 100.0))).collect();
                if select(ui, "zoom", &mut z, &items, 200.0) {
                    self.s.zoom = z.parse().unwrap_or(1.0);
                }
            });
        });
    }

    fn experimental(&mut self, ui: &mut Ui) {
        card(ui, 18, |ui| {
            setting(ui, "Modo comando", "Selecione um texto, segure o atalho e diga o que fazer com ele. Precisa de uma IA ligada.", |ui| {
                toggle(ui, &mut self.s.command_mode, "Modo comando")
            });
            if self.s.command_mode {
                line(ui);
                self.shortcut_row(ui, Action::Command);
                if !crate::llm::ready(&self.s) {
                    ui.horizontal(|ui| {
                        super::voice::bad(ui, "Nenhuma IA ligada ainda.");
                        if button(ui, Kind::Soft, "Escolher IA").clicked() {
                            self.go(Page::Voice);
                        }
                    });
                }
            }
            line(ui);
            setting(ui, "Dizer “aperte Enter”", "No fim do ditado, envia a mensagem por você.", |ui| toggle(ui, &mut self.s.press_enter, "Dizer aperte Enter"));
        });
    }

    fn data(&mut self, ui: &mut Ui) {
        title(ui, "Guardar meus ditados");
        card(ui, 18, |ui| {
            for (i, (id, name, about)) in [
                ("store", "Neste computador", "O texto fica até você apagar. O áudio some sozinho depois de 14 dias."),
                ("day", "Por 24 horas", "Depois disso, texto e áudio são apagados."),
                ("never", "Nunca", "Nada é guardado. O histórico e os números param de crescer."),
            ]
            .into_iter()
            .enumerate()
            {
                if i > 0 {
                    line(ui);
                }
                setting(ui, name, about, |ui| {
                    let mut on = self.s.keep == id;
                    if ui.radio(on, "").clicked() {
                        on = true;
                    }
                    if on {
                        self.s.keep = id.into();
                    }
                });
            }
        });
        ui.add_space(18.0);
        title(ui, "Seus arquivos");
        card(ui, 18, |ui| {
            setting(ui, "Pasta dos dados", "Histórico, dicionário, rascunhos e reuniões, em arquivos que você pode abrir.", |ui| {
                if button_ic(ui, Kind::Soft, icons::FOLDER_OPEN, "Abrir").clicked() {
                    let d = store::data_dir();
                    let _ = std::fs::create_dir_all(&d);
                    win::open_path(&d.to_string_lossy());
                }
            });
            line(ui);
            setting(ui, "Salvar uma cópia do histórico", "Uma planilha com data, programa e texto.", |ui| {
                if button_ic(ui, Kind::Soft, icons::DOWNLOAD, "Salvar").clicked() {
                    let csv = to_csv(&lock(&self.core.lib).history);
                    std::thread::spawn(move || {
                        if let Some(f) = rfd::FileDialog::new().set_file_name("ditados.csv").add_filter("Planilha", &["csv"]).save_file() {
                            let _ = std::fs::write(f, csv);
                        }
                    });
                }
            });
            line(ui);
            setting(ui, "Apagar o áudio dos ditados", "Os textos continuam no histórico.", |ui| {
                if button(ui, Kind::Danger, "Apagar áudios").clicked() {
                    self.opt.wipe = Some(false);
                }
            });
            line(ui);
            setting(ui, "Apagar todo o histórico", "Textos e áudios. Dicionário e rascunhos ficam.", |ui| {
                if button(ui, Kind::Danger, "Apagar tudo").clicked() {
                    self.opt.wipe = Some(true);
                }
            });
        });
        if let Some(all) = self.opt.wipe {
            let mut yes = false;
            let open = modal(ui.ctx(), "limpar", 420.0, if all { "Apagar todo o histórico?" } else { "Apagar todos os áudios?" }, |ui| {
                note(ui, "Não dá para desfazer.");
                ui.add_space(10.0);
                yes = button(ui, Kind::Danger, "Apagar").clicked();
            });
            if yes {
                let mut l = lock(&self.core.lib);
                for e in l.history.iter_mut().filter(|e| e.audio) {
                    let _ = std::fs::remove_file(Entry::audio_path(&e.id));
                    e.audio = false;
                }
                if all {
                    l.history.clear();
                }
                l.save_history();
                drop(l);
                self.core.touched();
                self.tell("Apagado");
            }
            if yes || !open {
                self.opt.wipe = None;
            }
        }
    }

    pub fn help(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        scaffold(ui, "Como *usar*", "", |ui| {
            let ptt = self.s.shortcut_text(Action::Ptt);
            let hf = self.s.shortcut_text(Action::HandsFree);
            let w = (ui.available_width() - 24.0) / 3.0;
            ui.horizontal_top(|ui| {
                ui.spacing_mut().item_spacing.x = 12.0;
                for (i, (h, t)) in [
                    ("Segure e fale", format!("Clique em um campo de texto, segure {ptt}, fale e solte.")),
                    ("Fale sem segurar", format!("Aperte {hf} para começar e de novo para terminar. Ou clique na barrinha.")),
                    ("Mudou de ideia?", format!("{} cancela. O áudio fica no histórico, se você quiser recuperar.", self.s.shortcut_text(Action::Cancel))),
                ]
                .into_iter()
                .enumerate()
                {
                    let (r, _) = ui.allocate_exact_size(vec2(w, 138.0), Sense::hover());
                    ui.painter().rect_filled(r, 14.0, p.side);
                    ui.painter().text(r.min + vec2(18.0, 28.0), Align2::LEFT_CENTER, (i + 1).to_string(), serif(26.0), p.fg);
                    ui.painter().text(r.min + vec2(18.0, 56.0), Align2::LEFT_CENTER, h, med(15.0), p.fg);
                    let g = ui.painter().layout(t, reg(13.5), p.soft, w - 34.0);
                    ui.painter().galley(r.min + vec2(18.0, 70.0), g, p.soft);
                }
            });
            ui.add_space(20.0);
            title(ui, "O que você pode dizer");
            card(ui, 18, |ui| {
                for (i, (a, b)) in [
                    ("novo parágrafo", "Pula uma linha em branco. Vale sozinho ou no meio da fala."),
                    ("nova linha", "Desce uma linha."),
                    ("apaga isso", "Desfaz o último ditado colado na janela."),
                    ("um gatilho seu", "O texto cadastrado em Atalhos de texto entra no lugar, igualzinho."),
                    ("aperte Enter", "Envia no fim do ditado, se estiver ligado em Experimental."),
                ]
                .into_iter()
                .enumerate()
                {
                    if i > 0 {
                        line(ui);
                    }
                    setting(ui, &format!("“{a}”"), b, |_| {});
                }
            });
            ui.add_space(20.0);
            title(ui, "Se algo não funcionar");
            for (q, a) in [
                ("O texto não aparece", "Clique no campo antes de ditar. Programas abertos como administrador não aceitam colagem de outros; nesse caso o texto fica copiado e basta apertar Ctrl+V."),
                ("Está lento", "Em Voz e IA, deixe ligada a placa de vídeo. Se a demora for da IA de revisão, use um modelo menor ou desligue a revisão."),
                ("Ele erra um nome", "Cadastre a palavra no Dicionário. Dá para ensinar a grafia errada que aparece e a certa."),
                ("A IA não responde", "O ditado é colado mesmo assim. Em Voz e IA, use Testar conexão para ver o motivo."),
                ("Onde ficam meus dados", "Em uma pasta neste computador, que você abre em Configurações, Dados e privacidade."),
            ] {
                CollapsingHeader::new(RichText::new(q).font(med(14.5))).id_salt(q).show(ui, |ui| {
                    say(ui, a, reg(14.0), p.soft);
                });
            }
            ui.add_space(16.0);
            note(ui, concat!("Ditado, versão ", env!("CARGO_PKG_VERSION")));
        });
    }
}

fn keys_rtl(ui: &mut Ui, c: &str) {
    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
        let p = pal(ui);
        ui.spacing_mut().item_spacing.x = 5.0;
        for k in c.split(" + ").collect::<Vec<_>>().into_iter().rev() {
            let g = ui.painter().layout_no_wrap(k.into(), med(12.5), p.fg);
            let (r, _) = ui.allocate_exact_size(vec2((g.size().x + 14.0).max(26.0), 26.0), Sense::hover());
            ui.painter().rect(r, 6.0, p.card, Stroke::new(1.0, p.sec), StrokeKind::Inside);
            ui.painter().galley(r.center() - g.size() / 2.0, g, p.fg);
        }
    });
}

/// Planilha com ponto e vírgula e BOM, do jeito que o Excel em português abre direto.
pub fn to_csv(h: &[Entry]) -> String {
    let q = |s: &str| {
        // célula que começa com = + - @ seria lida como fórmula
        let s = if s.starts_with(['=', '+', '-', '@']) { format!("'{s}") } else { s.to_string() };
        format!("\"{}\"", s.replace('"', "\"\""))
    };
    let mut o = String::from("\u{feff}Data;Programa;Palavras;Texto;Original\r\n");
    for e in h.iter().filter(|e| e.status == store::Status::Done) {
        o.push_str(&format!("{};{};{};{};{}\r\n", e.at.format("%d/%m/%Y %H:%M"), q(&e.app), e.words, q(e.shown()), q(&e.raw)));
    }
    o
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn csv_is_safe() {
        let e = Entry { text: "=1+1; \"oi\"".into(), raw: "a".into(), ..Default::default() };
        assert!(to_csv(&[e]).contains("\"'=1+1; \"\"oi\"\"\""));
    }
}
