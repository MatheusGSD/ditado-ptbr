//! Início: histórico dos ditados, totais e próximos passos.
use super::kit::*;
use super::Window;
use crate::engine;
use crate::icons;
use crate::session::{lock, Page};
use crate::store::{Action, Entry, Status};
use crate::text::{diff, Diff};
use crate::{llm, win};
use chrono::{Local, Timelike};
use eframe::egui::*;
use std::sync::atomic::Ordering;

#[derive(Default)]
pub struct HomeState {
    query: String,
    searching: bool,
    shown: usize,
    detail: Option<String>,
    delete: Option<String>,
    retry: Task<Result<(), String>>,
}

enum Do {
    Copy(String),
    Undo(String),
    Retry(String),
    Detail(String),
    Play(String),
    Save(String),
    Delete(String),
}

impl Window {
    pub fn home(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        ScrollArea::vertical().auto_shrink([false, false]).show(ui, |ui| {
            let full = ui.available_width();
            let side = if full > 1000.0 { 41.0 } else { 28.0 };
            let right = 250.0;
            let left = (full - side * 2.0 - right - 25.0).min(1100.0);
            ui.add_space(96.0);
            ui.horizontal_top(|ui| {
                ui.spacing_mut().item_spacing.x = 0.0;
                ui.add_space(side);
                ui.vertical(|ui| {
                    ui.set_width(left);
                    ui.spacing_mut().item_spacing = vec2(8.0, 0.0);
                    self.banner(ui, left);
                    self.history(ui, left);
                    ui.add_space(40.0);
                });
                ui.add_space(25.0);
                ui.vertical(|ui| {
                    ui.set_width(right);
                    ui.spacing_mut().item_spacing.y = 0.0;
                    self.totals(ui, right);
                    if !self.hidden("reunioes") {
                        ui.add_space(17.0);
                        self.try_meetings(ui, right);
                    }
                });
            });
        });
        self.entry_windows(ui.ctx(), p);
    }

    fn hidden(&self, id: &str) -> bool {
        self.s.hidden_cards.iter().any(|c| c == id)
    }

    fn banner(&mut self, ui: &mut Ui, w: f32) {
        let m = engine::model(&self.s.asr.model);
        let running = self.core.dl.running.load(Ordering::Relaxed);
        let missing = self.s.asr.engine == "local" && !m.ready();
        if !missing && self.hidden("estilo") {
            return;
        }
        let (r, _) = ui.allocate_exact_size(vec2(w, 105.0), Sense::hover());
        art(ui, r);
        let (head, about, label) = if running {
            let d = self.core.dl.done.load(Ordering::Relaxed);
            ("Baixando a *voz*", format!("{} de {}. Depois disso, funciona até sem internet.", mb(d), mb(m.bytes)), "Pausar")
        } else if missing {
            let e = lock(&self.core.dl.error).clone();
            ("Falta só a *voz*", e.unwrap_or_else(|| format!("Baixe o modelo que transcreve neste computador ({}).", mb(m.bytes))), "Baixar agora")
        } else {
            ("Escreva do *seu* jeito", "Defina estilos diferentes para mensagens, e-mails e outros apps.".to_string(), "Começar")
        };
        let g = ui.painter().layout_job(fancy(head, 27.0, CREAM));
        ui.painter().galley(pos2(r.left() + 28.0, r.top() + 21.0), g, CREAM);
        let g = ui.painter().layout(about, reg(14.5), CREAM, w - 240.0);
        ui.painter().galley(pos2(r.left() + 28.0, r.top() + 61.0), g, CREAM);
        if running {
            let v = self.core.dl.done.load(Ordering::Relaxed) as f32 / m.bytes as f32;
            let b = Rect::from_min_max(pos2(r.left(), r.bottom() - 4.0), r.max);
            ui.painter().with_clip_rect(b).rect_filled(Rect::from_min_size(r.min, vec2(w * v, r.height())), 16.0, ORANGE);
        }
        let bw = ui.painter().layout_no_wrap(label.into(), med(14.0), INK).size().x + 26.0;
        let br = Rect::from_min_size(pos2(r.right() - 24.0 - bw, r.top() + if missing || running { 36.0 } else { 48.0 }), vec2(bw, 33.0));
        let resp = ui.interact(br, Id::unique("faixa"), Sense::click()).on_hover_cursor(CursorIcon::PointingHand);
        ui.painter().rect_filled(br, 8.0, if resp.hovered() { Color32::WHITE } else { LIGHT.sec });
        ui.painter().text(br.center(), Align2::CENTER_CENTER, label, med(14.0), INK);
        resp.widget_info(|| WidgetInfo::labeled(Role::Button, true, label));
        if resp.clicked() {
            if running {
                self.core.dl.cancel.store(true, Ordering::Relaxed);
            } else if missing {
                self.core.start_download(m.id);
            } else {
                self.go(Page::Style);
            }
        }
        if !missing && !running {
            let x = ui.interact(Rect::from_center_size(pos2(r.right() - 24.0, r.top() + 24.0), vec2(26.0, 26.0)), Id::unique("x-faixa"), Sense::click());
            ui.painter().text(x.rect.center(), Align2::CENTER_CENTER, icons::X, ic(17.0), Color32::WHITE);
            if x.on_hover_cursor(CursorIcon::PointingHand).on_hover_text("Esconder").clicked() {
                self.s.hidden_cards.push("estilo".into());
            }
        }
        ui.add_space(45.0);
    }

