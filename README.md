# Wisprflow PT-BR

Ditado por voz em **português** com o modelo
[`freds0/distil-whisper-large-v3-ptbr`](https://huggingface.co/freds0/distil-whisper-large-v3-ptbr).
Funciona em **qualquer aplicativo**: segure uma tecla para gravar, solte para transcrever
e o texto é colado onde o cursor estiver — um clone local do Wisprflow.

Roda em **Windows, macOS e Linux**, em **GPU** (NVIDIA/CUDA, Intel Arc/XPU, Apple/MPS) ou
**CPU** (mais lento). Inclui um pipeline de treino adaptativo que aprende com seus erros.

---

## Requisitos

- Python 3.10+
- Microfone
- GPU recomendada (funciona em CPU, porém mais lento)
- Permissões por SO (ver [Plataformas](docs/PLATFORMS.md)):
  - **Windows**: rode como Administrador (hook global de teclado)
  - **macOS**: conceda Acessibilidade/Input Monitoring ao terminal/app
  - **Linux**: X11 (Wayland tem suporte limitado) + `xclip`/`xsel` para o clipboard

## Instalação

```bash
# clone e entre na pasta, então:
pip install -e .              # só o app de ditado
pip install -e .[training]    # + pipeline de treino adaptativo
pip install -e .[training,dev]  # + ferramentas de desenvolvimento (ruff, pytest)
```

Na primeira execução, o modelo (~3 GB) é baixado automaticamente e cacheado pelo
Hugging Face — a janela mostra o progresso do download e, nos inícios seguintes, o do
carregamento. Para pré-baixar e evitar rate-limits:

```bash
huggingface-cli login   # uma vez
python -c "from huggingface_hub import snapshot_download; snapshot_download('freds0/distil-whisper-large-v3-ptbr', allow_patterns=['*.json', '*.txt', 'model.safetensors'])"
```

`allow_patterns` baixa só o necessário: o repositório também traz sobras do treino do
autor (`model_1.safetensors` + `optimizer.bin`, ~7 GB) que o app não usa.

## Uso

```bash
wisprflow        # inicia o app (bandeja do sistema)
# equivalente: python -m wisprflow
```

1. Um ícone de **microfone** (azul) aparece na bandeja do sistema.
2. **Segure `Right Ctrl`** → o ícone fica vermelho, uma barra **● ouvindo** aparece no rodapé
   e o microfone ativa.
3. Fale em português.
4. **Solte `Right Ctrl`** → a barra some e o texto é transcrito e colado automaticamente.

Para sair: clique com o botão direito no ícone → **Sair**.

Para trocar a tecla, defina a variável de ambiente `WISPRFLOW_HOTKEY` (ex.: `right shift`,
`f9`, `ctrl`) — veja os nomes aceitos em `src/wisprflow/platform/hotkey.py`.

### Forçar CPU

```bash
WISPRFLOW_FORCE_CPU=1 wisprflow     # macOS/Linux
set WISPRFLOW_FORCE_CPU=1 && wisprflow   # Windows (cmd)
```

### Abrir por um ícone

Cria um atalho clicável (Área de Trabalho + Menu Iniciar) para abrir o app sem terminal:

```bash
wisprflow-launcher            # cria o atalho (.lnk no Windows; .command/.desktop no mac/Linux)
wisprflow-launcher --remove   # remove
```

> **Windows:** o atalho abre **como Administrador** (dispara o UAC) — sem elevação o hook
> global de teclado não captura as teclas. Numa conta de administrador (caso comum) o
> `pip install -e .` é enxergado pelo processo elevado. Numa conta de **usuário padrão**,
> instale o pacote *system-wide* (como admin), senão o atalho elevado não encontra o módulo.
> Os atalhos macOS/Linux são *best-effort* (não testados neste repo).

### Iniciar junto com o sistema

```bash
wisprflow-autostart            # instala (schtasks/launchd/XDG conforme o SO)
wisprflow-autostart --remove   # remove
```

---

## Polimento por LLM (opcional)

Uma etapa **opcional** limpa a transcrição antes de colar: remove cacoetes ("é…", "tipo",
"né"), corrige pontuação e gramática, preservando o sentido e o registro. Ex.:
*"ãã então manda pro joão que a reunião foi cancelada"* → *"Avise o João que a reunião foi
cancelada."*

- Ative em **Configurações → Polimento por LLM** (desligado por padrão → o ditado segue
  **100% offline** sem ele).
- Provedor atual: **OpenRouter**. Informe a chave (`OPENROUTER_API_KEY`, do `.env` ou no campo
  da janela) e escolha um modelo leve — padrão `google/gemma-3-4b-it`.
- Se o LLM falhar (sem chave, offline, timeout), o texto **cru** é colado mesmo assim — o
  polimento nunca trava o ditado.
- O texto polido é guardado junto do áudio (campo `polished`) para alimentar o treino futuro,
  sem virar "verdade" de treino automaticamente.
- A chave fica em **texto plano** localmente (no `.env` ou em `settings.json` na pasta de dados).
  Se essa pasta estiver sincronizada (OneDrive/Dropbox), prefira a variável de ambiente
  `OPENROUTER_API_KEY` a digitar a chave no campo da janela.

---

## Treino adaptativo

O app salva cada transcrição em `dataset/` e pode aprender com seus erros recorrentes:

```bash
wisprflow-read-aloud   # sessão de leitura guiada (coleta áudio rotulado)
wisprflow-generate     # gera frases focadas nas palavras que você mais erra (OpenRouter)
wisprflow-train        # fine-tuning de um adapter LoRA; recarregado no próximo start
```

A geração de frases usa OpenRouter (padrão `google/gemini-3.5-flash-lite`). Copie
`.env.example` para `.env` e defina `OPENROUTER_API_KEY`. Sem isso, apenas a geração
falha — o ditado funciona normal. Se o seu `.env` antigo fixa
`OPENROUTER_MODEL=google/gemini-2.0-flash-001`, apague essa linha: o modelo saiu do ar.

Os comandos acima também estão acessíveis pelo menu da bandeja.

---

## Empacotar como executável

```bash
pip install -e .[build]
python scripts/build.py          # → dist/WisprflowLocal/
```

> O executável é **somente ditado**. O pipeline de treino adaptativo (sessão de leitura,
> geração de frases, fine-tuning) requer instalação via `pip` + os comandos `wisprflow-*` —
> esses itens não aparecem no menu da bandeja do `.exe`.

---

## Estrutura do projeto

```
src/wisprflow/
├─ config.py        # constantes, paths e seleção de dispositivo (CUDA/XPU/MPS/CPU)
├─ model.py         # carregamento + transcrição do Whisper (compartilhado)
├─ app.py           # WisprApp: bandeja + atalho + worker de transcrição
├─ icon.py          # glifo de microfone (bandeja + .ico do .exe + atalho)
├─ autostart.py     # autostart por SO
├─ launcher.py      # atalho clicável p/ abrir o app (elevado no Windows)
├─ platform/        # integração com o SO: hotkey, clipboard, terminal, log
└─ training/        # coleta, análise de erros, geração de frases, leitura, fine-tuning
```

Mais detalhes em [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
Variáveis de ambiente úteis: `WISPRFLOW_HOTKEY`, `WISPRFLOW_FORCE_CPU`,
`WISPRFLOW_DATA_DIR`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`.

## Desenvolvimento

```bash
pip install -e .[training,dev]
ruff check . && ruff format --check .
pytest
```

Veja [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md).
