//! Cores, letras e peças reutilizadas por todas as telas.
use crate::icons;
use eframe::egui::*;
use std::sync::{Arc, Mutex};

#[derive(Clone, Copy, PartialEq)]
pub struct Pal {
    pub dark: bool,
    pub bg: Color32,
    pub side: Color32,
    pub sec: Color32,
    pub line: Color32,
    pub card: Color32,
    pub fg: Color32,
    pub soft: Color32,
    pub mute: Color32,
    pub hover: Color32,
    pub pill: Color32,
    pub pill_fg: Color32,
    pub red: Color32,
    pub green: Color32,
    pub teal: Color32,
}
pub const ORANGE: Color32 = Color32::from_rgb(0xff, 0xa9, 0x46);
pub const INK: Color32 = Color32::from_rgb(0x1a, 0x1a, 0x1a);
pub const CREAM: Color32 = Color32::from_rgb(0xff, 0xff, 0xeb);
pub const TEAL: Color32 = Color32::from_rgb(0x03, 0x4f, 0x46);

const fn c(v: u32) -> Color32 {
    Color32::from_rgb((v >> 16) as u8, (v >> 8) as u8, v as u8)
}
pub const LIGHT: Pal = Pal {
    dark: false,
    bg: c(0xfcfcfb),
    side: c(0xf5f4f0),
    sec: c(0xeeebe3),
    line: c(0xeeebe3),
    card: c(0xffffff),
    fg: INK,
    soft: c(0x3f3f3c),
    mute: c(0x71716e),
    hover: c(0xf5f4f0),
    pill: c(0xf4e1ff),
    pill_fg: c(0x7232a6),
    red: c(0xdc2626),
    green: c(0x059669),
    teal: TEAL,
};
pub const DARK: Pal = Pal {
    dark: true,
    bg: c(0x1a1a1a),
    side: c(0x101010),
    sec: c(0x30302f),
    line: c(0x30302f),
    card: c(0x202020),
    fg: c(0xe9e8e1),
    soft: c(0xdeddd7),
    mute: c(0x9d9c98),
    hover: c(0x262625),
    pill: c(0x3a2350),
    pill_fg: c(0xe3c4ff),
    red: c(0xff5757),
    green: c(0x34d399),
    teal: c(0x5cc4b4),
};

pub fn pal(ui: &Ui) -> Pal {
    ui.data(|d| d.get_temp(Id::unique("pal"))).unwrap_or(LIGHT)
}

pub fn med(px: f32) -> FontId {
    FontId::new(px, FontFamily::Name("med".into()))
}
pub fn semi(px: f32) -> FontId {
    FontId::new(px, FontFamily::Name("semi".into()))
}
pub fn reg(px: f32) -> FontId {
    FontId::proportional(px)
}
pub fn serif(px: f32) -> FontId {
    FontId::new(px, FontFamily::Name("serif".into()))
}
pub fn serif_i(px: f32) -> FontId {
    FontId::new(px, FontFamily::Name("serif-i".into()))
}
pub fn ic(px: f32) -> FontId {
    FontId::new(px, FontFamily::Name("ic".into()))
}

