use std::{env, fs, path::PathBuf};
fn main() {
    let root = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap());
    // Os motores de voz (whisper.cpp) ficam ao lado do executável.
    let out = PathBuf::from(env::var("OUT_DIR").unwrap());
    if let Some(target) = out.ancestors().nth(3) {
        for f in ["voz_cpu.dll", "voz_gpu.dll"] {
            let src = root.join("vendor").join(f);
            println!("cargo:rerun-if-changed={}", src.display());
            if src.exists() {
                if let Err(e) = fs::copy(&src, target.join(f)) {
                    println!("cargo:warning=não copiei {f}: {e}");
                }
            } else {
                println!("cargo:warning=faltando vendor/{f}: rode native/build.ps1");
            }
        }
    }
    // o segundo motor (transcribe.cpp) e o que ele precisa, numa pasta própria
    if let Some(target) = out.ancestors().nth(3) {
        let from = root.join("vendor").join("transcribe");
        println!("cargo:rerun-if-changed={}", from.display());
        let to = target.join("transcribe");
        let _ = fs::create_dir_all(&to);
        for e in fs::read_dir(&from).into_iter().flatten().flatten() {
            let p = e.path();
            if p.extension().is_some_and(|x| x == "dll") {
                let dest = to.join(e.file_name());
                // não copia por cima de uma biblioteca em uso pelo programa aberto
                if fs::metadata(&dest).map(|d| d.len()).ok() != fs::metadata(&p).map(|d| d.len()).ok() {
                    if let Err(err) = fs::copy(&p, &dest) {
                        println!("cargo:warning=não copiei {}: {err}", p.display());
                    }
                }
            }
        }
    }
    if env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("windows") {
        let mut r = winresource::WindowsResource::new();
        println!("cargo:rerun-if-changed=assets/app.ico");
        r.set_icon(&root.join("assets/app.ico").to_string_lossy());
        r.set("ProductName", "Ditado");
        r.set("FileDescription", "Ditado");
        if let Err(e) = r.compile() {
            println!("cargo:warning=ícone não embutido: {e}");
        }
    }
}
