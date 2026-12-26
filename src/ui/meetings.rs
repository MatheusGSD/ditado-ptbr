//! Reuniões: lista, gravação ao vivo, transcrição e resumo.
use super::kit::*;
use super::{scaffold, Window};
use crate::icons;
use crate::llm;
use crate::meeting;
use crate::session::{lock, Page};
use crate::store::Meeting;
use eframe::egui::*;
use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

#[derive(Clone, Copy, PartialEq, Default)]
enum Tab {
    Notes,
    #[default]
    Lines,
    Summary,
}

#[derive(Default)]
pub struct MeetState {
    open: Option<String>,
    tab: Tab,
    query: String,
    save: Option<Instant>,
    sum: Task<Result<(), String>>,
    delete: bool,
}

impl Window {
    pub fn meetings(&mut self, ui: &mut Ui) {
        if let Some(r) = self.meet.sum.take() {
            match r {
                Ok(()) => self.meet.tab = Tab::Summary,
                Err(e) => self.tell(e),
            }
        }
        if self.meet.save.is_some_and(|t| Instant::now() >= t) {
            self.meet.save = None;
            lock(&self.core.lib).save_meetings();
        }
        let m = self.meet.open.as_ref().and_then(|id| lock(&self.core.lib).meetings.iter().find(|m| m.id == *id).cloned());
        match m {
            Some(m) => self.meeting(ui, m),
            None => self.meeting_list(ui),
        }
    }

    fn begin_meeting(&mut self) {
        match meeting::start(&self.core) {
            Ok(id) => {
                self.meet.open = Some(id);
                self.meet.tab = Tab::Lines;
            }
            Err(e) => self.tell(e),
        }
    }

    fn meeting_list(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        scaffold(ui, "Reuniões", "Grava o seu microfone e o som do computador, transcreve enquanto vocês falam e resume no final.", |ui| {
            let live = lock(&self.core.meeting).as_ref().map(|l| l.id.clone());
            let mut go = false;
            search_row(ui, &mut self.meet.query, "Procurar nas reuniões", |ui| {
                go = if live.is_some() {
                    button_ic(ui, Kind::Orange, icons::CIRCLE_DOT, "Ver a que está gravando").clicked()
                } else {
                    button_ic(ui, Kind::Primary, icons::CIRCLE_DOT, "Gravar reunião").clicked()
                };
            });
            match &live {
                Some(id) if go => self.meet.open = Some(id.clone()),
                None if go => self.begin_meeting(),
                _ => {}
            }
            ui.add_space(8.0);
            let q = self.meet.query.to_lowercase();
            let list: Vec<(String, String, String, String)> = lock(&self.core.lib)
                .meetings
                .iter()
                .rev()
                .filter(|m| q.is_empty() || m.title.to_lowercase().contains(&q) || m.notes.to_lowercase().contains(&q) || m.lines.iter().any(|l| l.text.to_lowercase().contains(&q)))
                .map(|m| {
                    let sub = m.lines.first().map(|l| l.text.clone()).unwrap_or_else(|| "Sem falas".into());
                    (m.id.clone(), name(m), format!("{} · {}", short_date(m.at), meeting::clock(m.secs * 1000)), sub)
                })
                .collect();
            card(ui, 8, |ui| {
                ui.spacing_mut().item_spacing.y = 0.0;
                if list.is_empty() {
                    empty(ui, icons::CIRCLE_DOT, "Nenhuma reunião ainda", "Funciona com qualquer programa de chamada. Avise as outras pessoas que você vai gravar.");
                }
                for (i, (id, t, when, sub)) in list.iter().enumerate() {
                    let (r, resp) = ui.allocate_exact_size(vec2(ui.available_width(), 66.0), Sense::click());
                    if resp.hovered() {
                        ui.painter().rect_filled(r, 10.0, p.hover);
                    }
                    if i > 0 {
                        ui.painter().hline(r.x_range(), r.top(), Stroke::new(1.0, p.line));
                    }
                    let c = ui.painter().with_clip_rect(Rect::from_min_max(r.min, pos2(r.right() - 200.0, r.bottom())));
                    c.text(r.min + vec2(16.0, 24.0), Align2::LEFT_CENTER, t, med(14.5), p.fg);
                    c.text(r.min + vec2(16.0, 45.0), Align2::LEFT_CENTER, sub, reg(13.0), p.mute);
                    let on = live.as_ref() == Some(id);
                    ui.painter().text(pos2(r.right() - 16.0, r.center().y), Align2::RIGHT_CENTER, if on { "Gravando agora" } else { when }, reg(13.0), if on { p.red } else { p.mute });
                    resp.widget_info(|| WidgetInfo::labeled(Role::Button, true, t));
                    if resp.on_hover_cursor(CursorIcon::PointingHand).clicked() {
                        self.meet.open = Some(id.clone());
                    }
                }
            });
        });
    }