pub fn fonts(ctx: &Context) {
    let mut f = FontDefinitions::default();
    let fallback = f.families[&FontFamily::Proportional].clone();
    let files: [(&str, &'static [u8]); 6] = [
        ("fig4", include_bytes!("../../assets/figtree-400.ttf")),
        ("fig5", include_bytes!("../../assets/figtree-500.ttf")),
        ("fig6", include_bytes!("../../assets/figtree-600.ttf")),
        ("gar4", include_bytes!("../../assets/garamond-400.ttf")),
        ("gari", include_bytes!("../../assets/garamond-i.ttf")),
        ("icons", include_bytes!("../../assets/icons.ttf")),
    ];
    for (n, b) in files {
        let mut d = FontData::from_static(b);
        if n == "icons" {
            d.tweak.y_offset_factor = 0.085;
        }
        f.font_data.insert(n.into(), Arc::new(d));
    }
    for (fam, n) in [
        (FontFamily::Proportional, "fig4"),
        (FontFamily::Name("med".into()), "fig5"),
        (FontFamily::Name("semi".into()), "fig6"),
        (FontFamily::Name("serif".into()), "gar4"),
        (FontFamily::Name("serif-i".into()), "gari"),
        (FontFamily::Name("ic".into()), "icons"),
    ] {
        let mut l = vec![n.to_string()];
        l.extend(fallback.iter().cloned());
        f.families.insert(fam, l);
    }
    ctx.set_fonts(f);
}

pub fn theme(ctx: &Context, dark: bool) {
    let p = if dark { DARK } else { LIGHT };
    ctx.data_mut(|d| d.insert_temp(Id::unique("pal"), p));
    ctx.set_theme(if dark { Theme::Dark } else { Theme::Light });
    let mut v = if dark { Visuals::dark() } else { Visuals::light() };
    v.override_text_color = Some(p.fg);
    v.panel_fill = p.bg;
    v.window_fill = p.bg;
    v.window_stroke = Stroke::new(1.0, p.line);
    v.window_corner_radius = CornerRadius::same(14);
    v.menu_corner_radius = CornerRadius::same(12);
    v.popup_shadow = Shadow { offset: [0, 6], blur: 22, spread: 0, color: Color32::from_black_alpha(if dark { 120 } else { 28 }) };
    v.window_shadow = v.popup_shadow;
    v.extreme_bg_color = p.card;
    v.text_edit_bg_color = Some(p.card);
    v.selection.bg_fill = if dark { c(0x5a3b78) } else { c(0xe9d2fb) };
    v.selection.stroke = Stroke::new(1.0, p.fg);
    for (w, bg, st) in [
        (&mut v.widgets.noninteractive, p.bg, p.line),
        (&mut v.widgets.inactive, p.sec, p.line),
        (&mut v.widgets.hovered, p.hover, p.mute),
        (&mut v.widgets.active, p.sec, p.fg),
        (&mut v.widgets.open, p.sec, p.line),
    ] {
        w.bg_fill = bg;
        w.weak_bg_fill = bg;
        w.bg_stroke = Stroke::new(1.0, st);
        w.fg_stroke = Stroke::new(1.2, p.fg);
        w.corner_radius = CornerRadius::same(9);
        w.expansion = 0.0;
    }
    ctx.all_styles_mut(|s| {
        s.visuals = v.clone();
        s.spacing.item_spacing = vec2(8.0, 8.0);
        s.spacing.button_padding = vec2(12.0, 8.0);
        s.spacing.interact_size = vec2(36.0, 34.0);
        s.spacing.menu_margin = Margin::same(6);
        s.spacing.scroll = style::ScrollStyle::floating();
        s.spacing.combo_width = 220.0;
        s.interaction.selectable_labels = false;
        s.text_styles = [
            (TextStyle::Small, reg(12.0)),
            (TextStyle::Body, reg(14.0)),
            (TextStyle::Button, med(14.0)),
            (TextStyle::Heading, med(20.0)),
            (TextStyle::Monospace, FontId::monospace(13.0)),
        ]
        .into();
    });
}

// ---------------------------------------------------------------- textos

pub fn say(ui: &mut Ui, s: impl Into<String>, f: FontId, color: Color32) -> Response {
    ui.add(Label::new(RichText::new(s).font(f).color(color)).wrap())
}
pub fn body(ui: &mut Ui, s: impl Into<String>) -> Response {
    let p = pal(ui);
    say(ui, s, reg(14.0), p.fg)
}
pub fn note(ui: &mut Ui, s: impl Into<String>) -> Response {
    let p = pal(ui);
    say(ui, s, reg(13.0), p.mute)
}
pub fn title(ui: &mut Ui, s: impl Into<String>) -> Response {
    let p = pal(ui);
    say(ui, s, med(16.0), p.fg)
}

/// Texto serifado com palavras em itálico marcadas por *asteriscos*.
pub fn fancy(s: &str, px: f32, color: Color32) -> text::LayoutJob {
    let mut j = text::LayoutJob::default();
    for (i, part) in s.split('*').enumerate() {
        let f = if i % 2 == 1 { serif_i(px) } else { serif(px) };
        j.append(part, 0.0, TextFormat { font_id: f, color, ..Default::default() });
    }
    j
}

// ---------------------------------------------------------------- botões

#[derive(Clone, Copy, PartialEq)]
pub enum Kind {
    Primary,
    Soft,
    Orange,
    Ghost,
    Danger,
}

pub fn button(ui: &mut Ui, kind: Kind, s: &str) -> Response {
    button_ic(ui, kind, "", s)
}

pub fn button_ic(ui: &mut Ui, kind: Kind, icon: &str, s: &str) -> Response {
    let p = pal(ui);
    let on = ui.is_enabled();
    let (bg, hov, fg) = match kind {
        Kind::Primary => (p.fg, p.soft, p.bg),
        Kind::Soft => (p.sec, if p.dark { c(0x3c3c3a) } else { c(0xe4dfd3) }, p.fg),
        Kind::Orange => (ORANGE, c(0xffb864), INK),
        Kind::Ghost => (Color32::TRANSPARENT, p.sec, p.fg),
        Kind::Danger => (Color32::TRANSPARENT, if p.dark { c(0x472020) } else { c(0xfde8e8) }, p.red),
    };
    let g = ui.painter().layout_no_wrap(s.into(), med(14.0), fg);
    let iw = if icon.is_empty() { 0.0 } else { 22.0 };
    let size = vec2(g.size().x + iw + 28.0, 35.0);
    let (r, resp) = ui.allocate_exact_size(size, Sense::click());
    let fill = if resp.hovered() && on { hov } else { bg };
    let alpha = if on { 1.0 } else { 0.45 };
    let pt = ui.painter();
    if kind == Kind::Orange {
        pt.rect_filled(r.translate(vec2(0.0, 1.5)), 8.0, INK.gamma_multiply(alpha));
        pt.rect(r, 8.0, fill.gamma_multiply(alpha), Stroke::new(1.0, INK), StrokeKind::Inside);
    } else {
        pt.rect_filled(r, 9.0, fill.gamma_multiply(alpha));
    }
    if resp.has_focus() {
        pt.rect_stroke(r.expand(2.0), 10.0, Stroke::new(1.5, p.pill_fg), StrokeKind::Outside);
    }
    if !icon.is_empty() {
        pt.text(pos2(r.left() + 22.0, r.center().y), Align2::CENTER_CENTER, icon, ic(15.0), fg.gamma_multiply(alpha));
    }
    pt.galley_with_override_text_color(pos2(r.left() + 14.0 + iw, r.center().y - g.size().y / 2.0), g, fg.gamma_multiply(alpha));
    resp.widget_info(|| WidgetInfo::labeled(Role::Button, on, s));
    resp.on_hover_cursor(CursorIcon::PointingHand)
}

/// Botão só com ícone. `name` aparece ao passar o mouse e vale para leitores de tela.
pub fn icon_button(ui: &mut Ui, icon: &str, name: &str, on: bool) -> Response {
    let (r, resp) = ui.allocate_exact_size(vec2(30.0, 30.0), Sense::click());
    paint_icon_button(ui, r, &resp, icon, on);
    resp.widget_info(|| WidgetInfo::labeled(Role::Button, true, name));
    resp.on_hover_text(name).on_hover_cursor(CursorIcon::PointingHand)
}
pub fn icon_at(ui: &mut Ui, r: Rect, icon: &str, name: &str, id: impl std::hash::Hash + std::fmt::Debug) -> Response {
    let resp = ui.interact(r, ui.scope_id().with(id), Sense::click());
    paint_icon_button(ui, r, &resp, icon, false);
    resp.widget_info(|| WidgetInfo::labeled(Role::Button, true, name));
    resp.on_hover_text(name).on_hover_cursor(CursorIcon::PointingHand)
}
fn paint_icon_button(ui: &Ui, r: Rect, resp: &Response, icon: &str, on: bool) {
    let p = pal(ui);
    if resp.hovered() || resp.has_focus() || on {
        ui.painter().rect_filled(r, 8.0, p.sec);
    }
    ui.painter().text(r.center(), Align2::CENTER_CENTER, icon, ic(17.0), p.fg);
}

pub fn toggle(ui: &mut Ui, v: &mut bool, name: &str) -> Response {
    let p = pal(ui);
    let (r, mut resp) = ui.allocate_exact_size(vec2(40.0, 23.0), Sense::click());
    if resp.clicked() {
        *v = !*v;
        resp.mark_changed();
    }
    let t = ui.ctx().animate_bool_responsive(resp.id, *v);
    let off = if p.dark { c(0x4a4a48) } else { c(0xd5d1c6) };
    let bg = lerp(Rgba::from(off)..=Rgba::from(if p.dark { c(0x0f8f7f) } else { TEAL }), t);
    ui.painter().rect_filled(r, 12.0, bg);
    if resp.has_focus() {
        ui.painter().rect_stroke(r.expand(2.0), 14.0, Stroke::new(1.5, p.pill_fg), StrokeKind::Outside);
    }
    ui.painter().circle_filled(pos2(lerp(r.left() + 11.5..=r.right() - 11.5, t), r.center().y), 8.5, Color32::WHITE);
    let on = *v;
    resp.widget_info(|| WidgetInfo::selected(Role::Switch, true, on, name));
    resp.on_hover_cursor(CursorIcon::PointingHand)
}

pub fn tabs<T: PartialEq + Copy>(ui: &mut Ui, cur: &mut T, items: &[(T, &str)]) -> bool {
    let p = pal(ui);
    let mut hit = false;
    ui.horizontal(|ui| {
        ui.spacing_mut().item_spacing.x = 22.0;
        for (v, s) in items {
            let on = cur == v;
            let g = ui.painter().layout_no_wrap(s.to_string(), med(14.5), if on { p.fg } else { p.mute });
            let (r, resp) = ui.allocate_exact_size(vec2(g.size().x, 34.0), Sense::click());
            let color = if on || resp.hovered() { p.fg } else { p.mute };
            ui.painter().galley_with_override_text_color(pos2(r.left(), r.center().y - g.size().y / 2.0), g, color);
            if on {
                ui.painter().rect_filled(Rect::from_min_max(pos2(r.left(), r.bottom() - 2.0), r.max), 1.0, p.fg);
            }
            resp.widget_info(|| WidgetInfo::selected(Role::RadioButton, true, on, *s));
            if resp.on_hover_cursor(CursorIcon::PointingHand).clicked() && !on {
                *cur = *v;
                hit = true;
            }
        }
    });
    let r = ui.min_rect();
    ui.painter().hline(r.left()..=ui.max_rect().right(), ui.cursor().top() - ui.spacing().item_spacing.y, Stroke::new(1.0, p.line));
    hit
}

// ---------------------------------------------------------------- caixas e campos

pub fn card<R>(ui: &mut Ui, pad: i8, add: impl FnOnce(&mut Ui) -> R) -> R {
    let p = pal(ui);
    Frame::new()
        .fill(p.bg)
        .stroke(Stroke::new(1.0, p.line))
        .corner_radius(16)
        .inner_margin(Margin::same(pad))
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            add(ui)
        })
        .inner
}

