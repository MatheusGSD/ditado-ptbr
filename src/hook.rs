//! Atalhos globais. Um gancho de teclado do Windows vigia só as combinações escolhidas pela pessoa;
//! nada do que ela digita é guardado.
use crate::keys::{is_modifier, is_mouse, normalize, vk};
use crate::store::Action;
use crate::win;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::mpsc::Sender;
use std::sync::Mutex;
use windows::Win32::Foundation::{LPARAM, LRESULT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Threading::{GetCurrentThread, GetCurrentThreadId, SetThreadPriority, THREAD_PRIORITY_HIGHEST};
use windows::Win32::UI::WindowsAndMessaging::*;

#[derive(Debug, PartialEq, Clone)]
pub enum KeyMsg {
    Down(Action),
    Up(Action),
    /// Outra tecla foi apertada junto: a pessoa queria um atalho do Windows, não ditar.
    Other,
}

/// A parte que decide, separada do Windows para poder ser testada.
#[derive(Default)]
pub struct Matcher {
    combos: Vec<(Action, Vec<u16>)>,
    down: Vec<u16>,
    swallowed: Vec<u16>,
    active: Vec<(Action, Vec<u16>)>,
    /// Um atalho com Win ou Alt foi usado: ao soltar essas teclas, é preciso disfarçar.
    mask: bool,
    /// Há um ditado em andamento? (o Esc só é nosso nesse caso)
    pub busy: bool,
    /// Gravando um atalho novo: teclas vistas até agora.
    pub recording: Option<Vec<u16>>,
    pub recorded: Option<Vec<u16>>,
}

#[derive(Default, Debug, PartialEq)]
pub struct Verdict {
    pub msgs: Vec<KeyMsg>,
    pub swallow: bool,
    pub blank: bool,
}

impl Matcher {
    pub fn set(&mut self, combos: &[(Action, Vec<u16>)]) {
        self.combos = combos.iter().filter(|(_, k)| !k.is_empty()).map(|(a, k)| (*a, crate::keys::sorted(k))).collect();
        self.active.clear();
    }

    /// Remove teclas que o Windows já considera soltas (acontece ao bloquear a tela).
    fn prune(&mut self, still: &dyn Fn(u16) -> bool) -> Vec<KeyMsg> {
        let sw = &self.swallowed;
        self.down.retain(|k| sw.contains(k) || still(*k));
        let down = &self.down;
        let (ok, lost): (Vec<_>, Vec<_>) = self.active.drain(..).partition(|(_, c)| c.iter().all(|k| down.contains(k)));
        self.active = ok;
        lost.into_iter().map(|(a, _)| KeyMsg::Up(a)).collect()
    }

    pub fn key(&mut self, k: u16, pressed: bool, still: &dyn Fn(u16) -> bool) -> Verdict {
        let mut v = Verdict::default();
        if let Some(rec) = self.recording.as_mut() {
            if pressed {
                if !self.down.contains(&k) {
                    self.down.push(k);
                }
                if self.down.len() > rec.len() || !self.down.iter().all(|d| rec.contains(d)) {
                    *rec = self.down.clone();
                }
            } else {
                self.down.retain(|d| *d != k);
                if self.down.is_empty() && !rec.is_empty() {
                    self.recorded = self.recording.take();
                }
            }
            v.swallow = true;
            return v;
        }
        if !pressed {
            // sem isto, soltar o Win abriria o menu Iniciar e soltar o Alt ativaria o menu da janela
            v.blank = self.mask && matches!(k, vk::WIN | vk::ALT);
            self.down.retain(|d| *d != k);
            let (ended, rest): (Vec<_>, Vec<_>) = self.active.drain(..).partition(|(_, c)| c.contains(&k));
            self.active = rest;
            self.mask &= self.down.contains(&vk::WIN) || self.down.contains(&vk::ALT);
            v.msgs = ended.into_iter().map(|(a, _)| KeyMsg::Up(a)).collect();
            if let Some(i) = self.swallowed.iter().position(|d| *d == k) {
                self.swallowed.remove(i);
                v.swallow = true;
            }
            return v;
        }
        if self.down.contains(&k) {
            v.swallow = self.swallowed.contains(&k);
            return v;
        }
        v.msgs = self.prune(still);
        self.down.push(k);
        let now = crate::keys::sorted(&self.down);
        let hit = self.combos.iter().find(|(a, c)| *c == now && (*a != Action::Cancel || self.busy)).cloned();
        match hit {
            Some((a, c)) => {
                self.mask |= c.contains(&vk::WIN) || c.contains(&vk::ALT);
                if !is_modifier(k) {
                    self.swallowed.push(k);
                    v.swallow = true;
                }
                v.msgs.push(KeyMsg::Down(a));
                self.active.push((a, c));
            }
            // enquanto segura o atalho de fala, uma tecla estranha indica outro atalho (Ctrl+Win+seta)
            None if !self.active.is_empty() && !is_modifier(k) && !is_mouse(k) => v.msgs.push(KeyMsg::Other),
            None => {}
        }
        v
    }
}

static MATCHER: Mutex<Option<Matcher>> = Mutex::new(None);
static TX: Mutex<Option<Sender<crate::session::Cmd>>> = Mutex::new(None);
static THREAD: AtomicU32 = AtomicU32::new(0);
static WANT_MOUSE: AtomicBool = AtomicBool::new(false);
pub static ALIVE: AtomicBool = AtomicBool::new(false);
const RELOAD: u32 = WM_APP + 1;

fn with<R>(f: impl FnOnce(&mut Matcher) -> R) -> R {
    let mut g = MATCHER.lock().unwrap_or_else(|e| e.into_inner());
    f(g.get_or_insert_with(Matcher::default))
}

fn reload() {
    let t = THREAD.load(Ordering::Relaxed);
    if t != 0 {
        // SAFETY: mensagem simples para a nossa própria thread.
        unsafe {
            let _ = PostThreadMessageW(t, RELOAD, WPARAM(0), LPARAM(0));
        }
    }
}

pub fn set_combos(c: &[(Action, Vec<u16>)]) {
    with(|m| m.set(c));
    WANT_MOUSE.store(c.iter().any(|(_, k)| k.iter().any(|x| is_mouse(*x))), Ordering::Relaxed);
    reload();
}
pub fn set_busy(b: bool) {
    with(|m| m.busy = b);
}
pub fn start_recording() {
    with(|m| {
        m.down.clear();
        m.recorded = None;
        m.recording = Some(vec![]);
    });
    reload();
}
pub fn stop_recording() {
    with(|m| {
        m.recording = None;
        m.recorded = None;
        m.down.clear();
    });
    reload();
}
/// O que já foi apertado e, quando a pessoa solta tudo, o atalho pronto.
pub fn recording() -> (Vec<u16>, Option<Vec<u16>>) {
    with(|m| (m.recording.clone().unwrap_or_default(), m.recorded.take()))
}

fn handle(k: u16, pressed: bool) -> bool {
    let v = with(|m| m.key(normalize(k), pressed, &win::physically_down));
    if v.blank {
        win::blank_key();
    }
    if !v.msgs.is_empty() {
        if let Some(tx) = TX.lock().unwrap_or_else(|e| e.into_inner()).as_ref() {
            for m in v.msgs {
                let _ = tx.send(crate::session::Cmd::Key(m));
            }
        }
    }
    v.swallow
}

unsafe extern "system" fn keyboard(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    if code >= 0 {
        let e = &*(lp.0 as *const KBDLLHOOKSTRUCT);
        // ignora só o que nós mesmos digitamos; teclados virtuais e de acessibilidade continuam valendo
        if e.dwExtraInfo != win::MAGIC {
            let pressed = matches!(wp.0 as u32, WM_KEYDOWN | WM_SYSKEYDOWN);
            if handle(e.vkCode as u16, pressed) {
                return LRESULT(1);
            }
        }
    }
    CallNextHookEx(None, code, wp, lp)
}

unsafe extern "system" fn mouse(code: i32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    if code >= 0 && wp.0 as u32 != WM_MOUSEMOVE {
        let e = &*(lp.0 as *const MSLLHOOKSTRUCT);
        let x = if (e.mouseData >> 16) == 1 { vk::X1 } else { vk::X2 };
        let hit = match wp.0 as u32 {
            WM_MBUTTONDOWN => Some((vk::MIDDLE, true)),
            WM_MBUTTONUP => Some((vk::MIDDLE, false)),
            WM_XBUTTONDOWN => Some((x, true)),
            WM_XBUTTONUP => Some((x, false)),
            _ => None,
        };
        if let Some((k, p)) = hit {
            if handle(k, p) {
                return LRESULT(1);
            }
        }
    }
    CallNextHookEx(None, code, wp, lp)
}

pub fn start(tx: Sender<crate::session::Cmd>) {
    *TX.lock().unwrap() = Some(tx);
    std::thread::Builder::new()
        .name("atalhos".into())
        .spawn(|| {
            // SAFETY: os ganchos são instalados e removidos nesta mesma thread, que tem laço de mensagens.
            unsafe {
                let _ = SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST);
                let mut msg = MSG::default();
                let _ = PeekMessageW(&mut msg, None, WM_USER, WM_USER, PM_NOREMOVE);
                THREAD.store(GetCurrentThreadId(), Ordering::Relaxed);
                let inst = GetModuleHandleW(None).ok().map(|h| h.into());
                let Ok(kb) = SetWindowsHookExW(WH_KEYBOARD_LL, Some(keyboard), inst, 0) else { return };
                ALIVE.store(true, Ordering::Relaxed);
                // o gancho do mouse só existe quando algum atalho usa o mouse
                let mut ms: Option<HHOOK> = None;
                let sync = |ms: &mut Option<HHOOK>| {
                    let want = WANT_MOUSE.load(Ordering::Relaxed) || with(|m| m.recording.is_some());
                    if want && ms.is_none() {
                        *ms = SetWindowsHookExW(WH_MOUSE_LL, Some(mouse), inst, 0).ok();
                    } else if !want {
                        if let Some(h) = ms.take() {
                            let _ = UnhookWindowsHookEx(h);
                        }
                    }
                };
                sync(&mut ms);
                while GetMessageW(&mut msg, None, 0, 0).0 > 0 {
                    if msg.message == RELOAD {
                        sync(&mut ms);
                    }
                }
                let _ = UnhookWindowsHookEx(kb);
            }
        })
        .expect("thread de atalhos");
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::default_shortcuts;

    fn m() -> Matcher {
        let mut m = Matcher::default();
        m.set(&default_shortcuts());
        m
    }
    const YES: &dyn Fn(u16) -> bool = &|_| true;

    #[test]
    fn hold_to_talk() {
        let mut m = m();
        assert!(m.key(vk::CTRL, true, YES).msgs.is_empty());
        let v = m.key(vk::WIN, true, YES);
        assert_eq!(v, Verdict { msgs: vec![KeyMsg::Down(Action::Ptt)], swallow: false, blank: false });
        assert_eq!(m.key(vk::WIN, true, YES), Verdict::default());
        assert_eq!(m.key(vk::CTRL, false, YES).msgs, vec![KeyMsg::Up(Action::Ptt)]);
        assert_eq!(m.key(vk::WIN, false, YES), Verdict { msgs: vec![], swallow: false, blank: true });
        // Win sozinho continua abrindo o menu Iniciar
        m.key(vk::WIN, true, YES);
        assert!(!m.key(vk::WIN, false, YES).blank);
    }

    #[test]
    fn space_joins_and_is_swallowed() {
        let mut m = m();
        m.key(vk::CTRL, true, YES);
        m.key(vk::WIN, true, YES);
        let v = m.key(vk::SPACE, true, YES);
        assert_eq!(v.msgs, vec![KeyMsg::Down(Action::HandsFree)]);
        assert!(v.swallow && m.key(vk::SPACE, false, YES).swallow);
        m.key(vk::WIN, false, YES);
        m.key(vk::CTRL, false, YES);
        assert!(!m.key(vk::SPACE, true, YES).swallow);
    }

    #[test]
    fn esc_only_when_dictating() {
        let mut m = m();
        assert_eq!(m.key(vk::ESC, true, YES), Verdict::default());
        m.key(vk::ESC, false, YES);
        m.busy = true;
        assert!(m.key(vk::ESC, true, YES).swallow);
    }

    #[test]
    fn windows_shortcuts_survive() {
        let mut m = m();
        m.key(vk::CTRL, true, YES);
        m.key(vk::WIN, true, YES);
        let v = m.key(0x27, true, YES);
        assert_eq!((v.msgs, v.swallow), (vec![KeyMsg::Other], false));
    }

    #[test]
    fn keys_lost_on_lock_screen_do_not_stick() {
        let mut m = m();
        m.key(vk::WIN, true, YES);
        let v = m.key(vk::CTRL, true, &|k| k != vk::WIN);
        assert!(v.msgs.is_empty());
    }

    #[test]
    fn records_a_new_shortcut() {
        let mut m = m();
        m.recording = Some(vec![]);
        m.key(vk::ALT, true, YES);
        m.key(0x77, true, YES);
        m.key(vk::ALT, false, YES);
        assert!(m.recorded.is_none());
        m.key(0x77, false, YES);
        assert_eq!(m.recorded, Some(vec![vk::ALT, 0x77]));
    }
}
