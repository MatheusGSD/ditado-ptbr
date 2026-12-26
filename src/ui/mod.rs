//! A janela principal: moldura, menu lateral e troca de telas.
pub mod kit;
mod home;
mod insights;
mod lab;
mod library;
mod meetings;
mod options;
mod voice;

use crate::bar;
use crate::engine::State;
use crate::icons;
use crate::session::{lock, Cmd, Core, Page};
use crate::store::{self, Settings, Stats};
use crate::{llm, win};
use eframe::egui::*;
use kit::*;
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::sync::Arc;
use std::time::{Duration, Instant};

pub struct Shot {
    pub path: PathBuf,
    pub frame: u32,
    pub asked: bool,
}

pub struct Window {
    pub core: Arc<Core>,
    /// Cópia das preferências desta tela; o que mudar é gravado no fim do quadro.
    pub s: Settings,
    pub page: Page,
    pub shot: Option<Shot>,
    save_at: Option<Instant>,
    dark: Option<bool>,
    stats: Stats,
    stats_rev: u64,
    flash: Option<(String, Instant)>,
    home: home::HomeState,
    lib: library::LibState,
    meet: meetings::MeetState,
    voice: voice::VoiceState,
    opt: options::OptState,
    lab: lab::LabState,
}

impl Window {
    pub fn new(cc: &eframe::CreationContext<'_>, core: Arc<Core>, shot: Option<Shot>, page: Page) -> Window {
        use raw_window_handle::{HasWindowHandle, RawWindowHandle};
        if let Ok(RawWindowHandle::Win32(h)) = cc.window_handle().map(|h| h.as_raw()) {
            win::MAIN.store(h.hwnd.get(), Ordering::Relaxed);
            win::round_corners();
        }
        kit::fonts(&cc.egui_ctx);
        *lock(&core.ctx) = Some(cc.egui_ctx.clone());
        let s = core.cfg();
        Window {
            core,
            s,
            page,
            shot,
            save_at: None,
            dark: None,
            stats: Stats::default(),
            stats_rev: 0,
            flash: None,
            home: Default::default(),
            lib: Default::default(),
            meet: Default::default(),
            voice: Default::default(),
            opt: Default::default(),
            lab: Default::default(),
        }
    }

    pub fn tell(&mut self, s: impl Into<String>) {
        self.flash = Some((s.into(), Instant::now() + Duration::from_millis(2600)));
    }
    pub fn copy(&mut self, s: &str) {
        if win::copy_text(s) {
            self.tell("Copiado");
        }
    }
    pub fn go(&mut self, p: Page) {
        if self.page != p {
            self.page = p;
            self.voice.leave();
            self.opt.leave();
            self.lab.leave();
        }
    }

    fn begin(&mut self, ctx: &Context) {
        self.s = self.core.cfg();
        let goto = lock(&self.core.goto).take();
        if let Some(p) = goto {
            self.go(p);
        }
        let dark = match self.s.theme.as_str() {
            "dark" => true,
            "system" => ctx.input(|i| i.raw.system_theme) == Some(Theme::Dark),
            _ => false,
        };
        if self.dark != Some(dark) {
            self.dark = Some(dark);
            kit::theme(ctx, dark);
        }
        if (ctx.zoom_factor() - self.s.zoom).abs() > 0.001 {
            ctx.set_zoom_factor(self.s.zoom);
        }
        let rev = self.core.lib_rev.load(Ordering::Relaxed);
        if rev != self.stats_rev {
            self.stats_rev = rev;
            self.stats = store::stats(&lock(&self.core.lib).history, chrono::Local::now().date_naive());
        }
    }

    fn end(&mut self, ctx: &Context, before: &Settings) {
        if self.s != *before {
            {
                let mut g = lock(&self.core.settings);
                // a barrinha pode ter sido arrastada durante este quadro
                self.s.bar_pos = g.bar_pos;
                *g = self.s.clone();
            }
            let (a, b) = (before, &self.s);
            if a.shortcuts != b.shortcuts || a.command_mode != b.command_mode || a.transforms_on != b.transforms_on {
                self.core.send(Cmd::Reload);
            }
            if a.asr.engine != b.asr.engine || a.asr.model != b.asr.model || a.asr.gpu != b.asr.gpu {
                self.core.prepare();
            }
            if a.autostart != b.autostart && !win::set_autostart(b.autostart) {
                self.tell("O Windows não deixou mudar isso");
            }
            self.save_at = Some(Instant::now() + Duration::from_millis(350));
            ctx.request_repaint_after(Duration::from_millis(380));
        }
        if self.save_at.is_some_and(|t| Instant::now() >= t) {
            self.save_at = None;
            self.s.save();
        }
    }