pub fn tinted<R>(ui: &mut Ui, fill: Color32, pad: i8, add: impl FnOnce(&mut Ui) -> R) -> R {
    Frame::new()
        .fill(fill)
        .corner_radius(12)
        .inner_margin(Margin::same(pad))
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            add(ui)
        })
        .inner
}

/// Menu do botão direito em um campo de texto.
pub fn edit_menu(r: &Response) {
    r.context_menu(|ui| {
        ui.set_min_width(130.0);
        let items = [
            ("Recortar", ViewportCommand::RequestCut),
            ("Copiar", ViewportCommand::RequestCopy),
            ("Colar", ViewportCommand::RequestPaste),
        ];
        for (name, cmd) in items {
            if ui.button(name).clicked() {
                r.request_focus();
                ui.ctx().send_viewport_cmd(cmd);
                ui.close();
            }
        }
    });
}

pub fn field(ui: &mut Ui, v: &mut String, hint: &str, w: f32) -> Response {
    let p = pal(ui);
    let r = ui.add(
        TextEdit::singleline(v)
            .hint_text(RichText::new(hint).color(p.mute))
            .desired_width(w)
            .align(Align2::LEFT_CENTER)
            .min_size(vec2(0.0, 36.0))
            .margin(Margin::symmetric(11, 8)),
    );
    edit_menu(&r);
    r
}
pub fn area(ui: &mut Ui, v: &mut String, hint: &str, rows: usize) -> Response {
    let p = pal(ui);
    let r = ui.add(
        TextEdit::multiline(v)
            .hint_text(RichText::new(hint).color(p.mute))
            .desired_width(f32::INFINITY)
            .desired_rows(rows)
            .margin(Margin::symmetric(12, 10)),
    );
    edit_menu(&r);
    r
}

