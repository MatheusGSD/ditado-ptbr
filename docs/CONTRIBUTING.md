# Contribuindo

Relatos de uso em outros ambientes (macOS, Linux, NVIDIA, só CPU) são a contribuição mais
útil agora. Para mudar código: abra uma issue antes se a mudança for grande, faça um fork,
parta da branch `develop` e abra o PR para ela. Nunca inclua ditados reais, áudio ou chaves em
issues, testes ou exemplos. Falhas de segurança: [SECURITY.md](../SECURITY.md).

## Ambiente

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Unix: source .venv/bin/activate
pip install -e ".[training,dev]"
```

Python 3.11 ou mais novo (`requires-python`). O 3.10 nunca foi testado; para declará-lo de
novo, inclua-o antes no CI.

## Qualidade

```bash
ruff check .            # lint
ruff format .           # formata (ou --check no CI)
pytest                  # testes
```

O CI (`.github/workflows/ci.yml`) roda lint + testes em Ubuntu, Windows e macOS nos Pythons
3.11 e 3.12, e no Windows também no 3.14, o Python do ambiente de uso. Os testes cobrem apenas
lógica pura (histórico e concorrência entre processos, entrega do ditado, pipeline de ditado,
polimento e sessão de ditado com adaptadores falsos, comandos, dicionário, preferências,
seleção de dispositivo) — **não** baixam o modelo nem abrem áudio, teclado ou clipboard de
verdade. Teste que lê ou grava arquivos usa a fixture `data_dir` (`tests/conftest.py`), que
aponta o `DATA_DIR` para uma pasta temporária. Um teste local em Windows não comprova suporte
nos três SOs.

`.github/workflows/modelos.yml` roda toda segunda o `bench/check_models.py --strict` contra o
catálogo público do OpenRouter (sem chave). Ele falha só se um modelo em uso sumir ou estiver
para expirar; versão mais nova aparece no resumo — rode o bench correspondente antes de trocar
um padrão.

## Reprodutibilidade

`python bench/baseline_report.py` grava um retrato do ambiente (versões, commit, revisão e
SHA-256 dos pesos do ASR, dispositivo, configuração de modelos, telemetria) em
`bench/results/`. Rode antes de trocar modelo, dependência ou armazenamento.

Combinação conhecida (24/09/2026, Windows 11 + Intel Arc 140V/XPU):

| Componente | Versão |
|---|---|
| Python | 3.14.0 |
| torch | 2.12.1+xpu |
| transformers / huggingface-hub / peft | 5.4.0 / 1.8.0 / 0.19.1 |
| pywebview / pythonnet | 6.2.1 / 3.1.0 |
| silero-vad / portalocker | 6.2.1 / 4.4.0 |
| ASR `freds0/distil-whisper-large-v3-ptbr` | revisão `3edf997e` |

Atualize dependências por necessidade comprovada, primeiro num ambiente isolado (venv
separado), e registre um baseline novo depois.

## Convenções

- Strings voltadas ao usuário em **PT-BR**.
- `torch` e libs pesadas (`pynput`) são importadas **lazy**, dentro das funções, para
  manter os imports baratos e o CI headless.
- Sem pinagem de versão nas dependências — exceto o `ruff`, fixado no extra `dev` para o
  `ruff format --check` local e o do CI concordarem.
- A fonte da verdade das dependências é o `pyproject.toml`; o `requirements.txt` só
  aponta para ele.
- Código específico de SO mora em `wisprflow/platform/` — não espalhe `if sys.platform`
  pelo resto do código.
- Constantes em `wisprflow/config.py`; onde cada arquivo fica sob o `DATA_DIR`, em
  `wisprflow/datadir.py`; carregamento de modelos HF (`load_pretrained`) e inferência, em
  `wisprflow/model.py`. Evite duplicar essas rotinas.
- O histórico (`metadata.jsonl`) só é lido e gravado via `wisprflow.storage.HistoryStore`, e
  as regras de uma entrada ficam em `wisprflow.history`; as preferências, via
  `wisprflow.settings`; o canal bandeja↔janela (estado do app, locks, comandos), via
  `wisprflow.ipc`.

## Adicionando suporte a outra tecla de atalho

Edite `_build_key_map()` em `src/wisprflow/platform/hotkey.py` e documente o nome no
`config.HOTKEY`.
