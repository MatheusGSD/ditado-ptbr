//! Reconhecimento de voz: whisper.cpp dentro do app (placa de vídeo ou processador) ou um servidor
//! compatível com a API da OpenAI (por exemplo o vLLM servindo um Whisper).
use crate::store::{self, AsrCfg};
use libloading::{Library, Symbol};
use std::ffi::{c_char, c_int, c_void, CStr, CString};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};

pub struct ModelInfo {
    pub id: &'static str,
    pub name: &'static str,
    pub about: &'static str,
    pub url: &'static str,
    pub bytes: u64,
    pub sha256: &'static str,
    /// Só português?
    pub pt_only: bool,
    /// Repositório no Hugging Face; vazio nos sugeridos que vêm das listas fixas acima.
    pub repo: &'static str,
    /// Qual motor abre o arquivo: o whisper.cpp (.bin) ou o transcribe.cpp (.gguf).
    pub tc: bool,
}

const PTBR: &str = "https://huggingface.co/JoaoZaokk/distil-whisper-large-v3-ptbr-ggml/resolve/main/";
const GGML: &str = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/";

pub const MODELS: &[ModelInfo] = &[
    ModelInfo {
        id: "ptbr-q5",
        name: "Whisper PT-BR",
        about: "O mesmo modelo do ditado-ptbr, em versão leve. Recomendado para português.",
        url: "ggml-distil-whisper-large-v3-ptbr-q5_0.bin",
        bytes: 537_819_875,
        sha256: "48be4c4f134d323f5cf10171e10ca0729a93613bcb3fba8dd36cf68e5a843a81",
        pt_only: true,
        repo: "",
        tc: false,
    },
    ModelInfo {
        id: "ptbr-q8",
        name: "Whisper PT-BR (alta precisão)",
        about: "O mesmo modelo com menos compressão. Ocupa mais espaço e memória.",
        url: "ggml-distil-whisper-large-v3-ptbr-q8_0.bin",
        bytes: 818_305_955,
        sha256: "4ec2198a1b16f3dc8365dac8bde05dda4f39b8f71e9dbcafb01877cfda926c19",
        pt_only: true,
        repo: "",
        tc: false,
    },
    ModelInfo {
        id: "turbo-q5",
        name: "Whisper Turbo (99 idiomas)",
        about: "Para quem dita em mais de um idioma.",
        url: "ggml-large-v3-turbo-q5_0.bin",
        bytes: 574_041_195,
        sha256: "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
        pt_only: false,
        repo: "",
        tc: false,
    },
    ModelInfo {
        id: "cohere-nano",
        name: "Cohere Transcribe 2 Nano",
        about: "14 idiomas, inclusive português. Rápido e já tira hesitações. Da Cohere, licença Apache 2.0.",
        url: "cohere-transcribe-2.0-nano-Q8_0.gguf",
        bytes: 527_797_280,
        sha256: "2afb16bce03e75f2c25aefc3dbc0eaba8734a98a6ddb3bba50147d6b6fcbcd89",
        pt_only: false,
        repo: "handy-computer/cohere-transcribe-2.0-nano-gguf",
        tc: true,
    },
    ModelInfo {
        id: "parakeet-v3",
        name: "Parakeet v3",
        about: "25 idiomas europeus, inclusive português, e descobre o idioma sozinho. Da NVIDIA, licença CC-BY-4.0.",
        url: "parakeet-tdt-0.6b-v3-Q5_K_M.gguf",
        bytes: 548_946_272,
        sha256: "cc722e76adc1a629fc0b2535de879d99b8160d07ad4c0215e2ca7d7ea0ae4b8f",
        pt_only: false,
        repo: "handy-computer/parakeet-tdt-0.6b-v3-gguf",
        tc: true,
    },
];

static EXTRA: Mutex<Vec<&'static ModelInfo>> = Mutex::new(Vec::new());

pub fn model(id: &str) -> &'static ModelInfo {
    all().into_iter().find(|m| m.id == id).unwrap_or(&MODELS[0])
}

/// Os sugeridos e os achados na busca.
pub fn all() -> Vec<&'static ModelInfo> {
    let mut v: Vec<&'static ModelInfo> = MODELS.iter().collect();
    v.extend(EXTRA.lock().unwrap().iter().copied());
    v
}

/// Torna um modelo achado na busca conhecido pelo resto do programa (uma vez por modelo).
pub fn register(c: &store::CustomModel) -> &'static ModelInfo {
    let id = format!("hf:{}/{}", c.repo, c.file);
    let mut g = EXTRA.lock().unwrap();
    if let Some(m) = g.iter().find(|m| m.id == id) {
        return m;
    }
    let keep = |s: String| -> &'static str { Box::leak(s.into_boxed_str()) };
    let short = c.file.trim_end_matches(".bin").trim_start_matches("ggml-").to_string();
    let m: &'static ModelInfo = Box::leak(Box::new(ModelInfo {
        id: keep(id),
        name: keep(short),
        about: keep(format!("Achado no Hugging Face: {}", c.repo)),
        url: keep(c.file.clone()),
        bytes: c.bytes,
        sha256: keep(c.sha256.clone()),
        pt_only: false,
        repo: keep(c.repo.clone()),
        tc: c.file.ends_with(".gguf"),
    }));
    g.push(m);
    m
}

impl ModelInfo {
    pub fn path(&self) -> PathBuf {
        let d = store::data_dir().join("modelos");
        if self.repo.is_empty() {
            return d.join(self.url);
        }
        // nomes como "ggml-model.bin" se repetem entre repositórios
        d.join("hugging-face").join(format!("{}--{}", self.repo.replace('/', "--"), self.url))
    }
    pub fn ready(&self) -> bool {
        std::fs::metadata(self.path()).is_ok_and(|m| m.len() == self.bytes)
    }
    fn full_url(&self) -> String {
        if !self.repo.is_empty() {
            return format!("https://huggingface.co/{}/resolve/main/{}", self.repo, self.url);
        }
        format!("{}{}", if self.pt_only { PTBR } else { GGML }, self.url)
    }
}