pub fn select(ui: &mut Ui, id: &str, cur: &mut String, items: &[(String, String)], w: f32) -> bool {
    let shown = items.iter().find(|i| i.0 == *cur).map(|i| i.1.clone()).unwrap_or_else(|| cur.clone());
    let before = cur.clone();
    ComboBox::from_id_salt(id).selected_text(shown).width(w).height(320.0).show_ui(ui, |ui| {
        ui.set_min_width(w);
        for (v, s) in items {
            ui.selectable_value(cur, v.clone(), s);
        }
    });
    *cur != before
}

/// Linha de configuração: título e explicação à esquerda, controle à direita.
pub fn setting<R>(ui: &mut Ui, name: &str, about: &str, add: impl FnOnce(&mut Ui) -> R) -> R {
    let p = pal(ui);
    let w = ui.available_width();
    let h = if about.is_empty() { 36.0 } else { 46.0 };
    ui.allocate_ui_with_layout(vec2(w, h), Layout::right_to_left(Align::Center), |ui| {
        let out = add(ui);
        ui.add_space(16.0);
        ui.with_layout(Layout::top_down(Align::Min), |ui| {
            ui.spacing_mut().item_spacing.y = 3.0;
            ui.add_space(if about.is_empty() { 9.0 } else { 4.0 });
            say(ui, name, med(14.0), p.fg);
            if !about.is_empty() {
                note(ui, about);
            }
        });
        out
    })
    .inner
}

