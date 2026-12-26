//! Dicionário, atalhos de texto, estilo, transformações e rascunhos.
use super::kit::*;
use super::{scaffold, Window};
use crate::icons;
use crate::llm;
use crate::session::{lock, Page};
use crate::store::{Action, AppKind, Cleanup, Note, Snippet, Style, Transform, Word};
use crate::text;
use chrono::{DateTime, Local};
use eframe::egui::*;
use std::time::{Duration, Instant};

#[derive(Default)]
pub struct LibState {
    query: String,
    star_only: bool,
    word: Option<(Option<usize>, Word, bool)>,
    snip: Option<(Option<usize>, Snippet)>,
    kind: Option<AppKind>,
    sel: usize,
    trial: String,
    result: String,
    trying: Task<Result<String, String>>,
    note: Option<String>,
    note_query: String,
    save_notes: Option<Instant>,
    note_ai: Task<(String, String, Result<String, String>)>,
    versions: bool,
    del_note: bool,
    del_tr: bool,
}

/// Linha de uma lista com ações que aparecem ao passar o mouse.
fn row(ui: &mut Ui, first: bool, left: &str, mid: &str, right: &str, icons_: &[(&str, &str)]) -> Option<usize> {
    let p = pal(ui);
    let w = ui.available_width();
    let (r, resp) = ui.allocate_exact_size(vec2(w, 50.0), Sense::hover());
    let inside = ui.rect_contains_pointer(r);
    if inside {
        ui.painter().rect_filled(r, 10.0, p.hover);
    }
    if !first {
        ui.painter().hline(r.x_range(), r.top(), Stroke::new(1.0, p.line));
    }
    let pt = ui.painter().with_clip_rect(Rect::from_min_max(r.min, pos2(r.right() - 130.0, r.bottom())));
    let a = pt.text(pos2(r.left() + 14.0, r.center().y), Align2::LEFT_CENTER, left, med(14.5), p.fg);
    if !mid.is_empty() {
        let x = a.right().max(r.left() + 14.0) + 12.0;
        pt.text(pos2(x, r.center().y), Align2::LEFT_CENTER, icons::ARROW_RIGHT, ic(14.0), p.mute);
        pt.text(pos2(x + 26.0, r.center().y), Align2::LEFT_CENTER, mid.replace('\n', " "), reg(14.5), p.soft);
    }
    let mut hit = None;
    if inside {
        for (i, (icon, name)) in icons_.iter().enumerate() {
            let c = Rect::from_center_size(pos2(r.right() - 24.0 - 34.0 * (icons_.len() - 1 - i) as f32, r.center().y), vec2(30.0, 30.0));
            if icon_at(ui, c, icon, name, (resp.id, i)).clicked() {
                hit = Some(i);
            }
        }
    } else if !right.is_empty() {
        ui.painter().text(pos2(r.right() - 14.0, r.center().y), Align2::RIGHT_CENTER, right, ic(15.0), ORANGE);
    }
    hit
}