    fn meeting(&mut self, ui: &mut Ui, mut m: Meeting) {
        let p = pal(ui);
        let live = lock(&self.core.meeting).as_ref().filter(|l| l.id == m.id).map(|l| {
            (l.started.elapsed(), l.finishing, l.warning.clone(), f32::from_bits(l.meter.me.load(Ordering::Relaxed)), f32::from_bits(l.meter.others.load(Ordering::Relaxed)))
        });
        if live.is_some() {
            ui.ctx().request_repaint_after(Duration::from_millis(80));
        }
        let (t0, n0) = (m.title.clone(), m.notes.clone());
        let mut close = false;
        scaffold(ui, "", "", |ui| {
            ui.horizontal(|ui| {
                if button_ic(ui, Kind::Ghost, icons::CHEVRON_LEFT, "Reuniões").clicked() {
                    close = true;
                }
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    if live.is_none() {
                        if icon_button(ui, icons::TRASH_2, "Apagar", false).clicked() {
                            self.meet.delete = true;
                        }
                        if icon_button(ui, icons::COPY, "Copiar esta aba", false).clicked() {
                            let t = match self.meet.tab {
                                Tab::Notes => m.notes.clone(),
                                Tab::Lines => meeting::transcript(&m),
                                Tab::Summary => m.summary.clone(),
                            };
                            self.copy(&t);
                        }
                    }
                });
            });
            let hint = name(&Meeting { title: String::new(), at: m.at, ..Default::default() });
            ui.add(
                TextEdit::singleline(&mut m.title)
                    .frame(Frame::NONE)
                    .font(serif(32.0))
                    .hint_text(RichText::new(hint).font(serif(32.0)).color(p.mute))
                    .desired_width(f32::INFINITY),
            );
            if live.is_none() {
                note(ui, format!("{}  ·  {}", short_date(m.at), meeting::clock(m.secs * 1000)));
            }
            if let Some((t, finishing, warn, me, others)) = &live {
                ui.add_space(6.0);
                tinted(ui, p.side, 14, |ui| {
                    ui.horizontal(|ui| {
                        let (r, _) = ui.allocate_exact_size(vec2(14.0, 14.0), Sense::hover());
                        let a = 0.55 + 0.45 * (ui.input(|i| i.time) * 3.0).sin() as f32;
                        ui.painter().circle_filled(r.center(), 5.0, p.red.gamma_multiply(if *finishing { 0.4 } else { a }));
                        say(ui, if *finishing { "Terminando…".into() } else { meeting::clock(t.as_millis() as u64) }, med(15.0), p.fg);
                        ui.add_space(14.0);
                        note(ui, "Você");
                        progress(ui, me.sqrt() * 2.2, 90.0);
                        note(ui, "Outros");
                        progress(ui, others.sqrt() * 2.0, 90.0);
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            if ui.add_enabled_ui(!*finishing, |ui| button_ic(ui, Kind::Primary, icons::CIRCLE_STOP, "Terminar")).inner.clicked() {
                                meeting::stop(&self.core);
                            }
                        });
                    });
                    if let Some(w) = warn {
                        super::voice::bad(ui, w);
                    }
                });
            }
            ui.add_space(8.0);
            tabs(ui, &mut self.meet.tab, &[(Tab::Notes, "Minhas anotações"), (Tab::Lines, "Transcrição"), (Tab::Summary, "Resumo")]);
            ui.add_space(12.0);
            match self.meet.tab {
                Tab::Notes => {
                    area(ui, &mut m.notes, "Escreva ou dite o que for importante. A IA usa isto no resumo.", 14);
                }
                Tab::Lines => {
                    if m.lines.is_empty() {
                        empty(ui, icons::AUDIO_LINES, if live.is_some() { "Ouvindo…" } else { "Nenhuma fala" }, "As falas aparecem aqui depois de cada pausa.");
                    }
                    for l in &m.lines {
                        ui.horizontal_top(|ui| {
                            let (r, _) = ui.allocate_exact_size(vec2(96.0, 22.0), Sense::hover());
                            ui.painter().text(pos2(r.left(), r.top() + 10.0), Align2::LEFT_CENTER, if l.me { "Você" } else { "Outros" }, med(13.5), if l.me { p.pill_fg } else { p.teal });
                            ui.painter().text(pos2(r.left() + 52.0, r.top() + 10.5), Align2::LEFT_CENTER, meeting::clock(l.ms), reg(12.0), p.mute);
                            say(ui, &l.text, reg(14.5), p.fg);
                        });
                        ui.add_space(3.0);
                    }
                }
                Tab::Summary => {
                    if m.summary.is_empty() {
                        let ready = llm::ready(&self.s);
                        empty(
                            ui,
                            icons::SPARKLES,
                            if live.is_some() { "O resumo sai no final" } else { "Ainda sem resumo" },
                            if ready { "A IA escreve um resumo com as decisões e os próximos passos." } else { "Ligue uma IA local ou por API para ter resumos." },
                        );
                        if live.is_none() {
                            ui.vertical_centered(|ui| {
                                if !ready {
                                    if button(ui, Kind::Orange, "Escolher IA").clicked() {
                                        self.go(Page::Voice);
                                    }
                                } else {
                                    self.summarize_button(ui, &m.id, "Resumir agora");
                                }
                            });
                        }
                    } else {
                        for l in m.summary.lines() {
                            let t = l.trim().trim_start_matches('#').trim().trim_matches('*').trim_end_matches(':');
                            if t.is_empty() {
                                ui.add_space(6.0);
                            } else if matches!(t, "Resumo" | "Decisões" | "Próximos passos") {
                                say(ui, t, med(16.0), p.fg);
                            } else if let Some(x) = t.strip_prefix("- ").or(t.strip_prefix("* ")) {
                                ui.horizontal_top(|ui| {
                                    let (r, _) = ui.allocate_exact_size(vec2(14.0, 20.0), Sense::hover());
                                    ui.painter().circle_filled(r.center(), 2.2, p.fg);
                                    say(ui, x.replace("**", ""), reg(15.0), p.fg);
                                });
                            } else {
                                say(ui, t.replace("**", ""), reg(15.0), p.fg);
                            }
                        }
                        ui.add_space(10.0);
                        if live.is_none() {
                            self.summarize_button(ui, &m.id, "Refazer o resumo");
                        }
                    }
                }
            }
        });
        if m.title != t0 || m.notes != n0 {
            if let Some(x) = lock(&self.core.lib).meetings.iter_mut().find(|x| x.id == m.id) {
                x.title = m.title.clone();
                x.notes = m.notes.clone();
            }
            self.meet.save = Some(Instant::now() + Duration::from_millis(600));
            ui.ctx().request_repaint_after(Duration::from_millis(650));
        }
        if self.meet.delete {
            let mut yes = false;
            let open = modal(ui.ctx(), "apagar-reuniao", 400.0, "Apagar esta reunião?", |ui| {
                note(ui, "A transcrição, as anotações e o resumo somem deste computador.");
                ui.add_space(10.0);
                yes = button(ui, Kind::Danger, "Apagar").clicked();
            });
            if yes {
                let mut l = lock(&self.core.lib);
                l.meetings.retain(|x| x.id != m.id);
                l.save_meetings();
                drop(l);
                self.core.touched();
                close = true;
            }
            if yes || !open {
                self.meet.delete = false;
            }
        }
        if close {
            self.meet.open = None;
        }
    }

    fn summarize_button(&mut self, ui: &mut Ui, id: &str, label: &str) {
        let busy = self.meet.sum.busy();
        if ui.add_enabled_ui(!busy, |ui| button_ic(ui, Kind::Soft, icons::SPARKLES, if busy { "Resumindo…" } else { label })).inner.clicked() {
            let (c, id) = (self.core.clone(), id.to_string());
            self.meet.sum.run(ui.ctx(), move || meeting::resume(&c, &id));
        }
    }
}

fn name(m: &Meeting) -> String {
    if m.title.trim().is_empty() {
        format!("Reunião de {}", short_date(m.at))
    } else {
        m.title.clone()
    }
}