    fn history(&mut self, ui: &mut Ui, w: f32) {
        let p = pal(ui);
        let today = Local::now().date_naive();
        let by = if self.s.asr.engine == "server" { "servidor de voz" } else { engine::model(&self.s.asr.model).name };
        let (r, _) = ui.allocate_exact_size(vec2(w, 23.0), Sense::hover());
        let has_today = lock(&self.core.lib).history.iter().any(|e| e.at.date_naive() == today);
        if self.home.searching {
            let mut u = ui.new_child(UiBuilder::new().max_rect(Rect::from_min_size(pos2(r.left(), r.top() - 8.0), vec2(w - 40.0, 36.0))));
            let f = search(&mut u, &mut self.home.query, "Procurar nos seus ditados", w - 90.0);
            if f.gained_focus() || self.home.query.is_empty() {
                f.request_focus();
            }
        } else {
            let t = if has_today { "Ditados de hoje" } else { "Seus ditados" };
            let a = ui.painter().text(pos2(r.left(), r.center().y), Align2::LEFT_CENTER, t, med(15.5), p.fg);
            ui.painter().text(pos2(a.right() + 9.0, r.center().y + 1.0), Align2::LEFT_CENTER, format!("por {by}"), reg(11.5), p.mute);
        }
        let sr = Rect::from_center_size(pos2(r.right() - 14.0, r.center().y), vec2(30.0, 30.0));
        let on = self.home.searching;
        if icon_at(ui, sr, if on { icons::X } else { icons::SEARCH }, if on { "Fechar a busca" } else { "Procurar" }, "busca").clicked() {
            self.home.searching = !on;
            self.home.query.clear();
        }
        ui.add_space(12.0);

        let q = self.home.query.trim().to_lowercase();
        if self.home.shown == 0 {
            self.home.shown = 80;
        }
        // agrupa por dia, do mais novo para o mais antigo
        let mut groups: Vec<(chrono::NaiveDate, Vec<Entry>)> = vec![];
        let mut more = false;
        {
            let l = lock(&self.core.lib);
            let mut n = 0;
            for e in l.history.iter().rev() {
                if e.status == Status::Empty || (!q.is_empty() && !e.shown().to_lowercase().contains(&q) && !e.app.to_lowercase().contains(&q)) {
                    continue;
                }
                if n == self.home.shown {
                    more = true;
                    break;
                }
                n += 1;
                let d = e.at.date_naive();
                match groups.last_mut() {
                    Some((x, v)) if *x == d => v.push(e.clone()),
                    _ => groups.push((d, vec![e.clone()])),
                }
            }
        }
        if groups.is_empty() {
            card(ui, 8, |ui| {
                if q.is_empty() {
                    let k = self.s.shortcut_text(Action::Ptt);
                    empty(
                        ui,
                        icons::MIC,
                        "Seus ditados aparecem aqui",
                        &format!("Clique em qualquer campo de texto, segure {k}, fale e solte. O texto é colado onde estiver o cursor."),
                    );
                } else {
                    empty(ui, icons::SEARCH, "Nada encontrado", "Tente outra palavra.");
                }
            });
        }
        let mut act = None;
        for (i, (d, list)) in groups.iter().enumerate() {
            if i > 0 || *d != today {
                ui.add_space(if i > 0 { 26.0 } else { 6.0 });
                let name = if *d == today - chrono::Duration::days(1) { "ONTEM".into() } else { long_date(*d).to_uppercase() };
                let g = ui.painter().layout_job(text::LayoutJob::single_section(
                    name,
                    TextFormat { font_id: med(12.5), color: p.mute, extra_letter_spacing: 0.9, ..Default::default() },
                ));
                let (r, _) = ui.allocate_exact_size(vec2(w, 28.0), Sense::hover());
                ui.painter().galley(pos2(r.left(), r.top() + 2.0), g, p.mute);
            }
            self.group(ui, w, list, &mut act);
        }
        if more {
            ui.add_space(14.0);
            ui.vertical_centered(|ui| {
                if button(ui, Kind::Soft, "Mostrar mais").clicked() {
                    self.home.shown += 150;
                }
            });
        }
        if let Some(a) = act {
            self.entry_action(ui.ctx(), a);
        }
    }