    // ------------------------------------------------------------ moldura

    fn top_bar(&mut self, ui: &mut Ui, r: Rect) {
        let p = pal(ui);
        let ctx = ui.ctx().clone();
        let drag = ui.interact(r, Id::unique("barra-titulo"), Sense::click_and_drag());
        let max = ctx.input(|i| i.viewport().maximized.unwrap_or(false));
        if drag.drag_started() {
            ctx.send_viewport_cmd(ViewportCommand::StartDrag);
        }
        if drag.double_clicked() {
            ctx.send_viewport_cmd(ViewportCommand::Maximized(!max));
        }
        let at = |x: f32, w: f32| Rect::from_center_size(pos2(x, r.top() + 25.0), vec2(w, 30.0));
        if icon_at(ui, at(r.left() + 31.0, 30.0), icons::PANEL_LEFT, "Mostrar ou encolher o menu", "menu").clicked() {
            self.s.sidebar_open = !self.s.sidebar_open;
        }
        let me = icon_at(ui, at(r.left() + 68.0, 28.0), icons::CIRCLE_USER_ROUND, "Seus dados", "conta");
        Popup::menu(&me).width(330.0).gap(6.0).show(|ui| {
            ui.set_width(330.0);
            ui.add_space(8.0);
            ui.horizontal(|ui| {
                ui.add_space(10.0);
                let (r, _) = ui.allocate_exact_size(vec2(42.0, 42.0), Sense::hover());
                ui.painter().circle_filled(r.center(), 21.0, p.teal);
                ui.painter().text(r.center(), Align2::CENTER_CENTER, icons::HARD_DRIVE, ic(18.0), p.bg);
                ui.vertical(|ui| {
                    ui.spacing_mut().item_spacing.y = 2.0;
                    title(ui, "Sem conta, sem assinatura");
                    note(ui, "Tudo fica guardado neste computador.");
                });
            });
            ui.add_space(6.0);
            line(ui);
            if ui.button("Abrir a pasta dos meus dados").clicked() {
                let d = store::data_dir();
                let _ = std::fs::create_dir_all(&d);
                win::open_path(&d.to_string_lossy());
            }
            if ui.button("Dados e privacidade").clicked() {
                self.opt.tab = options::Tab::Data;
                self.go(Page::Settings);
            }
            if ui.button("Sair do Ditado").clicked() {
                bar::quit(&self.core);
            }
        });

        for (x, icon, name) in [
            (112.0, icons::MINUS, "Minimizar"),
            (66.0, if max { icons::COPY } else { icons::SQUARE }, if max { "Restaurar" } else { "Maximizar" }),
            (20.0, icons::X, "Fechar"),
        ] {
            let c = Rect::from_center_size(pos2(r.right() - x, r.top() + 25.0), vec2(40.0, 34.0));
            let resp = ui.interact(c, Id::unique(name), Sense::click());
            let close = name == "Fechar";
            if resp.hovered() {
                ui.painter().rect_filled(c, 8.0, if close { p.red } else { p.sec });
            }
            let fg = if close && resp.hovered() { Color32::WHITE } else { p.fg };
            ui.painter().text(c.center(), Align2::CENTER_CENTER, icon, ic(if icon == icons::SQUARE || icon == icons::COPY { 13.0 } else { 17.0 }), fg);
            resp.widget_info(|| WidgetInfo::labeled(Role::Button, true, name));
            if resp.clicked() {
                match name {
                    "Minimizar" => ctx.send_viewport_cmd(ViewportCommand::Minimized(true)),
                    "Fechar" => self.hide(),
                    _ => ctx.send_viewport_cmd(ViewportCommand::Maximized(!max)),
                }
            }
        }

        let bell = icon_at(ui, at(r.right() - 157.0, 30.0), icons::BELL, "Avisos", "avisos");
        Popup::menu(&bell).width(340.0).gap(6.0).show(|ui| self.notices(ui));
        let moon = if p.dark { icons::SUN } else { icons::MOON };
        if icon_at(ui, at(r.right() - 193.0, 30.0), moon, if p.dark { "Tema claro" } else { "Tema escuro" }, "tema").clicked() {
            self.s.theme = if p.dark { "light".into() } else { "dark".into() };
        }

        // no lugar do botão de assinatura: onde o texto é processado agora
        let t = llm::target(&self.s);
        let cloud = llm::ready(&self.s) && !t.local || self.s.asr.engine == "server" && !llm::is_private_host(&self.s.asr.server_url);
        let (txt, tip) = if cloud {
            ("Usando API externa", "Parte do seu ditado sai deste computador para o serviço que você escolheu.")
        } else if llm::ready(&self.s) && !llm::is_this_pc(&t.url) || self.s.asr.engine == "server" && !llm::is_this_pc(&self.s.asr.server_url) {
            ("100% na sua rede", "Sua voz e seus textos não saem da sua rede.")
        } else {
            ("100% no seu computador", "Sua voz e seus textos não saem desta máquina.")
        };
        let g = ui.painter().layout_no_wrap(txt.into(), med(14.0), p.pill_fg);
        let w = g.size().x + 24.0;
        let pr = Rect::from_min_size(pos2(r.right() - 215.0 - w, r.top() + 9.0), vec2(w, 32.0));
        let resp = ui.interact(pr, Id::unique("local"), Sense::click()).on_hover_text(tip).on_hover_cursor(CursorIcon::PointingHand);
        ui.painter().rect_filled(pr, 8.0, if resp.hovered() { p.pill.gamma_multiply(0.8) } else { p.pill });
        ui.painter().galley(pr.center() - g.size() / 2.0, g, p.pill_fg);
        if resp.clicked() {
            self.go(Page::Voice);
        }
    }

