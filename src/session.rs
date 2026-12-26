//! O ditado do começo ao fim: atalho → microfone → reconhecimento → revisão → colar → histórico.
use crate::audio::{self, Capture};
use crate::engine::{Download, Engine, State};
use crate::hook::{self, KeyMsg};
use crate::store::{Action, Cleanup, Entry, Library, Settings, Status};
use crate::{field, llm, text, win};
use chrono::Local;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::mpsc::{Receiver, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

// Tempos de gravação e de aviso.
pub const TAP: Duration = Duration::from_millis(500);
const COMMAND_GRACE: Duration = Duration::from_millis(1000);
const WARN_AT: Duration = Duration::from_secs(19 * 60);
const MAX_AT: Duration = Duration::from_secs(20 * 60);
const SLOW_AT: Duration = Duration::from_secs(4);
/// O aviso sonoro toca antes de os outros programas serem silenciados, e o do fim espera o som deles voltar.
const MUTE_AFTER: Duration = Duration::from_millis(300);
const SOUND_BACK: Duration = Duration::from_millis(200);
/// O volume mostrado na onda é a média deste intervalo.
const LEVEL_EVERY: Duration = Duration::from_millis(150);

#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Page {
    Home,
    Meetings,
    Insights,
    Dictionary,
    Snippets,
    Style,
    Transforms,
    Scratchpad,
    Lab,
    Voice,
    Settings,
    Help,
}

#[derive(Clone, PartialEq, Debug)]
pub enum Act {
    RecoverCancelled,
    Open(Page),
    CopyLast,
    Retry(String),
    Close,
}

#[derive(Clone, PartialEq, Debug)]
pub struct Toast {
    pub title: String,
    pub body: String,
    pub actions: Vec<(String, Act)>,
    pub until: Instant,
    pub bad: bool,
}

#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub enum Mode {
    #[default]
    Idle,
    Ptt,
    HandsFree,
    Processing,
}

#[derive(Clone, Default, PartialEq, Debug)]
pub struct BarView {
    pub mode: Mode,
    pub command: bool,
    pub toast: Option<Toast>,
}

#[derive(Debug)]
pub enum Cmd {
    Key(KeyMsg),
    /// Clique na pílula parada.
    Toggle,
    Finish,
    Cancel,
    Act(Act),
    Done(u64),
    /// As preferências mudaram.
    Reload,
    Quit,
}

pub struct Core {
    pub settings: Mutex<Settings>,
    pub lib: Mutex<Library>,
    pub lib_rev: AtomicU64,
    pub engine: Engine,
    pub dl: Download,
    pub tx: Sender<Cmd>,
    pub bar: Mutex<BarView>,
    level: AtomicU32,
    pub ctx: Mutex<Option<eframe::egui::Context>>,
    pub goto: Mutex<Option<Page>>,
    pub meeting: Mutex<Option<crate::meeting::Live>>,
    pub last: Mutex<Option<LastPaste>>,
    pub quitting: AtomicBool,
}

pub struct LastPaste {
    pub hwnd: isize,
    pub text: String,
}

pub fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

impl Core {
    pub fn new(tx: Sender<Cmd>, settings: Settings, lib: Library) -> Arc<Core> {
        Arc::new(Core {
            settings: Mutex::new(settings),
            lib: Mutex::new(lib),
            lib_rev: AtomicU64::new(1),
            engine: Engine::default(),
            dl: Download::default(),
            tx,
            bar: Mutex::default(),
            level: AtomicU32::new(0),
            ctx: Mutex::new(None),
            goto: Mutex::new(None),
            meeting: Mutex::new(None),
            last: Mutex::new(None),
            quitting: AtomicBool::new(false),
        })
    }
    pub fn cfg(&self) -> Settings {
        lock(&self.settings).clone()
    }
    pub fn send(&self, c: Cmd) {
        let _ = self.tx.send(c);
    }
    pub fn level(&self) -> f32 {
        f32::from_bits(self.level.load(Ordering::Relaxed))
    }
    pub fn set_level(&self, v: f32) {
        self.level.store(v.to_bits(), Ordering::Relaxed);
    }
    pub fn touched(&self) {
        self.lib_rev.fetch_add(1, Ordering::Relaxed);
        self.repaint();
    }
    pub fn repaint(&self) {
        if let Some(c) = lock(&self.ctx).as_ref() {
            c.request_repaint();
        }
    }
    pub fn open(&self, p: Page) {
        *lock(&self.goto) = Some(p);
        win::show_main();
        self.repaint();
    }
    fn mode(&self, mode: Mode, command: bool) {
        let mut b = lock(&self.bar);
        b.mode = mode;
        b.command = command;
        drop(b);
        crate::bar::wake();
    }
    pub fn toast(&self, title: &str, body: &str, secs: f32, bad: bool, actions: &[(&str, Act)]) {
        lock(&self.bar).toast = Some(Toast {
            title: title.into(),
            body: body.into(),
            actions: actions.iter().map(|(s, a)| (s.to_string(), a.clone())).collect(),
            until: Instant::now() + Duration::from_secs_f32(secs),
            bad,
        });
        crate::bar::wake();
    }