pub fn line(ui: &mut Ui) {
    let p = pal(ui);
    let w = ui.available_width();
    let (r, _) = ui.allocate_exact_size(vec2(w, 1.0), Sense::hover());
    ui.painter().rect_filled(r, 0.0, p.line);
}

pub fn chip(ui: &mut Ui, s: &str, bg: Color32, fg: Color32) -> Response {
    let g = ui.painter().layout_no_wrap(s.into(), med(12.0), fg);
    let (r, resp) = ui.allocate_exact_size(g.size() + vec2(16.0, 8.0), Sense::hover());
    ui.painter().rect_filled(r, 7.0, bg);
    ui.painter().galley(r.center() - g.size() / 2.0, g, fg);
    resp
}

pub fn progress(ui: &mut Ui, v: f32, w: f32) {
    let p = pal(ui);
    let (r, _) = ui.allocate_exact_size(vec2(w, 7.0), Sense::hover());
    ui.painter().rect_filled(r, 4.0, p.sec);
    let mut f = r;
    f.set_width((w * v.clamp(0.0, 1.0)).max(7.0));
    ui.painter().rect_filled(f, 4.0, ORANGE);
}

pub fn empty(ui: &mut Ui, icon: &str, head: &str, about: &str) {
    let p = pal(ui);
    ui.vertical_centered(|ui| {
        ui.add_space(38.0);
        let (r, _) = ui.allocate_exact_size(vec2(52.0, 52.0), Sense::hover());
        ui.painter().circle_filled(r.center(), 26.0, p.sec);
        ui.painter().text(r.center(), Align2::CENTER_CENTER, icon, ic(22.0), p.fg);
        ui.add_space(6.0);
        say(ui, head, med(16.0), p.fg);
        ui.scope(|ui| {
            ui.set_max_width(430.0);
            note(ui, about);
        });
        ui.add_space(34.0);
    });
}