    fn group(&mut self, ui: &mut Ui, w: f32, list: &[Entry], act: &mut Option<Do>) {
        let p = pal(ui);
        let tw = (w - 116.0 - 128.0).max(200.0);
        let bgs = ui.painter().add(Shape::Noop);
        let top = ui.cursor().top();
        for (i, e) in list.iter().enumerate() {
            let (txt, color) = match e.status {
                Status::Cancelled => ("Ditado cancelado. O áudio está guardado.".to_string(), p.mute),
                Status::Failed => (format!("Não deu certo: {}", e.note), p.red),
                _ => (e.shown().to_string(), p.fg),
            };
            let mut job = text::LayoutJob::simple(txt, reg(14.5), color, tw);
            for s in &mut job.sections {
                s.format.line_height = Some(20.0);
            }
            let g = ui.painter().layout_job(job);
            let lines = (g.size().y / 20.0).round().max(1.0);
            let h = 33.0 + 20.0 * lines;
            let (r, resp) = ui.allocate_exact_size(vec2(w, h), Sense::click());
            if !ui.is_rect_visible(r) {
                continue;
            }
            let inside = ui.rect_contains_pointer(r);
            if inside {
                let round = |on| if on { 15 } else { 0 };
                let cr = CornerRadius {
                    nw: round(i == 0),
                    ne: round(i == 0),
                    sw: round(i + 1 == list.len()),
                    se: round(i + 1 == list.len()),
                };
                ui.painter().rect_filled(r.shrink2(vec2(1.0, 0.0)), cr, p.hover);
            }
            if i > 0 {
                ui.painter().hline(r.x_range(), r.top(), Stroke::new(1.0, p.line));
            }
            let time = format!("{:02}:{:02}", e.at.hour(), e.at.minute());
            ui.painter().text(pos2(r.left() + 17.0, r.center().y), Align2::LEFT_CENTER, time, reg(13.0), p.mute);
            ui.painter().galley(pos2(r.left() + 116.0, r.center().y - g.size().y / 2.0), g, color);
            let id = e.id.clone();
            let menu_id = ui.scope_id().with(("menu", &id));
            if inside || Popup::is_id_open(ui.ctx(), menu_id) {
                let mut x = r.right() - 22.0;
                let mut ico = |ui: &mut Ui, icon: &str, name: &str| {
                    let b = icon_at(ui, Rect::from_center_size(pos2(x, r.center().y), vec2(30.0, 30.0)), icon, name, (&id, name.to_string()));
                    x -= 34.0;
                    b
                };
                let dots = ico(ui, icons::ELLIPSIS, "Mais opções");
                if e.audio && ico(ui, icons::PLAY, "Ouvir").clicked() {
                    *act = Some(Do::Play(id.clone()));
                }
                if e.status == Status::Done {
                    if ico(ui, icons::COPY, "Copiar").clicked() {
                        *act = Some(Do::Copy(e.shown().into()));
                    }
                } else if e.audio && ico(ui, icons::ROTATE_CCW, "Transcrever").clicked() {
                    *act = Some(Do::Retry(id.clone()));
                }
                Popup::menu(&dots).id(menu_id).width(230.0).show(|ui| {
                    if e.status == Status::Done && ui.button("Ver detalhes").clicked() {
                        *act = Some(Do::Detail(id.clone()));
                    }
                    if e.status == Status::Done && e.raw != e.text && !e.raw.is_empty() {
                        let s = if e.undone { "Voltar para o texto revisado" } else { "Desfazer a revisão" };
                        if ui.button(s).clicked() {
                            *act = Some(Do::Undo(id.clone()));
                        }
                    }
                    if e.audio {
                        if ui.button("Transcrever de novo").clicked() {
                            *act = Some(Do::Retry(id.clone()));
                        }
                        if ui.button("Salvar o áudio").clicked() {
                            *act = Some(Do::Save(id.clone()));
                        }
                    }
                    if ui.button(RichText::new("Apagar").color(p.red)).clicked() {
                        *act = Some(Do::Delete(id.clone()));
                    }
                });
            }
            if resp.double_clicked() && e.status == Status::Done {
                *act = Some(Do::Detail(e.id.clone()));
            }
        }
        let r = Rect::from_min_max(pos2(ui.cursor().left(), top), pos2(ui.cursor().left() + w, ui.cursor().top()));
        ui.painter().set(bgs, epaint::RectShape::new(r, 16, p.bg, Stroke::NONE, StrokeKind::Inside));
        ui.painter().rect_stroke(r, 16.0, Stroke::new(1.0, p.line), StrokeKind::Inside);
    }