#[derive(Default)]
pub struct Download {
    pub done: AtomicU64,
    pub running: AtomicBool,
    pub cancel: AtomicBool,
    pub error: Mutex<Option<String>>,
}

/// Baixa o modelo (continua de onde parou) e confere a impressão digital antes de usar.
pub fn download(m: &'static ModelInfo, d: &Download) -> Result<(), String> {
    use sha2::{Digest, Sha256};
    let path = m.path();
    std::fs::create_dir_all(path.parent().unwrap()).map_err(|e| e.to_string())?;
    let part = path.with_extension("parcial");
    let have = std::fs::metadata(&part).map(|x| x.len()).unwrap_or(0).min(m.bytes);
    if have < m.bytes {
        let mut req = ureq::get(m.full_url()).header("User-Agent", "ditado");
        if have > 0 {
            req = req.header("Range", format!("bytes={have}-"));
        }
        let mut res = req.call().map_err(|e| format!("Não consegui baixar: {}", net_error(&e)))?;
        let resume = res.status().as_u16() == 206;
        let mut f = std::fs::OpenOptions::new()
            .create(true)
            .write(true)
            .append(resume)
            .truncate(!resume)
            .open(&part)
            .map_err(|e| e.to_string())?;
        let mut total = if resume { have } else { 0 };
        let mut body = res.body_mut().with_config().limit(u64::MAX).reader();
        let mut buf = vec![0u8; 1 << 17];
        loop {
            if d.cancel.load(Ordering::Relaxed) {
                return Err("Download pausado".into());
            }
            let n = body.read(&mut buf).map_err(|_| "A conexão caiu. Tente de novo: ele continua de onde parou.".to_string())?;
            if n == 0 {
                break;
            }
            f.write_all(&buf[..n]).map_err(|e| format!("Não consegui gravar o arquivo: {e}"))?;
            total += n as u64;
            d.done.store(total, Ordering::Relaxed);
        }
    }
    let mut f = std::fs::File::open(&part).map_err(|e| e.to_string())?;
    let mut h = Sha256::new();
    std::io::copy(&mut f, &mut h).map_err(|e| e.to_string())?;
    drop(f);
    let got: String = h.finalize().iter().map(|b| format!("{b:02x}")).collect();
    if got != m.sha256 {
        let _ = std::fs::remove_file(&part);
        return Err("O arquivo chegou estragado. Tente baixar de novo.".into());
    }
    // o whisper.cpp só abre arquivos que começam com esta marca
    let mut magic = [0u8; 4];
    let ok = std::fs::File::open(&part).and_then(|mut f| f.read_exact(&mut magic)).is_ok() && &magic == if m.tc { b"GGUF" } else { b"lmgg" };
    if !ok {
        let _ = std::fs::remove_file(&part);
        return Err("Este arquivo não é um modelo de voz que o Ditado abra. Escolha outro.".into());
    }
    std::fs::rename(&part, &path).map_err(|e| e.to_string())
}

// ---------------------------------------------------------------- busca no Hugging Face

/// Um repositório com arquivos no formato do whisper.cpp.
#[derive(Clone, Debug)]
pub struct Found {
    pub repo: String,
    /// Downloads nos últimos 30 dias e desde sempre (o site não conta alguns repositórios: aí fica 0).
    pub downloads: u64,
    pub downloads_ever: u64,
    pub likes: u64,
    /// Datas no formato AAAA-MM-DD (ordenam como texto).
    pub created: String,
    pub updated: String,
    pub license: String,
    /// Códigos de idioma das etiquetas (pt, en, ko…).
    pub languages: Vec<String>,
    /// Modelo de origem, quando informado (openai/whisper-large-v3…).
    pub base: String,
    /// Arquivos com tamanho; vazio se não deu para ler a lista.
    pub files: Vec<FoundFile>,
}

impl Found {
    pub fn smallest(&self) -> u64 {
        self.files.iter().map(|f| f.bytes).min().unwrap_or(0)
    }
    pub fn largest(&self) -> u64 {
        self.files.iter().map(|f| f.bytes).max().unwrap_or(0)
    }
    /// Todos os arquivos são da versão que só entende inglês?
    pub fn english_only(&self) -> bool {
        !self.files.is_empty() && self.files.iter().all(|f| f.file.contains(".en."))
    }
}

#[derive(Clone, Debug)]
pub struct FoundFile {
    pub file: String,
    pub bytes: u64,
    pub sha256: String,
}

/// Arquivos que o whisper.cpp abre: ggml*.bin, menos os detectores de voz.
fn usable(name: &str) -> bool {
    let n = name.to_lowercase();
    n.ends_with(".bin") && n.contains("ggml") && !n.contains("silero") && !n.contains("vad") && !n.contains('/')
}

fn hub(path: &str) -> Result<serde_json::Value, String> {
    crate::llm::agent(20.0)
        .get(format!("https://huggingface.co/api/{path}"))
        .call()
        .map_err(|e| format!("A busca não respondeu: {}", net_error(&e)))?
        .body_mut()
        .read_json()
        .map_err(|e| e.to_string())
}

fn encode(q: &str) -> String {
    q.bytes().map(|b| if b.is_ascii_alphanumeric() || b"-_.".contains(&b) { (b as char).to_string() } else { format!("%{b:02X}") }).collect()
}

const EXPAND: &str = "expand[]=siblings&expand[]=tags&expand[]=downloads&expand[]=downloadsAllTime&expand[]=likes&expand[]=createdAt&expand[]=lastModified";

