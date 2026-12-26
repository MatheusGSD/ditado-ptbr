# CLAUDE.md

Ditado: app de ditado por voz para Windows, em Rust + egui (eframe). Textos da interface,
comentários e documentação em PT-BR. A versão antiga, em Python, está na tag `python-final`.

## Comandos

```powershell
cargo test --locked                       # testes (os #[ignore] pedem modelo, rede ou janela real)
cargo run --release --locked              # abre o app
cargo run -- --screenshot x.png --tela voz # foto de uma tela, sem ligar atalho, barra ou bandeja
powershell -ExecutionPolicy Bypass -File instalador\montar.ps1   # instalador (Inno Setup 6)
```

`DITADO_DATA_DIR` troca a pasta de dados (padrão `%LOCALAPPDATA%\Ditado`). Use uma pasta
temporária ao testar: a padrão tem os ditados reais da pessoa. `--tela` aceita os nomes em `src/main.rs`.

## Estrutura

- `src/session.rs`: sessão de ditado, do atalho ao texto colado
- `src/engine.rs`: modelos de voz, download, whisper.cpp (`vendor/voz_*.dll`) e servidor de voz
- `src/tc.rs`: segundo motor, transcribe.cpp (`vendor/transcribe/`), para modelos `.gguf`
- `src/llm.rs`: provedores de IA e revisão · `src/text.rs`: regras de texto e dicionário
- `src/store.rs`: preferências, histórico e demais dados
- `src/win.rs`, `src/hook.rs`, `src/field.rs`, `src/keys.rs`: Windows (colar, atalhos, campo em foco)
- `src/audio.rs`, `src/meeting.rs`: captura e reuniões
- `src/bar.rs`, `src/paint.rs`, `src/ui/`: barrinha e janela
- `native/`: código C++ e script que gera as `voz_*.dll`

## Cuidados

- Repositório público: nada de ditado real, áudio, chave ou captura de tela com dados pessoais.
- Não publicar `MECHANICS.md` nem `mechanics.json` (estudo do Wispr Flow); ficam no `.gitignore`.
- Mudou uma dependência? Refaça `instalador/LICENCAS.txt` com `instalador/licencas.py`.
- A versão vem do `Cargo.toml`.

## Agent skills

- Issues no GitHub, via `gh`: `docs/agents/issue-tracker.md`
- Etiquetas de triagem: `docs/agents/triage-labels.md`
- Documentação de domínio: `docs/agents/domain.md`
