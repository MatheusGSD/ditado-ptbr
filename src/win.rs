//! A parte que conversa com o Windows: janela em foco, colar e copiar, sons, cofre de chaves e início automático.
use crate::store::AppKind;
use std::ffi::c_void;
use std::sync::atomic::{AtomicIsize, Ordering};
use std::sync::{Condvar, Mutex, OnceLock};
use std::time::{Duration, Instant};
use windows::core::{w, PCWSTR, PWSTR};
use windows::Win32::Foundation::{CloseHandle, GlobalFree, LocalFree, HANDLE, HGLOBAL, HLOCAL, HWND, LPARAM, LRESULT, WAIT_OBJECT_0, WPARAM};
use windows::Win32::Security::Cryptography::{CryptProtectData, CryptUnprotectData, CRYPTPROTECT_UI_FORBIDDEN, CRYPT_INTEGER_BLOB};
use windows::Win32::Security::{GetTokenInformation, TokenElevation, TOKEN_ELEVATION, TOKEN_QUERY};
use windows::Win32::System::DataExchange::*;
use windows::Win32::System::Memory::{GlobalAlloc, GlobalLock, GlobalSize, GlobalUnlock, GMEM_MOVEABLE};
use windows::Win32::System::Registry::*;
use windows::Win32::System::Threading::*;
use windows::Win32::UI::Input::KeyboardAndMouse::*;
use windows::Win32::UI::WindowsAndMessaging::*;

/// Marca nos eventos de teclado que nós mesmos geramos, para o atalho global ignorá-los.
pub const MAGIC: usize = 0x0D17_AD00;
/// Tecla sem função: impede o menu Iniciar (Win) e o menu da janela (Alt) de abrirem depois do atalho.
const BLANK: u16 = 0xE8;

pub fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain([0]).collect()
}

// ---------------------------------------------------------------- cofre (DPAPI)

pub fn protect(s: &str) -> String {
    if s.is_empty() {
        return String::new();
    }
    let data = CRYPT_INTEGER_BLOB { cbData: s.len() as u32, pbData: s.as_ptr() as *mut u8 };
    let mut out = CRYPT_INTEGER_BLOB::default();
    // SAFETY: os blocos vivem até o fim da chamada; a saída é copiada e liberada.
    unsafe {
        if CryptProtectData(&data, PCWSTR::null(), None, None, None, CRYPTPROTECT_UI_FORBIDDEN, &mut out).is_err() {
            return String::new();
        }
        let v = std::slice::from_raw_parts(out.pbData, out.cbData as usize);
        let hex = v.iter().map(|b| format!("{b:02x}")).collect();
        let _ = LocalFree(Some(HLOCAL(out.pbData as *mut c_void)));
        hex
    }
}

pub fn unprotect(hex: &str) -> String {
    let b: Vec<u8> = hex.as_bytes().chunks_exact(2).filter_map(|c| u8::from_str_radix(std::str::from_utf8(c).ok()?, 16).ok()).collect();
    if b.is_empty() {
        return String::new();
    }
    let data = CRYPT_INTEGER_BLOB { cbData: b.len() as u32, pbData: b.as_ptr() as *mut u8 };
    let mut out = CRYPT_INTEGER_BLOB::default();
    // SAFETY: como acima.
    unsafe {
        if CryptUnprotectData(&data, None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, &mut out).is_err() {
            return String::new();
        }
        let s = String::from_utf8_lossy(std::slice::from_raw_parts(out.pbData, out.cbData as usize)).into_owned();
        let _ = LocalFree(Some(HLOCAL(out.pbData as *mut c_void)));
        s
    }
}

// ---------------------------------------------------------------- janela em foco

#[derive(Clone, Debug, Default)]
pub struct Fore {
    pub hwnd: isize,
    pub exe: String,
    /// Nome bonito do programa ("Google Chrome").
    pub name: String,
    pub title: String,
    /// Aberto como administrador: o Windows não deixa colar nele.
    pub blocked: bool,
}

pub fn foreground() -> Fore {
    // SAFETY: só consultas; todos os buffers têm o tamanho informado.
    unsafe {
        let h = GetForegroundWindow();
        if h.is_invalid() {
            return Fore::default();
        }
        let mut b = [0u16; 512];
        let n = GetWindowTextW(h, &mut b);
        let title = String::from_utf16_lossy(&b[..n as usize]);
        let mut pid = 0;
        GetWindowThreadProcessId(h, Some(&mut pid));
        let mut f = Fore { hwnd: h.0 as isize, title, ..Default::default() };
        let Ok(p) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else {
            f.blocked = true;
            return f;
        };
        let mut path = [0u16; 1024];
        let mut len = path.len() as u32;
        if QueryFullProcessImageNameW(p, PROCESS_NAME_WIN32, PWSTR(path.as_mut_ptr()), &mut len).is_ok() {
            let path = String::from_utf16_lossy(&path[..len as usize]);
            f.exe = path.rsplit('\\').next().unwrap_or("").to_lowercase();
            f.name = friendly(&path).unwrap_or_else(|| crate::text::capitalize(f.exe.trim_end_matches(".exe")));
        }
        if pid != GetCurrentProcessId() {
            f.blocked = elevated(p) && !elevated(GetCurrentProcess());
        }
        let _ = CloseHandle(p);
        f
    }
}

