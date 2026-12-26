//! Segundo motor de voz: transcribe.cpp (MIT), para modelos que o whisper.cpp não abre, como o Parakeet (NVIDIA)
//! e o Cohere Transcribe. As bibliotecas ficam na pasta "transcribe", ao lado do programa.
use libloading::{Library, Symbol};
use std::ffi::{c_char, c_int, c_void, CStr, CString};
use std::sync::OnceLock;

const OK: c_int = 0;
const BACKEND_CPU: c_int = 1;
const BACKEND_VULKAN: c_int = 3;
const STYLE_CLEAN: c_int = 2;
// índices de transcribe_abi_struct
const ABI_LOAD: c_int = 0;
const ABI_SESSION: c_int = 1;
const ABI_RUN: c_int = 2;
const ABI_DEVICE: c_int = 13;

#[repr(C)]
struct LoadParams {
    struct_size: u64,
    backend: c_int,
    device: *mut c_void,
    no_mmap: bool,
    metadata_only: bool,
}

#[repr(C)]
struct SessionParams {
    struct_size: u64,
    n_threads: c_int,
    kv_type: c_int,
    n_ctx: i32,
}

#[repr(C)]
struct RunParams {
    struct_size: u64,
    task: c_int,
    timestamps: c_int,
    pnc: c_int,
    itn: c_int,
    diarize: c_int,
    language: *const c_char,
    target_language: *const c_char,
    keep_special_tags: bool,
    family: *const c_void,
    spec_k_drafts: i32,
    vocabulary: *const *const c_char,
    n_vocabulary: i32,
    prompt: *const c_char,
    prefix: *const c_char,
    transcript_style: c_int,
}

#[repr(C)]
struct DeviceInfo {
    struct_size: u64,
    name: *const c_char,
    description: *const c_char,
    kind: *const c_char,
    device_id: *const c_char,
    memory_total: u64,
    memory_free: u64,
    device_type: c_int,
    device_uuid: *const c_char,
}

/// A biblioteca, carregada uma vez e conferida contra o tamanho das estruturas acima.
fn lib() -> Result<&'static Library, String> {
    static LIB: OnceLock<Result<Library, String>> = OnceLock::new();
    LIB.get_or_init(|| {
        let dir = std::env::current_exe().map_err(|e| e.to_string())?.parent().ok_or("sem pasta")?.join("transcribe");
        // SAFETY: biblioteca conhecida (transcribe.cpp 0.6.0); as dependências vêm da mesma pasta.
        unsafe {
            const ALTERED_SEARCH_PATH: u32 = 0x8;
            let l = libloading::os::windows::Library::load_with_flags(dir.join("transcribe.dll"), ALTERED_SEARCH_PATH)
                .map_err(|_| "O segundo motor de voz não foi encontrado ao lado do programa".to_string())?;
            let l: Library = l.into();
            let size: Symbol<unsafe extern "C" fn(c_int) -> usize> = l.get(b"transcribe_abi_struct_size\0").map_err(|e| e.to_string())?;
            let same = size(ABI_LOAD) == size_of::<LoadParams>()
                && size(ABI_SESSION) == size_of::<SessionParams>()
                && size(ABI_RUN) == size_of::<RunParams>()
                && size(ABI_DEVICE) == size_of::<DeviceInfo>();
            if !same {
                return Err("Versão do segundo motor de voz incompatível".into());
            }
            // os avisos da biblioteca iriam para a janela preta; só os erros interessam e eles voltam como código
            if let Ok(log) = l.get::<unsafe extern "C" fn(Option<unsafe extern "C" fn(c_int, *const c_char, *mut c_void)>, *mut c_void)>(b"transcribe_log_set\0") {
                log(Some(quiet), std::ptr::null_mut());
            }
            let init: Symbol<unsafe extern "C" fn() -> c_int> = l.get(b"transcribe_init_backends_default\0").map_err(|e| e.to_string())?;
            if init() != OK {
                return Err("O segundo motor de voz não achou placa de vídeo nem processador compatível".into());
            }
            drop(size);
            drop(init);
            Ok(l)
        }
    })
    .as_ref()
    .map_err(|e| e.clone())
}

unsafe extern "C" fn quiet(_level: c_int, _msg: *const c_char, _user: *mut c_void) {}

fn status(l: &Library, s: c_int) -> String {
    // SAFETY: devolve um texto estático.
    unsafe {
        match l.get::<unsafe extern "C" fn(c_int) -> *const c_char>(b"transcribe_status_string\0") {
            Ok(f) => CStr::from_ptr(f(s)).to_string_lossy().into_owned(),
            Err(_) => format!("código {s}"),
        }
    }
}

pub struct Tc {
    session: *mut c_void,
    pub device: String,
}
// SAFETY: a sessão só é usada atrás do Mutex do motor.
unsafe impl Send for Tc {}