impl Window {
    pub fn dictionary(&mut self, ui: &mut Ui) {
        let ctx = ui.ctx().clone();
        scaffold(ui, "Dicionário", "Nomes, siglas e termos que o reconhecimento costuma errar. Vale na transcrição e na revisão da IA.", |ui| {
            let l = &mut self.lib;
            search_row(ui, &mut l.query, "Procurar", |ui| {
                if button_ic(ui, Kind::Primary, icons::PLUS, "Nova palavra").clicked() {
                    l.word = Some((None, Word::default(), false));
                }
                if super::voice::choice(ui, "Favoritas", l.star_only).clicked() {
                    l.star_only = !l.star_only;
                }
            });
            ui.add_space(8.0);
            let q = self.lib.query.to_lowercase();
            let mut act = None;
            let list: Vec<(usize, Word)> = lock(&self.core.lib)
                .words
                .iter()
                .cloned()
                .enumerate()
                .filter(|(_, w)| (!self.lib.star_only || w.star) && (w.word.to_lowercase().contains(&q) || w.from.to_lowercase().contains(&q)))
                .collect();
            card(ui, 8, |ui| {
                ui.spacing_mut().item_spacing.y = 0.0;
                if list.is_empty() {
                    empty(ui, icons::BOOK_OPEN, "Nenhuma palavra por aqui", "Comece pelos nomes que você mais usa: pessoas, empresas, produtos.");
                }
                for (n, (i, w)) in list.iter().enumerate().rev() {
                    let (l, m) = if w.from.is_empty() { (w.word.as_str(), "") } else { (w.from.as_str(), w.word.as_str()) };
                    let star = if w.star { "Tirar das favoritas" } else { "Favoritar" };
                    if let Some(a) = row(ui, n + 1 == list.len(), l, m, if w.star { icons::STAR } else { "" }, &[(icons::STAR, star), (icons::PENCIL, "Editar"), (icons::TRASH_2, "Apagar")]) {
                        act = Some((*i, a));
                    }
                }
            });
            if let Some((i, a)) = act {
                let mut l = lock(&self.core.lib);
                match a {
                    0 => l.words[i].star = !l.words[i].star,
                    1 => self.lib.word = Some((Some(i), l.words[i].clone(), !l.words[i].from.is_empty())),
                    _ => {
                        l.words.remove(i);
                    }
                }
                l.save_words();
            }
        });
        let Some((at, mut w, mut fix)) = self.lib.word.take() else { return };
        let mut save = false;
        let open = modal(&ctx, "palavra", 440.0, if at.is_some() { "Editar palavra" } else { "Nova palavra" }, |ui| {
            setting(ui, "Corrigir uma grafia errada", "Ligue se ele sempre escreve a palavra do mesmo jeito errado.", |ui| toggle(ui, &mut fix, "Corrigir uma grafia errada"));
            ui.add_space(4.0);
            if fix {
                body(ui, "Quando aparecer");
                field(ui, &mut w.from, "ex.: uísper", 440.0);
            }
            body(ui, if fix { "Escrever" } else { "Palavra ou nome, do jeito certo" });
            let f = field(ui, &mut w.word, "ex.: Wispr", 440.0);
            ui.add_space(8.0);
            let good = !w.word.trim().is_empty() && (!fix || !w.from.trim().is_empty());
            ui.add_enabled_ui(good, |ui| {
                save = button(ui, Kind::Primary, "Salvar").clicked() || (good && f.lost_focus() && ui.input(|i| i.key_pressed(Key::Enter)));
            });
        });
        if save {
            if !fix {
                w.from.clear();
            }
            w.word = w.word.trim().into();
            w.from = w.from.trim().into();
            let mut l = lock(&self.core.lib);
            match at.filter(|i| *i < l.words.len()) {
                Some(i) => l.words[i] = w,
                None => {
                    l.words.retain(|x| !(x.word.eq_ignore_ascii_case(&w.word) && x.from.eq_ignore_ascii_case(&w.from)));
                    l.words.push(w);
                }
            }
            l.save_words();
        } else if open {
            self.lib.word = Some((at, w, fix));
        }
    }