/// Procura modelos do Whisper no Hugging Face. Só o termo digitado é enviado.
pub fn search(q: &str, pt: bool) -> Result<Vec<Found>, String> {
    let q = q.trim();
    let list = |path: String| -> Result<Vec<serde_json::Value>, String> { Ok(hub(&path)?.as_array().cloned().unwrap_or_default()) };
    // a busca do site só olha o nome do repositório; a etiqueta "whisper" falta em muitos (inclusive no oficial)
    let low = q.to_lowercase();
    let mut raw = vec![];
    let mut terms = vec!["whisper", "ggml", "whisper.cpp"];
    if pt {
        // os modelos em português nem sempre têm "whisper" ou "ggml" entre os mais baixados
        terms.extend(["ptbr", "pt-br", "portuguese", "brazil", "brasil"]);
    }
    for term in terms {
        let mut l = list(format!("models?search={term}&limit=1000&sort=downloads&{EXPAND}"))?;
        l.retain(|m| m["id"].as_str().is_some_and(|id| id.to_lowercase().contains(&low)));
        raw.extend(l);
    }
    if !q.is_empty() {
        raw.extend(list(format!("models?search={}&limit=1000&sort=downloads&{EXPAND}", encode(q)))?);
    }
    let whisper = |m: &serde_json::Value| {
        m["id"].as_str().is_some_and(|id| id.to_lowercase().contains("whisper"))
            || m["tags"].as_array().is_some_and(|t| t.iter().any(|x| x.as_str() == Some("whisper")))
    };
    raw.retain(whisper);
    if pt {
        raw.retain(portuguese);
    }
    let mut out: Vec<Found> = vec![];
    for m in raw {
        let Some(repo) = m["id"].as_str() else { continue };
        let has = m["siblings"].as_array().is_some_and(|s| s.iter().any(|f| f["rfilename"].as_str().is_some_and(usable)));
        if !has || out.iter().any(|f| f.repo == repo) {
            continue;
        }
        let tags: Vec<&str> = m["tags"].as_array().map(|t| t.iter().filter_map(|x| x.as_str()).collect()).unwrap_or_default();
        let tag = |p: &str| tags.iter().find_map(|t| t.strip_prefix(p)).unwrap_or("").to_string();
        let day = |k: &str| m[k].as_str().unwrap_or("").chars().take(10).collect::<String>();
        out.push(Found {
            repo: repo.into(),
            downloads: m["downloads"].as_u64().unwrap_or(0),
            downloads_ever: m["downloadsAllTime"].as_u64().unwrap_or(0),
            likes: m["likes"].as_u64().unwrap_or(0),
            created: day("createdAt"),
            updated: day("lastModified"),
            license: tag("license:"),
            // etiquetas de idioma são códigos curtos soltos (pt, en) ou "language:xx"
            languages: tags
                .iter()
                .map(|t| t.strip_prefix("language:").unwrap_or(t))
                .filter(|t| (t.len() == 2 || t.len() == 3) && t.chars().all(|c| c.is_ascii_lowercase()) && !["mit", "us"].contains(t))
                .map(String::from)
                .collect(),
            base: tags.iter().filter_map(|t| t.strip_prefix("base_model:")).find(|t| !t.contains(':')).unwrap_or("").to_string(),
            files: vec![],
        });
    }
    out.sort_by(|a, b| (b.downloads, b.likes).cmp(&(a.downloads, a.likes)));
    out.truncate(80);
    // o tamanho de cada arquivo vem de outra consulta: 8 de cada vez
    let next = std::sync::atomic::AtomicUsize::new(0);
    let sizes: Vec<Mutex<Vec<FoundFile>>> = out.iter().map(|_| Mutex::new(vec![])).collect();
    std::thread::scope(|sc| {
        for _ in 0..8 {
            sc.spawn(|| loop {
                let i = next.fetch_add(1, Ordering::Relaxed);
                let Some(f) = out.get(i) else { break };
                *sizes[i].lock().unwrap() = files(&f.repo).unwrap_or_default();
            });
        }
    });
    for (f, s) in out.iter_mut().zip(sizes) {
        f.files = s.into_inner().unwrap();
    }
    Ok(out)
}

/// O repositório diz que é em português: etiqueta "pt" ou o nome (ptbr, pt-br, portuguese, brasil…).
fn portuguese(m: &serde_json::Value) -> bool {
    let tag = m["tags"].as_array().is_some_and(|t| t.iter().any(|x| matches!(x.as_str(), Some("pt" | "language:pt" | "pt-BR" | "pt-br"))));
    let names = std::iter::once(m["id"].as_str().unwrap_or("").to_string())
        // só os arquivos do whisper.cpp, sem a extensão (".pt" é o formato do PyTorch, não português)
        .chain(m["siblings"].as_array().into_iter().flatten().filter_map(|f| f["rfilename"].as_str().filter(|n| usable(n)).map(|n| n.trim_end_matches(".bin").to_string())));
    tag || names.into_iter().any(|n| {
        let n = n.to_lowercase();
        n.contains("portugu") || n.contains("brazil") || n.contains("brasil") || n.split(|c: char| !c.is_ascii_alphanumeric()).any(|w| matches!(w, "pt" | "ptbr"))
    })
}

/// Os arquivos de um repositório, com tamanho e impressão digital.
pub fn files(repo: &str) -> Result<Vec<FoundFile>, String> {
    let v = hub(&format!("models/{repo}/tree/main"))?;
    let mut out: Vec<FoundFile> = v
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|f| {
            let file = f["path"].as_str().filter(|p| usable(p))?;
            let sha = f["lfs"]["oid"].as_str()?;
            Some(FoundFile { file: file.into(), bytes: f["lfs"]["size"].as_u64().or(f["size"].as_u64())?, sha256: sha.into() })
        })
        .collect();
    out.sort_by_key(|f| f.bytes);
    Ok(out)
}