    fn entry_action(&mut self, ctx: &Context, a: Do) {
        match a {
            Do::Copy(t) => self.copy(&t),
            Do::Undo(id) => {
                let mut l = lock(&self.core.lib);
                if let Some(e) = l.history.iter_mut().find(|e| e.id == id) {
                    e.undone = !e.undone;
                }
                l.save_history();
            }
            Do::Retry(id) => {
                if !self.home.retry.busy() {
                    let c = self.core.clone();
                    self.home.retry.run(ctx, move || crate::session::retry(&c, &id));
                    self.tell("Transcrevendo de novo…");
                }
            }
            Do::Detail(id) => self.home.detail = Some(id),
            Do::Play(id) => win::play_file(&Entry::audio_path(&id)),
            Do::Save(id) => {
                std::thread::spawn(move || {
                    if let Some(to) = rfd::FileDialog::new().set_file_name("ditado.wav").add_filter("Áudio", &["wav"]).save_file() {
                        let _ = std::fs::copy(Entry::audio_path(&id), to);
                    }
                });
            }
            Do::Delete(id) => self.home.delete = Some(id),
        }
    }

    fn entry_windows(&mut self, ctx: &Context, p: Pal) {
        if let Some(r) = self.home.retry.take() {
            self.tell(match r {
                Ok(()) => "Pronto".to_string(),
                Err(e) => e,
            });
        }
        if let Some(id) = self.home.delete.clone() {
            let mut yes = false;
            let open = modal(ctx, "apagar", 400.0, "Apagar este ditado?", |ui| {
                note(ui, "O texto e o áudio somem deste computador. Não dá para desfazer.");
                ui.add_space(10.0);
                yes = button(ui, Kind::Danger, "Apagar").clicked();
            });
            if yes {
                let mut l = lock(&self.core.lib);
                l.history.retain(|e| e.id != id);
                l.save_history();
                drop(l);
                let _ = std::fs::remove_file(Entry::audio_path(&id));
                self.core.touched();
            }
            if yes || !open {
                self.home.delete = None;
            }
        }
        let Some(id) = self.home.detail.clone() else { return };
        let Some(e) = lock(&self.core.lib).history.iter().find(|e| e.id == id).cloned() else {
            self.home.detail = None;
            return;
        };
        let mut copy = None;
        let open = modal(ctx, "detalhe", 560.0, "Detalhes do ditado", |ui| {
            let mut info = vec![short_date(e.at)];
            if !e.app.is_empty() {
                info.push(e.app.clone());
            }
            info.push(format!("{} palavras", e.words));
            info.push(format!("{:.1} s de fala", e.speech_secs));
            info.push(format!("pronto em {:.1} s", e.ms as f32 / 1000.0));
            note(ui, info.join("  ·  "));
            let ai = if e.ai.is_empty() { "regras simples, sem IA".to_string() } else { e.ai.clone() };
            note(ui, format!("Voz: {}  ·  Revisão: {ai}", e.by));
            if !e.note.is_empty() {
                say(ui, &e.note, reg(13.0), p.red);
            }
            ui.add_space(8.0);
            ScrollArea::vertical().max_height(380.0).show(ui, |ui| {
                say(ui, "O que você disse", med(13.0), p.mute);
                tinted(ui, p.side, 12, |ui| say(ui, &e.raw, reg(14.5), p.fg));
                ui.add_space(6.0);
                say(ui, "O que foi colado", med(13.0), p.mute);
                tinted(ui, p.side, 12, |ui| {
                    let mut j = text::LayoutJob::default();
                    j.wrap.max_width = ui.available_width();
                    for (k, s) in diff(&e.raw, &e.text) {
                        if k == Diff::Removed {
                            continue;
                        }
                        let mut f = TextFormat { font_id: reg(14.5), color: p.fg, ..Default::default() };
                        if k == Diff::Added {
                            f.color = p.green;
                        }
                        j.append(&format!("{s} "), 0.0, f);
                    }
                    ui.label(j);
                });
            });
            ui.add_space(10.0);
            ui.horizontal(|ui| {
                if button_ic(ui, Kind::Primary, icons::COPY, "Copiar").clicked() {
                    copy = Some(e.text.clone());
                }
                if button(ui, Kind::Soft, "Copiar o original").clicked() {
                    copy = Some(e.raw.clone());
                }
            });
        });
        if let Some(t) = copy {
            self.copy(&t);
        }
        if !open {
            self.home.detail = None;
        }
    }