    fn notices(&mut self, ui: &mut Ui) {
        ui.set_width(340.0);
        ui.add_space(4.0);
        let items: Vec<(String, String)> = lock(&self.core.lib)
            .history
            .iter()
            .rev()
            .filter(|e| !e.note.is_empty() || e.status == store::Status::Cancelled)
            .take(6)
            .map(|e| {
                let t = match e.status {
                    store::Status::Cancelled => "Ditado cancelado".to_string(),
                    store::Status::Failed => format!("Não deu certo: {}", e.note),
                    _ => format!("Sem a revisão da IA: {}", e.note),
                };
                (t, short_date(e.at))
            })
            .collect();
        if items.is_empty() {
            empty(ui, icons::BELL, "Nenhum aviso", "Se um ditado falhar ou a IA não responder, aparece aqui.");
        }
        for (t, d) in items {
            ui.horizontal(|ui| {
                ui.add_space(8.0);
                ui.vertical(|ui| {
                    ui.spacing_mut().item_spacing.y = 2.0;
                    body(ui, t);
                    note(ui, d);
                    ui.add_space(6.0);
                });
            });
        }
    }

    fn hide(&mut self) {
        self.s.save();
        if !self.s.hidden_cards.iter().any(|c| c == "fechou") {
            self.s.hidden_cards.push("fechou".into());
            lock(&self.core.settings).hidden_cards.push("fechou".into());
            self.core.toast("O Ditado continua ligado", "Ele fica perto do relógio. Para fechar de vez, clique no ícone com o botão direito e escolha Sair.", 8.0, false, &[]);
        }
        win::hide_main();
    }

