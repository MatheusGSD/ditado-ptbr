# Notas por plataforma

O ditado ao vivo depende de três capacidades específicas do SO: **hook global de teclado**
(atalho push-to-talk), **injeção de texto** (clipboard + atalho de colar) e **ícone de
bandeja**. A janela (Histórico/Configurações) usa `pywebview` e o widget flutuante (orb)
usa Tk; os dois são opcionais — sem eles, o ditado segue pela bandeja. Esta página resume
o que cada SO exige.

## Windows

- **Funciona out of the box** com `pip install -e .` + `wisprflow`.
- **Administrador é opcional.** O atalho global e a colagem funcionam sem elevação. Só não
  alcançam janelas que rodam como Administrador (Gerenciador de Tarefas, um terminal elevado):
  o Windows impede um processo comum de ler ou enviar teclas a elas. Rode o app elevado apenas
  se você dita nesses programas: `wisprflow-launcher --admin` cria o atalho que pede a
  elevação (UAC) a cada abertura.
- GPU: NVIDIA (CUDA) ou Intel Arc (XPU). Sem GPU, cai para CPU automaticamente.
- Autostart: atalho na pasta Inicializar do usuário, sem elevação e sem pedir Administrador
  para instalar. O Windows permite desligá-lo também em Configurações → Aplicativos →
  Inicialização; nesse caso a janela do app continua mostrando "Iniciar com o sistema" ligado.
  - `wisprflow-autostart --admin`, num terminal de Administrador, troca o atalho por uma tarefa
    agendada que inicia o app **elevado**, sem UAC. Ela executa o Python e o código da
    instalação, arquivos que em geral a sua conta pode alterar: qualquer programa rodando como
    você poderia trocá-los e ganhar elevação no próximo logon. Evite em máquina compartilhada
    ou corporativa.
  - Até a 0.3.0 o autostart era sempre essa tarefa, por meio de
    `%USERPROFILE%\wisprflow_launch.bat`. Instalar de novo ou usar `--remove` apaga a tarefa e
    o `.bat`. Como ela foi criada por um Administrador, o Windows pede a elevação uma vez.
- Janela: `pywebview` sobre o Edge WebView2 via `pythonnet` (validado no Python 3.14). O
  indicador flutuante usa `WS_EX_NOACTIVATE`: clicar nele não tira o foco do app onde o texto
  será colado.
- Indicador: janela em camadas com alfa por pixel (`UpdateLayeredWindow`) e DPI por thread —
  orb clássico ou partículas, nítidos em 125–200 %. Se a janela em camadas falhar, volta o orb
  clássico com cor-chave.

## macOS

> Não testado em hardware nesta versão — implementado com as libs corretas. Reporte
> problemas.

- Conceda permissões em **Ajustes do Sistema → Privacidade e Segurança**:
  - **Acessibilidade** e **Monitoramento de entrada** (Input Monitoring) ao Terminal/iTerm
    (ou ao app empacotado) — necessário para o `pynput` ler/enviar teclas.
- Colar usa **Cmd+V** automaticamente.
- GPU: Apple Metal (**MPS**) com `float32`. Sem isso, CPU.
- Autostart: LaunchAgent em `~/Library/LaunchAgents`.
- Janela: `pywebview` usa o WebKit do sistema.
- Indicador: só o orb clássico por enquanto (as partículas pedem alfa por pixel, feito só no
  Windows); o estilo escolhido em Configurações fica guardado para quando chegar.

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
- Janela: `pywebview` com backend GTK ou Qt; orb e overlay precisam do Tk (`python3-tk`).
- Indicador: só o orb clássico por enquanto, como no macOS.

## Matriz de dispositivos

| Dispositivo | Detecção | dtype | Observação |
|---|---|---|---|
| CUDA | `torch.cuda.is_available()` | float16 | NVIDIA |
| XPU | `torch.xpu.is_available()` | float16 | Intel Arc/oneAPI (config atual) |
| MPS | `torch.backends.mps.is_available()` | float32 | Apple Metal |
| CPU | fallback | float32 | mais lento |

Force CPU com `WISPRFLOW_FORCE_CPU=1`.