unsafe fn elevated(p: HANDLE) -> bool {
    let mut t = HANDLE::default();
    if OpenProcessToken(p, TOKEN_QUERY, &mut t).is_err() {
        return true;
    }
    let mut e = TOKEN_ELEVATION::default();
    let mut n = 0;
    let ok = GetTokenInformation(t, TokenElevation, Some(&mut e as *mut _ as *mut c_void), size_of::<TOKEN_ELEVATION>() as u32, &mut n);
    let _ = CloseHandle(t);
    ok.is_ok() && e.TokenIsElevated != 0
}

/// Descrição gravada no próprio programa.
unsafe fn friendly(path: &str) -> Option<String> {
    use windows::Win32::Storage::FileSystem::*;
    let p = wide(path);
    let n = GetFileVersionInfoSizeW(PCWSTR(p.as_ptr()), None);
    if n == 0 {
        return None;
    }
    let mut d = vec![0u8; n as usize];
    GetFileVersionInfoW(PCWSTR(p.as_ptr()), None, n, d.as_mut_ptr() as *mut c_void).ok()?;
    let (mut v, mut len) = (std::ptr::null_mut::<c_void>(), 0u32);
    if !VerQueryValueW(d.as_ptr() as *const c_void, w!("\\VarFileInfo\\Translation"), &mut v, &mut len).as_bool() || len < 4 {
        return None;
    }
    let t = std::slice::from_raw_parts(v as *const u16, 2);
    let key = wide(&format!("\\StringFileInfo\\{:04x}{:04x}\\FileDescription", t[0], t[1]));
    if !VerQueryValueW(d.as_ptr() as *const c_void, PCWSTR(key.as_ptr()), &mut v, &mut len).as_bool() || len < 2 {
        return None;
    }
    let s = String::from_utf16_lossy(std::slice::from_raw_parts(v as *const u16, len as usize - 1));
    let s = s.trim_matches(['\0', ' ']).to_string();
    (!s.is_empty() && s.len() < 60).then_some(s)
}

/// Em que tipo de lugar a pessoa está escrevendo (decide o estilo).
pub fn kind(f: &Fore) -> AppKind {
    const PERSONAL: &[&str] = &["whatsapp", "telegram", "signal", "messenger", "discord", "wechat", "viber"];
    const WORK: &[&str] = &["slack", "teams", "linkedin", "google chat", "mattermost", "zoom"];
    const EMAIL: &[&str] = &["outlook", "thunderbird", "gmail", "proton mail", "yahoo mail", "superhuman", "spark", "olk", "hxoutlook"];
    const BROWSERS: &[&str] = &["chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "zen", "comet", "iexplore"];
    let exe = f.exe.trim_end_matches(".exe");
    // no navegador, quem diz onde a pessoa está é o título da aba
    let hay = if BROWSERS.contains(&exe) { f.title.to_lowercase() } else { exe.to_string() };
    let has = |l: &[&str]| l.iter().any(|x| hay.contains(x));
    if has(EMAIL) {
        AppKind::Email
    } else if has(PERSONAL) {
        AppKind::Personal
    } else if has(WORK) {
        AppKind::Work
    } else {
        AppKind::Other
    }
}

// ---------------------------------------------------------------- teclado

fn key(vk: u16, up: bool) -> INPUT {
    // teclas "estendidas" precisam da marca para não virarem as do teclado numérico
    let ext = matches!(vk, 0x21..=0x28 | 0x2D | 0x2E | 0x5B | 0x5C | 0xA3 | 0xA5);
    let mut fl = KEYBD_EVENT_FLAGS(0);
    if up {
        fl |= KEYEVENTF_KEYUP;
    }
    if ext {
        fl |= KEYEVENTF_EXTENDEDKEY;
    }
    // SAFETY: MapVirtualKeyW é uma consulta pura.
    let scan = unsafe { MapVirtualKeyW(vk as u32, MAPVK_VK_TO_VSC) } as u16;
    INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 { ki: KEYBDINPUT { wVk: VIRTUAL_KEY(vk), wScan: scan, dwFlags: fl, time: 0, dwExtraInfo: MAGIC } },
    }
}

fn send(list: &[INPUT]) -> bool {
    // SAFETY: `list` é um vetor válido de INPUT.
    unsafe { SendInput(list, size_of::<INPUT>() as i32) as usize == list.len() }
}

pub fn blank_key() {
    send(&[key(BLANK, false), key(BLANK, true)]);
}

fn is_down(vk: u16) -> bool {
    // SAFETY: consulta pura.
    unsafe { GetAsyncKeyState(vk as i32) < 0 }
}

pub fn physically_down(k: u16) -> bool {
    is_down(k) || (k == 0x5B && is_down(0x5C))
}

/// Solta por conta própria o que a pessoa ainda estiver segurando, para o Ctrl+V não virar outro atalho.
fn release_modifiers() {
    const M: [u16; 8] = [0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5, 0x5B, 0x5C];
    let held: Vec<u16> = M.into_iter().filter(|k| is_down(*k)).collect();
    if !held.is_empty() {
        blank_key();
        send(&held.iter().map(|k| key(*k, true)).collect::<Vec<_>>());
    }
}

/// Tempo entre apertar e soltar, e entre copiar e colar.
const HOLD: Duration = Duration::from_millis(50);

fn chord(k: u16) -> bool {
    release_modifiers();
    let down = send(&[key(0xA2, false), key(k, false)]);
    std::thread::sleep(HOLD);
    let up = [key(k, true), key(0xA2, true)];
    // se soltar falhar, tenta mais uma vez para a tecla não ficar presa
    (send(&up) || send(&up)) && down
}