pub fn net_error(e: &ureq::Error) -> String {
    match e {
        ureq::Error::StatusCode(401) | ureq::Error::StatusCode(403) => "a chave não foi aceita".into(),
        ureq::Error::StatusCode(404) => "endereço ou modelo não encontrado".into(),
        ureq::Error::StatusCode(429) => "limite de uso atingido".into(),
        ureq::Error::StatusCode(c) => format!("o servidor respondeu com erro {c}"),
        ureq::Error::Timeout(_) => "demorou demais para responder".into(),
        ureq::Error::ConnectionFailed | ureq::Error::HostNotFound | ureq::Error::Io(_) => "sem resposta nesse endereço".into(),
        e => e.to_string(),
    }
}

// ---------------------------------------------------------------- motor local

type Load = unsafe extern "C" fn(*const c_char, c_int) -> *mut c_void;
type Run = unsafe extern "C" fn(
    *mut c_void,
    *const f32,
    c_int,
    *const c_char,
    *const c_char,
    c_int,
    c_int,
    c_int,
    c_int,
) -> c_int;

struct Dll {
    lib: Library,
}

impl Dll {
    fn open(gpu: bool) -> Option<Dll> {
        let dir = std::env::current_exe().ok()?.parent()?.to_path_buf();
        let p = dir.join(if gpu { "voz_gpu.dll" } else { "voz_cpu.dll" });
        // SAFETY: a biblioteca é nossa (native/voz.cpp) e não executa nada perigoso ao carregar.
        let lib = unsafe { Library::new(p) }.ok()?;
        let d = Dll { lib };
        // SAFETY: assinatura definida em native/voz.cpp.
        let abi = unsafe { d.get::<unsafe extern "C" fn() -> c_int>(b"voz_abi\0")?() };
        (abi == 1).then_some(d)
    }
    unsafe fn get<T>(&self, name: &[u8]) -> Option<Symbol<'_, T>> {
        self.lib.get(name).ok()
    }
}

pub struct Local {
    dll: Dll,
    ptr: *mut c_void,
    vad: *mut c_void,
    pub model: String,
    pub wanted_gpu: bool,
    pub device: String,
    /// Modelos do segundo motor (Parakeet, Cohere…); o detector de voz continua vindo do primeiro.
    tc: Option<crate::tc::Tc>,
}
// SAFETY: o ponteiro só é usado atrás do Mutex do Engine, e o lado C também trava.
unsafe impl Send for Local {}

impl Local {
    fn load(m: &ModelInfo, gpu: bool) -> Result<Local, String> {
        if !m.ready() {
            return Err("O modelo de voz ainda não foi baixado".into());
        }
        // os dois motores usam estas instruções; sem elas o programa fecharia sozinho
        if !std::is_x86_feature_detected!("avx2") {
            return Err("O processador deste computador é antigo demais para transcrever aqui. Use um servidor de voz externo.".into());
        }
        if m.tc {
            let tc = crate::tc::Tc::open(&m.path(), gpu)?;
            let dll = Dll::open(false).ok_or("O motor de voz não foi encontrado ao lado do programa")?;
            // SAFETY: só carrega o detector de voz da biblioteca nossa.
            let vad = unsafe { Self::load_vad(&dll) };
            let device = tc.device.clone();
            let mut l = Local { dll, ptr: std::ptr::null_mut(), vad, model: m.id.into(), wanted_gpu: gpu, device, tc: Some(tc) };
            let _ = l.run(&vec![0.0; 16_000], "pt", false);
            return Ok(l);
        }
        let (dll, on_gpu) = match gpu.then(|| Dll::open(true)).flatten() {
            Some(d) => (d, true),
            None => (Dll::open(false).ok_or("O motor de voz não foi encontrado ao lado do programa")?, false),
        };
        let path = CString::new(m.path().to_string_lossy().as_bytes()).map_err(|e| e.to_string())?;
        // SAFETY: assinaturas de native/voz.cpp; `path` vive até o fim da chamada.
        unsafe {
            let mut device = "Processador".to_string();
            let mut use_gpu = false;
            if on_gpu {
                let mut b = [0 as c_char; 160];
                if let Some(f) = dll.get::<unsafe extern "C" fn(*mut c_char, c_int) -> c_int>(b"voz_gpu_name\0") {
                    if f(b.as_mut_ptr(), b.len() as c_int) > 0 {
                        device = CStr::from_ptr(b.as_ptr()).to_string_lossy().into_owned();
                        use_gpu = true;
                    }
                }
            }
            let load: Symbol<Load> = dll.get(b"voz_load\0").ok_or("Motor de voz incompatível")?;
            let mut ptr = load(path.as_ptr(), use_gpu as c_int);
            if ptr.is_null() && use_gpu {
                device = "Processador".into();
                ptr = load(path.as_ptr(), 0);
            }
            drop(load);
            if ptr.is_null() {
                return Err("O modelo de voz não abriu. Baixe de novo em Voz e IA.".into());
            }
            let vad = Self::load_vad(&dll);
            let mut l = Local { dll, ptr, vad, model: m.id.into(), wanted_gpu: gpu, device, tc: None };
            // a primeira passada prepara a placa de vídeo; sem isso, o primeiro ditado seria lento
            let _ = l.run(&vec![0.0; 16_000], "pt", false);
            Ok(l)
        }
    }