    pub fn snippets(&mut self, ui: &mut Ui) {
        let ctx = ui.ctx().clone();
        scaffold(ui, "Atalhos de *texto*", "Diga uma frase curta e um texto inteiro entra no lugar, sem passar pela IA.", |ui| {
            let l = &mut self.lib;
            search_row(ui, &mut l.query, "Procurar", |ui| {
                if button_ic(ui, Kind::Primary, icons::PLUS, "Novo atalho").clicked() {
                    l.snip = Some((None, Snippet::default()));
                }
            });
            ui.add_space(8.0);
            let q = self.lib.query.to_lowercase();
            let mut act = None;
            let list: Vec<(usize, Snippet)> = lock(&self.core.lib)
                .snippets
                .iter()
                .cloned()
                .enumerate()
                .filter(|(_, s)| s.trigger.to_lowercase().contains(&q) || s.text.to_lowercase().contains(&q))
                .collect();
            card(ui, 8, |ui| {
                ui.spacing_mut().item_spacing.y = 0.0;
                if list.is_empty() {
                    empty(ui, icons::SCISSORS, "Nenhum atalho de texto", "Exemplo: ao dizer “meu endereço”, o endereço completo é colado.");
                }
                for (n, (i, s)) in list.iter().enumerate().rev() {
                    if let Some(a) = row(ui, n + 1 == list.len(), &format!("“{}”", s.trigger), &s.text, "", &[(icons::COPY, "Copiar"), (icons::PENCIL, "Editar"), (icons::TRASH_2, "Apagar")]) {
                        act = Some((*i, a));
                    }
                }
            });
            if let Some((i, a)) = act {
                let mut l = lock(&self.core.lib);
                let s = l.snippets[i].clone();
                match a {
                    0 => {
                        drop(l);
                        self.copy(&s.text);
                    }
                    1 => self.lib.snip = Some((Some(i), s)),
                    _ => {
                        l.snippets.remove(i);
                        l.save_snippets();
                    }
                }
            }
        });
        let Some((at, mut s)) = self.lib.snip.take() else { return };
        let mut save = false;
        let taken = lock(&self.core.lib).snippets.iter().enumerate().any(|(i, x)| Some(i) != at && !s.trigger.trim().is_empty() && text::normalize(&x.trigger) == text::normalize(&s.trigger));
        let open = modal(&ctx, "atalho", 500.0, if at.is_some() { "Editar atalho de texto" } else { "Novo atalho de texto" }, |ui| {
            body(ui, "Quando eu disser");
            field(ui, &mut s.trigger, "ex.: meu endereço", 500.0);
            if taken {
                super::voice::bad(ui, "Já existe um atalho com essa frase.");
            }
            body(ui, "Escrever");
            ScrollArea::vertical().max_height(260.0).show(ui, |ui| area(ui, &mut s.text, "O texto completo, com as linhas que quiser", 6));
            ui.add_space(8.0);
            ui.add_enabled_ui(!text::normalize(&s.trigger).is_empty() && !s.text.trim().is_empty() && !taken, |ui| {
                save = button(ui, Kind::Primary, "Salvar").clicked();
            });
        });
        if save {
            let mut l = lock(&self.core.lib);
            match at.filter(|i| *i < l.snippets.len()) {
                Some(i) => l.snippets[i] = s,
                None => l.snippets.push(s),
            }
            l.save_snippets();
        } else if open {
            self.lib.snip = Some((at, s));
        }
    }

    pub fn style(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        scaffold(ui, "Escreva do *seu* jeito", "O estilo muda conforme o lugar onde você está escrevendo.", |ui| {
            let mut k = self.lib.kind.unwrap_or(AppKind::Personal);
            tabs(ui, &mut k, &[(AppKind::Personal, "Mensagens pessoais"), (AppKind::Work, "Mensagens de trabalho"), (AppKind::Email, "E-mail"), (AppKind::Other, "Outros")]);
            self.lib.kind = Some(k);
            ui.add_space(8.0);
            note(
                ui,
                match k {
                    AppKind::Personal => "Vale em WhatsApp, Telegram, Discord, Signal e Messenger.",
                    AppKind::Work => "Vale em Slack, Teams, LinkedIn e Google Chat.",
                    AppKind::Email => "Vale em Gmail, Outlook, Thunderbird e outros programas de e-mail.",
                    AppKind::Other => "Vale em todos os outros programas.",
                },
            );
            ui.add_space(6.0);
            let last = if k == AppKind::Personal || k == AppKind::Other { Style::VeryCasual } else { Style::Excited };
            let cur = self.s.styles.get(k);
            let w = (ui.available_width() - 28.0) / 3.0;
            ui.horizontal_top(|ui| {
                ui.spacing_mut().item_spacing.x = 14.0;
                for st in [Style::Formal, Style::Casual, last] {
                    if style_card(ui, w, k, st, cur == st) {
                        self.s.styles.set(k, st);
                    }
                }
            });
            ui.add_space(26.0);
            say(ui, "Quanto a revisão pode mexer", med(18.0), p.fg);
            note(ui, "Do texto exatamente como você falou até uma reescrita curta e bem acabada.");
            ui.add_space(6.0);
            let w = (ui.available_width() - 36.0) / 4.0;
            ui.horizontal_top(|ui| {
                ui.spacing_mut().item_spacing.x = 12.0;
                for (c, name, about) in [
                    (Cleanup::None, "Nada", "Fica como foi transcrito, com hesitações e tudo."),
                    (Cleanup::Light, "Leve", "Tira hesitações e corrige a gramática. As palavras são suas."),
                    (Cleanup::Medium, "Média", "Deixa mais claro e direto, sem perder informação."),
                    (Cleanup::High, "Alta", "Reescreve para ficar curto e bem acabado."),
                ] {
                    let on = self.s.cleanup == c;
                    let (r, resp) = ui.allocate_exact_size(vec2(w, 112.0), Sense::click());
                    let fill = if on { p.pill } else if resp.hovered() { p.hover } else { p.bg };
                    ui.painter().rect(r, 14.0, fill, Stroke::new(1.0, if on { p.pill_fg } else { p.line }), StrokeKind::Inside);
                    ui.painter().text(r.min + vec2(16.0, 24.0), Align2::LEFT_CENTER, name, med(15.0), p.fg);
                    let g = ui.painter().layout(about.into(), reg(13.0), p.soft, w - 30.0);
                    ui.painter().galley(r.min + vec2(16.0, 40.0), g, p.soft);
                    resp.widget_info(|| WidgetInfo::selected(Role::RadioButton, true, on, name));
                    if resp.on_hover_cursor(CursorIcon::PointingHand).clicked() {
                        self.s.cleanup = c;
                    }
                }
            });
            if !llm::ready(&self.s) && self.s.cleanup != Cleanup::None {
                ui.add_space(12.0);
                tinted(ui, p.side, 16, |ui| {
                    setting(ui, "Sem IA, faço só o básico", "Tiro hesitações e ajusto maiúsculas e o ponto final. Para a revisão completa, ligue uma IA local ou por API.", |ui| {
                        if button(ui, Kind::Orange, "Escolher IA").clicked() {
                            self.go(Page::Voice);
                        }
                    });
                });
            }
        });
    }