    fn sidebar(&mut self, ui: &mut Ui, r: Rect) {
        let p = pal(ui);
        let wide = self.s.sidebar_open;
        let logo = ui.ctx().memory_mut(|m| m.data.get_temp::<TextureHandle>(Id::unique("logo"))).unwrap_or_else(|| {
            let m = crate::paint::logo(96);
            let img = ColorImage::from_rgba_unmultiplied([96, 96], &crate::paint::straight(&m));
            let t = ui.ctx().load_texture("logo", img, TextureOptions::LINEAR);
            ui.ctx().data_mut(|d| d.insert_temp(Id::unique("logo"), t.clone()));
            t
        });
        let lr = Rect::from_center_size(pos2(r.left() + 33.0, r.top() + 27.0), vec2(25.0, 25.0));
        ui.painter().image(logo.id(), lr, Rect::from_min_max(pos2(0.0, 0.0), pos2(1.0, 1.0)), Color32::WHITE);
        if wide {
            ui.painter().text(pos2(r.left() + 53.0, r.top() + 27.0), Align2::LEFT_CENTER, "Ditado", semi(21.0), p.fg);
        }
        let mut y = r.top() + 70.0;
        let main = [
            (Page::Home, icons::LAYOUT_GRID, "Início"),
            (Page::Meetings, icons::CIRCLE_DOT, "Reuniões"),
            (Page::Insights, icons::CHART_COLUMN, "Números"),
            (Page::Dictionary, icons::BOOK_OPEN, "Dicionário"),
            (Page::Snippets, icons::SCISSORS, "Atalhos de texto"),
            (Page::Style, icons::TYPE, "Estilo"),
            (Page::Transforms, icons::WAND_SPARKLES, "Transformações"),
            (Page::Scratchpad, icons::NOTEBOOK_PEN, "Rascunhos"),
            (Page::Lab, icons::FLASK_CONICAL, "Laboratório"),
        ];
        for (pg, icon, name) in main {
            self.nav(ui, r, y, pg, icon, name);
            y += 40.0;
        }
        let foot = [
            (Page::Voice, icons::CPU, "Voz e IA"),
            (Page::Settings, icons::SETTINGS, "Configurações"),
            (Page::Help, icons::CIRCLE_QUESTION_MARK, "Ajuda"),
        ];
        let mut fy = r.bottom() - 44.0 - 40.0 * (foot.len() - 1) as f32;
        if fy - 12.0 > y {
            ui.painter().hline(r.left() + 14.0..=r.right() - 12.0, fy - 8.0, Stroke::new(1.0, p.line));
        }
        let top = fy;
        for (pg, icon, name) in foot {
            self.nav(ui, r, fy, pg, icon, name);
            fy += 40.0;
        }
        if wide && top - y > 178.0 && !self.s.hidden_cards.iter().any(|c| c == "estado") {
            self.state_card(ui, Rect::from_min_max(pos2(r.left() + 14.0, top - 170.0), pos2(r.right() - 12.0, top - 17.0)));
        }
    }

    fn nav(&mut self, ui: &mut Ui, r: Rect, y: f32, pg: Page, icon: &str, name: &str) {
        let p = pal(ui);
        let wide = self.s.sidebar_open;
        let b = Rect::from_min_max(pos2(r.left() + 14.0, y), pos2(r.right() - 12.0, y + 36.0));
        let resp = ui.interact(b, Id::unique(("nav", name)), Sense::click()).on_hover_cursor(CursorIcon::PointingHand);
        let on = self.page == pg;
        if on || resp.hovered() || resp.has_focus() {
            ui.painter().rect_filled(b, 8.0, if on { p.sec } else { p.sec.gamma_multiply(0.6) });
        }
        ui.painter().text(pos2(b.left() + 17.0, b.center().y), Align2::CENTER_CENTER, icon, ic(17.5), p.fg);
        if wide {
            ui.painter().text(pos2(b.left() + 34.0, b.center().y), Align2::LEFT_CENTER, name, med(14.5), p.fg);
        }
        resp.widget_info(|| WidgetInfo::selected(Role::Button, true, on, name));
        let clicked = resp.clicked();
        if !wide {
            resp.on_hover_text(name);
        }
        if clicked {
            self.go(pg);
        }
    }

    /// Cartão do menu lateral: como está o modelo de voz.
    fn state_card(&mut self, ui: &mut Ui, r: Rect) {
        let p = pal(ui);
        ui.painter().rect(r, 14.0, p.card, Stroke::new(1.0, p.line), StrokeKind::Inside);
        let st = lock(&self.core.engine.state).clone();
        let down = self.core.dl.running.load(Ordering::Relaxed);
        let (head, about) = if down {
            let m = crate::engine::model(&self.s.asr.model);
            let v = self.core.dl.done.load(Ordering::Relaxed) as f32 / m.bytes as f32;
            ("Baixando o modelo", format!("{:.0}% pronto. Pode continuar usando o computador.", v * 100.0))
        } else {
            match st {
                State::Ready(d) if self.s.asr.engine == "server" => ("Voz por servidor", format!("{d} em uso para transcrever.")),
                State::Ready(d) => ("Voz pronta", format!("Rodando aqui: {}.", short_device(&d))),
                State::Loading => ("Abrindo o modelo", "Leva alguns segundos.".into()),
                State::Missing | State::Off => ("Falta o modelo", "Baixe uma vez e dite até sem internet.".into()),
                State::Error(e) => ("Voz com problema", e),
            }
        };
        let mut u = ui.new_child(UiBuilder::new().max_rect(r.shrink2(vec2(16.0, 15.0))));
        u.spacing_mut().item_spacing.y = 5.0;
        say(&mut u, head, med(14.5), p.fg);
        say(&mut u, about, reg(14.0), p.soft);
        let br = Rect::from_min_size(pos2(r.left() + 16.0, r.bottom() - 50.0), vec2(150.0, 35.0));
        let mut b = ui.new_child(UiBuilder::new().max_rect(br));
        if button(&mut b, Kind::Soft, "Ver modelos").clicked() {
            self.go(Page::Voice);
        }
        if icon_at(ui, Rect::from_center_size(pos2(r.right() - 22.0, r.top() + 24.0), vec2(26.0, 26.0)), icons::X, "Esconder", "x-estado").clicked() {
            self.s.hidden_cards.push("estado".into());
        }
    }