    /// Carrega o modelo em segundo plano.
    pub fn prepare(self: &Arc<Self>) {
        let c = self.clone();
        std::thread::spawn(move || {
            let cfg = c.cfg().asr;
            let _ = c.engine.prepare(&cfg);
            c.repaint();
        });
    }

    pub fn start_download(self: &Arc<Self>, id: &str) {
        if self.dl.running.swap(true, Ordering::SeqCst) {
            return;
        }
        let m = crate::engine::model(id);
        *lock(&self.dl.error) = None;
        self.dl.cancel.store(false, Ordering::Relaxed);
        self.dl.done.store(0, Ordering::Relaxed);
        let c = self.clone();
        std::thread::spawn(move || {
            let r = crate::engine::download(m, &c.dl);
            let ok = r.is_ok();
            *lock(&c.dl.error) = r.err();
            c.dl.running.store(false, Ordering::SeqCst);
            if ok {
                c.prepare();
            }
            c.repaint();
        });
    }

    fn remember(&self, e: &Entry, pcm: Option<&[f32]>) {
        let mut e = e.clone();
        if lock(&self.settings).keep == "never" {
            return;
        }
        if let Some(p) = pcm {
            e.audio = audio::save_wav(&Entry::audio_path(&e.id), p).is_ok();
        }
        let mut l = lock(&self.lib);
        match l.history.iter_mut().find(|x| x.id == e.id) {
            Some(x) => *x = e,
            None => l.history.push(e),
        }
        l.save_history();
        drop(l);
        self.touched();
    }

    /// Cola e anota o que foi colado, para "apaga isso" e "colar último".
    /// `raw_paste`: cola exatamente como está, sem acertar espaços e maiúsculas.
    fn deliver(&self, s: &str, raw_paste: bool) -> win::Pasted {
        let mut f = win::foreground();
        let mut out = s.to_string();
        let mut c = field::Field::default();
        // a nossa própria janela não descreve os campos para o Windows; e ninguém vê dentro de uma janela de administrador
        if f.hwnd != win::main_hwnd().0 as isize && !f.blocked {
            c = field::look(&f.exe);
            if c.refocused {
                f = win::foreground();
            }
        }
        if !raw_paste {
            // sem saber o que há em volta, fica só o espaço no fim, que separa um ditado do outro
            let names = lock(&self.lib).words.clone();
            out = text::fit(s, &c.before, &c.after, &c.selected, &names);
        }
        let r = win::paste(&out, &f);
        let why = match r {
            win::Pasted::Yes => "",
            win::Pasted::Failed => "Outro programa está segurando a área de transferência. O texto ficou no histórico.",
            _ if f.blocked => "Este programa roda como administrador e o Windows não deixa colar nele. Aperte Ctrl+V.",
            _ => "Não encontrei onde colar. O texto está copiado: clique no lugar certo e aperte Ctrl+V.",
        };
        if !why.is_empty() {
            self.toast(if r == win::Pasted::Failed { "Não consegui colar" } else { "Texto copiado" }, why, 6.0, false, &[]);
        }
        *lock(&self.last) = (r == win::Pasted::Yes).then(|| LastPaste { hwnd: f.hwnd, text: out });
        r
    }

    pub fn last_text(&self) -> Option<String> {
        let l = lock(&self.lib);
        let h = l.history.iter().rev().find(|e| e.status == Status::Done).map(|e| e.shown().to_string());
        h.or_else(|| lock(&self.last).as_ref().map(|l| l.text.trim().to_string()))
    }
}

// ---------------------------------------------------------------- do som ao texto

pub struct Cleaned {
    pub text: String,
    pub ai: String,
    /// Por que a IA não foi usada, quando deveria ter sido.
    pub why: String,
    pub fixes: u32,
    pub dict_fixes: u32,
}