    pub fn transforms(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        if let Some(r) = self.lib.trying.take() {
            match r {
                Ok(s) => self.lib.result = s,
                Err(e) => {
                    self.lib.result.clear();
                    self.tell(format!("Não funcionou: {e}"));
                }
            }
        }
        scaffold(ui, "Transformações", "Selecione um texto em qualquer programa e aperte o atalho: ele é reescrito no lugar.", |ui| {
            setting(ui, "Atalhos das transformações", "Desligue se outro programa já usa essas teclas.", |ui| toggle(ui, &mut self.s.transforms_on, "Atalhos das transformações"));
            ui.add_space(8.0);
            self.lib.sel = self.lib.sel.min(self.s.transforms.len().saturating_sub(1));
            let w = ui.available_width();
            ui.horizontal_top(|ui| {
                ui.vertical(|ui| {
                    ui.set_width(270.0);
                    ui.spacing_mut().item_spacing.y = 8.0;
                    for (i, t) in self.s.transforms.iter().enumerate() {
                        let on = i == self.lib.sel;
                        let (r, resp) = ui.allocate_exact_size(vec2(270.0, 66.0), Sense::click());
                        let fill = if on { p.sec } else if resp.hovered() { p.hover } else { p.bg };
                        ui.painter().rect(r, 12.0, fill, Stroke::new(1.0, p.line), StrokeKind::Inside);
                        let icon = match t.id.as_str() {
                            "polir" => icons::SPARKLES,
                            "prompt" => icons::WAND_SPARKLES,
                            _ => icons::PENCIL,
                        };
                        ui.painter().text(pos2(r.left() + 26.0, r.center().y), Align2::CENTER_CENTER, icon, ic(18.0), p.fg);
                        let name = if t.name.trim().is_empty() { "Sem nome" } else { &t.name };
                        ui.painter().text(pos2(r.left() + 48.0, r.top() + 24.0), Align2::LEFT_CENTER, name, med(14.5), p.fg);
                        let k = if i < 9 && self.s.shortcut(Action::Transform(i as u8)).is_some() { self.s.shortcut_text(Action::Transform(i as u8)) } else { t.subtitle.clone() };
                        ui.painter().text(pos2(r.left() + 48.0, r.top() + 44.0), Align2::LEFT_CENTER, k, reg(13.0), p.mute);
                        resp.widget_info(|| WidgetInfo::selected(Role::Button, true, on, name));
                        if resp.on_hover_cursor(CursorIcon::PointingHand).clicked() {
                            self.lib.sel = i;
                            self.lib.result.clear();
                        }
                    }
                    if self.s.transforms.len() < 9 && button_ic(ui, Kind::Ghost, icons::PLUS, "Criar a minha").clicked() {
                        self.s.transforms.push(Transform { name: "Nova transformação".into(), ..Default::default() });
                        self.lib.sel = self.s.transforms.len() - 1;
                        let i = self.lib.sel as u8;
                        let k = vec![crate::keys::vk::WIN, crate::keys::vk::ALT, (b'1' + i) as u16];
                        if self.s.shortcut(Action::Transform(i)).is_none() && !self.s.shortcuts.iter().any(|(_, c)| crate::keys::sorted(c) == crate::keys::sorted(&k)) {
                            self.s.shortcuts.push((Action::Transform(i), k));
                        }
                    }
                });
                ui.add_space(10.0);
                ui.vertical(|ui| {
                    ui.set_width(w - 288.0);
                    self.transform_editor(ui);
                });
            });
        });
        self.recorder(ui.ctx());
        if self.lib.del_tr {
            let mut yes = false;
            let open = modal(ui.ctx(), "apagar-tr", 400.0, "Apagar esta transformação?", |ui| {
                note(ui, "Não dá para desfazer.");
                ui.add_space(10.0);
                yes = button(ui, Kind::Danger, "Apagar").clicked();
            });
            if yes && self.lib.sel < self.s.transforms.len() {
                let i = self.lib.sel as u8;
                let t = self.s.transforms.remove(self.lib.sel);
                if self.s.auto_transform.as_ref() == Some(&t.id) {
                    self.s.auto_transform = None;
                }
                // os atalhos acompanham as transformações que subiram uma posição
                self.s.shortcuts.retain(|(a, _)| *a != Action::Transform(i));
                for (a, _) in self.s.shortcuts.iter_mut() {
                    if let Action::Transform(n) = a {
                        if *n > i {
                            *n -= 1;
                        }
                    }
                }
            }
            if yes || !open {
                self.lib.del_tr = false;
            }
        }
    }

