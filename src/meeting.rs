//! Reuniões: grava o microfone ("Você") e o som do computador ("Outros"), transcreve ao vivo e resume com a IA.
use crate::audio::{self, Capture};
use crate::session::{lock, Act, Core, Page};
use crate::store::{Line, Meeting};
use crate::{llm, text};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

const BLOCK: usize = 512;
const MIN_SILENCE: usize = 22; // 700 ms
const MIN_SPEECH: usize = 8; // 250 ms
const MAX_BLOCKS: usize = 28 * 16_000 / BLOCK;

#[derive(Default)]
pub struct Meter {
    pub me: AtomicU32,
    pub others: AtomicU32,
}

pub struct Live {
    pub id: String,
    pub started: Instant,
    pub stop: Arc<AtomicBool>,
    pub meter: Arc<Meter>,
    pub finishing: bool,
    pub warning: Option<String>,
}

pub fn start(core: &Arc<Core>) -> Result<String, String> {
    if lock(&core.meeting).is_some() {
        return Err("Já há uma reunião em andamento".into());
    }
    let cfg = core.cfg();
    if cfg.asr.engine == "local" && !crate::engine::model(&cfg.asr.model).ready() {
        return Err("Baixe o modelo de voz antes, em Voz e IA".into());
    }
    let m = Meeting::default();
    let id = m.id.clone();
    let live = Live {
        id: id.clone(),
        started: Instant::now(),
        stop: Arc::default(),
        meter: Arc::default(),
        finishing: false,
        warning: None,
    };
    let (stop, meter) = (live.stop.clone(), live.meter.clone());
    let mut l = lock(&core.lib);
    l.meetings.push(m);
    l.save_meetings();
    drop(l);
    *lock(&core.meeting) = Some(live);
    core.touched();
    core.prepare();
    let (c, i) = (core.clone(), id.clone());
    std::thread::Builder::new().name("reuniao".into()).spawn(move || run(c, i, stop, meter)).map_err(|e| e.to_string())?;
    Ok(id)
}

pub fn stop(core: &Arc<Core>) {
    if let Some(l) = lock(&core.meeting).as_mut() {
        l.finishing = true;
        l.stop.store(true, Ordering::Relaxed);
    }
    core.repaint();
}

struct Source {
    cap: Capture,
    me: bool,
    buf: Vec<f32>,
    /// Amostras já consumidas desde o início da reunião.
    base: u64,
}

impl Source {
    /// Traz o áudio novo; o som do computador não manda nada no silêncio, então completa com zeros.
    fn pull(&mut self, t: Duration) {
        self.buf.extend(self.cap.take());
        let want = (t.as_secs_f64() * audio::RATE as f64) as u64;
        // alguns fones entregam, na partida, segundos de som de antes da reunião
        let extra = (self.base + self.buf.len() as u64).saturating_sub(want + audio::RATE as u64 / 2);
        if extra > 0 && self.base == 0 {
            self.buf.drain(..(extra as usize).min(self.buf.len()));
        }
        let have = self.base + self.buf.len() as u64;
        if have + (audio::RATE as u64) < want {
            self.buf.resize(self.buf.len() + (want - have) as usize - audio::RATE as usize / 4, 0.0);
        }
    }
}

/// Onde termina a próxima fala completa: (início, fim, até onde descartar), em blocos.
pub fn next_segment(p: &[f32], flush: bool) -> Option<(usize, usize, usize)> {
    let a = p.iter().position(|x| *x > 0.5)?;
    let (mut last, mut n) = (a, 0);
    for (i, x) in p.iter().enumerate().skip(a) {
        if *x > 0.5 {
            last = i;
            n += 1;
        }
        let quiet = i - last >= MIN_SILENCE;
        let long = i - a + 1 >= MAX_BLOCKS;
        if quiet || long || (flush && i + 1 == p.len()) {
            return if n >= MIN_SPEECH { Some((a.saturating_sub(6), (last + 7).min(p.len()), i + 1)) } else { Some((0, 0, i + 1)) };
        }
    }
    None
}