    /// Sem a moldura do Windows, as bordas da janela precisam aceitar o arrasto.
    fn edges(&self, ctx: &Context) {
        if ctx.input(|i| i.viewport().maximized.unwrap_or(false)) {
            return;
        }
        let r = ctx.content_rect();
        let Some(m) = ctx.input(|i| i.pointer.hover_pos()) else { return };
        let g = 5.0;
        let (l, rt, t, b) = (m.x < r.left() + g, m.x > r.right() - g, m.y < r.top() + g, m.y > r.bottom() - g);
        use ResizeDirection as D;
        let (d, c) = match (l, rt, t, b) {
            (true, _, true, _) => (D::NorthWest, CursorIcon::ResizeNwSe),
            (_, true, _, true) => (D::SouthEast, CursorIcon::ResizeNwSe),
            (_, true, true, _) => (D::NorthEast, CursorIcon::ResizeNeSw),
            (true, _, _, true) => (D::SouthWest, CursorIcon::ResizeNeSw),
            (true, ..) => (D::West, CursorIcon::ResizeHorizontal),
            (_, true, ..) => (D::East, CursorIcon::ResizeHorizontal),
            (_, _, true, _) => (D::North, CursorIcon::ResizeVertical),
            (_, _, _, true) => (D::South, CursorIcon::ResizeVertical),
            _ => return,
        };
        ctx.set_cursor_icon(c);
        if ctx.input(|i| i.pointer.primary_pressed()) {
            ctx.send_viewport_cmd(ViewportCommand::BeginResize(d));
        }
    }

    fn screenshot(&mut self, ctx: &Context) {
        let Some(s) = self.shot.as_mut() else { return };
        ctx.request_repaint();
        s.frame += 1;
        if s.frame >= 120 && !s.asked {
            s.asked = true;
            let path = s.path.clone();
            ctx.send_viewport_cmd(ViewportCommand::Screenshot(ScreenshotCallback::new(move |img| {
                let code = match save_png(&path, &img) {
                    Ok(()) => 0,
                    Err(e) => {
                        eprintln!("não consegui salvar a imagem: {e}");
                        1
                    }
                };
                std::process::exit(code);
            })));
        }
        if s.frame > 900 {
            eprintln!("a imagem da janela não chegou");
            std::process::exit(2);
        }
    }
}

pub fn short_device(d: &str) -> String {
    d.replace("(R)", "").replace("(TM)", "").replace(" Graphics", "").split_whitespace().collect::<Vec<_>>().join(" ")
}

fn save_png(path: &std::path::Path, img: &ColorImage) -> Result<(), String> {
    if let Some(d) = path.parent().filter(|d| !d.as_os_str().is_empty()) {
        std::fs::create_dir_all(d).map_err(|e| e.to_string())?;
    }
    let f = std::io::BufWriter::new(std::fs::File::create(path).map_err(|e| e.to_string())?);
    let mut e = png::Encoder::new(f, img.width() as u32, img.height() as u32);
    e.set_color(png::ColorType::Rgba);
    e.set_depth(png::BitDepth::Eight);
    let data: Vec<u8> = img.pixels().iter().flat_map(|p| [p.r(), p.g(), p.b(), 255]).collect();
    e.write_header().and_then(|mut w| w.write_image_data(&data)).map_err(|e| e.to_string())
}

