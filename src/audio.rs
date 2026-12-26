//! Microfone e som do computador, sempre convertidos para 16 kHz mono (o que o Whisper espera).
use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use cpal::{FromSample, Sample, SampleFormat, SizedSample};
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
use std::sync::{Arc, Mutex};

pub const RATE: u32 = 16_000;

/// Reamostrador com filtro (sinc com janela de Hann), guardando o estado entre blocos.
pub struct Resampler {
    step: f64,
    cutoff: f64,
    half: usize,
    buf: Vec<f32>,
    /// Posição da próxima amostra de saída, medida em amostras de `buf`.
    pos: f64,
}

impl Resampler {
    pub fn new(from: u32) -> Self {
        let step = from as f64 / RATE as f64;
        let cutoff = (1.0 / step).min(1.0) * 0.94;
        let half = (14.0 / cutoff).ceil() as usize;
        Resampler { step, cutoff, half, buf: vec![0.0; half], pos: half as f64 }
    }

    pub fn push(&mut self, input: &[f32], out: &mut Vec<f32>) {
        if (self.step - 1.0).abs() < 1e-9 {
            out.extend_from_slice(input);
            return;
        }
        self.buf.extend_from_slice(input);
        while self.pos + (self.half as f64) < self.buf.len() as f64 {
            let c = self.pos.floor() as usize;
            let (lo, hi) = (c + 1 - self.half.min(c + 1), (c + self.half).min(self.buf.len() - 1));
            let (mut acc, mut norm) = (0.0f64, 0.0f64);
            for i in lo..=hi {
                let x = i as f64 - self.pos;
                let r = x / self.half as f64;
                if r.abs() >= 1.0 {
                    continue;
                }
                let t = std::f64::consts::PI * x * self.cutoff;
                let sinc = if t.abs() < 1e-9 { 1.0 } else { t.sin() / t };
                let w = sinc * 0.5 * (1.0 + (std::f64::consts::PI * r).cos());
                acc += self.buf[i] as f64 * w;
                norm += w;
            }
            out.push((acc / norm) as f32);
            self.pos += self.step;
        }
        let drop = (self.pos.floor() as usize).saturating_sub(self.half);
        if drop > 4096 {
            self.buf.drain(..drop);
            self.pos -= drop as f64;
        }
    }
}

#[derive(Default)]
pub struct Shared {
    pub samples: Mutex<Vec<f32>>,
    level: AtomicU32,
    pub broken: AtomicBool,
}

impl Shared {
    /// Volume do último bloco (RMS, 0 a 1).
    pub fn level(&self) -> f32 {
        f32::from_bits(self.level.load(Ordering::Relaxed))
    }
}

/// Uma captura em andamento. Para quando é descartada.
pub struct Capture {
    /// Vazio só quando o som vem de um arquivo (testes).
    _stream: Option<cpal::Stream>,
    pub shared: Arc<Shared>,
    pub device: String,
}

impl Capture {
    pub fn take(&self) -> Vec<f32> {
        std::mem::take(&mut self.shared.samples.lock().unwrap())
    }
}

pub fn microphones() -> Vec<String> {
    let mut out = vec![];
    if let Ok(list) = cpal::default_host().input_devices() {
        for d in list {
            if let Ok(x) = d.description() {
                if !out.iter().any(|n| n == x.name()) {
                    out.push(x.name().to_string());
                }
            }
        }
    }
    out
}

fn open(dev: cpal::Device, cfg: cpal::SupportedStreamConfig) -> Result<Capture, String> {
    let name = dev.description().map(|d| d.name().to_string()).unwrap_or_default();
    let shared = Arc::new(Shared::default());
    let fmt = cfg.sample_format();
    let stream = match fmt {
        SampleFormat::F32 => build::<f32>(&dev, cfg, shared.clone()),
        SampleFormat::I16 => build::<i16>(&dev, cfg, shared.clone()),
        SampleFormat::I32 => build::<i32>(&dev, cfg, shared.clone()),
        SampleFormat::U8 => build::<u8>(&dev, cfg, shared.clone()),
        f => return Err(format!("O microfone usa um formato que não conheço ({f})")),
    }
    .map_err(|e| format!("Não consegui abrir {name}: {e}"))?;
    stream.play().map_err(|e| format!("Não consegui ligar {name}: {e}"))?;
    Ok(Capture { _stream: Some(stream), shared, device: name })
}