    fn transform_editor(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        let i = self.lib.sel;
        let Some(mut t) = self.s.transforms.get(i).cloned() else { return };
        card(ui, 20, |ui| {
            ui.horizontal(|ui| {
                if t.builtin {
                    say(ui, &t.name, med(17.0), p.fg);
                } else {
                    field(ui, &mut t.name, "Nome", 300.0);
                }
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    if !t.builtin && icon_button(ui, icons::TRASH_2, "Apagar", false).clicked() {
                        self.lib.del_tr = true;
                    }
                });
            });
            note(ui, &t.subtitle);
            ui.add_space(6.0);
            for (r, on) in t.rules.iter_mut() {
                setting(ui, r, "", |ui| toggle(ui, on, r));
            }
            body(ui, if t.rules.is_empty() { "Instruções para a IA" } else { "Instruções extras (opcional)" });
            area(ui, &mut t.prompt, "ex.: Transforme em uma lista de tarefas, com o responsável de cada uma.", 4);
            ui.add_space(4.0);
            line(ui);
            self.shortcut_row(ui, Action::Transform(i as u8));
            line(ui);
            let mut auto = self.s.auto_transform.as_ref() == Some(&t.id);
            setting(ui, "Aplicar em todo ditado", "Passa por aqui antes de colar. Deixa o ditado um pouco mais lento.", |ui| {
                if toggle(ui, &mut auto, "Aplicar em todo ditado").changed() {
                    self.s.auto_transform = auto.then(|| t.id.clone());
                }
            });
        });
        self.s.transforms[i] = t.clone();
        ui.add_space(8.0);
        card(ui, 20, |ui| {
            title(ui, "Experimente");
            area(ui, &mut self.lib.trial, "Escreva ou dite um texto aqui", 3);
            ui.horizontal(|ui| {
                let ready = llm::ready(&self.s);
                let busy = self.lib.trying.busy();
                if ui.add_enabled_ui(ready && !busy && !self.lib.trial.trim().is_empty(), |ui| button(ui, Kind::Primary, if busy { "Reescrevendo…" } else { "Transformar" })).inner.clicked() {
                    let (tg, x) = (llm::target(&self.s), self.lib.trial.clone());
                    let words = lock(&self.core.lib).words.clone();
                    self.lib.trying.run(ui.ctx(), move || llm::transform(&tg, &t, &words, &x));
                }
                if !ready {
                    note(ui, "As transformações precisam de uma IA.");
                    if button(ui, Kind::Orange, "Escolher IA").clicked() {
                        self.go(Page::Voice);
                    }
                }
            });
            if !self.lib.result.is_empty() {
                let r = self.lib.result.clone();
                tinted(ui, p.side, 14, |ui| body(ui, &r));
                if button_ic(ui, Kind::Soft, icons::COPY, "Copiar").clicked() {
                    self.copy(&r);
                }
            }
        });
    }

    pub fn scratchpad(&mut self, ui: &mut Ui) {
        let p = pal(ui);
        let ctx = ui.ctx().clone();
        if let Some((id, why, r)) = self.lib.note_ai.take() {
            match r {
                Ok(s) => {
                    let mut l = lock(&self.core.lib);
                    if let Some(n) = l.notes.iter_mut().find(|n| n.id == id) {
                        let old = std::mem::replace(&mut n.text, s);
                        n.versions.push((Local::now(), why, old));
                    }
                    l.save_notes();
                }
                Err(e) => self.tell(format!("Não funcionou: {e}")),
            }
        }
        if self.lib.save_notes.is_some_and(|t| Instant::now() >= t) {
            self.lib.save_notes = None;
            lock(&self.core.lib).save_notes();
        }
        let r = ui.max_rect();
        let left = Rect::from_min_max(r.min + vec2(22.0, 30.0), pos2(r.left() + 280.0, r.bottom() - 12.0));
        let right = Rect::from_min_max(pos2(r.left() + 302.0, r.top() + 30.0), r.max - vec2(34.0, 20.0));
        let mut list: Vec<(String, String, bool, DateTime<Local>)> = {
            let q = self.lib.note_query.to_lowercase();
            lock(&self.core.lib).notes.iter().filter(|n| n.text.to_lowercase().contains(&q)).map(|n| (n.id.clone(), n.title(), n.pinned, n.at)).collect()
        };
        list.sort_by_key(|(_, _, pin, at)| (std::cmp::Reverse(*pin), std::cmp::Reverse(*at)));
        if self.lib.note.is_none() {
            self.lib.note = list.first().map(|n| n.0.clone());
        }
        let mut u = ui.new_child(UiBuilder::new().id_salt("lista").max_rect(left));
        u.horizontal(|ui| {
            ui.add(Label::new(fancy("Rascunhos", 27.0, p.fg)));
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                if icon_button(ui, icons::PLUS, "Nova nota", false).clicked() {
                    let n = Note::default();
                    self.lib.note = Some(n.id.clone());
                    lock(&self.core.lib).notes.push(n);
                    ui.memory_mut(|m| m.request_focus(Id::unique("nota")));
                }
            });
        });
        u.add_space(4.0);
        search(&mut u, &mut self.lib.note_query, "Procurar", 258.0);
        u.add_space(4.0);
        ScrollArea::vertical().id_salt("notas").auto_shrink([false, false]).show(&mut u, |ui| {
            ui.spacing_mut().item_spacing.y = 3.0;
            for (id, t, pin, at) in &list {
                let on = self.lib.note.as_ref() == Some(id);
                let (r, resp) = ui.allocate_exact_size(vec2(ui.available_width(), 52.0), Sense::click());
                if on || resp.hovered() {
                    ui.painter().rect_filled(r, 10.0, if on { p.sec } else { p.hover });
                }
                let c = ui.painter().with_clip_rect(r.shrink2(vec2(10.0, 0.0)));
                c.text(pos2(r.left() + 12.0, r.top() + 18.0), Align2::LEFT_CENTER, t, med(14.0), p.fg);
                c.text(pos2(r.left() + 12.0, r.top() + 37.0), Align2::LEFT_CENTER, short_date(*at), reg(12.0), p.mute);
                if *pin {
                    ui.painter().text(pos2(r.right() - 16.0, r.center().y), Align2::CENTER_CENTER, icons::PIN, ic(13.0), p.mute);
                }
                resp.widget_info(|| WidgetInfo::selected(Role::Button, true, on, t));
                if resp.on_hover_cursor(CursorIcon::PointingHand).clicked() {
                    self.lib.note = Some(id.clone());
                }
            }
        });
        ui.painter().vline(r.left() + 291.0, r.y_range(), Stroke::new(1.0, p.line));

        let mut e = ui.new_child(UiBuilder::new().id_salt("editor").max_rect(right));
        let found = self.lib.note.as_ref().and_then(|id| lock(&self.core.lib).notes.iter().find(|n| n.id == *id).cloned());
        let Some(mut n) = found else {
            self.lib.note = None;
            e.add_space(80.0);
            empty(&mut e, icons::NOTEBOOK_PEN, "Um lugar para pensar falando", "Crie uma nota, clique nela e dite à vontade. Depois a IA pode organizar.");
            return;
        };
        let mut changed = false;
        e.horizontal(|ui| {
            if icon_button(ui, if n.pinned { icons::PIN_OFF } else { icons::PIN }, if n.pinned { "Desafixar" } else { "Fixar" }, false).clicked() {
                n.pinned = !n.pinned;
                changed = true;
            }
            if icon_button(ui, icons::COPY, "Copiar", false).clicked() {
                self.copy(&n.text);
            }
            if icon_button(ui, icons::HISTORY, "Versões anteriores", false).clicked() {
                self.lib.versions = true;
            }
            if icon_button(ui, icons::TRASH_2, "Apagar", false).clicked() {
                self.lib.del_note = true;
            }
            let busy = self.lib.note_ai.busy();
            let b = ui.add_enabled_ui(!busy && !n.text.trim().is_empty(), |ui| button_ic(ui, Kind::Soft, icons::WAND_SPARKLES, if busy { "Reescrevendo…" } else { "Transformar" })).inner;
            Popup::menu(&b).width(230.0).show(|ui| {
                for t in self.s.transforms.clone() {
                    if ui.button(&t.name).clicked() {
                        if llm::ready(&self.s) {
                            let (tg, x, id) = (llm::target(&self.s), n.text.clone(), n.id.clone());
                            let words = lock(&self.core.lib).words.clone();
                            self.lib.note_ai.run(ui.ctx(), move || (id, format!("Antes de {}", t.name), llm::transform(&tg, &t, &words, &x)));
                        } else {
                            self.go(Page::Voice);
                        }
                    }
                }
            });
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| note(ui, format!("{} palavras", text::word_count(&n.text))));
        });
        e.add_space(4.0);
        ScrollArea::vertical().id_salt("texto").auto_shrink([false, false]).show(&mut e, |ui| {
            let r = ui.add(
                TextEdit::multiline(&mut n.text)
                    .id(Id::unique("nota"))
                    .frame(Frame::NONE)
                    .font(reg(16.0))
                    .hint_text(RichText::new("Escreva, ou segure o atalho e fale…").color(p.mute))
                    .desired_width(f32::INFINITY)
                    .min_size(vec2(0.0, (right.height() - 70.0).max(80.0))),
            );
            if r.changed() {
                n.at = Local::now();
                changed = true;
            }
        });
        if self.lib.versions {
            let mut back = None;
            let open = modal(&ctx, "versoes", 560.0, "Versões anteriores", |ui| {
                if n.versions.is_empty() {
                    note(ui, "Cada vez que a IA reescreve a nota, o texto de antes fica guardado aqui.");
                }
                ScrollArea::vertical().max_height(420.0).show(ui, |ui| {
                    for (i, (at, why, t)) in n.versions.iter().enumerate().rev() {
                        tinted(ui, p.side, 12, |ui| {
                            note(ui, format!("{} · {why}", short_date(*at)));
                            body(ui, t.chars().take(400).collect::<String>());
                            if button(ui, Kind::Soft, "Voltar para esta").clicked() {
                                back = Some(i);
                            }
                        });
                    }
                });
            });
            if let Some(i) = back {
                let t = n.versions[i].2.clone();
                let old = std::mem::replace(&mut n.text, t);
                n.versions.push((Local::now(), "Antes de voltar".into(), old));
                changed = true;
            }
            if !open || back.is_some() {
                self.lib.versions = false;
            }
        }
        if self.lib.del_note {
            let mut yes = false;
            let open = modal(&ctx, "apagar-nota", 400.0, "Apagar esta nota?", |ui| {
                note(ui, n.title());
                ui.add_space(10.0);
                yes = button(ui, Kind::Danger, "Apagar").clicked();
            });
            if yes {
                let mut l = lock(&self.core.lib);
                l.notes.retain(|x| x.id != n.id);
                l.save_notes();
                self.lib.note = None;
            }
            if yes || !open {
                self.lib.del_note = false;
            }
            if yes {
                return;
            }
        }
        if changed {
            if let Some(x) = lock(&self.core.lib).notes.iter_mut().find(|x| x.id == n.id) {
                *x = n;
            }
            self.lib.save_notes = Some(Instant::now() + Duration::from_millis(600));
            ctx.request_repaint_after(Duration::from_millis(650));
        }
    }
}