    unsafe fn load_vad(dll: &Dll) -> *mut c_void {
        let p = store::data_dir().join("modelos").join("silero-vad.bin");
        let bytes = include_bytes!("../assets/silero-vad.bin");
        if std::fs::metadata(&p).map(|m| m.len()).unwrap_or(0) != bytes.len() as u64 {
            let _ = std::fs::create_dir_all(p.parent().unwrap());
            let _ = std::fs::write(&p, bytes);
        }
        let Ok(c) = CString::new(p.to_string_lossy().as_bytes()) else { return std::ptr::null_mut() };
        match dll.get::<unsafe extern "C" fn(*const c_char) -> *mut c_void>(b"voz_vad_load\0") {
            Some(f) => f(c.as_ptr()),
            None => std::ptr::null_mut(),
        }
    }

    /// O Whisper sempre analisa 30 s; para falas curtas basta a parte com som (2 a 3 vezes mais rápido).
    /// Se o texto sair repetitivo, refaz com a janela inteira.
    fn run(&mut self, pcm: &[f32], lang: &str, stamps: bool) -> Result<String, String> {
        if let Some(t) = self.tc.as_mut() {
            return t.run(pcm, if lang == "auto" { "" } else { lang });
        }
        let frames = pcm.len().max(17_600) / 320 + 64;
        if frames < 1300 {
            let t = self.pass(pcm, lang, stamps, frames.max(384) as c_int)?;
            if !strange(&t, pcm.len() as f32 / 16_000.0) {
                return Ok(t);
            }
        }
        self.pass(pcm, lang, stamps, 0)
    }

    fn pass(&mut self, pcm: &[f32], lang: &str, stamps: bool, ctx: c_int) -> Result<String, String> {
        // o Whisper precisa de pelo menos 1 segundo
        let mut padded;
        let pcm = if pcm.len() < 17_600 {
            padded = pcm.to_vec();
            padded.resize(17_600, 0.0);
            &padded
        } else {
            pcm
        };
        let lang = CString::new(lang).unwrap();
        let threads = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4)/ 2;
        let threads = threads.clamp(2, 8) as c_int;
        // SAFETY: `pcm` e as strings vivem até o fim da chamada; a resposta é copiada antes da próxima.
        unsafe {
            let run: Symbol<Run> = self.dll.get(b"voz_run\0").ok_or("Motor de voz incompatível")?;
            let n = run(self.ptr, pcm.as_ptr(), pcm.len() as c_int, lang.as_ptr(), std::ptr::null(), threads, 1, stamps as c_int, ctx);
            if n < 0 {
                return Err(format!("O reconhecimento de voz falhou (código {n})"));
            }
            let text: Symbol<unsafe extern "C" fn(*mut c_void) -> *const c_char> =
                self.dll.get(b"voz_text\0").ok_or("Motor de voz incompatível")?;
            Ok(CStr::from_ptr(text(self.ptr)).to_string_lossy().trim().to_string())
        }
    }

    /// Chance de haver voz em cada bloco de 512 amostras (32 ms).
    pub fn speech(&mut self, pcm: &[f32]) -> Vec<f32> {
        if self.vad.is_null() {
            return pcm.chunks(512).map(|c| if energy(c) > 0.008 { 1.0 } else { 0.0 }).collect();
        }
        // SAFETY: assinaturas de native/voz.cpp.
        unsafe {
            let (Some(reset), Some(prob)) = (
                self.dll.get::<unsafe extern "C" fn(*mut c_void)>(b"voz_vad_reset\0"),
                self.dll.get::<unsafe extern "C" fn(*mut c_void, *const f32, c_int) -> f32>(b"voz_vad_prob\0"),
            ) else {
                return vec![];
            };
            reset(self.vad);
            pcm.chunks_exact(512).map(|c| prob(self.vad, c.as_ptr(), 512)).collect()
        }
    }
}

impl Drop for Local {
    fn drop(&mut self) {
        // SAFETY: ponteiros criados por esta mesma biblioteca e liberados uma única vez.
        unsafe {
            if let Some(f) = self.dll.get::<unsafe extern "C" fn(*mut c_void)>(b"voz_free\0").filter(|_| !self.ptr.is_null()) {
                f(self.ptr);
            }
            if let Some(f) = self.dll.get::<unsafe extern "C" fn(*mut c_void)>(b"voz_vad_free\0") {
                f(self.vad);
            }
        }
    }
}

pub fn energy(c: &[f32]) -> f32 {
    (c.iter().map(|x| x * x).sum::<f32>() / c.len().max(1) as f32).sqrt()
}

// ---------------------------------------------------------------- fachada

#[derive(Clone, PartialEq, Debug, Default)]
pub enum State {
    #[default]
    Off,
    Missing,
    Loading,
    Ready(String),
    Error(String),
}

#[derive(Default)]
pub struct Engine {
    local: Mutex<Option<Local>>,
    pub state: Mutex<State>,
}

pub struct Heard {
    pub text: String,
    pub speech_secs: f32,
    pub by: String,
}

impl Engine {
    fn set(&self, s: State) {
        *self.state.lock().unwrap() = s;
    }

    /// Deixa o modelo pronto na memória (chamado em segundo plano ao abrir e ao trocar de modelo).
    pub fn prepare(&self, cfg: &AsrCfg) -> Result<(), String> {
        if cfg.engine == "server" {
            *self.local.lock().unwrap() = None;
            self.set(State::Ready("Servidor".into()));
            return Ok(());
        }
        let m = model(&cfg.model);
        let mut g = self.local.lock().unwrap();
        if g.as_ref().is_some_and(|l| l.model == m.id && l.wanted_gpu == cfg.gpu) {
            return Ok(());
        }
        if !m.ready() {
            *g = None;
            self.set(State::Missing);
            return Err("O modelo de voz ainda não foi baixado".into());
        }
        self.set(State::Loading);
        *g = None;
        match Local::load(m, cfg.gpu) {
            Ok(l) => {
                self.set(State::Ready(l.device.clone()));
                *g = Some(l);
                Ok(())
            }
            Err(e) => {
                self.set(State::Error(e.clone()));
                Err(e)
            }
        }
    }

