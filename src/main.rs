//! Ditado: segure um atalho, fale e o texto aparece onde está o cursor.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod audio;
mod bar;
mod engine;
mod field;
mod hook;
mod icons;
mod keys;
mod llm;
mod meeting;
mod paint;
mod session;
mod store;
mod tc;
mod text;
mod ui;
mod win;

use eframe::egui;
use session::{Core, Page};
use std::path::{Path, PathBuf};
use std::sync::mpsc::channel;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let after = |name: &str| args.iter().position(|a| a == name).and_then(|i| args.get(i + 1)).cloned();

    // ferramentas de oficina, usadas só para montar e conferir o programa
    let tool = if let Some(f) = after("--icone") {
        Some(std::fs::write(f, paint::ico()).map_err(|e| e.to_string()))
    } else if let Some(f) = after("--barra") {
        Some(bar::preview(Path::new(&f)))
    } else if let Some(t) = after("--revisar") {
        Some(session::review(&t))
    } else if args.iter().any(|a| a == "--entradas") {
        Some(audio::probe())
    } else if let Some(n) = after("--reuniao") {
        Some(meeting::trial(n.parse().unwrap_or(20)))
    } else if let Some(m) = after("--baixar") {
        Some(engine::download(engine::model(&m), &Default::default()))
    } else {
        after("--transcrever").map(|f| engine::transcribe_file(Path::new(&f)))
    };
    if let Some(r) = tool {
        if let Err(e) = r {
            eprintln!("{e}");
            std::process::exit(1);
        }
        return;
    }

    let shot = after("--screenshot").map(|p| ui::Shot { path: PathBuf::from(p), frame: 0, asked: false });
    let hidden = args.iter().any(|a| a == "--oculto") && shot.is_none();
    let page = match after("--tela").as_deref() {
        Some("reunioes") => Page::Meetings,
        Some("numeros") => Page::Insights,
        Some("dicionario") => Page::Dictionary,
        Some("atalhos") => Page::Snippets,
        Some("estilo") => Page::Style,
        Some("transformacoes") => Page::Transforms,
        Some("rascunhos") => Page::Scratchpad,
        Some("laboratorio") => Page::Lab,
        Some("voz") => Page::Voice,
        Some("configuracoes") => Page::Settings,
        Some("ajuda") => Page::Help,
        _ => Page::Home,
    };

    let live = shot.is_none();
    if live && !win::single_instance(win::show_main) {
        return;
    }

    let (tx, rx) = channel();
    let core = Core::new(tx, store::Settings::load(), store::Library::load());
    if live {
        // na foto da janela nada disso liga: sem atalho global, sem barrinha e sem ícone perto do relógio
        // devolve o som dos outros programas, se da última vez fomos fechados no meio de um ditado
        std::thread::spawn(win::unsilence);
        hook::start(core.tx.clone());
        session::start(core.clone(), rx);
        bar::start(core.clone());
        core.prepare();
    } else if core.cfg().asr.engine == "local" && engine::model(&core.cfg().asr.model).ready() {
        core.prepare();
    }

    let icon = paint::logo(256);
    let mut vp = egui::ViewportBuilder::default()
        .with_title("Ditado")
        .with_app_id("ditado")
        .with_inner_size([1350.0, 835.0])
        .with_min_inner_size([1000.0, 640.0])
        .with_decorations(false)
        .with_visible(!hidden)
        .with_icon(egui::IconData { rgba: paint::straight(&icon), width: 256, height: 256 });
    if !live {
        vp = vp.with_active(false).with_window_level(egui::WindowLevel::AlwaysOnBottom);
    }
    let opts = eframe::NativeOptions { viewport: vp, centered: true, persist_window: false, ..Default::default() };
    let r = eframe::run_native("Ditado", opts, Box::new(move |cc| Ok(Box::new(ui::Window::new(cc, core, shot, page)))));
    if let Err(e) = r {
        eprintln!("não consegui abrir a janela: {e}");
        std::process::exit(1);
    }
}