/// Revisão do texto transcrito: IA quando ligada, regras simples quando não.
pub fn polish(s: &Settings, words: &[crate::store::Word], raw: &str, f: &win::Fore) -> Cleaned {
    let kind = win::kind(f);
    let style = s.styles.get(kind);
    let (mut out, mut ai, mut why) = (String::new(), String::new(), String::new());
    if s.cleanup != Cleanup::None && llm::ready(s) {
        let t = llm::target(s);
        match llm::cleanup(&t, s.cleanup, style, &llm::Context { kind, app: &f.name, words }, raw) {
            Ok(x) => {
                out = x;
                ai = t.name.into();
            }
            Err(e) => why = format!("{}: {e}", t.name),
        }
    }
    if out.is_empty() {
        out = if s.cleanup == Cleanup::None { raw.to_string() } else { text::light_cleanup(raw).0 };
        out = text::apply_style(&out, style);
    }
    if let Some(tr) = s.auto_transform.as_ref().and_then(|id| s.transforms.iter().find(|t| t.id == *id)) {
        if llm::ready(s) {
            let t = llm::target(s);
            match llm::transform(&t, tr, words, &out) {
                Ok(x) => {
                    out = x;
                    ai = format!("{} · {}", t.name, tr.name);
                }
                Err(e) => why = format!("{}: {e}", t.name),
            }
        }
    }
    let fixes = if s.cleanup == Cleanup::None && ai.is_empty() { 0 } else { text::changed_words(raw, &out) };
    let (out, dict_fixes) = text::apply_dictionary(&out, words);
    Cleaned { text: text::inline_breaks(&out), ai, why, fixes, dict_fixes }
}

/// Teste manual: passa cada linha de um arquivo pela revisão configurada.
pub fn review(file: &str) -> Result<(), String> {
    let s = Settings::load();
    let words = Library::load().words;
    for l in std::fs::read_to_string(file).map_err(|e| e.to_string())?.lines().filter(|l| !l.trim().is_empty()) {
        let t = Instant::now();
        let c = polish(&s, &words, l, &win::Fore::default());
        println!("{l}\n  -> {}\n  [{} {} em {} ms]", c.text.replace('\n', "⏎"), c.ai, c.why, t.elapsed().as_millis());
    }
    Ok(())
}

struct Take {
    pcm: Vec<f32>,
    fore: win::Fore,
    command: bool,
    mic: String,
}

fn process(core: &Arc<Core>, take: Take, dead: &AtomicBool) -> Option<Entry> {
    let t0 = Instant::now();
    let s = core.cfg();
    let mut e = Entry { app: take.fore.name.clone(), secs: take.pcm.len() as f32 / audio::RATE as f32, ..Default::default() };
    let gone = || dead.load(Ordering::Relaxed);
    // lê a seleção só agora, com as teclas do atalho já soltas
    let sel = if take.command { win::selection(&take.fore) } else { String::new() };
    let heard = match core.engine.transcribe(&s.asr, &s.languages, &take.pcm) {
        Ok(h) => h,
        Err(m) => {
            if gone() {
                return None;
            }
            e.status = Status::Failed;
            e.note = m.clone();
            core.remember(&e, Some(&take.pcm));
            let again = Act::Retry(e.id.clone());
            core.toast("Não consegui transcrever", &m, 10.0, true, &[("Tentar de novo", again), ("Voz e IA", Act::Open(Page::Voice))]);
            return Some(e);
        }
    };
    e.raw = heard.text.clone();
    e.speech_secs = heard.speech_secs;
    e.by = heard.by;
    if gone() {
        e.status = Status::Cancelled;
        core.remember(&e, Some(&take.pcm));
        return None;
    }
    if heard.text.trim().is_empty() {
        e.status = Status::Empty;
        core.toast(
            "Não ouvi nada",
            &format!("Confira se o microfone certo está ligado: {}.", take.mic),
            5.0,
            false,
            &[("Escolher microfone", Act::Open(Page::Settings))],
        );
        return Some(e);
    }

    if take.command {
        let t = llm::target(&s);
        match llm::command(&t, &heard.text, &sel) {
            Ok(x) => {
                if gone() {
                    return None;
                }
                core.deliver(&x, true);
                e.text = x;
                e.ai = format!("{} · comando", t.name);
            }
            Err(m) => {
                e.status = Status::Failed;
                e.note = m.clone();
                core.toast("O comando não funcionou", &format!("{}: {m}", t.name), 8.0, true, &[("Voz e IA", Act::Open(Page::Voice))]);
            }
        }
        e.ms = t0.elapsed().as_millis() as u32;
        core.remember(&e, Some(&take.pcm));
        return Some(e);
    }

    let mut raw = heard.text.clone();
    let mut enter = false;
    if s.press_enter {
        if let Some(r) = text::take_press_enter(&raw) {
            raw = r;
            enter = true;
        }
    }
    match text::full_command(&raw) {
        Some(text::Spoken::Undo) => {
            let mut last = lock(&core.last);
            let here = win::foreground().hwnd;
            if last.as_ref().is_some_and(|l| l.hwnd == here) {
                *last = None;
                drop(last);
                win::undo();
            } else {
                drop(last);
                core.toast("Nada para apagar", "Não encontrei um ditado recente nesta janela.", 4.0, false, &[]);
            }
            return Some(e);
        }
        Some(text::Spoken::Text(b)) => {
            core.deliver(&b, true);
            return Some(e);
        }
        None => {}
    }
    let (words, snip) = {
        let l = lock(&core.lib);
        (l.words.clone(), text::find_snippet(&raw, &l.snippets).map(|x| x.text.clone()))
    };
    if let Some(x) = snip {
        e.text = x;
        e.ai = "Atalho de texto".into();
    } else if !raw.trim().is_empty() {
        let c = polish(&s, &words, &raw, &take.fore);
        e.text = c.text;
        e.ai = c.ai;
        e.note = c.why;
        e.fixes = c.fixes;
        e.dict_fixes = c.dict_fixes;
    }
    if gone() {
        e.status = Status::Cancelled;
        core.remember(&e, Some(&take.pcm));
        return None;
    }
    e.words = text::word_count(&e.text);
    // Enter só depois de colar de verdade
    let pasted = e.text.is_empty() || core.deliver(&e.text, false) == win::Pasted::Yes;
    if enter && pasted {
        std::thread::sleep(Duration::from_millis(120));
        win::press_enter();
    }
    e.ms = t0.elapsed().as_millis() as u32;
    core.remember(&e, Some(&take.pcm));
    if !e.note.is_empty() && s.notifications {
        core.toast("Colei sem a revisão da IA", &e.note, 6.0, false, &[("Voz e IA", Act::Open(Page::Voice))]);
    }
    Some(e)
}

