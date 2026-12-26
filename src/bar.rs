//! A barrinha flutuante no pé da tela, os avisos acima dela e o ícone perto do relógio.
//! É uma janela à parte, que nunca rouba o foco do programa onde a pessoa está escrevendo.
use crate::icons;
use crate::paint::{Canvas, Rgba, BOLD, INK, REGULAR, WHITE};
use crate::session::{lock, Act, BarView, Cmd, Core, Mode, Page, Toast};
use crate::store::Action;
use crate::win;
use std::cell::RefCell;
use std::sync::atomic::{AtomicIsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tray_icon::menu::{Menu, MenuEvent, MenuItem, PredefinedMenuItem};
use tray_icon::{Icon, MouseButton, MouseButtonState, TrayIcon, TrayIconBuilder, TrayIconEvent};
use windows::core::w;
use windows::Win32::Foundation::*;
use windows::Win32::Graphics::Gdi::*;
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::Controls::WM_MOUSELEAVE;
use windows::Win32::UI::HiDpi::*;
use windows::Win32::UI::Input::KeyboardAndMouse::{ReleaseCapture, SetCapture, TrackMouseEvent, TME_LEAVE, TRACKMOUSEEVENT};
use windows::Win32::UI::WindowsAndMessaging::*;

const W: f32 = 400.0;
const H: f32 = 238.0;
/// Distância até o pé da área útil, medida com o original aberto ao lado.
const GAP: f32 = 16.0;
const BARS: usize = 10;

#[derive(Clone, Copy, PartialEq, Debug)]
enum Hit {
    Pill,
    Cancel,
    Finish,
    Button(usize),
    CloseToast,
    Card,
}

enum Ev {
    Move(f32, f32),
    Leave,
    Down,
    Up,
    Menu,
}

thread_local! {
    static EVENTS: RefCell<Vec<Ev>> = const { RefCell::new(vec![]) };
}
static HWND_BAR: AtomicIsize = AtomicIsize::new(0);

/// Acorda a barra na hora, sem esperar a próxima olhada.
pub fn wake() {
    let h = HWND_BAR.load(Ordering::Relaxed);
    if h != 0 {
        // SAFETY: mensagem vazia para a nossa janela.
        unsafe {
            let _ = PostMessageW(Some(HWND(h as _)), WM_APP, WPARAM(0), LPARAM(0));
        }
    }
}

unsafe extern "system" fn wndproc(h: HWND, m: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    let push = |e| EVENTS.with(|v| v.borrow_mut().push(e));
    match m {
        WM_MOUSEMOVE => {
            let (x, y) = ((lp.0 & 0xffff) as i16, (lp.0 >> 16 & 0xffff) as i16);
            push(Ev::Move(x as f32, y as f32));
            let mut t = TRACKMOUSEEVENT { cbSize: size_of::<TRACKMOUSEEVENT>() as u32, dwFlags: TME_LEAVE, hwndTrack: h, dwHoverTime: 0 };
            let _ = TrackMouseEvent(&mut t);
        }
        WM_MOUSELEAVE => push(Ev::Leave),
        WM_LBUTTONDOWN => {
            SetCapture(h);
            push(Ev::Down);
        }
        WM_LBUTTONUP => {
            let _ = ReleaseCapture();
            push(Ev::Up);
        }
        WM_RBUTTONUP => push(Ev::Menu),
        WM_MOUSEACTIVATE => return LRESULT(MA_NOACTIVATE as isize),
        _ => return DefWindowProcW(h, m, wp, lp),
    }
    LRESULT(0)
}

struct Bar {
    core: Arc<Core>,
    hwnd: HWND,
    cv: Canvas,
    /// Centro e base da pílula, em pixels da tela.
    at: (f32, f32),
    flip: bool,
    view: BarView,
    hits: Vec<(f32, f32, f32, f32, Hit)>,
    hover: Option<Hit>,
    mouse: (f32, f32),
    press: Option<(Hit, POINT, (f32, f32), bool)>,
    size: (f32, f32),
    from: (f32, f32),
    changed: Instant,
    t0: Instant,
    visible: bool,
    hidden_until: Option<Instant>,
    recording: bool,
    level: f32,
    drawn: Instant,
}

pub fn start(core: Arc<Core>) {
    std::thread::Builder::new()
        .name("barra".into())
        .spawn(move || {
            // SAFETY: janela criada, usada e destruída nesta thread.
            if let Err(e) = unsafe { run(core) } {
                eprintln!("barra: {e}");
            }
        })
        .expect("thread da barra");
}

fn tray(core: &Arc<Core>) -> Option<TrayIcon> {
    let m = Menu::new();
    let add = |id: &str, s: &str| m.append(&MenuItem::with_id(id, s, true, None));
    add("open", "Abrir o Ditado").ok()?;
    m.append(&PredefinedMenuItem::separator()).ok()?;
    add("paste", "Copiar último ditado").ok()?;
    add("meeting", "Gravar uma reunião").ok()?;
    add("hide", "Esconder a barrinha por 1 hora").ok()?;
    m.append(&PredefinedMenuItem::separator()).ok()?;
    add("settings", "Configurações").ok()?;
    add("quit", "Sair").ok()?;
    let c = core.clone();
    MenuEvent::set_event_handler(Some(Arc::new(move |e: MenuEvent| match e.id.0.as_str() {
        "open" => c.open(Page::Home),
        "paste" => c.send(Cmd::Act(Act::CopyLast)),
        "meeting" => {
            if let Err(m) = crate::meeting::start(&c) {
                c.toast("Reuniões", &m, 5.0, false, &[]);
            }
            c.open(Page::Meetings);
        }
        "hide" => HIDE.store(true, Ordering::Relaxed),
        "settings" => c.open(Page::Settings),
        "quit" => quit(&c),
        _ => {}
    })));
    let c = core.clone();
    TrayIconEvent::set_event_handler(Some(move |e| {
        if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = e {
            win::show_main();
            c.repaint();
        }
    }));
    let img = crate::paint::logo(32);
    TrayIconBuilder::new()
        .with_menu(Box::new(m))
        .with_menu_on_left_click(false)
        .with_tooltip("Ditado")
        .with_icon(Icon::from_rgba(crate::paint::straight(&img), 32, 32).ok()?)
        .build()
        .ok()
}
static HIDE: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// Fecha de verdade: para o ditado, guarda tudo e encerra.
pub fn quit(core: &Arc<Core>) {
    core.quitting.store(true, Ordering::Relaxed);
    core.send(Cmd::Quit);
    let live = {
        let mut m = lock(&core.meeting);
        if let Some(l) = m.as_mut() {
            l.stop.store(true, Ordering::Relaxed);
        }
        m.is_some()
    };
    let c = core.clone();
    std::thread::spawn(move || {
        // dá um tempo para a última fala da reunião ser transcrita
        let t = Instant::now();
        while live && lock(&c.meeting).is_some() && t.elapsed() < Duration::from_secs(12) {
            std::thread::sleep(Duration::from_millis(100));
        }
        std::thread::sleep(Duration::from_millis(150));
        lock(&c.settings).save();
        let l = lock(&c.lib);
        l.save_notes();
        l.save_meetings();
        std::process::exit(0);
    });
}

unsafe fn run(core: Arc<Core>) -> windows::core::Result<()> {
    SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    let inst: HINSTANCE = GetModuleHandleW(None)?.into();
    let class = WNDCLASSW {
        lpfnWndProc: Some(wndproc),
        hInstance: inst,
        lpszClassName: w!("DitadoBarra"),
        hCursor: LoadCursorW(None, IDC_HAND)?,
        ..Default::default()
    };
    RegisterClassW(&class);
    let hwnd = CreateWindowExW(
        WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
        w!("DitadoBarra"),
        w!("Barra do Ditado"),
        WS_POPUP,
        0,
        0,
        10,
        10,
        None,
        None,
        Some(inst),
        None,
    )?;
    HWND_BAR.store(hwnd.0 as isize, Ordering::Relaxed);
    let tray = tray(&core);
    let mut b = Bar {
        core,
        hwnd,
        cv: Canvas::new(W, H, 1.0),
        at: (0.0, 0.0),
        flip: false,
        view: BarView::default(),
        hits: vec![],
        hover: None,
        mouse: (-1.0, -1.0),
        press: None,
        size: (40.0, 8.0),
        from: (40.0, 8.0),
        changed: Instant::now() - Duration::from_secs(1),
        t0: Instant::now(),
        visible: false,
        hidden_until: None,
        recording: false,
        level: 0.0,
        drawn: Instant::now(),
    };
    let mut placed: Option<Instant> = None;
    let mut dirty = true;
    loop {
        let wait = if b.animating() { 15 } else { 400 };
        MsgWaitForMultipleObjects(None, false, wait, QS_ALLINPUT);
        let mut m = MSG::default();
        while PeekMessageW(&mut m, None, 0, 0, PM_REMOVE).as_bool() {
            if m.message == WM_QUIT {
                return Ok(());
            }
            let _ = TranslateMessage(&m);
            DispatchMessageW(&m);
        }
        for e in EVENTS.with(|v| std::mem::take(&mut *v.borrow_mut())) {
            if matches!(e, Ev::Menu) {
                if let Some(t) = &tray {
                    t.show_menu();
                }
            }
            dirty |= b.event(e);
        }
        if HIDE.swap(false, Ordering::Relaxed) {
            b.hidden_until = Some(Instant::now() + Duration::from_secs(3600));
            dirty = true;
        }
        dirty |= b.sync();
        if b.press.is_none() && placed.is_none_or(|t| t.elapsed() > Duration::from_millis(350)) {
            placed = Some(Instant::now());
            dirty |= b.place();
        }
        if dirty || b.animating() {
            b.draw();
            b.present();
        }
        dirty = false;
    }
}

fn work_area(m: HMONITOR) -> Option<(RECT, f32)> {
    // SAFETY: estruturas com o tamanho certo.
    unsafe {
        let mut i = MONITORINFO { cbSize: size_of::<MONITORINFO>() as u32, ..Default::default() };
        if !GetMonitorInfoW(m, &mut i).as_bool() {
            return None;
        }
        let (mut x, mut y) = (96, 96);
        let _ = GetDpiForMonitor(m, MDT_EFFECTIVE_DPI, &mut x, &mut y);
        Some((i.rcWork, x as f32 / 96.0))
    }
}

/// Um jogo, vídeo ou apresentação em tela cheia está na frente?
fn fullscreen() -> bool {
    use windows::Win32::UI::Shell::{SHQueryUserNotificationState, QUNS_PRESENTATION_MODE, QUNS_RUNNING_D3D_FULL_SCREEN};
    // SAFETY: consulta pura.
    unsafe { SHQueryUserNotificationState() }.is_ok_and(|s| s == QUNS_PRESENTATION_MODE || s == QUNS_RUNNING_D3D_FULL_SCREEN)
}

impl Bar {
    fn target(&self) -> (f32, f32) {
        match self.view.mode {
            Mode::Idle if matches!(self.hover, Some(Hit::Pill)) || self.press.is_some() => (50.0, 30.0),
            Mode::Idle => (40.0, 8.0),
            Mode::Ptt => (73.0, 30.0),
            Mode::HandsFree => (102.5, 30.0),
            Mode::Processing => (98.0, 30.0),
        }
    }

    fn animating(&self) -> bool {
        self.visible && (self.view.mode != Mode::Idle || self.changed.elapsed() < Duration::from_millis(140) || self.recording || self.press.is_some())
    }

    fn sync(&mut self) -> bool {
        let before = self.target();
        {
            let mut v = lock(&self.core.bar);
            let keep = matches!(self.hover, Some(Hit::Button(_) | Hit::CloseToast | Hit::Card));
            if let Some(t) = v.toast.as_mut() {
                if keep {
                    t.until = t.until.max(Instant::now() + Duration::from_secs(1));
                } else if Instant::now() >= t.until {
                    v.toast = None;
                }
            }
            if *v == self.view {
                let r = lock(&self.core.meeting).is_some();
                let c = r != self.recording;
                self.recording = r;
                return c;
            }
            self.view = v.clone();
        }
        self.retarget(before);
        true
    }

    fn retarget(&mut self, before: (f32, f32)) {
        if self.target() != before {
            self.from = self.size;
            self.changed = Instant::now();
        }
    }

    /// Escolhe o monitor da janela em foco e a posição guardada. Devolve se algo mudou.
    fn place(&mut self) -> bool {
        // SAFETY: consultas e reposicionamento da nossa janela.
        unsafe {
            let s = lock(&self.core.settings);
            let (pos, show) = (s.bar_pos, s.show_bar);
            drop(s);
            if self.hidden_until.is_some_and(|t| Instant::now() > t) {
                self.hidden_until = None;
            }
            let busy = self.view.mode != Mode::Idle || self.view.toast.is_some();
            let vis = busy || (show && self.hidden_until.is_none() && !fullscreen());
            let f = GetForegroundWindow();
            let mon = MonitorFromWindow(f, MONITOR_DEFAULTTOPRIMARY);
            let Some((r, k)) = work_area(mon) else { return false };
            let (fx, fy) = pos.unwrap_or((0.5, 1.0));
            let (rw, rh) = ((r.right - r.left) as f32, (r.bottom - r.top) as f32);
            let at = (
                (r.left as f32 + fx * rw).clamp(r.left as f32 + 60.0 * k, r.right as f32 - 60.0 * k),
                (r.top as f32 + fy * rh).clamp(r.top as f32 + 50.0 * k, r.bottom as f32) - GAP * k,
            );
            let flip = at.1 - (H - GAP) * k < r.top as f32;
            let mut changed = at != self.at || flip != self.flip;
            if self.cv.k != k {
                self.cv = Canvas::new(W, H, k);
                changed = true;
            }
            self.at = at;
            self.flip = flip;
            if vis != self.visible {
                self.visible = vis;
                changed = true;
                let _ = ShowWindow(self.hwnd, if vis { SW_SHOWNOACTIVATE } else { SW_HIDE });
            }
            if vis {
                let _ = SetWindowPos(self.hwnd, Some(HWND_TOPMOST), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
            }
            changed
        }
    }

    fn hit(&self) -> Option<Hit> {
        let (x, y) = self.mouse;
        self.hits.iter().rev().find(|(a, b, w, h, _)| x >= *a && x < a + w && y >= *b && y < b + h).map(|h| h.4)
    }

    fn event(&mut self, e: Ev) -> bool {
        let before = self.target();
        match e {
            Ev::Move(x, y) => {
                self.mouse = (x / self.cv.k, y / self.cv.k);
                if let Some((Hit::Pill, p0, at0, moved)) = self.press.as_mut() {
                    let mut p = POINT::default();
                    // SAFETY: consulta pura.
                    unsafe {
                        let _ = GetCursorPos(&mut p);
                    }
                    let (dx, dy) = ((p.x - p0.x) as f32, (p.y - p0.y) as f32);
                    if *moved || dx.hypot(dy) > 5.0 * self.cv.k {
                        *moved = true;
                        self.at = (at0.0 + dx, at0.1 + dy);
                    }
                    return true;
                }
                let h = self.hit();
                if h == self.hover {
                    return false;
                }
                self.hover = h;
            }
            Ev::Leave => {
                if self.press.is_some() {
                    return false;
                }
                self.mouse = (-1.0, -1.0);
                self.hover = None;
            }
            Ev::Down => {
                let mut p = POINT::default();
                // SAFETY: consulta pura.
                unsafe {
                    let _ = GetCursorPos(&mut p);
                }
                if let Some(h) = self.hit() {
                    self.press = Some((h, p, self.at, false));
                }
            }
            Ev::Up => {
                let Some((h, _, _, moved)) = self.press.take() else { return false };
                if moved {
                    self.save_pos();
                } else if self.hit() == Some(h) {
                    self.click(h);
                }
                self.hover = self.hit();
            }
            Ev::Menu => return false,
        }
        self.retarget(before);
        true
    }

    fn save_pos(&mut self) {
        // SAFETY: consultas.
        let m = unsafe { MonitorFromPoint(POINT { x: self.at.0 as i32, y: self.at.1 as i32 }, MONITOR_DEFAULTTONEAREST) };
        if let Some((r, k)) = work_area(m) {
            let x = (self.at.0 - r.left as f32) / (r.right - r.left) as f32;
            let y = (self.at.1 + GAP * k - r.top as f32) / (r.bottom - r.top) as f32;
            let snap = |v: f32, t: f32| if (v - t).abs() < 0.03 { t } else { v.clamp(0.0, 1.0) };
            let p = (snap(x, 0.5), snap(y, 1.0));
            let mut s = lock(&self.core.settings);
            s.bar_pos = (p != (0.5, 1.0)).then_some(p);
            s.save();
        }
    }

    fn click(&mut self, h: Hit) {
        match h {
            Hit::Pill if matches!(self.view.mode, Mode::Idle) => self.core.send(Cmd::Toggle),
            Hit::Pill | Hit::Card => {}
            Hit::Cancel => self.core.send(Cmd::Cancel),
            Hit::Finish => self.core.send(Cmd::Finish),
            Hit::CloseToast => lock(&self.core.bar).toast = None,
            Hit::Button(i) => {
                let t = lock(&self.core.bar).toast.take();
                if let Some((_, a)) = t.and_then(|t| t.actions.get(i).cloned()) {
                    self.core.send(Cmd::Act(a));
                }
            }
        }
    }

    fn draw(&mut self) {
        let t = (self.changed.elapsed().as_secs_f32() / 0.1).min(1.0);
        let e = 1.0 - (1.0 - t).powi(3);
        let to = self.target();
        self.size = (self.from.0 + (to.0 - self.from.0) * e, self.from.1 + (to.1 - self.from.1) * e);
        let target = self.core.level();
        // 85% do valor anterior a cada quadro de 1/60 s, seja qual for o ritmo do desenho
        let dt = self.drawn.elapsed().as_secs_f32().min(0.2);
        self.drawn = Instant::now();
        self.level = target + (self.level - target) * 0.85f32.powf(dt * 60.0);
        self.cv.clear();
        self.hits.clear();
        let (w, h) = self.size;
        let (cx, edge) = (W / 2.0, if self.flip { GAP + 30.0 } else { H - GAP });
        let (x, y) = (cx - w / 2.0, edge - h);
        let cy = y + h / 2.0;
        let mode = self.view.mode;
        // área sensível um pouco maior que a pílula parada (quase transparente, só para o mouse)
        if mode == Mode::Idle {
            self.cv.fill(cx - 32.0, edge - 22.0, 64.0, 24.0, 6.0, [0, 0, 0, 2]);
            self.hits.push((cx - 32.0, edge - 32.0, 64.0, 36.0, Hit::Pill));
        }
        let r = if h > 20.0 { h / 2.0 } else { 6.0f32.min(h / 2.0) };
        let small = mode == Mode::Idle && h < 14.0;
        let accent: Rgba = [0xd9, 0xa8, 0xff, 255];
        self.cv.fill(x, y, w, h, r, if small { [0, 0, 0, 128] } else { [0, 0, 0, 255] });
        self.cv.stroke(x, y, w, h, r, 1.0, if self.view.command { accent } else { [255, 255, 255, if small { 128 } else { 64 }] });
        let secs = self.t0.elapsed().as_secs_f32();
        match mode {
            Mode::Idle if h > 22.0 => self.cv.icon(15.0, cx, cy, icons::MIC, WHITE),
            Mode::Idle => {}
            Mode::Ptt => wave(&mut self.cv, cx, cy, secs, self.level, if self.view.command { accent } else { WHITE }),
            Mode::HandsFree => {
                wave(&mut self.cv, cx, cy, secs, self.level, if self.view.command { accent } else { WHITE });
                if w > 90.0 {
                    for (bx, hit, ic, bg, fg) in [
                        (x + 15.0, Hit::Cancel, icons::X, [70, 70, 68, 255], WHITE),
                        (x + w - 15.0, Hit::Finish, icons::CHECK, WHITE, INK),
                    ] {
                        let bg = if self.hover == Some(hit) && hit == Hit::Cancel { [110, 110, 106, 255] } else { bg };
                        self.cv.fill(bx - 9.0, cy - 9.0, 18.0, 18.0, 9.0, bg);
                        self.cv.icon(11.0, bx, cy, ic, fg);
                        self.hits.push((bx - 13.0, cy - 15.0, 26.0, 30.0, hit));
                    }
                }
            }
            Mode::Processing => {
                for i in 0..BARS {
                    let p = (secs * 1.4 - i as f32 * 0.09).rem_euclid(1.0);
                    let a = 70.0 + 185.0 * (1.0 - (p * 2.0 - 1.0).abs()).powi(2);
                    let bx = cx + (i as f32 - (BARS as f32 - 1.0) / 2.0) * 5.0;
                    self.cv.fill(bx - 1.25, cy - 1.25, 2.5, 2.5, 1.25, [255, 255, 255, a as u8]);
                }
            }
        }
        if self.recording {
            let a = (160.0 + 95.0 * (secs * 3.0).sin()) as u8;
            let (dx, dy) = if small { (x + w + 8.0, cy) } else { (x + w + 9.0, cy) };
            self.cv.fill(dx - 3.5, dy - 3.5, 7.0, 7.0, 3.5, [0xff, 0x57, 0x57, a]);
        }
        let up = !self.flip;
        let near = if up { edge - 30.0 - 10.0 } else { edge + 10.0 };
        if let Some(t) = self.view.toast.clone() {
            self.toast(&t, near, up);
        } else if mode == Mode::Idle && self.hover == Some(Hit::Pill) && self.press.is_none() {
            let k = lock(&self.core.settings).shortcut_text(Action::Ptt);
            let s = format!("Clique ou segure {k} para ditar");
            let tw = self.cv.measure(REGULAR, 13.0, &s) + 24.0;
            let ty = if up { near - 30.0 } else { near };
            self.cv.fill(cx - tw / 2.0, ty, tw, 30.0, 9.0, INK);
            self.cv.text(REGULAR, 13.0, cx - tw / 2.0 + 12.0, ty + 19.5, &s, WHITE);
        }
    }

    fn toast(&mut self, t: &Toast, near: f32, up: bool) {
        let w = 344.0;
        let body = self.cv.wrap(REGULAR, 13.0, &t.body, w - 32.0);
        let h = 38.0 + body.len() as f32 * 18.0 + if t.actions.is_empty() { 8.0 } else { 46.0 };
        let (x, y) = ((W - w) / 2.0, if up { (near - h).max(1.0) } else { near });
        self.cv.fill(x, y, w, h, 14.0, INK);
        self.cv.stroke(x, y, w, h, 14.0, 1.0, if t.bad { [0xff, 0x57, 0x57, 190] } else { [255, 255, 255, 40] });
        self.hits.push((x, y, w, h, Hit::Card));
        self.cv.text(BOLD, 14.0, x + 16.0, y + 25.0, &t.title, WHITE);
        for (i, l) in body.iter().enumerate() {
            self.cv.text(REGULAR, 13.0, x + 16.0, y + 45.0 + i as f32 * 18.0, l, [0xde, 0xdd, 0xd7, 255]);
        }
        let on = self.hover == Some(Hit::CloseToast);
        self.cv.icon(13.0, x + w - 18.0, y + 20.0, icons::X, if on { WHITE } else { [0x9d, 0x9c, 0x98, 255] });
        self.hits.push((x + w - 32.0, y + 6.0, 28.0, 28.0, Hit::CloseToast));
        let mut bx = x + 16.0;
        let by = y + h - 40.0;
        for (i, (s, _)) in t.actions.iter().enumerate() {
            let bw = self.cv.measure(BOLD, 13.0, s) + 24.0;
            let on = self.hover == Some(Hit::Button(i));
            let (bg, fg) = if i == 0 { (if on { [0xff, 0xff, 0xeb, 255] } else { WHITE }, INK) } else { ([255, 255, 255, if on { 60 } else { 32 }], WHITE) };
            self.cv.fill(bx, by, bw, 28.0, 8.0, bg);
            self.cv.text(BOLD, 13.0, bx + 12.0, by + 18.5, s, fg);
            self.hits.push((bx, by, bw, 28.0, Hit::Button(i)));
            bx += bw + 8.0;
        }
    }

    fn present(&self) {
        if !self.visible {
            return;
        }
        let k = self.cv.k;
        let (pw, ph) = (self.cv.map.width() as i32, self.cv.map.height() as i32);
        let edge = if self.flip { GAP + 30.0 } else { H - GAP };
        // SAFETY: o bitmap tem exatamente pw×ph×4 bytes e é liberado no fim.
        unsafe {
            let screen = GetDC(None);
            let dc = CreateCompatibleDC(Some(screen));
            let bi = BITMAPINFO {
                bmiHeader: BITMAPINFOHEADER {
                    biSize: size_of::<BITMAPINFOHEADER>() as u32,
                    biWidth: pw,
                    biHeight: -ph,
                    biPlanes: 1,
                    biBitCount: 32,
                    ..Default::default()
                },
                ..Default::default()
            };
            let mut bits = std::ptr::null_mut();
            if let Ok(bmp) = CreateDIBSection(Some(dc), &bi, DIB_RGB_COLORS, &mut bits, None, 0) {
                let dst = std::slice::from_raw_parts_mut(bits as *mut u8, (pw * ph * 4) as usize);
                for (d, s) in dst.chunks_exact_mut(4).zip(self.cv.map.data().chunks_exact(4)) {
                    d.copy_from_slice(&[s[2], s[1], s[0], s[3]]);
                }
                let old = SelectObject(dc, bmp.into());
                let pos = POINT { x: (self.at.0 - W / 2.0 * k).round() as i32, y: (self.at.1 - edge * k).round() as i32 };
                let size = SIZE { cx: pw, cy: ph };
                let src = POINT::default();
                let blend = BLENDFUNCTION { BlendOp: AC_SRC_OVER as u8, SourceConstantAlpha: 255, AlphaFormat: AC_SRC_ALPHA as u8, ..Default::default() };
                let _ = UpdateLayeredWindow(self.hwnd, Some(screen), Some(&pos), Some(&size), Some(dc), Some(&src), COLORREF(0), Some(&blend), ULW_ALPHA);
                SelectObject(dc, old);
                let _ = DeleteObject(bmp.into());
            }
            let _ = DeleteDC(dc);
            ReleaseDC(None, screen);
        }
    }
}

/// As 10 barrinhas do original: a curva, os atrasos e as larguras vêm da folha de estilos dele.
pub fn wave(cv: &mut Canvas, cx: f32, cy: f32, secs: f32, level: f32, c: Rgba) {
    for i in 0..BARS {
        let h = bar_height(i, secs, level);
        let x = cx + (i as f32 - (BARS as f32 - 1.0) / 2.0) * 4.0;
        cv.fill(x - 1.0, cy - h / 2.0, 2.0, h, 0.5, c);
    }
}

pub fn bar_height(i: usize, secs: f32, level: f32) -> f32 {
    const KEYS: [(f32, f32); 6] = [(0.0, 1.0), (0.2, 1.2), (0.4, 1.5), (0.8, 1.1), (0.9, 1.3), (1.0, 1.0)];
    let d = (i as f32 - (BARS as f32 - 1.0) / 2.0).abs();
    let shape = (1.0 - d * d / 48.0).max(0.0);
    // barra de 2 px, esticada até 5 vezes pelo volume (0 a 1)
    let scale = 2.0 * (level * 5.0).max(1.0);
    let delay = if i < BARS / 2 { i as f32 * 0.1 } else { -(i as f32) * 0.1 };
    let t = (secs - delay).rem_euclid(1.0);
    let j = KEYS.iter().rposition(|k| k.0 <= t).unwrap_or(0).min(KEYS.len() - 2);
    let (a, b) = (KEYS[j], KEYS[j + 1]);
    let wave = a.1 + (b.1 - a.1) * (t - a.0) / (b.0 - a.0);
    (scale * shape * wave).clamp(2.0, 20.0)
}

/// Figura da barrinha em cada estado (para conferir o desenho sem abrir a janela).
pub fn preview(path: &std::path::Path) -> Result<(), String> {
    use std::sync::mpsc::channel;
    let core = Core::new(channel().0, Default::default(), Default::default());
    let k = 2.0;
    let mut all = Canvas::new(W * 2.0, H * 3.0, k);
    all.fill(0.0, 0.0, W * 2.0, H * 3.0, 0.0, [0xb9, 0xc4, 0xc0, 255]);
    let t = Toast {
        title: "Ditado cancelado".into(),
        body: "O áudio ficou no histórico, se você mudar de ideia.".into(),
        actions: vec![("Desfazer".into(), Act::RecoverCancelled), ("Abrir".into(), Act::Close)],
        until: Instant::now(),
        bad: false,
    };
    let cases = [
        (Mode::Idle, None, None),
        (Mode::Idle, Some(Hit::Pill), None),
        (Mode::Ptt, None, None),
        (Mode::HandsFree, None, None),
        (Mode::Processing, None, None),
        (Mode::Idle, None, Some(t)),
    ];
    for (i, (mode, hover, toast)) in cases.into_iter().enumerate() {
        let mut b = Bar {
            core: core.clone(),
            hwnd: HWND::default(),
            cv: Canvas::new(W, H, k),
            at: (0.0, 0.0),
            flip: false,
            view: BarView { mode, command: false, toast },
            hits: vec![],
            hover,
            mouse: (0.0, 0.0),
            press: None,
            size: (40.0, 8.0),
            from: (40.0, 8.0),
            changed: Instant::now() - Duration::from_secs(1),
            t0: Instant::now() - Duration::from_millis(350),
            visible: true,
            hidden_until: None,
            recording: false,
            level: 0.7,
            drawn: Instant::now(),
        };
        core.set_level(0.7);
        b.draw();
        let (x, y) = ((i % 2) as f32 * W * k, (i / 2) as f32 * H * k);
        all.map.draw_pixmap(x as i32, y as i32, b.cv.map.as_ref(), &Default::default(), tiny_skia::Transform::identity(), None);
    }
    all.map.save_png(path).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bars_stay_inside_the_pill() {
        for i in 0..BARS {
            for t in 0..50 {
                for l in [0.0, 0.1, 0.5, 1.0] {
                    let h = bar_height(i, t as f32 * 0.07, l);
                    assert!((2.0..=20.0).contains(&h));
                }
            }
        }
        assert!(bar_height(4, 0.0, 0.8) > bar_height(0, 0.0, 0.8));
    }
}