fn sample(k: AppKind, s: Style) -> &'static str {
    match (k, s) {
        (AppKind::Email, Style::Formal) => "Oi, Marina,\n\nFoi ótimo conversar com você hoje. Fico no aguardo da proposta.\n\nAbraço,\nLéo",
        (AppKind::Email, Style::Casual) => "Oi Marina\n\nFoi ótimo conversar com você hoje. Fico no aguardo da proposta\n\nAbraço\nLéo",
        (AppKind::Email, _) => "Oi, Marina!\n\nFoi ótimo conversar com você hoje! Fico no aguardo da proposta!\n\nAbraço,\nLéo",
        (AppKind::Work, Style::Formal) => "Oi! Se você tiver um tempinho, podemos rever o prazo do projeto?",
        (AppKind::Work, Style::Casual) => "Oi, se tiver um tempinho podemos rever o prazo do projeto?",
        (AppKind::Work, _) => "Oi! Se você tiver um tempinho, bora rever o prazo do projeto!",
        (AppKind::Personal, Style::Formal) => "Oi! Você está livre para almoçar amanhã? Pode ser ao meio-dia.",
        (AppKind::Personal, Style::Casual) => "Oi, você está livre pra almoçar amanhã? Pode ser meio-dia",
        (AppKind::Personal, _) => "oi vc tá livre pra almoçar amanhã? pode ser meio-dia",
        (_, Style::Formal) => "Até agora, estou gostando do resultado. Amanhã testo o resto.",
        (_, Style::Casual) => "Até agora estou gostando do resultado. Amanhã testo o resto",
        (_, _) => "até agora tô gostando do resultado. amanhã testo o resto",
    }
}