impl eframe::App for Window {
    fn logic(&mut self, ctx: &Context, _f: &mut eframe::Frame) {
        // fechar pela barra de tarefas ou Alt+F4: só esconde, o ditado continua funcionando
        if ctx.input(|i| i.viewport().close_requested()) && self.shot.is_none() && !self.core.quitting.load(Ordering::Relaxed) {
            ctx.send_viewport_cmd(ViewportCommand::CancelClose);
            self.hide();
        }
    }

    fn ui(&mut self, ui: &mut Ui, _f: &mut eframe::Frame) {
        let ctx = ui.ctx().clone();
        self.begin(&ctx);
        let before = self.s.clone();
        let p = pal(ui);
        let all = ctx.content_rect();
        ui.painter().rect_filled(all, 0.0, p.side);
        let top = Rect::from_min_max(all.min, pos2(all.right(), all.top() + 50.0));
        self.top_bar(ui, top);
        let sw = if self.s.sidebar_open { 219.0 } else { 62.0 };
        self.sidebar(ui, Rect::from_min_max(pos2(all.left(), top.bottom()), pos2(all.left() + sw, all.bottom())));
        let r = Rect::from_min_max(pos2(all.left() + sw, top.bottom()), pos2(all.right() - 5.0, all.bottom() - 4.0));
        ui.painter().rect(r, 20.0, p.bg, Stroke::new(1.0, p.line), StrokeKind::Inside);
        let mut u = ui.new_child(UiBuilder::new().id_salt(("pagina", self.page as u8)).max_rect(r.shrink(1.0)));
        u.set_clip_rect(r.shrink(1.5));
        match self.page {
            Page::Home => self.home(&mut u),
            Page::Meetings => self.meetings(&mut u),
            Page::Insights => self.insights(&mut u),
            Page::Dictionary => self.dictionary(&mut u),
            Page::Snippets => self.snippets(&mut u),
            Page::Style => self.style(&mut u),
            Page::Transforms => self.transforms(&mut u),
            Page::Scratchpad => self.scratchpad(&mut u),
            Page::Lab => self.lab(&mut u),
            Page::Voice => self.voice(&mut u),
            Page::Settings => self.options(&mut u),
            Page::Help => self.help(&mut u),
        }
        if let Some((s, t)) = self.flash.clone() {
            if Instant::now() < t {
                Area::new(Id::unique("flash")).order(Order::Tooltip).anchor(Align2::CENTER_BOTTOM, vec2(sw / 2.0, -26.0)).show(&ctx, |ui| {
                    Frame::new().fill(p.fg).corner_radius(10).inner_margin(Margin::symmetric(16, 10)).show(ui, |ui| {
                        say(ui, s, med(14.0), p.bg);
                    });
                });
                ctx.request_repaint_after(Duration::from_millis(200));
            } else {
                self.flash = None;
            }
        }
        self.edges(&ctx);
        self.end(&ctx, &before);
        if self.core.dl.running.load(Ordering::Relaxed) {
            ctx.request_repaint_after(Duration::from_millis(250));
        }
        self.screenshot(&ctx);
    }

    fn clear_color(&self, _v: &Visuals) -> [f32; 4] {
        let p = if self.dark == Some(true) { DARK } else { LIGHT };
        p.side.to_normalized_gamma_f32()
    }
}

/// Área rolável com margens, largura máxima, título e explicação.
pub fn scaffold(ui: &mut Ui, head: &str, about: &str, add: impl FnOnce(&mut Ui)) {
    let p = pal(ui);
    ScrollArea::vertical().auto_shrink([false, false]).show(ui, |ui| {
        let w = (ui.available_width() - 82.0).min(1044.0);
        let side = (ui.available_width() - w) / 2.0;
        ui.horizontal_top(|ui| {
            ui.spacing_mut().item_spacing.x = 0.0;
            ui.add_space(side);
            ui.vertical(|ui| {
                ui.spacing_mut().item_spacing = vec2(8.0, 8.0);
                ui.set_width(w);
                ui.add_space(34.0);
                if !head.is_empty() {
                    ui.add(Label::new(fancy(head, 32.0, p.fg)));
                    if !about.is_empty() {
                        say(ui, about, reg(15.0), p.mute);
                    }
                    ui.add_space(14.0);
                }
                add(ui);
                ui.add_space(50.0);
            });
        });
    });
}