/// Refaz um ditado a partir do áudio guardado.
pub fn retry(core: &Arc<Core>, id: &str) -> Result<(), String> {
    let Some(mut e) = lock(&core.lib).history.iter().find(|e| e.id == id).cloned() else { return Err("Este ditado não existe mais".into()) };
    let pcm = audio::load_wav(&Entry::audio_path(id))?;
    let s = core.cfg();
    let h = core.engine.transcribe(&s.asr, &s.languages, &pcm)?;
    if h.text.is_empty() {
        return Err("Não ouvi nenhuma fala nesse áudio".into());
    }
    let words = lock(&core.lib).words.clone();
    let c = polish(&s, &words, &h.text, &win::Fore { name: e.app.clone(), ..Default::default() });
    e.raw = h.text;
    e.by = h.by;
    e.speech_secs = h.speech_secs;
    e.words = text::word_count(&c.text);
    e.text = c.text;
    e.ai = c.ai;
    e.note = c.why;
    e.fixes = c.fixes;
    e.dict_fixes = c.dict_fixes;
    e.undone = false;
    e.status = Status::Done;
    core.remember(&e, None);
    Ok(())
}

// ---------------------------------------------------------------- máquina de estados

struct Rec {
    cap: Capture,
    buf: Vec<f32>,
    started: Instant,
    locked: bool,
    command: bool,
    fore: win::Fore,
    /// Toque rápido demais: descarta se não vier um segundo toque.
    drop_at: Option<Instant>,
    warned: bool,
    peak: f32,
    quiet_note: bool,
    mute_at: Option<Instant>,
    silenced: bool,
    /// Piso de ruído (dB) e blocos à espera da próxima média.
    floor: f32,
    levels: (f32, u32),
    level_at: Instant,
}

struct Work {
    id: u64,
    since: Instant,
    dead: Arc<AtomicBool>,
    slow_note: bool,
    /// Transformação de texto: não há áudio para recuperar.
    audio: bool,
}

struct Session {
    core: Arc<Core>,
    rec: Option<Rec>,
    work: Option<Work>,
    cancelled: Option<Take>,
    next: u64,
    /// Ctrl+Win já encerrou o ditado; o Espaço que vem logo depois não deve começar outro.
    ended: Option<Instant>,
}

pub fn start(core: Arc<Core>, rx: Receiver<Cmd>) {
    std::thread::Builder::new().name("ditado".into()).spawn(move || run(core, rx)).expect("thread do ditado");
}