pub fn press_enter() {
    release_modifiers();
    send(&[key(0x0D, false), key(0x0D, true)]);
}

pub fn undo() {
    chord(b'Z' as u16);
}

// ---------------------------------------------------------------- área de transferência

const CF_TEXT16: u32 = 13;

struct Clip;
impl Clip {
    fn open() -> Option<Clip> {
        Clip::open_for(None)
    }
    /// Outro programa pode estar usando: tenta de novo em 5, 10, 20… ms, até 250 ms no total.
    fn open_for(owner: Option<HWND>) -> Option<Clip> {
        let (mut wait, mut spent) = (5u64, 0u64);
        loop {
            // SAFETY: cada abertura bem-sucedida é fechada no Drop.
            if unsafe { OpenClipboard(owner) }.is_ok() {
                return Some(Clip);
            }
            if spent >= 250 {
                return None;
            }
            std::thread::sleep(Duration::from_millis(wait));
            spent += wait;
            wait = (wait * 2).min(250 - spent);
        }
    }
}
impl Drop for Clip {
    fn drop(&mut self) {
        // SAFETY: só existe se OpenClipboard deu certo.
        unsafe {
            let _ = CloseClipboard();
        }
    }
}

unsafe fn put(fmt: u32, bytes: &[u8]) -> bool {
    let Ok(h) = GlobalAlloc(GMEM_MOVEABLE, bytes.len().max(1)) else { return false };
    let p = GlobalLock(h) as *mut u8;
    if p.is_null() {
        let _ = GlobalFree(Some(h));
        return false;
    }
    std::ptr::copy_nonoverlapping(bytes.as_ptr(), p, bytes.len());
    let _ = GlobalUnlock(h);
    if SetClipboardData(fmt, Some(HANDLE(h.0))).is_err() {
        let _ = GlobalFree(Some(h));
        return false;
    }
    true
}

type Saved = Vec<(u32, Vec<u8>)>;

/// Guarda tudo que dá para guardar do que a pessoa tinha copiado (texto, formatação, imagem, arquivos).
fn save_clipboard() -> Saved {
    let mut out = vec![];
    let Some(_c) = Clip::open() else { return out };
    let mut total = 0;
    // SAFETY: a área de transferência está aberta por nós; os dados são copiados na hora.
    unsafe {
        let mut f = 0;
        loop {
            f = EnumClipboardFormats(f);
            if f == 0 {
                break;
            }
            // estes não são blocos de memória comuns
            if matches!(f, 2 | 3 | 9 | 14 | 0x80..=0x8E | 0x300..=0x3FF) {
                continue;
            }
            let Ok(h) = GetClipboardData(f) else { continue };
            let g = HGLOBAL(h.0);
            let n = GlobalSize(g);
            if n == 0 || total + n > 64 << 20 {
                continue;
            }
            let p = GlobalLock(g) as *const u8;
            if !p.is_null() {
                out.push((f, std::slice::from_raw_parts(p, n).to_vec()));
                total += n;
                let _ = GlobalUnlock(g);
            }
        }
    }
    out
}

fn restore_clipboard(s: &Saved) {
    if let Some(_c) = Clip::open() {
        // SAFETY: área aberta por nós.
        unsafe {
            let _ = EmptyClipboard();
            for (f, b) in s {
                put(*f, b);
            }
        }
    }
}

fn utf16_bytes(s: &str) -> Vec<u8> {
    wide(&s.replace("\r\n", "\n").replace('\n', "\r\n")).iter().flat_map(|u| u.to_le_bytes()).collect()
}

/// Copia de verdade, conferindo se o Windows registrou a troca: até 3 tentativas, com 25 ms entre elas.
fn set_text(s: &str) -> bool {
    let b = utf16_bytes(s);
    for n in 0..3 {
        if n > 0 {
            std::thread::sleep(Duration::from_millis(25));
        }
        // SAFETY: consultas e área aberta por nós.
        unsafe {
            let seq = GetClipboardSequenceNumber();
            let Some(_c) = Clip::open() else { continue };
            let _ = EmptyClipboard();
            if put(CF_TEXT16, &b) && GetClipboardSequenceNumber() != seq {
                return true;
            }
        }
    }
    false
}

/// O texto copiado no momento, sem espaços nem quebras de linha nas pontas.
pub fn clipboard_text() -> Option<String> {
    let t = arboard::Clipboard::new().ok()?.get_text().ok()?;
    let t = t.trim();
    (!t.is_empty()).then(|| t.to_string())
}

pub fn copy_text(s: &str) -> bool {
    set_text(s)
}

fn get_text() -> String {
    let Some(_c) = Clip::open() else { return String::new() };
    // SAFETY: área aberta por nós; leitura limitada ao tamanho do bloco.
    unsafe {
        let Ok(h) = GetClipboardData(CF_TEXT16) else { return String::new() };
        let g = HGLOBAL(h.0);
        let p = GlobalLock(g) as *const u16;
        if p.is_null() {
            return String::new();
        }
        let v = std::slice::from_raw_parts(p, GlobalSize(g) / 2);
        let s = String::from_utf16_lossy(&v[..v.iter().position(|c| *c == 0).unwrap_or(v.len())]);
        let _ = GlobalUnlock(g);
        s.replace("\r\n", "\n")
    }
}