fn build<T>(dev: &cpal::Device, cfg: cpal::SupportedStreamConfig, sh: Arc<Shared>) -> Result<cpal::Stream, cpal::Error>
where
    T: SizedSample + Send + 'static,
    f32: FromSample<T>,
{
    let ch = cfg.channels().max(1) as usize;
    let mut rs = Resampler::new(cfg.sample_rate());
    let (mut mono, mut out) = (Vec::<f32>::new(), Vec::<f32>::new());
    let err = sh.clone();
    dev.build_input_stream(
        cfg.into(),
        move |data: &[T], _: &cpal::InputCallbackInfo| {
            mono.clear();
            out.clear();
            for f in data.chunks_exact(ch) {
                mono.push(f.iter().map(|s| f32::from_sample(*s)).sum::<f32>() / ch as f32);
            }
            if !mono.is_empty() {
                let rms = (mono.iter().map(|x| x * x).sum::<f32>() / mono.len() as f32).sqrt();
                sh.level.store(rms.to_bits(), Ordering::Relaxed);
            }
            rs.push(&mono, &mut out);
            sh.samples.lock().unwrap().extend_from_slice(&out);
        },
        move |e: cpal::Error| {
            if matches!(e.kind(), cpal::ErrorKind::DeviceNotAvailable | cpal::ErrorKind::StreamInvalidated) {
                err.broken.store(true, Ordering::Relaxed);
            }
        },
        Some(std::time::Duration::from_secs(4)),
    )
}