fn combos(s: &Settings) -> Vec<(Action, Vec<u16>)> {
    s.shortcuts
        .iter()
        .filter(|(a, _)| match a {
            Action::Command => s.command_mode,
            Action::Transform(_) => s.transforms_on,
            _ => true,
        })
        .cloned()
        .collect()
}

fn run(core: Arc<Core>, rx: Receiver<Cmd>) {
    hook::set_combos(&combos(&core.cfg()));
    let mut s = Session { core, rec: None, work: None, cancelled: None, next: 1, ended: None };
    if lock(&s.core.settings).shortcut(Action::Ptt).is_some_and(|k| crate::keys::sorted(k) == [crate::keys::vk::CTRL, crate::keys::vk::WIN]) {
        if let Some(name) = win::rival() {
            let m = format!("Ele usa as mesmas teclas, então os dois vão ouvir você. Feche o {name} ou troque o atalho aqui.");
            s.core.toast(&format!("O {name} também está aberto"), &m, 20.0, true, &[("Trocar atalho", Act::Open(Page::Settings))]);
        }
    }
    let mut swept: Option<Instant> = None;
    loop {
        let wait = match (&s.rec, &s.work) {
            (Some(_), _) => 25,
            (_, Some(_)) => 100,
            _ => 60_000,
        };
        match rx.recv_timeout(Duration::from_millis(wait)) {
            Ok(Cmd::Quit) | Err(RecvTimeoutError::Disconnected) => {
                if let Some(r) = s.rec.take() {
                    unmute(&r);
                }
                return;
            }
            Ok(c) => s.on(c),
            Err(RecvTimeoutError::Timeout) => {}
        }
        s.tick();
        if swept.is_none_or(|t| t.elapsed() > Duration::from_secs(1800)) {
            swept = Some(Instant::now());
            let keep = s.core.cfg().keep;
            lock(&s.core.lib).expire(&keep, Local::now());
            s.core.touched();
        }
        hook::set_busy(s.rec.is_some() || s.work.is_some());
    }
}

fn unmute(r: &Rec) {
    if r.silenced {
        win::unsilence();
    }
}

/// Volume de 0 a 1: 20 dB acima do ponto mais silencioso ouvido até agora já é o máximo.
fn loudness(rms: f32, floor: &mut f32) -> f32 {
    let db = 20.0 * (rms + 1e-10).log10();
    if db < *floor {
        *floor = db.max(-60.0);
    }
    ((db - *floor) / 20.0).clamp(0.0, 1.0)
}

impl Session {
    fn sound(&self, t: win::Tone) {
        self.sound_in(t, Duration::ZERO);
    }
    fn sound_in(&self, t: win::Tone, after: Duration) {
        if lock(&self.core.settings).sounds {
            win::play(t, after);
        }
    }

    fn on(&mut self, c: Cmd) {
        match c {
            Cmd::Key(KeyMsg::Down(a)) => self.down(a),
            Cmd::Key(KeyMsg::Up(a)) => self.up(a),
            Cmd::Key(KeyMsg::Other) => {
                if self.rec.as_ref().is_some_and(|r| !r.locked && r.started.elapsed() < COMMAND_GRACE) {
                    self.discard();
                }
            }
            Cmd::Toggle => self.hands_free(),
            Cmd::Finish => self.finish(),
            Cmd::Cancel => self.cancel(),
            Cmd::Reload => hook::set_combos(&combos(&self.core.cfg())),
            Cmd::Done(id) => {
                if self.work.as_ref().is_some_and(|w| w.id == id) {
                    self.work = None;
                    self.core.mode(Mode::Idle, false);
                }
            }
            Cmd::Act(a) => self.act(a),
            Cmd::Quit => {}
        }
    }

    fn act(&mut self, a: Act) {
        match a {
            Act::RecoverCancelled => {
                if let (Some(t), None, None) = (self.cancelled.take(), &self.rec, &self.work) {
                    self.process(t);
                }
            }
            Act::Open(p) => self.core.open(p),
            Act::CopyLast => self.copy_last(),
            Act::Retry(id) => {
                let c = self.core.clone();
                std::thread::spawn(move || match retry(&c, &id) {
                    Ok(()) => c.toast("Pronto", "O texto está no histórico.", 5.0, false, &[("Copiar", Act::CopyLast), ("Abrir", Act::Open(Page::Home))]),
                    Err(m) => c.toast("Não deu certo", &m, 6.0, true, &[("Voz e IA", Act::Open(Page::Voice))]),
                });
            }
            Act::Close => {}
        }
    }