/// Sem fone de ouvido, o microfone escuta os outros: reconhece a fala repetida.
fn echo(a: &str, b: &str) -> bool {
    let w = |s: &str| text::normalize(s).split(|c: char| !c.is_alphanumeric()).filter(|w| w.len() > 1).map(String::from).collect::<Vec<_>>();
    let (a, b) = (w(a), w(b));
    a.len() >= 3 && a.iter().filter(|x| b.contains(x)).count() as f32 / a.len() as f32 > 0.7
}

fn add(core: &Core, id: &str, line: Line) {
    let mut l = lock(&core.lib);
    let Some(m) = l.meetings.iter_mut().find(|m| m.id == id) else { return };
    let near = |x: &Line| x.ms.abs_diff(line.ms) < 12_000;
    if line.me {
        if m.lines.iter().any(|x| !x.me && near(x) && echo(&line.text, &x.text)) {
            return;
        }
    } else {
        m.lines.retain(|x| !(x.me && near(x) && echo(&x.text, &line.text)));
    }
    let at = m.lines.iter().rposition(|x| x.ms <= line.ms).map_or(0, |i| i + 1);
    m.lines.insert(at, line);
    l.save_meetings();
    drop(l);
    core.touched();
}

fn run(core: Arc<Core>, id: String, stop: Arc<AtomicBool>, meter: Arc<Meter>) {
    let cfg = core.cfg();
    let mut src = vec![];
    let mut warn = vec![];
    for (me, c) in [(true, audio::microphone(&cfg.mic)), (false, audio::speakers())] {
        match c {
            Ok(cap) => src.push(Source { cap, me, buf: vec![], base: 0 }),
            Err(e) => warn.push(e),
        }
    }
    if let Some(l) = lock(&core.meeting).as_mut() {
        l.warning = (!warn.is_empty()).then(|| warn.join(" "));
    }
    let t0 = Instant::now();
    let mut secs = 0;
    while !src.is_empty() {
        let done = stop.load(Ordering::Relaxed);
        let t = t0.elapsed();
        for s in &mut src {
            s.pull(t);
            let m = if s.me { &meter.me } else { &meter.others };
            m.store(s.cap.shared.level().to_bits(), Ordering::Relaxed);
            let p = core.engine.speech(&s.buf);
            let mut used = 0;
            while let Some((a, b, upto)) = next_segment(&p[used..], done) {
                if b > a {
                    let (x, y) = ((used + a) * BLOCK, ((used + b) * BLOCK).min(s.buf.len()));
                    let ms = (s.base + x as u64) * 1000 / audio::RATE as u64;
                    match core.engine.transcribe(&cfg.asr, &cfg.languages, &s.buf[x..y]) {
                        Ok(h) if !h.text.is_empty() => {
                            let words = lock(&core.lib).words.clone();
                            add(&core, &id, Line { ms, me: s.me, text: text::apply_dictionary(&h.text, &words).0 });
                        }
                        Ok(_) => {}
                        Err(e) => {
                            if let Some(l) = lock(&core.meeting).as_mut() {
                                l.warning = Some(e);
                            }
                        }
                    }
                }
                used += upto;
            }
            // silêncio comprido não precisa ficar na memória
            let tail = p.len() - used;
            if used == 0 && tail > 200 && p.iter().all(|x| *x <= 0.5) {
                used = p.len() - 40;
            }
            s.buf.drain(..used * BLOCK);
            s.base += (used * BLOCK) as u64;
        }
        secs = t.as_secs();
        if done {
            break;
        }
        let until = Instant::now() + Duration::from_millis(800);
        while Instant::now() < until && !stop.load(Ordering::Relaxed) {
            std::thread::sleep(Duration::from_millis(40));
            for s in &src {
                let m = if s.me { &meter.me } else { &meter.others };
                m.store(s.cap.shared.level().to_bits(), Ordering::Relaxed);
            }
        }
    }
    drop(src);
    {
        let mut l = lock(&core.lib);
        if let Some(m) = l.meetings.iter_mut().find(|m| m.id == id) {
            m.secs = secs;
        }
        l.save_meetings();
    }
    let out = resume(&core, &id);
    *lock(&core.meeting) = None;
    core.touched();
    match out {
        Ok(()) => core.toast("Resumo pronto", "Sua reunião foi transcrita e resumida.", 6.0, false, &[("Abrir", Act::Open(Page::Meetings))]),
        Err(e) => core.toast("Reunião salva", &e, 6.0, false, &[("Abrir", Act::Open(Page::Meetings))]),
    }
}