    /// Transcreve uma fala. Texto vazio = ninguém falou.
    pub fn transcribe(&self, cfg: &AsrCfg, langs: &[String], pcm: &[f32]) -> Result<Heard, String> {
        if cfg.engine == "server" {
            let loud = pcm.chunks(512).filter(|c| energy(c) > 0.008).count() as f32 * 0.032;
            if loud < 0.12 {
                return Ok(Heard { text: String::new(), speech_secs: 0.0, by: cfg.server_model.clone() });
            }
            let text = server(cfg, langs, pcm)?;
            return Ok(Heard { text, speech_secs: loud, by: cfg.server_model.clone() });
        }
        self.prepare(cfg)?;
        let mut g = self.local.lock().unwrap();
        g.as_mut().ok_or("O modelo de voz não está carregado")?.hear(langs, pcm)
    }

    pub fn speech(&self, pcm: &[f32]) -> Vec<f32> {
        match self.local.lock().unwrap().as_mut() {
            Some(l) => l.speech(pcm),
            None => pcm.chunks_exact(512).map(|c| if energy(c) > 0.008 { 1.0 } else { 0.0 }).collect(),
        }
    }
}

impl Local {
    /// Corta o silêncio, divide falas longas e transcreve.
    fn hear(&mut self, langs: &[String], pcm: &[f32]) -> Result<Heard, String> {
        let p = self.speech(pcm);
        let voiced: Vec<usize> = p.iter().enumerate().filter(|(_, x)| **x > 0.5).map(|(i, _)| i).collect();
        let speech_secs = voiced.len() as f32 * 0.032;
        let m = model(&self.model);
        if voiced.len() < 3 {
            return Ok(Heard { text: String::new(), speech_secs: 0.0, by: m.name.into() });
        }
        // corta o silêncio das pontas (o Whisper inventa frases no silêncio), com folga de 300 ms
        let a = (voiced[0] * 512).saturating_sub(4800);
        let b = ((voiced[voiced.len() - 1] + 1) * 512 + 4800).min(pcm.len());
        let lang = if m.pt_only {
            "pt"
        } else if langs.len() == 1 {
            langs[0].as_str()
        } else {
            "auto"
        };
        let mut parts = vec![];
        for (x, y) in cuts(&p, a, b) {
            let t = tidy(&self.run(&pcm[x..y], lang, false)?);
            if !t.is_empty() {
                parts.push(t);
            }
        }
        Ok(Heard { text: parts.join(" "), speech_secs, by: m.name.into() })
    }
}

/// Resultado de um modelo no teste do Laboratório.
pub struct Trial {
    pub device: String,
    pub open_ms: u128,
    pub run_ms: u128,
    pub text: String,
}

/// Abre um modelo à parte (sem mexer no que está em uso), transcreve e fecha.
pub fn trial(m: &'static ModelInfo, gpu: bool, langs: &[String], pcm: &[f32]) -> Result<Trial, String> {
    let t = std::time::Instant::now();
    let mut l = Local::load(m, gpu)?;
    let open_ms = t.elapsed().as_millis();
    let t = std::time::Instant::now();
    let h = l.hear(langs, pcm)?;
    Ok(Trial { device: l.device.clone(), open_ms, run_ms: t.elapsed().as_millis(), text: h.text })
}

/// O mesmo teste num servidor de transcrição.
pub fn trial_server(cfg: &AsrCfg, langs: &[String], pcm: &[f32]) -> Result<Trial, String> {
    let t = std::time::Instant::now();
    let text = server(cfg, langs, pcm)?;
    Ok(Trial { device: "Servidor".into(), open_ms: 0, run_ms: t.elapsed().as_millis(), text })
}

/// Texto impossível para a duração, ou o mesmo trecho repetido várias vezes.
fn strange(t: &str, secs: f32) -> bool {
    let w: Vec<String> = t.split_whitespace().map(|w| w.to_lowercase()).collect();
    if w.len() as f32 > 6.0 + secs * 6.0 {
        return true;
    }
    (1..=6).any(|n| w.windows(n * 4).any(|x| (1..4).all(|i| x[..n] == x[i * n..(i + 1) * n])))
}

/// Divide falas longas em pedaços de até 28 s (como no original), cortando na pausa mais silenciosa.
fn cuts(prob: &[f32], a: usize, b: usize) -> Vec<(usize, usize)> {
    const MAX: usize = 28 * 16_000 / 512;
    const LOOK: usize = 12 * 16_000 / 512;
    let (mut x, end, mut out) = (a / 512, b.div_ceil(512), vec![]);
    while end - x > MAX {
        // a pausa mais longa do trecho final; empate = a mais tardia
        let smooth = |i: usize| (i.saturating_sub(5)..i + 6).filter_map(|j| prob.get(j)).sum::<f32>();
        let cut = (x + MAX - LOOK..x + MAX).rev().min_by(|i, j| smooth(*i).total_cmp(&smooth(*j))).unwrap_or(x + MAX);
        out.push((x * 512, cut * 512));
        x = cut;
    }
    out.push((x * 512, b));
    out
}

/// Junta quebras do Whisper e descarta frases que ele costuma inventar no silêncio.
fn tidy(s: &str) -> String {
    let t = s.split_whitespace().collect::<Vec<_>>().join(" ");
    let low = t.to_lowercase();
    let ghost = ["legendas pela comunidade", "amara.org", "legenda por", "transcrição e legendas"];
    if t.len() < 80 && ghost.iter().any(|g| low.contains(g)) {
        return String::new();
    }
    t
}