fn style_card(ui: &mut Ui, w: f32, k: AppKind, s: Style, on: bool) -> bool {
    let p = pal(ui);
    let (name, about) = match s {
        Style::Formal => ("Formal", "Maiúsculas e pontuação"),
        Style::Casual => ("Casual", "Maiúsculas, menos pontuação"),
        Style::Excited => ("Animado", "Mais pontos de exclamação"),
        Style::VeryCasual => ("Bem casual", "Sem maiúsculas, pouca pontuação"),
    };
    let (r, resp) = ui.allocate_exact_size(vec2(w, if k == AppKind::Email { 268.0 } else { 176.0 }), Sense::click());
    ui.painter().rect(r, 16.0, if on || resp.hovered() { p.side } else { p.bg }, Stroke::new(if on { 2.0 } else { 1.0 }, if on { p.fg } else { p.line }), StrokeKind::Inside);
    let f = if s == Style::VeryCasual { serif_i(28.0) } else { serif(28.0) };
    ui.painter().text(r.min + vec2(20.0, 32.0), Align2::LEFT_CENTER, name, f, p.fg);
    ui.painter().text(r.min + vec2(20.0, 58.0), Align2::LEFT_CENTER, about, reg(13.0), p.mute);
    let g = ui.painter().layout(sample(k, s).into(), reg(13.5), p.fg, w - 68.0);
    let b = Rect::from_min_size(r.min + vec2(18.0, 82.0), vec2(w - 36.0, g.size().y + 26.0));
    ui.painter().rect(b, 12.0, p.card, Stroke::new(1.0, p.line), StrokeKind::Inside);
    ui.painter().galley(b.min + vec2(16.0, 13.0), g, p.fg);
    if on {
        ui.painter().text(pos2(r.right() - 24.0, r.top() + 30.0), Align2::CENTER_CENTER, icons::CIRCLE_CHECK, ic(20.0), p.fg);
    }
    resp.widget_info(|| WidgetInfo::selected(Role::RadioButton, true, on, name));
    resp.on_hover_cursor(CursorIcon::PointingHand).clicked()
}