#[derive(PartialEq, Debug)]
pub enum Pasted {
    Yes,
    /// Ficou copiado: a janela é de administrador ou não há janela em foco.
    OnlyCopied,
    /// O programa em foco não leu o texto: provavelmente não havia onde escrever. Ficou copiado.
    NotRead,
    Failed,
}

/// Depois de o programa ler o texto, quanto esperar para devolver o que estava copiado; e quanto esperar pela leitura.
fn patience(exe: &str) -> (Duration, Duration) {
    const REMOTE: &[&str] = &["vncviewer", "tvnviewer", "mstsc", "msrdc", "wfica32", "vmware-view", "rdcman", "anydesk", "teamviewer"];
    const SLOW: &[&str] = &["outlook", "olk", "winword", "whatsapp"];
    let exe = exe.trim_end_matches(".exe");
    let ms = |a, b| (Duration::from_millis(a), Duration::from_millis(b));
    if REMOTE.contains(&exe) {
        ms(5000, 3000)
    } else if SLOW.contains(&exe) {
        ms(3000, 3000)
    } else {
        ms(500, 1000)
    }
}

// O texto fica "prometido": o Windows só o pede quando alguém cola. É assim que sabemos se a colagem deu certo.
struct Offer {
    bytes: Vec<u8>,
    read: bool,
}
static OFFER: Mutex<Option<Offer>> = Mutex::new(None);
static READ: Condvar = Condvar::new();
/// Número da colagem que vai devolver, e o que a pessoa tinha copiado enquanto não é devolvido.
static KEPT: Mutex<(u64, Option<Saved>)> = Mutex::new((0, None));
const OFFER_NOW: u32 = WM_APP + 7;

fn guard<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

unsafe extern "system" fn clip_proc(h: HWND, m: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    match m {
        OFFER_NOW => {
            let Some(_c) = Clip::open_for(Some(h)) else { return LRESULT(0) };
            if EmptyClipboard().is_err() {
                return LRESULT(0);
            }
            // sem dados: o Windows avisa quando alguém pedir (o retorno nulo aqui não é erro)
            let _ = SetClipboardData(CF_TEXT16, None);
            // pede para não entrar no histórico da área de transferência nem na nuvem
            put(RegisterClipboardFormatW(w!("ExcludeClipboardContentFromMonitorProcessing")), &[0]);
            put(RegisterClipboardFormatW(w!("CanIncludeInClipboardHistory")), &0u32.to_le_bytes());
            put(RegisterClipboardFormatW(w!("CanUploadToCloudClipboard")), &0u32.to_le_bytes());
            LRESULT(IsClipboardFormatAvailable(CF_TEXT16).is_ok() as isize)
        }
        WM_RENDERFORMAT => {
            if wp.0 as u32 == CF_TEXT16 {
                if let Some(o) = guard(&OFFER).as_mut() {
                    put(CF_TEXT16, &o.bytes);
                    o.read = true;
                    READ.notify_all();
                }
            }
            LRESULT(0)
        }
        _ => DefWindowProcW(h, m, wp, lp),
    }
}

/// Janela invisível que guarda o texto prometido.
fn clip_window() -> Option<HWND> {
    static H: OnceLock<isize> = OnceLock::new();
    let h = *H.get_or_init(|| {
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            // SAFETY: a janela nasce e vive nesta thread, que atende as mensagens até o programa fechar.
            unsafe {
                let name = w!("DitadoColar");
                let c = WNDCLASSW { lpfnWndProc: Some(clip_proc), lpszClassName: name, ..Default::default() };
                RegisterClassW(&c);
                let h = CreateWindowExW(WINDOW_EX_STYLE(0), name, name, WINDOW_STYLE(0), 0, 0, 0, 0, Some(HWND_MESSAGE), None, None, None);
                let _ = tx.send(h.map_or(0, |h| h.0 as isize));
                let mut m = MSG::default();
                while GetMessageW(&mut m, None, 0, 0).0 > 0 {
                    DispatchMessageW(&m);
                }
            }
        });
        rx.recv().unwrap_or(0)
    });
    (h != 0).then_some(HWND(h as *mut c_void))
}

fn ours(h: HWND) -> bool {
    // SAFETY: consulta pura.
    unsafe { GetClipboardOwner() }.is_ok_and(|o| o == h)
}

/// Cola o texto onde o cursor está e devolve o que a pessoa tinha copiado antes.
pub fn paste(s: &str, f: &Fore) -> Pasted {
    let copy = || if copy_text(s) { Pasted::OnlyCopied } else { Pasted::Failed };
    if f.blocked || f.hwnd == 0 {
        return copy();
    }
    let Some(h) = clip_window() else { return copy() };
    let (give_back, limit) = patience(&f.exe);
    let turn = {
        let mut k = guard(&KEPT);
        k.0 += 1;
        // ditados seguidos: o que está lá agora é o nosso ditado anterior, não o que a pessoa copiou
        if !(ours(h) && k.1.is_some()) {
            k.1 = Some(save_clipboard());
        }
        k.0
    };
    *guard(&OFFER) = Some(Offer { bytes: utf16_bytes(s), read: false });
    // SAFETY: mensagem para a nossa própria janela.
    if unsafe { SendMessageW(h, OFFER_NOW, None, None) }.0 == 0 {
        guard(&KEPT).1 = None;
        return copy();
    }
    std::thread::sleep(HOLD);
    let sent = chord(b'V' as u16);
    let read = sent && {
        let g = guard(&OFFER);
        let (g, _) = READ.wait_timeout_while(g, limit, |o| o.as_ref().is_some_and(|o| !o.read)).unwrap_or_else(|e| e.into_inner());
        g.as_ref().is_some_and(|o| o.read)
    };
    if !read {
        // deixa o texto copiado de verdade, para a pessoa colar onde quiser
        guard(&KEPT).1 = None;
        if ours(h) {
            copy_text(s);
        }
        return if sent { Pasted::NotRead } else { Pasted::OnlyCopied };
    }
    let h = h.0 as isize;
    std::thread::spawn(move || {
        let h = HWND(h as *mut c_void);
        std::thread::sleep(give_back);
        let mut k = guard(&KEPT);
        if k.0 != turn {
            return;
        }
        // se alguém copiou outra coisa nesse meio-tempo, vale a cópia nova
        if let Some(before) = k.1.take().filter(|_| ours(h)) {
            restore_clipboard(&before);
        }
    });
    Pasted::Yes
}