pub fn server(cfg: &AsrCfg, langs: &[String], pcm: &[f32]) -> Result<String, String> {
    let b = "----ditado7f3a91";
    let mut body: Vec<u8> = vec![];
    let mut field = |k: &str, v: &str| {
        body.extend_from_slice(format!("--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n").as_bytes())
    };
    field("model", &cfg.server_model);
    field("response_format", "json");
    if langs.len() == 1 {
        field("language", &langs[0]);
    }
    body.extend_from_slice(
        format!("--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"fala.wav\"\r\nContent-Type: audio/wav\r\n\r\n")
            .as_bytes(),
    );
    body.extend_from_slice(&crate::audio::wav_bytes(pcm));
    body.extend_from_slice(format!("\r\n--{b}--\r\n").as_bytes());
    let url = format!("{}/audio/transcriptions", crate::llm::quick_localhost(cfg.server_url.trim().trim_end_matches('/')));
    let agent = crate::llm::agent(60.0);
    let mut req = agent.post(&url).header("Content-Type", format!("multipart/form-data; boundary={b}"));
    let key = crate::win::unprotect(&cfg.server_key);
    if !key.is_empty() {
        req = req.header("Authorization", format!("Bearer {key}"));
    }
    let mut res = req.send(&body[..]).map_err(|e| format!("Servidor de voz: {}", net_error(&e)))?;
    let v: serde_json::Value = res.body_mut().read_json().map_err(|_| "Servidor de voz: resposta inesperada".to_string())?;
    v["text"].as_str().map(tidy).ok_or_else(|| "Servidor de voz: resposta inesperada".into())
}