impl Tc {
    pub fn open(path: &std::path::Path, gpu: bool) -> Result<Tc, String> {
        let l = lib()?;
        let p = CString::new(path.to_string_lossy().as_bytes()).map_err(|e| e.to_string())?;
        // SAFETY: estruturas preenchidas pelas funções _init da própria biblioteca (tamanhos conferidos em lib()).
        unsafe {
            let load_init: Symbol<unsafe extern "C" fn(*mut LoadParams)> = l.get(b"transcribe_model_load_params_init\0").map_err(|e| e.to_string())?;
            let sess_init: Symbol<unsafe extern "C" fn(*mut SessionParams)> = l.get(b"transcribe_session_params_init\0").map_err(|e| e.to_string())?;
            let open: Symbol<unsafe extern "C" fn(*const c_char, *const LoadParams, *const SessionParams, *mut *mut c_void) -> c_int> =
                l.get(b"transcribe_open\0").map_err(|e| e.to_string())?;
            let mut sp: SessionParams = std::mem::zeroed();
            sess_init(&mut sp);
            sp.n_threads = (std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4) / 2).clamp(2, 8) as c_int;
            let mut last = String::new();
            for backend in if gpu { vec![BACKEND_VULKAN, BACKEND_CPU] } else { vec![BACKEND_CPU] } {
                let mut lp: LoadParams = std::mem::zeroed();
                load_init(&mut lp);
                lp.backend = backend;
                let mut s = std::ptr::null_mut();
                let r = open(p.as_ptr(), &lp, &sp, &mut s);
                if r == OK && !s.is_null() {
                    let device = if backend == BACKEND_CPU { "Processador".to_string() } else { device_name(l, s).unwrap_or_else(|| "Placa de vídeo".into()) };
                    return Ok(Tc { session: s, device });
                }
                last = status(l, r);
            }
            Err(format!("O modelo de voz não abriu ({last})"))
        }
    }

    /// `lang` vazio = o modelo descobre o idioma.
    pub fn run(&mut self, pcm: &[f32], lang: &str) -> Result<String, String> {
        let l = lib()?;
        // SAFETY: `pcm` e `lang` vivem até o fim da chamada; o texto é copiado antes da próxima.
        unsafe {
            let init: Symbol<unsafe extern "C" fn(*mut RunParams)> = l.get(b"transcribe_run_params_init\0").map_err(|e| e.to_string())?;
            let run: Symbol<unsafe extern "C" fn(*mut c_void, *const f32, c_int, *const RunParams) -> c_int> =
                l.get(b"transcribe_run\0").map_err(|e| e.to_string())?;
            let text: Symbol<unsafe extern "C" fn(*const c_void) -> *const c_char> = l.get(b"transcribe_full_text\0").map_err(|e| e.to_string())?;
            let code = CString::new(lang).unwrap_or_default();
            let mut rp: RunParams = std::mem::zeroed();
            init(&mut rp);
            // tira hesitações nos modelos que sabem fazer isso (Cohere); os outros ignoram
            rp.transcript_style = STYLE_CLEAN;
            if !lang.is_empty() {
                rp.language = code.as_ptr();
            }
            let mut r = run(self.session, pcm.as_ptr(), pcm.len() as c_int, &rp);
            if r != OK && !lang.is_empty() {
                // modelo que não aceita escolher o idioma: deixa ele descobrir
                rp.language = std::ptr::null();
                r = run(self.session, pcm.as_ptr(), pcm.len() as c_int, &rp);
            }
            if r != OK {
                return Err(format!("O reconhecimento de voz falhou ({})", status(l, r)));
            }
            let t = text(self.session);
            Ok(if t.is_null() { String::new() } else { CStr::from_ptr(t).to_string_lossy().trim().to_string() })
        }
    }
}

unsafe fn device_name(l: &Library, s: *mut c_void) -> Option<String> {
    let model: Symbol<unsafe extern "C" fn(*const c_void) -> *const c_void> = l.get(b"transcribe_get_model\0").ok()?;
    let dev: Symbol<unsafe extern "C" fn(*const c_void) -> *mut c_void> = l.get(b"transcribe_model_device\0").ok()?;
    let init: Symbol<unsafe extern "C" fn(*mut DeviceInfo)> = l.get(b"transcribe_device_info_init\0").ok()?;
    let info: Symbol<unsafe extern "C" fn(*mut c_void, *mut DeviceInfo) -> c_int> = l.get(b"transcribe_device_get_info\0").ok()?;
    let d = dev(model(s));
    if d.is_null() {
        return None;
    }
    let mut i: DeviceInfo = std::mem::zeroed();
    init(&mut i);
    if info(d, &mut i) != OK || i.description.is_null() {
        return None;
    }
    Some(CStr::from_ptr(i.description).to_string_lossy().into_owned())
}

impl Drop for Tc {
    fn drop(&mut self) {
        if let Ok(l) = lib() {
            // SAFETY: sessão aberta por transcribe_open e liberada uma vez.
            unsafe {
                if let Ok(close) = l.get::<unsafe extern "C" fn(*mut c_void)>(b"transcribe_close\0") {
                    close(self.session);
                }
            }
        }
    }
}