/// Busca que ocupa a linha, com os botões encostados à direita (na ordem inversa).
pub fn search_row(ui: &mut Ui, q: &mut String, hint: &str, right: impl FnOnce(&mut Ui)) {
    let w = ui.available_width();
    ui.allocate_ui_with_layout(vec2(w, 36.0), Layout::right_to_left(Align::Center), |ui| {
        right(ui);
        let w = ui.available_width();
        search(ui, q, hint, w);
    });
}

pub fn search(ui: &mut Ui, q: &mut String, hint: &str, w: f32) -> Response {
    let p = pal(ui);
    let r = ui.add(
        TextEdit::singleline(q)
            .hint_text(RichText::new(hint).color(p.mute))
            .desired_width(w)
            .align(Align2::LEFT_CENTER)
            .min_size(vec2(0.0, 36.0))
            .margin(Margin { left: 34, right: 10, top: 8, bottom: 8 }),
    );
    ui.painter().text(pos2(r.rect.left() + 18.0, r.rect.center().y), Align2::CENTER_CENTER, icons::SEARCH, ic(15.0), p.mute);
    edit_menu(&r);
    r
}

/// Janela por cima da tela, com título e X. Devolve false quando a pessoa fecha.
pub fn modal(ctx: &Context, id: &str, w: f32, head: &str, add: impl FnOnce(&mut Ui)) -> bool {
    let p = ctx.data(|d| d.get_temp::<Pal>(Id::unique("pal"))).unwrap_or(LIGHT);
    let mut open = true;
    let m = Modal::new(Id::unique(id))
        .frame(Frame::new().fill(p.bg).stroke(Stroke::new(1.0, p.line)).corner_radius(18).inner_margin(Margin::same(24)))
        .show(ctx, |ui| {
            ui.set_width(w);
            ui.horizontal(|ui| {
                say(ui, head, med(19.0), p.fg);
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    if icon_button(ui, icons::X, "Fechar", false).clicked() {
                        open = false;
                    }
                });
            });
            ui.add_space(8.0);
            add(ui);
        });
    open && !m.should_close()
}

/// Trabalho em segundo plano cujo resultado aparece na tela quando fica pronto.
pub struct Task<T>(Option<Arc<Mutex<Option<T>>>>);
impl<T> Default for Task<T> {
    fn default() -> Self {
        Task(None)
    }
}
impl<T: Send + 'static> Task<T> {
    pub fn run(&mut self, ctx: &Context, f: impl FnOnce() -> T + Send + 'static) {
        let slot = Arc::new(Mutex::new(None));
        self.0 = Some(slot.clone());
        let ctx = ctx.clone();
        std::thread::spawn(move || {
            let v = f();
            *slot.lock().unwrap() = Some(v);
            ctx.request_repaint();
        });
    }
    pub fn busy(&self) -> bool {
        self.0.is_some()
    }
    pub fn take(&mut self) -> Option<T> {
        let v = self.0.as_ref()?.lock().unwrap().take();
        if v.is_some() {
            self.0 = None;
        }
        v
    }
}

pub fn num(n: u64) -> String {
    let s = n.to_string();
    let mut o = String::new();
    for (i, ch) in s.chars().enumerate() {
        if i > 0 && (s.len() - i) % 3 == 0 {
            o.push('.');
        }
        o.push(ch);
    }
    o
}

pub fn mb(b: u64) -> String {
    format!("{} MB", (b as f64 / 1e6).round())
}

const MONTHS: [&str; 12] =
    ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"];
pub fn long_date(d: chrono::NaiveDate) -> String {
    use chrono::Datelike;
    format!("{} de {} de {}", d.day(), MONTHS[d.month0() as usize], d.year())
}
pub fn short_date(d: chrono::DateTime<chrono::Local>) -> String {
    use chrono::{Datelike, Timelike};
    format!("{} de {}, {:02}:{:02}", d.day(), &MONTHS[d.month0() as usize][..3], d.hour(), d.minute())
}