    fn copy_last(&self) {
        match self.core.last_text() {
            Some(t) if win::copy_text(&t) => self.core.toast("Copiado", "O último ditado está pronto para colar.", 2.5, false, &[]),
            _ => self.core.toast("Nada para copiar", "Você ainda não ditou nada.", 3.0, false, &[]),
        }
    }

    fn down(&mut self, a: Action) {
        match a {
            Action::Ptt => {
                let Some(r) = self.rec.as_mut() else { return self.begin(false, false) };
                let young = r.started.elapsed() < TAP;
                if !r.locked {
                    // segundo toque rápido: passa para mãos livres
                    r.locked = true;
                    r.drop_at = None;
                    let cmd = r.command;
                    self.core.mode(Mode::HandsFree, cmd);
                    self.sound(win::Tone::Lock);
                } else if young {
                    self.discard();
                } else {
                    self.finish();
                }
            }
            Action::HandsFree => self.hands_free(),
            Action::Command => match self.rec.as_mut() {
                None => self.begin(false, true),
                Some(r) if !r.command && r.started.elapsed() < COMMAND_GRACE => {
                    if !self.llm_ok() {
                        return self.discard();
                    }
                    let r = self.rec.as_mut().unwrap();
                    r.command = true;
                    let m = if r.locked { Mode::HandsFree } else { Mode::Ptt };
                    self.core.mode(m, true);
                }
                Some(r) if r.locked => self.finish(),
                Some(_) => {}
            },
            Action::Cancel => self.cancel(),
            Action::PasteLast => match self.core.last_text() {
                Some(t) => {
                    let c = self.core.clone();
                    std::thread::spawn(move || c.deliver(&t, true));
                }
                None => self.core.toast("Nada para colar", "Você ainda não ditou nada.", 3.0, false, &[]),
            },
            Action::CopyLast => self.copy_last(),
            Action::Scratchpad => self.core.open(Page::Scratchpad),
            Action::Transform(i) => self.transform(i as usize),
        }
    }

    fn up(&mut self, a: Action) {
        if !matches!(a, Action::Ptt | Action::Command) {
            return;
        }
        let Some(r) = self.rec.as_mut() else { return };
        // soltar o Alt do modo comando também solta o Ctrl+Win: só o primeiro conta
        if r.locked || r.drop_at.is_some() {
            return;
        }
        if r.started.elapsed() < TAP {
            r.drop_at = Some(Instant::now() + TAP);
        } else {
            self.finish();
        }
    }

    fn hands_free(&mut self) {
        match self.rec.as_mut() {
            None if self.ended.is_some_and(|t| t.elapsed() < TAP) => {}
            None => self.begin(true, false),
            Some(r) if !r.locked => {
                r.locked = true;
                r.drop_at = None;
                let cmd = r.command;
                self.core.mode(Mode::HandsFree, cmd);
                self.sound(win::Tone::Lock);
            }
            Some(r) if r.started.elapsed() < TAP => self.discard(),
            Some(_) => self.finish(),
        }
    }

    fn llm_ok(&self) -> bool {
        if llm::ready(&self.core.cfg()) {
            return true;
        }
        self.core.toast(
            "Falta ligar uma IA",
            "O modo comando e as transformações precisam de uma IA: um servidor local ou uma API.",
            7.0,
            false,
            &[("Configurar", Act::Open(Page::Voice))],
        );
        false
    }

    fn begin(&mut self, locked: bool, command: bool) {
        if self.work.is_some() {
            self.core.toast("Só um instante", "Ainda estou terminando o ditado anterior.", 3.0, false, &[]);
            return;
        }
        let s = self.core.cfg();
        if s.asr.engine == "local" && !crate::engine::model(&s.asr.model).ready() {
            let running = self.core.dl.running.load(Ordering::Relaxed);
            let m = if running { "Ele ainda está baixando. Já já você pode ditar." } else { "Baixe uma vez e depois dite até sem internet." };
            self.core.toast("Falta o modelo de voz", m, 7.0, false, &[("Abrir", Act::Open(Page::Voice))]);
            return;
        }
        if command && !self.llm_ok() {
            return;
        }
        let fore = win::foreground();
        let cap = match audio::microphone(&s.mic) {
            Ok(c) => c,
            Err(m) => {
                self.core.toast("Microfone indisponível", &m, 8.0, true, &[("Escolher microfone", Act::Open(Page::Settings))]);
                return;
            }
        };
        self.sound(win::Tone::Start);
        field::save(&fore.exe);
        self.cancelled = None;
        lock(&self.core.bar).toast = None;
        self.core.set_level(0.0);
        self.core.mode(if locked { Mode::HandsFree } else { Mode::Ptt }, command);
        self.core.prepare();
        self.rec = Some(Rec {
            cap,
            buf: vec![],
            started: Instant::now(),
            locked,
            command,
            fore,
            drop_at: None,
            warned: false,
            peak: 0.0,
            quiet_note: false,
            // espera o aviso sonoro terminar antes de silenciar o computador
            mute_at: s.mute_audio.then(|| Instant::now() + MUTE_AFTER),
            silenced: false,
            floor: 0.0,
            levels: (0.0, 0),
            level_at: Instant::now(),
        });
    }