/// Finge ser um microfone, tocando um WAV em tempo real. Serve para testar o ditado inteiro sem ninguém falar.
fn from_file(path: &str) -> Result<Capture, String> {
    let pcm = load_wav(Path::new(path))?;
    let shared = Arc::new(Shared::default());
    let out = Arc::downgrade(&shared);
    std::thread::spawn(move || {
        let t = std::time::Instant::now();
        let mut at = 0;
        while let Some(s) = out.upgrade() {
            let want = (t.elapsed().as_secs_f64() * RATE as f64) as usize;
            let mut c = vec![0.0; want - at];
            if at < pcm.len() {
                let n = c.len().min(pcm.len() - at);
                c[..n].copy_from_slice(&pcm[at..at + n]);
            }
            at = want;
            let rms = (c.iter().map(|x| x * x).sum::<f32>() / c.len().max(1) as f32).sqrt();
            s.level.store(rms.to_bits(), Ordering::Relaxed);
            s.samples.lock().unwrap().extend(c);
            drop(s);
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
    });
    Ok(Capture { _stream: None, shared, device: "arquivo de teste".into() })
}

/// Abre o microfone escolhido; se ele não estiver conectado, usa o padrão do Windows.
pub fn microphone(wanted: &str) -> Result<Capture, String> {
    if let Ok(f) = std::env::var("DITADO_AUDIO_TESTE") {
        return from_file(&f);
    }
    let host = cpal::default_host();
    let mut dev = None;
    if !wanted.is_empty() {
        dev = host
            .input_devices()
            .ok()
            .and_then(|mut l| l.find(|d| d.description().is_ok_and(|x| x.name() == wanted)));
    }
    let dev = dev.or_else(|| host.default_input_device()).ok_or("Nenhum microfone encontrado")?;
    let cfg = dev.default_input_config().map_err(|e| format!("O microfone não respondeu: {e}"))?;
    open(dev, cfg)
}

/// O que sai nas caixas de som (a voz dos outros numa reunião).
pub fn speakers() -> Result<Capture, String> {
    if std::env::var_os("DITADO_AUDIO_TESTE").is_some() {
        return from_file(&std::env::var("DITADO_AUDIO_TESTE2").map_err(|_| "Sem som do computador no teste".to_string())?);
    }
    let dev = cpal::default_host().default_output_device().ok_or("Nenhuma saída de som encontrada")?;
    let cfg = dev.default_output_config().map_err(|e| format!("A saída de som não respondeu: {e}"))?;
    open(dev, cfg)
}

/// Teste manual: abre microfone e som do computador por 1 s e diz se chega áudio. Nada é gravado.
pub fn probe() -> Result<(), String> {
    println!("microfones: {:?}", microphones());
    for (n, c) in [("microfone", microphone("")), ("som do computador", speakers())] {
        match c {
            Ok(c) => {
                let v: Vec<usize> = (0..4)
                    .map(|_| {
                        std::thread::sleep(std::time::Duration::from_secs(1));
                        c.take().len()
                    })
                    .collect();
                println!("{n}: {} — amostras por segundo: {v:?}", c.device);
            }
            Err(e) => println!("{n}: {e}"),
        }
    }
    Ok(())
}

pub fn save_wav(path: &Path, pcm: &[f32]) -> Result<(), String> {
    if let Some(p) = path.parent() {
        std::fs::create_dir_all(p).map_err(|e| e.to_string())?;
    }
    let spec = hound::WavSpec { channels: 1, sample_rate: RATE, bits_per_sample: 16, sample_format: hound::SampleFormat::Int };
    let mut w = hound::WavWriter::create(path, spec).map_err(|e| e.to_string())?;
    for s in pcm {
        w.write_sample((s.clamp(-1.0, 1.0) * 32767.0) as i16).map_err(|e| e.to_string())?;
    }
    w.finalize().map_err(|e| e.to_string())
}

pub fn load_wav(path: &Path) -> Result<Vec<f32>, String> {
    let mut r = hound::WavReader::open(path).map_err(|_| "O áudio não está mais guardado".to_string())?;
    let spec = r.spec();
    let all: Vec<f32> = match spec.sample_format {
        hound::SampleFormat::Float => r.samples::<f32>().flatten().collect(),
        hound::SampleFormat::Int => {
            let m = (1i64 << (spec.bits_per_sample - 1)) as f32;
            r.samples::<i32>().flatten().map(|s| s as f32 / m).collect()
        }
    };
    let ch = spec.channels.max(1) as usize;
    let mono: Vec<f32> = all.chunks_exact(ch).map(|c| c.iter().sum::<f32>() / ch as f32).collect();
    if spec.sample_rate == RATE {
        return Ok(mono);
    }
    let mut out = vec![];
    let mut rs = Resampler::new(spec.sample_rate);
    rs.push(&mono, &mut out);
    rs.push(&vec![0.0; spec.sample_rate as usize / 20], &mut out);
    Ok(out)
}

/// WAV inteiro na memória (para mandar a um servidor de transcrição).
pub fn wav_bytes(pcm: &[f32]) -> Vec<u8> {
    let n = pcm.len() * 2;
    let mut b = Vec::with_capacity(44 + n);
    b.extend_from_slice(b"RIFF");
    b.extend_from_slice(&(36 + n as u32).to_le_bytes());
    b.extend_from_slice(b"WAVEfmt \x10\0\0\0\x01\0\x01\0");
    b.extend_from_slice(&RATE.to_le_bytes());
    b.extend_from_slice(&(RATE * 2).to_le_bytes());
    b.extend_from_slice(b"\x02\0\x10\0data");
    b.extend_from_slice(&(n as u32).to_le_bytes());
    for s in pcm {
        b.extend_from_slice(&((s.clamp(-1.0, 1.0) * 32767.0) as i16).to_le_bytes());
    }
    b
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tone(hz: f32, rate: u32) -> Vec<f32> {
        (0..rate).map(|i| (i as f32 * hz * std::f32::consts::TAU / rate as f32).sin() * 0.5).collect()
    }
    fn rms(v: &[f32]) -> f32 {
        (v.iter().map(|x| x * x).sum::<f32>() / v.len() as f32).sqrt()
    }

    #[test]
    fn resample_keeps_voice_and_blocks_aliasing() {
        for rate in [44_100, 48_000] {
            let mut out = vec![];
            let mut r = Resampler::new(rate);
            for c in tone(1000.0, rate).chunks(480) {
                r.push(c, &mut out);
            }
            assert!((out.len() as i32 - 16_000).abs() < 40, "{}", out.len());
            assert!((rms(&out[400..15_000]) - 0.3535).abs() < 0.01);
            let mut hi = vec![];
            Resampler::new(rate).push(&tone(12_000.0, rate), &mut hi);
            assert!(rms(&hi[400..15_000]) < 0.01, "{}", rms(&hi[400..15_000]));
        }
    }
}