    fn totals(&mut self, ui: &mut Ui, w: f32) {
        let p = pal(ui);
        let show_ai = !self.hidden("ia");
        let h = if show_ai { 323.0 } else { 167.0 };
        let (r, _) = ui.allocate_exact_size(vec2(w, h), Sense::hover());
        ui.painter().rect(r, 16.0, p.side, Stroke::new(1.0, p.line), StrokeKind::Inside);
        let notes = lock(&self.core.lib).meetings.len() as u64;
        for (i, (n, s)) in [
            (self.stats.words, if self.stats.words == 1 { "palavra ditada" } else { "palavras ditadas" }),
            (notes, if notes == 1 { "reunião gravada" } else { "reuniões gravadas" }),
            (self.stats.streak as u64, if self.stats.streak == 1 { "dia seguido" } else { "dias seguidos" }),
        ]
        .into_iter()
        .enumerate()
        {
            let y = r.top() + 42.0 + i as f32 * 44.0;
            let a = ui.painter().text(pos2(r.left() + 25.0, y - 1.0), Align2::LEFT_CENTER, num(n), serif(28.0), p.fg);
            ui.painter().text(pos2(a.right() + 7.0, y + 1.5), Align2::LEFT_CENTER, s, reg(15.5), p.fg);
        }
        if !show_ai {
            return;
        }
        let y0 = r.top() + 167.0;
        ui.painter().hline(r.x_range(), y0, Stroke::new(1.0, p.line));
        let ready = llm::ready(&self.s);
        let t = llm::target(&self.s);
        let (head, about, label) = if ready {
            ("Revisão por IA ligada".to_string(), format!("{}{}", t.name, if llm::is_this_pc(&t.url) { ", neste computador" } else if t.local { ", na sua rede" } else { ", por API" }), "Trocar ou testar")
        } else {
            ("Ligue uma IA".to_string(), "vLLM local ou API externa".to_string(), "Escolher IA")
        };
        ui.painter().text(pos2(r.left() + 25.0, y0 + 37.0), Align2::LEFT_CENTER, head, med(15.5), p.fg);
        ui.painter().text(pos2(r.left() + 25.0, y0 + 63.0), Align2::LEFT_CENTER, about, reg(14.5), p.fg);
        let br = Rect::from_min_size(pos2(r.left() + 25.0, y0 + 97.0), vec2(w - 50.0, 33.0));
        let resp = ui.interact(br, Id::unique("ligar-ia"), Sense::click()).on_hover_cursor(CursorIcon::PointingHand);
        ui.painter().rect_filled(br.translate(vec2(0.0, 1.5)), 7.0, INK);
        ui.painter().rect(br, 7.0, if resp.hovered() { Color32::from_rgb(0xff, 0xb8, 0x64) } else { ORANGE }, Stroke::new(1.2, INK), StrokeKind::Inside);
        ui.painter().text(br.center(), Align2::CENTER_CENTER, label, med(14.5), INK);
        resp.widget_info(|| WidgetInfo::labeled(Role::Button, true, label));
        if resp.clicked() {
            self.go(Page::Voice);
        }
        if icon_at(ui, Rect::from_center_size(pos2(r.right() - 16.0, y0 + 16.0), vec2(26.0, 26.0)), icons::X, "Esconder", "x-ia").clicked() {
            self.s.hidden_cards.push("ia".into());
        }
    }