    fn end(&mut self) -> Option<Take> {
        let mut r = self.rec.take()?;
        self.ended = Some(Instant::now());
        r.buf.extend(r.cap.take());
        unmute(&r);
        self.core.set_level(0.0);
        self.core.mode(Mode::Idle, false);
        let mic = r.cap.device.clone();
        Some(Take { pcm: r.buf, fore: r.fore, command: r.command, mic })
    }

    fn finish(&mut self) {
        // o fim da última palavra ainda está chegando do microfone
        if self.rec.is_some() {
            std::thread::sleep(Duration::from_millis(90));
        }
        let back = self.rec.as_ref().is_some_and(|r| r.silenced);
        let Some(t) = self.end() else { return };
        self.sound_in(win::Tone::Stop, if back { SOUND_BACK } else { Duration::ZERO });
        self.process(t);
    }

    fn discard(&mut self) {
        self.end();
    }

    fn cancel(&mut self) {
        if let Some(t) = self.end() {
            self.sound(win::Tone::Cancel);
            if t.pcm.len() > audio::RATE as usize {
                let e = Entry {
                    app: t.fore.name.clone(),
                    secs: t.pcm.len() as f32 / audio::RATE as f32,
                    status: Status::Cancelled,
                    ..Default::default()
                };
                self.core.remember(&e, Some(&t.pcm));
                self.cancelled = Some(t);
                self.core.toast("Ditado cancelado", "Nada foi colado.", 6.0, false, &[("Desfazer", Act::RecoverCancelled)]);
            }
        } else if let Some(w) = self.work.take() {
            w.dead.store(true, Ordering::Relaxed);
            self.sound(win::Tone::Cancel);
            self.core.mode(Mode::Idle, false);
            let body = if w.audio { "O áudio ficou no histórico, se você mudar de ideia." } else { "O texto não foi alterado." };
            self.core.toast("Cancelado", body, 4.0, false, &[]);
        }
    }

    fn work(&mut self, audio: bool) -> (u64, Arc<AtomicBool>) {
        let id = self.next;
        self.next += 1;
        let dead = Arc::new(AtomicBool::new(false));
        self.work = Some(Work { id, since: Instant::now(), dead: dead.clone(), slow_note: false, audio });
        (id, dead)
    }

