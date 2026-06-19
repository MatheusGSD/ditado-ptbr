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

Na primeira execução, o modelo (~1,5 GB) é baixado automaticamente e cacheado pelo
Hugging Face. Para pré-baixar e evitar rate-limits:

```bash
huggingface-cli login   # uma vez
python -c "from huggingface_hub import snapshot_download; snapshot_download('freds0/distil-whisper-large-v3-ptbr')"
```

## Uso

```bash
wisprflow        # inicia o app (bandeja do sistema)
# equivalente: python -m wisprflow
```

1. Um ícone cinza aparece na bandeja do sistema.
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

### Iniciar junto com o sistema

```bash
wisprflow-autostart            # instala (schtasks/launchd/XDG conforme o SO)
wisprflow-autostart --remove   # remove
```

---

## Treino adaptativo

O app salva cada transcrição em `dataset/` e pode aprender com seus erros recorrentes:

```bash
wisprflow-read-aloud   # sessão de leitura guiada (coleta áudio rotulado)
wisprflow-generate     # gera frases focadas nas palavras que você mais erra (OpenRouter)
wisprflow-train        # fine-tuning de um adapter LoRA; recarregado no próximo start
```

A geração de frases usa OpenRouter (Gemini Flash). Copie `.env.example` para `.env` e
defina `OPENROUTER_API_KEY`. Sem isso, apenas a geração falha — o ditado funciona normal.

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
├─ autostart.py     # autostart por SO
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