/// O texto selecionado no programa em foco (vazio se não há seleção).
pub fn selection(f: &Fore) -> String {
    if f.blocked || f.hwnd == 0 {
        return String::new();
    }
    let before = save_clipboard();
    // SAFETY: consultas puras.
    let seq = unsafe { GetClipboardSequenceNumber() };
    chord(b'C' as u16);
    let t = Instant::now();
    while unsafe { GetClipboardSequenceNumber() } == seq {
        if t.elapsed() > Duration::from_millis(450) {
            return String::new();
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    std::thread::sleep(Duration::from_millis(30));
    let s = get_text();
    restore_clipboard(&before);
    s
}

// ---------------------------------------------------------------- sons

#[derive(Clone, Copy)]
pub enum Tone {
    Start,
    Lock,
    Stop,
    Cancel,
}

/// Sinais curtos feitos na hora (nada gravado do original).
pub fn tone_wav(t: Tone) -> Vec<u8> {
    let notes: &[(f32, f32)] = match t {
        Tone::Start => &[(523.25, 0.06), (783.99, 0.10)],
        Tone::Lock => &[(783.99, 0.06), (1046.5, 0.10)],
        Tone::Stop => &[(783.99, 0.06), (523.25, 0.11)],
        Tone::Cancel => &[(392.0, 0.07), (293.66, 0.12)],
    };
    let mut pcm = vec![];
    for (hz, secs) in notes {
        let n = (secs * 16_000.0) as usize;
        for i in 0..n {
            let x = i as f32 / 16_000.0;
            let env = (i as f32 / 80.0).min(1.0) * (1.0 - i as f32 / n as f32).powf(1.4);
            let s = (x * hz * std::f32::consts::TAU).sin() + 0.25 * (x * hz * 2.0 * std::f32::consts::TAU).sin();
            pcm.push(s * env * 0.11);
        }
    }
    crate::audio::wav_bytes(&pcm)
}

pub fn play(t: Tone, after: Duration) {
    use windows::Win32::Media::Audio::{PlaySoundW, SND_MEMORY, SND_NODEFAULT, SND_SYNC};
    std::thread::spawn(move || {
        std::thread::sleep(after);
        let b = tone_wav(t);
        // SAFETY: SND_SYNC: `b` continua viva até o som terminar.
        unsafe {
            let _ = PlaySoundW(PCWSTR(b.as_ptr() as *const u16), None, SND_MEMORY | SND_SYNC | SND_NODEFAULT);
        }
    });
}

/// Toca um áudio guardado, sem travar a janela.
pub fn play_file(p: &std::path::Path) {
    use windows::Win32::Media::Audio::{PlaySoundW, SND_ASYNC, SND_FILENAME, SND_NODEFAULT};
    let w = wide(&p.to_string_lossy());
    // SAFETY: o Windows copia o nome antes de voltar.
    unsafe {
        let _ = PlaySoundW(PCWSTR(w.as_ptr()), None, SND_FILENAME | SND_ASYNC | SND_NODEFAULT);
    }
}

/// Volumes a devolver. Ficam também em arquivo: se o programa for fechado à força, voltam na próxima abertura.
static VOLUMES: Mutex<Vec<(String, f32)>> = Mutex::new(Vec::new());

fn volumes_file() -> std::path::PathBuf {
    crate::store::data_dir().join("volumes.json")
}

/// Passa por todos os programas que estão tocando som na saída padrão, menos nós.
fn each_session(mut f: impl FnMut(&str, &windows::Win32::Media::Audio::ISimpleAudioVolume)) -> windows::core::Result<()> {
    use windows::core::Interface;
    use windows::Win32::Media::Audio::*;
    use windows::Win32::System::Com::*;
    // SAFETY: COM iniciado nesta thread antes do uso; o nome devolvido é liberado depois de copiado.
    unsafe {
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
        let e: IMMDeviceEnumerator = CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL)?;
        let m: IAudioSessionManager2 = e.GetDefaultAudioEndpoint(eRender, eConsole)?.Activate(CLSCTX_ALL, None)?;
        let l = m.GetSessionEnumerator()?;
        for i in 0..l.GetCount()? {
            let Ok(c) = l.GetSession(i).and_then(|s| s.cast::<IAudioSessionControl2>()) else { continue };
            if c.GetProcessId().is_ok_and(|p| p == GetCurrentProcessId()) {
                continue;
            }
            let (Ok(id), Ok(v)) = (c.GetSessionInstanceIdentifier(), c.cast::<ISimpleAudioVolume>()) else { continue };
            f(&id.to_string().unwrap_or_default(), &v);
            CoTaskMemFree(Some(id.0 as *const c_void));
        }
    }
    Ok(())
}

/// Abaixa a zero o volume de cada programa enquanto a pessoa fala. Os nossos avisos continuam audíveis.
pub fn silence() -> bool {
    let mut old = guard(&VOLUMES);
    if !old.is_empty() {
        return true;
    }
    // SAFETY: os objetos são válidos durante a passagem.
    let _ = each_session(|id, v| unsafe {
        if let Ok(x) = v.GetMasterVolume() {
            if x > 0.0 {
                old.push((id.into(), x));
            }
        }
    });
    // sem conseguir anotar os volumes, melhor não mexer neles
    let noted = !old.is_empty() && serde_json::to_vec(&*old).is_ok_and(|b| std::fs::write(volumes_file(), b).is_ok());
    if !noted {
        old.clear();
        return false;
    }
    // SAFETY: idem.
    let _ = each_session(|id, v| unsafe {
        if old.iter().any(|o| o.0 == id) {
            let _ = v.SetMasterVolume(0.0, std::ptr::null());
        }
    });
    true
}

/// Devolve os volumes guardados por `silence` (ou por uma execução anterior que não terminou direito).
pub fn unsilence() {
    let mut old = guard(&VOLUMES);
    if old.is_empty() {
        let Ok(b) = std::fs::read(volumes_file()) else { return };
        *old = serde_json::from_slice(&b).unwrap_or_default();
    }
    // SAFETY: idem.
    let done = each_session(|id, v| unsafe {
        // o programa pode ter sido reaberto no meio: o nome dele continua igual, só muda o número no fim
        let app = |s: &str| s.rsplit_once('|').map(|x| x.0.to_string());
        let zero = v.GetMasterVolume().is_ok_and(|x| x == 0.0);
        if let Some(o) = old.iter().find(|o| o.0 == id).or_else(|| old.iter().find(|o| zero && app(&o.0) == app(id))) {
            let _ = v.SetMasterVolume(o.1.clamp(0.0, 1.0), std::ptr::null());
        }
    });
    if done.is_ok() {
        let _ = std::fs::remove_file(volumes_file());
    }
    old.clear();
}

// ---------------------------------------------------------------- início automático, instância única, janela

const RUN: PCWSTR = w!("Software\\Microsoft\\Windows\\CurrentVersion\\Run");
const RUN_NAME: PCWSTR = w!("Ditado");

pub fn set_autostart(on: bool) -> bool {
    // SAFETY: grava só o nosso próprio valor, na chave do usuário atual.
    unsafe {
        if !on {
            let _ = RegDeleteKeyValueW(HKEY_CURRENT_USER, RUN, RUN_NAME);
            return true;
        }
        let Ok(exe) = std::env::current_exe() else { return false };
        let v = wide(&format!("\"{}\" --oculto", exe.display()));
        RegSetKeyValueW(HKEY_CURRENT_USER, RUN, RUN_NAME, REG_SZ.0, Some(v.as_ptr() as *const c_void), (v.len() * 2) as u32).is_ok()
    }
}

/// A janela principal, para mostrar e esconder de qualquer thread.
pub static MAIN: AtomicIsize = AtomicIsize::new(0);

pub fn main_hwnd() -> HWND {
    HWND(MAIN.load(Ordering::Relaxed) as *mut c_void)
}

/// Cantos arredondados do Windows 11 (a janela não usa a moldura padrão).
pub fn round_corners() {
    use windows::Win32::Graphics::Dwm::{DwmSetWindowAttribute, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND};
    let v = DWMWCP_ROUND;
    // SAFETY: o valor tem o tamanho informado; no Windows 10 a chamada só devolve erro.
    unsafe {
        let _ = DwmSetWindowAttribute(main_hwnd(), DWMWA_WINDOW_CORNER_PREFERENCE, &v as *const _ as *const c_void, 4);
    }
}

pub fn show_main() {
    let h = main_hwnd();
    // SAFETY: funções toleram uma janela inválida.
    unsafe {
        if h.is_invalid() {
            return;
        }
        let _ = ShowWindow(h, if IsIconic(h).as_bool() { SW_RESTORE } else { SW_SHOW });
        let _ = SetForegroundWindow(h);
    }
}

pub fn hide_main() {
    // SAFETY: idem.
    unsafe {
        let _ = ShowWindow(main_hwnd(), SW_HIDE);
    }
}

/// true = somos a única cópia aberta. Se já houver outra, pede para ela mostrar a janela.
pub fn single_instance(on_show: impl Fn() + Send + 'static) -> bool {
    let name = w!("Local\\DitadoMostrarJanela");
    // SAFETY: o evento fica aberto enquanto o programa viver.
    unsafe {
        if let Ok(e) = OpenEventW(SYNCHRONIZATION_ACCESS_RIGHTS(0x0002), false, name) {
            let _ = AllowSetForegroundWindow(ASFW_ANY);
            let _ = SetEvent(e);
            let _ = CloseHandle(e);
            return false;
        }
        let Ok(e) = CreateEventW(None, false, false, name) else { return true };
        // o instalador procura este nome para pedir que o programa seja fechado antes de trocar os arquivos
        let _ = windows::Win32::System::Threading::CreateMutexW(None, false, w!("DitadoAberto"));
        let raw = e.0 as isize;
        std::thread::spawn(move || loop {
            if WaitForSingleObject(HANDLE(raw as *mut c_void), INFINITE) != WAIT_OBJECT_0 {
                return;
            }
            on_show();
        });
    }
    true
}

/// Outro programa de ditado aberto, que provavelmente usa os mesmos atalhos.
pub fn rival() -> Option<&'static str> {
    use windows::Win32::System::ProcessStatus::EnumProcesses;
    // SAFETY: o vetor tem o tamanho informado; cada processo aberto é fechado.
    unsafe {
        let mut ids = vec![0u32; 4096];
        let mut n = 0;
        EnumProcesses(ids.as_mut_ptr(), (ids.len() * 4) as u32, &mut n).ok()?;
        for id in &ids[..n as usize / 4] {
            let Ok(p) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, *id) else { continue };
            let mut b = [0u16; 1024];
            let mut len = b.len() as u32;
            let ok = QueryFullProcessImageNameW(p, PROCESS_NAME_WIN32, PWSTR(b.as_mut_ptr()), &mut len).is_ok();
            let _ = CloseHandle(p);
            if ok && String::from_utf16_lossy(&b[..len as usize]).to_lowercase().ends_with("\\wispr flow.exe") {
                return Some("Wispr Flow");
            }
        }
        None
    }
}