    fn try_meetings(&mut self, ui: &mut Ui, w: f32) {
        let p = pal(ui);
        let (r, resp) = ui.allocate_exact_size(vec2(w, 208.0), Sense::click());
        ui.painter().rect(r, 16.0, p.side, Stroke::new(1.0, p.line), StrokeKind::Inside);
        // miniatura de uma reunião
        let m = Rect::from_min_size(pos2(r.left() + 25.0, r.top() + 30.0), vec2(w - 50.0, 74.0));
        ui.painter().rect(m, 7.0, p.card, Stroke::new(1.0, p.line), StrokeKind::Inside);
        ui.painter().text(m.min + vec2(10.0, 13.0), Align2::LEFT_CENTER, "Reunião de equipe", serif(12.0), p.fg);
        for (i, (who, s, c)) in [("Você", "Fechamos na sexta?", p.pill), ("Outros", "Sim, eu mando a ata.", p.sec)].into_iter().enumerate() {
            let y = m.top() + 34.0 + i as f32 * 22.0;
            ui.painter().text(pos2(m.left() + 10.0, y), Align2::LEFT_CENTER, who, reg(8.5), p.mute);
            let b = Rect::from_min_size(pos2(m.left() + 42.0, y - 8.0), vec2(104.0, 16.0));
            ui.painter().rect_filled(b, 5.0, c);
            ui.painter().text(pos2(b.left() + 7.0, y), Align2::LEFT_CENTER, s, reg(8.5), p.fg);
        }
        for (i, h) in [8.0, 15.0, 22.0, 13.0, 18.0, 9.0].into_iter().enumerate() {
            let x = m.right() - 36.0 + i as f32 * 5.0;
            ui.painter().rect_filled(Rect::from_center_size(pos2(x, m.center().y + 8.0), vec2(2.5, h)), 1.5, ORANGE);
        }
        ui.painter().text(pos2(r.left() + 25.0, r.top() + 129.0), Align2::LEFT_CENTER, "Experimente as reuniões", med(14.5), p.fg);
        let g = ui.painter().layout("Transcrição ao vivo e resumo, sem mandar o áudio para fora".into(), reg(13.0), p.fg, w - 46.0);
        ui.painter().galley(pos2(r.left() + 25.0, r.top() + 143.0), g, p.fg);
        resp.widget_info(|| WidgetInfo::labeled(Role::Button, true, "Abrir reuniões"));
        if resp.on_hover_cursor(CursorIcon::PointingHand).clicked() {
            self.go(Page::Meetings);
        }
        if icon_at(ui, Rect::from_center_size(pos2(r.right() - 16.0, r.top() + 16.0), vec2(26.0, 26.0)), icons::X, "Esconder", "x-reunioes").clicked() {
            self.s.hidden_cards.push("reunioes".into());
        }
    }
}