/// Usado pelos testes manuais: transcreve um arquivo.
pub fn transcribe_file(path: &Path) -> Result<(), String> {
    let pcm = crate::audio::load_wav(path)?;
    let s = store::Settings::load();
    let e = Arc::new(Engine::default());
    let t = std::time::Instant::now();
    e.prepare(&s.asr)?;
    println!("modelo pronto em {:?}: {:?}", t.elapsed(), e.state.lock().unwrap());
    for _ in 0..3 {
        let t = std::time::Instant::now();
        let h = e.transcribe(&s.asr, &s.languages, &pcm)?;
        println!("{:.1}s de áudio, {:.1}s de fala, {:?}: {}", pcm.len() as f32 / 16e3, h.speech_secs, t.elapsed(), h.text);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn long_speech_is_cut_at_pauses() {
        let mut p = vec![0.9f32; 2000];
        p[700..725].fill(0.0);
        let c = cuts(&p, 0, 2000 * 512);
        assert!((700..725).contains(&(c[0].1 / 512)), "{c:?}");
        assert!(c.windows(2).all(|w| w[0].1 == w[1].0) && c.iter().all(|(a, b)| b - a <= 28 * 16_000));
        assert_eq!(c.last().unwrap().1, 2000 * 512);
        assert_eq!(cuts(&p, 1000, 9000).len(), 1);
    }

    #[test]
    fn repeated_text_is_strange() {
        assert!(strange("e a gente e a gente e a gente e a gente", 8.0));
        assert!(!strange("não, não, muito obrigado a todos", 3.0));
        assert!(strange(&"palavra ".repeat(40), 2.0));
    }

    #[test]
    fn ghosts() {
        assert_eq!(tidy("Legendas pela comunidade Amara.org"), "");
        assert_eq!(tidy(" oi\n tudo "), "oi tudo");
    }

    /// Lê com a voz do Windows o texto do Laboratório e compara com o modelo baixado. Só roda quando pedido.
    #[test]
    #[ignore]
    fn trial_counts_errors() {
        let f = std::env::var("DITADO_LEITURA").expect("DITADO_LEITURA");
        let (pcm, reference) = (crate::audio::load_wav(Path::new(&f)).unwrap(), std::env::var("DITADO_TEXTO").unwrap());
        for m in MODELS.iter().filter(|m| m.ready()) {
            let t = trial(m, true, &["pt".into()], &pcm).unwrap();
            let (e, n) = crate::text::word_errors(&reference, &t.text);
            eprintln!("{}: {} · abriu {} ms · {} ms · {e}/{n} · {}", m.name, t.device, t.open_ms, t.run_ms, t.text);
            assert!(n > 30 && e * 4 < n, "erros demais");
        }
    }

    #[test]
    fn found_models_have_their_own_place() {
        let c = store::CustomModel { repo: "alguem/whisper-x".into(), file: "ggml-model.bin".into(), bytes: 10, sha256: "ab".into() };
        let m = register(&c);
        assert!(std::ptr::eq(m, register(&c)));
        assert_eq!(model("hf:alguem/whisper-x/ggml-model.bin").name, "model");
        assert!(m.path().ends_with("hugging-face/alguem--whisper-x--ggml-model.bin"));
        assert_eq!(m.full_url(), "https://huggingface.co/alguem/whisper-x/resolve/main/ggml-model.bin");
        assert!(usable("ggml-large-v3-q5_0.bin") && !usable("pytorch_model.bin") && !usable("ggml-silero-v5.bin"));
        assert_eq!(encode("pt br/á"), "pt%20br%2F%C3%A1");
    }

    /// Busca de verdade no Hugging Face (só o termo é enviado). Só roda quando pedido.
    #[test]
    #[ignore]
    fn search_finds_models() {
        let l = search("ptbr", false).unwrap();
        assert!(l.iter().any(|f| f.repo == "JoaoZaokk/distil-whisper-large-v3-ptbr-ggml"));
        eprintln!("{:?}", l.iter().map(|f| &f.repo).collect::<Vec<_>>());
        let f = l.iter().find(|f| f.repo.contains("ptbr")).unwrap().files.clone();
        eprintln!("{f:?}");
        assert!(!f.is_empty() && f.iter().all(|x| x.sha256.len() == 64 && x.bytes > 1_000_000));
        let pt = search("", true).unwrap();
        eprintln!("em português: {:?}", pt.iter().map(|f| &f.repo).collect::<Vec<_>>());
        assert!(pt.iter().any(|f| f.repo == "JoaoZaokk/distil-whisper-large-v3-ptbr-ggml") && !pt.iter().any(|f| f.repo == "ggerganov/whisper.cpp" || f.repo.contains("french")));
        let all = search("", false).unwrap();
        eprintln!("{} repositórios sem termo; primeiro {}", all.len(), all[0].repo);
        let w = all.iter().find(|f| f.repo == "ggerganov/whisper.cpp").unwrap();
        eprintln!("{w:?}");
        assert!(w.likes > 100 && w.created.starts_with("2023") && w.smallest() < 100_000_000 && w.largest() > 1_000_000_000);
        assert!(all.len() >= 10 && all.iter().any(|f| f.repo == "ggerganov/whisper.cpp"));
    }

    /// Baixa pela busca o menor modelo oficial, abre e transcreve. Só roda quando pedido (usa a pasta DITADO_DATA_DIR).
    #[test]
    #[ignore]
    fn found_model_downloads_and_runs() {
        let repo = "ggerganov/whisper.cpp";
        let f = files(repo).unwrap().into_iter().find(|f| f.file == "ggml-tiny.bin").unwrap();
        let m = register(&store::CustomModel { repo: repo.into(), file: f.file, bytes: f.bytes, sha256: f.sha256 });
        download(m, &Download::default()).unwrap();
        assert!(m.ready() && model(m.id).ready());
        let pcm = crate::audio::load_wav(Path::new(&std::env::var("DITADO_LEITURA").unwrap())).unwrap();
        let t = trial(m, true, &["pt".into()], &pcm).unwrap();
        eprintln!("{}: {}", t.device, t.text);
        assert!(t.text.to_lowercase().contains("reuni"));
    }

    #[test]
    fn knows_portuguese_models() {
        let m = |id: &str, tags: &[&str]| serde_json::json!({ "id": id, "tags": tags, "siblings": [] });
        assert!(portuguese(&m("alguem/whisper-large-ptbr-ggml", &[])));
        assert!(portuguese(&m("alguem/whisper-small-pt", &[])));
        assert!(portuguese(&m("alguem/whisper-x", &["pt"])));
        assert!(!portuguese(&m("alguem/whisper-medium-korean-ggml", &["ko"])));
        assert!(!portuguese(&m("alguem/whisper-ckpt-ggml", &[])));
        let mut x = m("alguem/whisper-french", &["fr"]);
        x["siblings"] = serde_json::json!([{ "rfilename": "model.pt" }, { "rfilename": "ggml-model.bin" }]);
        assert!(!portuguese(&x));
    }

    /// Os dois modelos do segundo motor, com a leitura do Laboratório. Só roda quando pedido:
    /// DITADO_DATA_DIR com os arquivos em modelos/hugging-face, DITADO_LEITURA e DITADO_TEXTO.
    #[test]
    #[ignore]
    fn second_engine_transcribes() {
        let pcm = crate::audio::load_wav(Path::new(&std::env::var("DITADO_LEITURA").unwrap())).unwrap();
        let reference = std::env::var("DITADO_TEXTO").unwrap();
        for m in [model("parakeet-v3"), model("cohere-nano")] {
            assert!(m.ready(), "falta {}", m.name);
            let file = m.url;
            for gpu in [true, false] {
                let t = trial(m, gpu, &["pt".into()], &pcm).unwrap();
                let (e, n) = crate::text::word_errors(&reference, &t.text);
                eprintln!("{file} · {} · abriu {} ms · {} ms · {e}/{n} · {}", t.device, t.open_ms, t.run_ms, t.text);
            }
        }
    }

    /// Compara os três modelos em gravações reais, sem mostrar o que foi dito: só tempos e quantas palavras
    /// cada par discorda (não há texto certo para comparar). DITADO_REAIS = pasta com os WAV.
    #[test]
    #[ignore]
    fn three_models_on_real_speech() {
        let dir = std::env::var("DITADO_REAIS").unwrap();
        let runs: Vec<&'static ModelInfo> = vec![model("ptbr-q5"), model("parakeet-v3"), model("cohere-nano")];
        let mut runs: Vec<(&'static ModelInfo, Local)> = runs.into_iter().map(|m| (m, Local::load(m, true).unwrap())).collect();
        let (mut secs, mut ms, mut words) = (0.0f32, [0u128; 3], [0usize; 3]);
        let mut pair = [[0usize; 3]; 3];
        for f in std::fs::read_dir(dir).unwrap().flatten() {
            let pcm = crate::audio::load_wav(&f.path()).unwrap();
            secs += pcm.len() as f32 / 16_000.0;
            let mut out = vec![];
            for (i, (_, l)) in runs.iter_mut().enumerate() {
                let t = std::time::Instant::now();
                let h = l.hear(&["pt".into()], &pcm).unwrap();
                ms[i] += t.elapsed().as_millis();
                words[i] += h.text.split_whitespace().count();
                out.push(h.text);
            }
            for a in 0..3 {
                for b in 0..3 {
                    pair[a][b] += crate::text::word_errors(&out[a], &out[b]).0;
                }
            }
        }
        eprintln!("{secs:.0} s de fala real");
        for (i, (m, l)) in runs.iter().enumerate() {
            eprintln!("{} ({}): {} ms no total, {} palavras; discorda de [W, P, C]: {:?}", m.name, l.device, ms[i], words[i], pair[i]);
        }
    }
}
