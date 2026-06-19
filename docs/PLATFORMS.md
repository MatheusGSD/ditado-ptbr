# Notas por plataforma

O ditado ao vivo depende de três capacidades específicas do SO: **hook global de teclado**
(atalho push-to-talk), **injeção de texto** (clipboard + atalho de colar) e **ícone de
bandeja**. Esta página resume o que cada SO exige.

## Windows

- **Funciona out of the box** com `pip install -e .` + `wisprflow`.
- **Execute como Administrador** para o hook global de teclado capturar teclas de forma
  confiável em qualquer janela (inclusive apps elevados).
- GPU: NVIDIA (CUDA) ou Intel Arc (XPU). Sem GPU, cai para CPU automaticamente.
- Autostart: tarefa agendada (`schtasks`) que roda no logon, elevada.

## macOS

> Não testado em hardware nesta versão — implementado com as libs corretas. Reporte
> problemas.

- Conceda permissões em **Ajustes do Sistema → Privacidade e Segurança**:
  - **Acessibilidade** e **Monitoramento de entrada** (Input Monitoring) ao Terminal/iTerm
    (ou ao app empacotado) — necessário para o `pynput` ler/enviar teclas.
- Colar usa **Cmd+V** automaticamente.
- GPU: Apple Metal (**MPS**) com `float32`. Sem isso, CPU.
- Autostart: LaunchAgent em `~/Library/LaunchAgents`.

## Linux

> Não testado em hardware nesta versão.

- Requer **X11** — o hook global do `pynput` tem suporte limitado no Wayland. Em sessões
  Wayland, faça login numa sessão "Xorg".
- Clipboard via `pyperclip` requer **`xclip`** ou **`xsel`** instalado:
  ```bash
  sudo apt install xclip            # Debian/Ubuntu
  ```
- Bandeja: o `pystray` usa AppIndicator/GTK; em alguns ambientes pode exigir
  `gir1.2-appindicator3` ou similar.
- Autostart: entrada XDG em `~/.config/autostart`.

## Matriz de dispositivos

| Dispositivo | Detecção | dtype | Observação |
|---|---|---|---|
| CUDA | `torch.cuda.is_available()` | float16 | NVIDIA |
| XPU | `torch.xpu.is_available()` | float16 | Intel Arc/oneAPI (config atual) |
| MPS | `torch.backends.mps.is_available()` | float32 | Apple Metal |
| CPU | fallback | float32 | mais lento |

Force CPU com `WISPRFLOW_FORCE_CPU=1`.