/// Título e resumo pela IA.
pub fn resume(core: &Arc<Core>, id: &str) -> Result<(), String> {
    let Some(m) = lock(&core.lib).meetings.iter().find(|m| m.id == id).cloned() else { return Err("A reunião foi apagada.".into()) };
    if m.lines.is_empty() && m.notes.trim().is_empty() {
        return Err("Não ouvi nenhuma fala.".into());
    }
    let s = core.cfg();
    if !llm::ready(&s) {
        return Err("A transcrição está pronta. Ligue uma IA para ter também o resumo.".into());
    }
    let (title, body) = llm::summarize(&llm::target(&s), &m.notes, &transcript(&m)).map_err(|e| format!("Sem resumo: {e}"))?;
    let mut l = lock(&core.lib);
    if let Some(m) = l.meetings.iter_mut().find(|m| m.id == id) {
        if m.title.trim().is_empty() {
            m.title = title;
        }
        m.summary = body;
    }
    l.save_meetings();
    drop(l);
    core.touched();
    Ok(())
}

pub fn clock(ms: u64) -> String {
    let s = ms / 1000;
    if s >= 3600 {
        format!("{}:{:02}:{:02}", s / 3600, s / 60 % 60, s % 60)
    } else {
        format!("{}:{:02}", s / 60, s % 60)
    }
}

pub fn transcript(m: &Meeting) -> String {
    m.lines.iter().map(|l| format!("[{}] {}: {}\n", clock(l.ms), if l.me { "Você" } else { "Outros" }, l.text)).collect()
}

/// Teste manual: grava uma reunião de alguns segundos e mostra o resultado.
pub fn trial(secs: u64) -> Result<(), String> {
    let core = Core::new(std::sync::mpsc::channel().0, crate::store::Settings::load(), Default::default());
    core.engine.prepare(&core.cfg().asr)?;
    let id = start(&core)?;
    std::thread::sleep(Duration::from_secs(secs));
    stop(&core);
    while lock(&core.meeting).is_some() {
        std::thread::sleep(Duration::from_millis(100));
    }
    let l = lock(&core.lib);
    let m = l.meetings.iter().find(|m| m.id == id).ok_or("a reunião sumiu")?;
    println!("{}\n{}\n{}", transcript(m), m.title, m.summary);
    println!("{:?}", lock(&core.bar).toast);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn segments() {
        let mut p = vec![0.0; 10];
        p.extend([0.9; 40]);
        assert_eq!(next_segment(&p, false), None);
        assert_eq!(next_segment(&p, true), Some((4, 50, 50)));
        p.extend([0.0; 30]);
        assert_eq!(next_segment(&p, false), Some((4, 56, 72)));
        assert_eq!(next_segment(&[0.9, 0.9, 0.0], true), Some((0, 0, 3)));
        assert_eq!(next_segment(&vec![0.9; 2000], false).unwrap().2, MAX_BLOCKS);
        assert_eq!(next_segment(&[0.0; 50], true), None);
    }

    #[test]
    fn echo_is_recognised() {
        assert!(echo("vamos fechar o orçamento hoje", "Vamos fechar o orçamento hoje."));
        assert!(!echo("eu acho que sim", "Vamos fechar o orçamento hoje."));
    }
}