/// Faixa escura com luzes desfocadas, desenhada por nós (no original há uma foto).
fn art(ui: &Ui, r: Rect) {
    let tex = ui.ctx().data_mut(|d| d.get_temp::<TextureHandle>(Id::unique("arte"))).unwrap_or_else(|| {
        let (w, h) = (512usize, 70usize);
        let blobs: [(f32, f32, f32, f32, [f32; 3]); 7] = [
            (0.62, 0.75, 0.07, 1.6, [0.95, 0.62, 0.22]),
            (0.70, 0.15, 0.06, 1.1, [0.55, 0.20, 0.10]),
            (0.76, 0.85, 0.05, 1.2, [0.98, 0.50, 0.28]),
            (0.83, 0.30, 0.07, 1.4, [0.02, 0.42, 0.38]),
            (0.90, 0.80, 0.06, 1.3, [0.90, 0.64, 0.30]),
            (0.96, 0.15, 0.05, 1.0, [0.46, 0.22, 0.62]),
            (0.56, 0.20, 0.05, 0.9, [0.20, 0.10, 0.22]),
        ];
        let mut px = Vec::with_capacity(w * h);
        for y in 0..h {
            for x in 0..w {
                let (u, v) = (x as f32 / w as f32, y as f32 / h as f32);
                let mut c = [0.02f32, 0.015, 0.02];
                for (bx, by, s, sy, col) in &blobs {
                    let dx = (u - bx) / s;
                    let dy = (v - by) / (s * 7.0 * sy * 0.6);
                    let a = (-(dx * dx + dy * dy)).exp() * 0.8;
                    for i in 0..3 {
                        c[i] += col[i] * a;
                    }
                }
                // riscos verticais leves, como luz passando depressa
                let f = 0.88 + 0.12 * (u * 190.0 + (v * 3.0).sin() * 2.0).sin();
                px.push(Color32::from_rgb((c[0] * f * 255.0).min(255.0) as u8, (c[1] * f * 255.0).min(255.0) as u8, (c[2] * f * 255.0).min(255.0) as u8));
            }
        }
        let t = ui.ctx().load_texture("arte", ColorImage::new([w, h], px), TextureOptions::LINEAR);
        ui.ctx().data_mut(|d| d.insert_temp(Id::unique("arte"), t.clone()));
        t
    });
    let mut s = epaint::RectShape::filled(r, 16.0, Color32::WHITE);
    s.brush = Some(std::sync::Arc::new(epaint::Brush { fill_texture_id: tex.id(), uv: Rect::from_min_max(pos2(0.0, 0.0), pos2(1.0, 1.0)) }));
    ui.painter().add(s);
}