    fn process(&mut self, t: Take) {
        self.core.mode(Mode::Processing, t.command);
        let (id, dead) = self.work(true);
        let core = self.core.clone();
        std::thread::spawn(move || {
            let c = core.clone();
            let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(move || process(&c, t, &dead)));
            if r.is_err() {
                core.toast("Algo deu errado", "Esse ditado se perdeu. Tente de novo.", 6.0, true, &[]);
            }
            core.send(Cmd::Done(id));
        });
    }

    fn transform(&mut self, i: usize) {
        if self.rec.is_some() || self.work.is_some() || !self.llm_ok() {
            return;
        }
        let s = self.core.cfg();
        let Some(tr) = s.transforms.get(i).cloned() else { return };
        self.core.mode(Mode::Processing, true);
        let (id, dead) = self.work(false);
        let core = self.core.clone();
        std::thread::spawn(move || {
            let f = win::foreground();
            let sel = win::selection(&f);
            if sel.trim().is_empty() {
                core.toast(&tr.name, "Selecione um texto primeiro e aperte o atalho de novo.", 5.0, false, &[]);
            } else {
                let words = lock(&core.lib).words.clone();
                match llm::transform(&llm::target(&s), &tr, &words, &sel) {
                    Ok(x) if !dead.load(Ordering::Relaxed) => {
                        core.deliver(&x, true);
                        core.toast(&tr.name, "Texto reescrito. Ctrl+Z desfaz.", 4.0, false, &[]);
                    }
                    Ok(_) => {}
                    Err(m) => core.toast("A transformação não funcionou", &m, 7.0, true, &[("Voz e IA", Act::Open(Page::Voice))]),
                }
            }
            core.send(Cmd::Done(id));
        });
    }

    fn tick(&mut self) {
        if let Some(r) = self.rec.as_mut() {
            let new = r.cap.take();
            r.buf.extend(new);
            let l = r.cap.shared.level();
            r.peak = r.peak.max(l);
            r.levels.0 += loudness(l, &mut r.floor);
            r.levels.1 += 1;
            if r.level_at.elapsed() >= LEVEL_EVERY {
                self.core.set_level(r.levels.0 / r.levels.1 as f32);
                r.levels = (0.0, 0);
                r.level_at = Instant::now();
            }
            let t = r.started.elapsed();
            if r.mute_at.is_some_and(|m| Instant::now() >= m) {
                r.mute_at = None;
                // numa reunião, silenciar os outros programas calaria as pessoas na gravação
                r.silenced = lock(&self.core.meeting).is_none() && win::silence();
            }
            if !r.quiet_note && t > Duration::from_secs(3) && r.peak < 0.0004 && r.drop_at.is_none() {
                r.quiet_note = true;
                let d = r.cap.device.clone();
                self.core.toast(
                    "O microfone está mudo",
                    &format!("Não chega som de {d}."),
                    6.0,
                    false,
                    &[("Escolher microfone", Act::Open(Page::Settings))],
                );
            }
            let r = self.rec.as_mut().unwrap();
            if !r.warned && t >= WARN_AT {
                r.warned = true;
                self.core.toast("Falta 1 minuto", "Um ditado pode ter até 20 minutos.", 8.0, false, &[]);
            }
            if r.drop_at.is_some_and(|d| Instant::now() >= d) {
                self.discard();
                let keys = lock(&self.core.settings).shortcut_text(Action::Ptt);
                self.core.toast("Segure, não toque", &format!("Segure {keys} enquanto fala e solte no fim."), 4.0, false, &[]);
            } else if t >= MAX_AT {
                self.finish();
            } else if self.rec.as_ref().unwrap().cap.shared.broken.load(Ordering::Relaxed) {
                self.finish();
                self.core.toast("O microfone foi desconectado", "Vou usar o que já ouvi.", 5.0, false, &[]);
            }
        }
        if let Some(w) = self.work.as_mut() {
            if !w.slow_note && w.since.elapsed() >= SLOW_AT {
                w.slow_note = true;
                let loading = *lock(&self.core.engine.state) == State::Loading;
                let m = if loading { "Estou abrindo o modelo de voz." } else { "Aperte Esc se quiser cancelar." };
                self.core.toast("Demorando mais que o normal…", m, 4.0, false, &[]);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::{Style, Word};

    #[test]
    fn rules_only_when_ai_is_off() {
        let mut s = Settings::default();
        let w = [Word { word: "GitHub".into(), ..Default::default() }];
        let f = win::Fore { exe: "slack.exe".into(), ..Default::default() };
        let c = polish(&s, &w, "hum subi o o código no github. Novo parágrafo. Pode revisar.", &f);
        assert_eq!(c.text, "Subi o código no GitHub.\n\nPode revisar.");
        assert!(c.ai.is_empty() && c.why.is_empty() && c.dict_fixes == 1);
        s.styles.work = Style::Casual;
        assert!(polish(&s, &w, "Tudo certo.", &f).text.ends_with("certo"));
        s.cleanup = Cleanup::None;
        assert!(polish(&s, &w, "hum oi", &f).text.starts_with("hum"));
    }

    #[test]
    fn falls_back_when_server_is_down() {
        let mut s = Settings { llm_on: true, ..Default::default() };
        s.providers.insert("vllm".into(), crate::store::ProviderCfg { url: "http://127.0.0.1:9/v1".into(), model: "x".into(), key: String::new() });
        let c = polish(&s, &[], "ãã vamos lá", &win::Fore::default());
        assert_eq!(c.text, "Vamos lá");
        assert!(c.why.starts_with("vLLM"), "{}", c.why);
    }

    /// O silêncio fica no zero e 20 dB acima dele já enche a barra.
    #[test]
    fn loudness_follows_the_room() {
        let mut floor = 0.0;
        assert_eq!(loudness(0.001, &mut floor), 0.0); // -60 dB
        assert!((loudness(0.00316, &mut floor) - 0.5).abs() < 0.01); // -50 dB
        assert_eq!(loudness(0.05, &mut floor), 1.0);
        loudness(0.0, &mut floor);
        assert_eq!(floor, -60.0);
    }
}