pub fn open_path(p: &str) {
    let p = wide(p);
    // SAFETY: a string vive até o fim da chamada.
    unsafe {
        windows::Win32::UI::Shell::ShellExecuteW(None, w!("open"), PCWSTR(p.as_ptr()), PCWSTR::null(), PCWSTR::null(), SW_SHOWNORMAL);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Ctrl+V nos campos depende de a biblioteca de telas enxergar a área de transferência do Windows.
    /// Só lê, e nunca mostra o conteúdo: pode haver uma senha copiada.
    fn fields_see_the_windows_clipboard() {
        let Some(real) = clipboard_text() else { return eprintln!("nada copiado: sem o que comparar") };
        // SAFETY: sem janela, no Windows o parâmetro nem é usado.
        let seen = unsafe { egui_winit::clipboard::Clipboard::new(None) }.get().unwrap_or_default();
        assert!(seen.replace("\r\n", "\n").trim() == real.replace("\r\n", "\n"), "os campos não enxergam o que foi copiado");
        eprintln!("os campos enxergam o que foi copiado");
    }

    /// O texto prometido chega a quem pede, sabemos que foi lido, e o que estava copiado volta.
    /// Não aperta tecla nenhuma; a pessoa pode ter uma senha copiada, então nada é mostrado.
    #[test]
    fn promised_text_is_seen_being_read() {
        let before = save_clipboard();
        let had = clipboard_text();
        let h = clip_window().expect("janela");
        *guard(&OFFER) = Some(Offer { bytes: utf16_bytes("um\ndois"), read: false });
        // SAFETY: mensagem para a nossa própria janela.
        let offered = unsafe { SendMessageW(h, OFFER_NOW, None, None) }.0 == 1;
        let untouched = guard(&OFFER).as_ref().is_some_and(|o| !o.read);
        let mine = ours(h);
        let got = clipboard_text();
        let read = guard(&OFFER).as_ref().is_some_and(|o| o.read);
        let copied = set_text("conferido") && clipboard_text().as_deref() == Some("conferido");
        restore_clipboard(&before);
        assert!(offered && mine && copied);
        assert!(untouched, "alguém leu antes da hora");
        assert_eq!(got.map(|g| g.replace('\r', "")).as_deref(), Some("um\ndois"));
        assert!(read);
        assert!(clipboard_text() == had, "o que estava copiado não voltou");
        fields_see_the_windows_clipboard();
    }

    /// Cala os outros programas por um instante e confere que cada volume volta ao que era.
    #[test]
    fn volumes_come_back() {
        let all = || {
            let mut v = vec![];
            // SAFETY: consulta pura.
            let _ = each_session(|id, x| v.push((id.to_string(), unsafe { x.GetMasterVolume() }.unwrap_or(-1.0))));
            v
        };
        let before = all();
        let on = silence();
        let during = all();
        unsilence();
        let after = all();
        eprintln!("{} programas com som", before.len());
        if on {
            assert!(during.iter().all(|x| x.1 <= 0.0));
        }
        assert!(before == after, "algum volume não voltou");
        assert!(!volumes_file().exists());
    }

    /// Só diz o tipo do campo em foco; nunca o conteúdo.
    #[test]
    fn field_in_focus_answers_in_time() {
        let t = Instant::now();
        let f = crate::field::look(&foreground().exe);
        eprintln!("{:?} em {:?}", f.status, t.elapsed());
        assert!(t.elapsed() < Duration::from_millis(1300));
    }

    /// Cola de verdade num campo de uma janela nossa. Toma o foco por um instante: só roda quando pedido e com o computador parado.
    #[test]
    #[ignore]
    fn pastes_into_a_real_field() {
        use windows::Win32::UI::Input::KeyboardAndMouse::{GetLastInputInfo, SetFocus, LASTINPUTINFO};
        let touched = || {
            let mut l = LASTINPUTINFO { cbSize: size_of::<LASTINPUTINFO>() as u32, dwTime: 0 };
            // SAFETY: consulta pura.
            unsafe { GetLastInputInfo(&mut l) }.as_bool().then_some(l.dwTime)
        };
        let (begin, mut since, mut seen) = (Instant::now(), Instant::now(), touched());
        while since.elapsed() < Duration::from_secs(120) {
            assert!(begin.elapsed() < Duration::from_secs(1500), "o computador não ficou parado");
            std::thread::sleep(Duration::from_secs(1));
            let now = touched();
            if now != seen {
                (seen, since) = (now, Instant::now());
            }
        }
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || unsafe {
            // SAFETY: janelas criadas e atendidas nesta thread.
            let style = WS_POPUP | WS_VISIBLE | WS_BORDER;
            let top = CreateWindowExW(WS_EX_TOPMOST, w!("STATIC"), w!("Teste do Ditado"), style, 200, 200, 600, 200, None, None, None, None).unwrap();
            let edit = CreateWindowExW(WINDOW_EX_STYLE(0), w!("EDIT"), w!("Vou levar  de amanhã"), WS_CHILD | WS_VISIBLE, 0, 0, 600, 200, Some(top), None, None, None).unwrap();
            // o Windows só entrega o foco a quem acabou de receber uma tecla
            for _ in 0..10 {
                blank_key();
                std::thread::sleep(Duration::from_millis(60));
                let mut m = MSG::default();
                while PeekMessageW(&mut m, None, 0, 0, PM_REMOVE).as_bool() {
                    DispatchMessageW(&m);
                }
                use windows::Win32::System::Threading::{AttachThreadInput, GetCurrentThreadId};
                let front = GetWindowThreadProcessId(GetForegroundWindow(), None);
                let _ = AttachThreadInput(GetCurrentThreadId(), front, true);
                let _ = BringWindowToTop(top);
                let _ = SetForegroundWindow(top);
                let _ = AttachThreadInput(GetCurrentThreadId(), front, false);
                if GetForegroundWindow() == top {
                    break;
                }
            }
            let _ = SetFocus(Some(edit));
            SendMessageW(edit, 0x00B1, Some(WPARAM(10)), Some(LPARAM(10))); // cursor depois de "Vou levar "
            let _ = tx.send((top.0 as isize, edit.0 as isize));
            let mut m = MSG::default();
            while GetMessageW(&mut m, None, 0, 0).0 > 0 {
                let _ = TranslateMessage(&m);
                DispatchMessageW(&m);
            }
        });
        let (top, edit) = rx.recv().unwrap();
        std::thread::sleep(Duration::from_millis(400));
        let text = || {
            let mut b = [0u16; 400];
            // SAFETY: o tamanho do buffer vai junto.
            let n = unsafe { SendMessageW(HWND(edit as *mut c_void), WM_GETTEXT, Some(WPARAM(400)), Some(LPARAM(b.as_mut_ptr() as isize))) }.0;
            String::from_utf16_lossy(&b[..n as usize])
        };
        let mine = || foreground().hwnd == top;
        let had = clipboard_text();
        if !mine() {
            panic!("a janela de teste não ganhou o foco (está em {}); nada foi digitado", foreground().exe);
        }
        let f = foreground();
        let c = crate::field::look(&f.exe);
        eprintln!("{c:?}");
        let out = crate::text::fit("Para a reunião.", &c.before, &c.after, &c.selected, &[]);
        assert!(mine());
        let t = Instant::now();
        let one = paste(&out, &f);
        eprintln!("{one:?} em {:?}: {:?}", t.elapsed(), text());
        // logo em seguida, antes de a primeira devolução acontecer
        assert!(mine());
        let two = paste(" 2", &f);
        let full = text();
        std::thread::sleep(Duration::from_millis(1200));
        let back = clipboard_text() == had;
        // um campo que não aceita escrita nunca pede o texto
        // SAFETY: mensagens para a nossa janela.
        unsafe { SendMessageW(HWND(edit as *mut c_void), 0x00CF, Some(WPARAM(1)), None) };
        let before = save_clipboard();
        assert!(mine());
        let t = Instant::now();
        let three = paste("ninguém lê", &f);
        eprintln!("{three:?} em {:?}", t.elapsed());
        let copied = clipboard_text().as_deref() == Some("ninguém lê");
        restore_clipboard(&before);
        unsafe { let _ = PostMessageW(Some(HWND(top as *mut c_void)), WM_CLOSE, WPARAM(0), LPARAM(0)); }
        eprintln!("{full:?}");
        assert!(one == Pasted::Yes && two == Pasted::Yes);
        assert_eq!(full, "Vou levar para a reunião 2 de amanhã");
        assert!(back, "o que estava copiado não voltou");
        assert!(three == Pasted::NotRead && copied);
    }

    #[test]
    fn patience_per_program() {
        let f = |e| patience(e).0.as_millis();
        assert_eq!((f("notepad.exe"), f("winword.exe"), f("mstsc.exe")), (500, 3000, 5000));
        assert_eq!(patience("chrome.exe").1.as_millis(), 1000);
    }

    #[test]
    fn secrets_round_trip() {
        let c = protect("sk-teste-ção");
        assert!(!c.contains("sk-teste") && c.len() > 40);
        assert_eq!(unprotect(&c), "sk-teste-ção");
        assert_eq!(unprotect("zz"), "");
    }

    #[test]
    fn kinds() {
        let f = |exe: &str, title: &str| kind(&Fore { exe: exe.into(), title: title.into(), ..Default::default() });
        assert_eq!(f("chrome.exe", "Caixa de entrada - Gmail - Google Chrome"), AppKind::Email);
        assert_eq!(f("whatsapp.root.exe", ""), AppKind::Personal);
        assert_eq!(f("ms-teams.exe", ""), AppKind::Work);
        assert_eq!(f("notepad.exe", "carta para o gmail"), AppKind::Other);
    }
}
