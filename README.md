# Ditado PT-BR

Ditado por voz em **português** que roda na sua máquina. Segure uma tecla, fale, solte: o
texto é transcrito pelo
[`freds0/distil-whisper-large-v3-ptbr`](https://huggingface.co/freds0/distil-whisper-large-v3-ptbr)
e colado onde o cursor estiver, em **qualquer aplicativo**.

Tem uma janela de Histórico e Configurações, um indicador flutuante, modo mãos-livres,
comandos de voz, dicionário pessoal, snippets, polimento opcional por LLM e um pipeline de
treino adaptativo que aprende com seus erros.

> Projeto independente, inspirado na Wispr Flow. Não tem vínculo com a Wispr nem usa código
> ou serviços dela. O pacote e os comandos ainda se chamam `wisprflow`, o nome antigo do
> projeto.

### O que já foi testado

| Ambiente | Situação |
|---|---|
| Windows 11 + Intel Arc (XPU) | Em uso diário |
| Windows em CPU | Transcreve certo, mas devagar: 9,4 s de fala levaram 9,4 s num notebook (dez/2026) |
| Windows + NVIDIA (CUDA) | Implementado, nunca testado |
| macOS e Linux | Os testes automáticos passam, mas o app nunca foi usado de verdade neles |

Testou num ambiente diferente? Abra uma issue contando como foi, mesmo que tenha dado certo.

---

## Requisitos

- Python 3.11+ (usado no dia a dia: 3.14 no Windows)
- Microfone
- ~3 GB livres para o modelo, além das bibliotecas
- GPU recomendada (funciona em CPU, porém mais lento)
- Permissões por SO (ver [Plataformas](docs/PLATFORMS.md)):
  - **Windows**: nenhuma. Só rode como Administrador se for ditar em janelas que também
    rodam como Administrador
  - **macOS**: conceda Acessibilidade/Input Monitoring ao terminal/app
  - **Linux**: X11 (Wayland tem suporte limitado) + `xclip`/`xsel` para o clipboard

## Instalação

```bash
git clone https://github.com/MatheusGSD/ditado-ptbr.git
cd ditado-ptbr
python -m venv .venv
# Windows: .venv\Scripts\activate   |   macOS/Linux: source .venv/bin/activate
pip install -e .
```

**Com GPU no Windows**, instale antes o PyTorch da sua placa: o `pip` comum traz a versão só
de CPU. Escolha o comando em
[pytorch.org/get-started](https://pytorch.org/get-started/locally/) (CUDA para NVIDIA). Para
Intel Arc: `pip install torch --index-url https://download.pytorch.org/whl/xpu`.

Extras opcionais: `pip install -e ".[training]"` (treino adaptativo) e
`pip install -e ".[training,dev]"` (também `ruff` e `pytest`).

Na primeira execução, o modelo (~3 GB) é baixado automaticamente e cacheado pelo
Hugging Face — a janela mostra o progresso do download e, nos inícios seguintes, o do
carregamento. Para pré-baixar e evitar rate-limits:

```bash
hf auth login   # uma vez
python -c "from huggingface_hub import snapshot_download; snapshot_download('freds0/distil-whisper-large-v3-ptbr', allow_patterns=['*.json', '*.txt', 'model.safetensors'])"
```

**Rede corporativa?** Algumas bloqueiam o `huggingface.co` (erro 403). Baixe o modelo em outra
rede, ou copie de quem já tem a pasta `models--freds0--distil-whisper-large-v3-ptbr` de
`~/.cache/huggingface/hub` (no Windows, `%USERPROFILE%\.cache\huggingface\hub`) para o mesmo
lugar na sua máquina. Com o modelo no cache, o app não precisa mais de rede.

`allow_patterns` baixa só o necessário: o repositório também traz sobras do treino do
autor (`model_1.safetensors` + `optimizer.bin`, ~7 GB) que o app não usa.

## Uso

```bash
wisprflow        # inicia o app (bandeja + janela)
# equivalente: python -m wisprflow
```

1. Um ícone de **microfone** aparece na bandeja e a janela abre no Histórico.
2. **Segure `Right Ctrl`** e fale. O widget flutuante (orb) muda de cor e mostra uma prévia
   do texto enquanto você fala.
3. **Solte** → o texto é transcrito e colado onde o cursor estiver.

Para sair: botão direito no ícone da bandeja → **Sair** (fecha a janela junto).

- **Atalho:** troque em Configurações → Atalho; vale na hora, sem reiniciar. A variável
  `WISPRFLOW_HOTKEY` (ex.: `right shift`, `f9`) define só o valor inicial.
- **Mãos-livres:** clique no orb (ou "Modo mãos-livres" na bandeja). Fale e pause: cada frase
  é colada sozinha. Clique de novo para parar.
- **Comandos de voz:** "novo parágrafo" e "nova linha" no meio do ditado viram quebras;
  "Parágrafo." dito sozinho insere uma quebra de parágrafo; "apaga isso" ou "desfazer" ditos
  sozinhos enviam Ctrl+Z (Cmd+Z no macOS). Junto com outras palavras, "apaga isso" é texto
  comum.
- **Dicionário pessoal:** nomes e jargão com a grafia certa (substituição sempre ligada e
  offline); o Histórico sugere termos a partir das suas correções.
- **Snippets:** um gatilho falado cola um texto pronto (ex.: sua assinatura).
- **Histórico:** mostra o texto que foi colado e, no botão de versões, o original, o polido e
  o final. Se a colagem falhar, o ditado fica salvo com o selo "Não colado" e o botão
  "Tentar colar novamente" — o app nunca recola sozinho. "Corrigir" edita a transcrição
  original, que é o que treina o modelo.
- **Bandeja:** Histórico, Configurações, **Modo de ditado** (Rápido ou Com polimento),
  **Copiar último ditado**, Modo mãos-livres e, na instalação via pip, os itens de treino.

### Forçar CPU

```bash
WISPRFLOW_FORCE_CPU=1 wisprflow     # macOS/Linux
set WISPRFLOW_FORCE_CPU=1 && wisprflow   # Windows (cmd)
```

Ou escolha o processamento em Configurações (vale ao reiniciar o app).

### Abrir por um ícone

Cria um atalho clicável (Área de Trabalho + Menu Iniciar) para abrir o app sem terminal:

```bash
wisprflow-launcher            # cria o atalho (.lnk no Windows; .command/.desktop no mac/Linux)
wisprflow-launcher --remove   # remove
```

> **Windows:** o atalho abre o app **sem elevação**. Se você dita também em janelas abertas
> como Administrador, crie-o com `wisprflow-launcher --admin` (o Windows pergunta a cada
> abertura). Numa conta de **usuário padrão**, o `--admin` pede o pacote instalado
> *system-wide* (como admin), senão o atalho elevado não encontra o módulo.
> Os atalhos macOS/Linux são *best-effort* (não testados neste repo).
>
> Os atalhos criados até a 0.3.0 abriam sempre como Administrador: rode `wisprflow-launcher`
> de novo para trocá-los.

### Iniciar junto com o sistema

```bash
wisprflow-autostart            # instala (pasta Inicializar/launchd/XDG conforme o SO)
wisprflow-autostart --remove   # remove
```

No autostart o app sobe só na bandeja, sem abrir a janela. No Windows ele inicia sem elevação
e não pede Administrador para instalar; para iniciar elevado, veja o `--admin` em
[Plataformas](docs/PLATFORMS.md#windows). Também dá para ligar em Configurações → Iniciar com
o sistema.

---

## Privacidade

- **Transcrição local.** O áudio nunca sai da máquina. A internet é usada para baixar o modelo
  no primeiro uso.
- **O polimento na nuvem envia o texto** de cada ditado ao provedor escolhido (OpenRouter ou
  Anthropic). Vem desligado; com ele ligado, a janela mostra para onde o texto vai.
- **A geração de frases de treino** (`wisprflow-generate`, opcional) envia ao OpenRouter as
  palavras que você mais erra.
- **O app guarda o que você dita.** Cada ditado fica salvo com o áudio, sem criptografia, na
  pasta de dados (Configurações mostra onde, com o botão para abrir). Você pode excluir um ditado
  ou apagar tudo. Não dite senhas.
- **Sem telemetria externa.** Os tempos medidos ficam só no seu histórico.

Limites conhecidos e como relatar uma falha: [SECURITY.md](SECURITY.md).

---

## Polimento por LLM (opcional)

Uma etapa **opcional** limpa a transcrição antes de colar: remove cacoetes ("é…", "tipo",
"né"), corrige pontuação e gramática, preservando as palavras, o sentido e o registro. Ex.:
*"ãã então tipo a gente precisa marcar a reunião né pra semana que vem"* → *"Então, a gente
precisa marcar a reunião para a semana que vem."*

- **Desligado por padrão**: sem ele, o ditado é 100% offline. Ligue em Configurações →
  Polimento por LLM ou pela bandeja em **Modo de ditado**; vale no próximo ditado.
- Quatro provedores:
  - **OpenRouter** (nuvem, padrão `google/gemini-3.1-flash-lite`, escolhido por benchmark):
    precisa da chave `OPENROUTER_API_KEY` (`.env` ou campo da janela). Na nuvem, o polimento
    leva cerca de 1,5 s.
  - **Anthropic** (nuvem, padrão `claude-haiku-5-5`): a API da Anthropic direto, com a
    chave `ANTHROPIC_API_KEY` (`.env` ou campo da janela).
  - **Servidor local** (offline): qualquer servidor compatível com a API da OpenAI na
    máquina (Ollama, llama-server), sem chave.
  - **Embarcado** (offline): um modelo do Hugging Face carregado dentro do app, como o
    Whisper (padrão `Qwen/Qwen2.5-1.5B-Instruct`).
- Se o LLM falhar, demorar além do prazo (4 s na nuvem, 30 s no local), responder algo
  desproporcional ou engolir um comando de voz, o texto **sem polimento** é colado — o
  polimento nunca trava o ditado. Cada ditado registra o modo, o modelo e o motivo de um
  fallback; o rodapé do Histórico separa a latência por modo e a do polimento por
  provedor · modelo.
- O texto polido é guardado junto do áudio (campo `polished`) para alimentar o treino futuro,
  sem virar "verdade" de treino automaticamente.
- A chave fica em **texto plano** localmente (no `.env` ou em `settings.json` na pasta de dados).
  Se essa pasta estiver sincronizada (OneDrive/Dropbox), prefira a variável de ambiente
  `OPENROUTER_API_KEY` a digitar a chave no campo da janela.

---

## Treino adaptativo

O app salva cada ditado na pasta de dados e pode aprender com seus erros recorrentes:

```bash
wisprflow-read-aloud   # sessão de leitura guiada (coleta áudio rotulado)
wisprflow-generate     # gera frases focadas nas palavras que você mais erra (OpenRouter)
wisprflow-train        # fine-tuning de um adapter LoRA; recarregado no próximo start
```

A geração de frases usa OpenRouter (padrão `google/gemini-3.5-flash-lite`). Copie
`.env.example` para `.env` e defina `OPENROUTER_API_KEY`. Sem isso, apenas a geração
falha — o ditado funciona normal. Se o seu `.env` antigo fixa
`OPENROUTER_MODEL=google/gemini-2.0-flash-001`, apague essa linha: o modelo saiu do ar.
Modelos de nuvem são lançados e aposentados o tempo todo: `python bench/check_models.py`
confere todos os IDs em uso contra o catálogo do OpenRouter.

Os comandos acima também estão acessíveis pelo menu da bandeja.

---

## Empacotar como executável

```bash
pip install -e ".[build]"
python scripts/build.py          # → dist/WisprflowLocal/
```

> O executável é **somente ditado**. O pipeline de treino adaptativo (sessão de leitura,
> geração de frases, fine-tuning) requer instalação via `pip` + os comandos `wisprflow-*` —
> esses itens não aparecem no menu da bandeja do `.exe`.

---

## Estrutura do projeto

```
src/wisprflow/
├─ config.py        # constantes, DATA_DIR e seleção de dispositivo (CUDA/XPU/MPS/CPU)
├─ datadir.py       # onde fica cada arquivo da pasta de dados + leitura/gravação de JSON
├─ settings.py      # preferências (settings.json) compartilhadas por bandeja e janela
├─ ipc.py           # canal bandeja↔janela: estado do app, presença, comandos
├─ model.py         # carregador de modelos do Hugging Face + transcrição do Whisper
├─ app.py           # WisprApp: liga bandeja, atalho, orb, sessão e worker
├─ session.py       # sessão de ditado: push-to-talk, mãos-livres e prévia ao vivo
├─ pipeline.py      # pipeline de ditado: comando > snippet > polimento/dicionário
├─ polish.py        # provedor de polimento (nuvem ou servidor local via HTTP)
├─ polish_local.py  # polimento embarcado (modelo HF dentro do app)
├─ history.py       # regras da entrada do histórico (versões, entrega)
├─ storage.py       # histórico (metadata.jsonl + áudios) com lock entre processos
├─ commands.py      # comandos de voz  ·  snippets.py: gatilho → texto pronto
├─ dictionary.py    # dicionário pessoal + sugestões a partir das correções
├─ vad.py           # segmentação do mãos-livres (Silero)
├─ telemetry.py     # agrega a latência por modo e por provedor · modelo
├─ ui/              # janela (pywebview): Histórico, Configurações, Dicionário, Snippets
├─ platform/        # integração com o SO: atalho, clipboard, orb, terminal, log
└─ training/        # coleta, análise de erros, geração de frases, leitura, fine-tuning
```

Mais detalhes em [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
Variáveis de ambiente úteis: `WISPRFLOW_HOTKEY`, `WISPRFLOW_FORCE_CPU`,
`WISPRFLOW_DATA_DIR`, `OPENROUTER_API_KEY`, `OPENROUTER_MODEL`, `ANTHROPIC_API_KEY`.

## Desenvolvimento

```bash
pip install -e ".[training,dev]"
ruff check . && ruff format --check .
pytest
```

Benchmarks e ferramentas de avaliação ficam em [`bench/`](bench/README.md), fora do produto.
Veja [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md).

## Licença

[MIT](LICENSE). Os modelos são baixados à parte e têm licença própria:
[`freds0/distil-whisper-large-v3-ptbr`](https://huggingface.co/freds0/distil-whisper-large-v3-ptbr)
(MIT), [Silero VAD](https://github.com/snakers4/silero-vad) (MIT) e, se você usar o polimento
embarcado, [`Qwen2.5-1.5B-Instruct`](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct)
(Apache 2.0). `pynput` e `pystray` são LGPLv3: considere isso antes de redistribuir o
executável empacotado.
