# Contribuindo

## Ambiente

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate   |   Unix: source .venv/bin/activate
pip install -e .[training,dev]
```

## Qualidade

```bash
ruff check .            # lint
ruff format .           # formata (ou --check no CI)
pytest                  # testes
```

O CI (`.github/workflows/ci.yml`) roda lint + testes em Ubuntu, Windows e macOS, nos
Pythons 3.11 e 3.12. Os testes cobrem apenas lógica pura (análise de erros, coleta de
dados, fila de frases, seleção de dispositivo) — **não** baixam o modelo nem abrem áudio.

## Convenções

- Strings voltadas ao usuário em **PT-BR**.
- `torch` e libs pesadas (`pynput`) são importadas **lazy**, dentro das funções, para
  manter os imports baratos e o CI headless.
- Sem pinagem de versão nas dependências.
- A fonte da verdade das dependências é o `pyproject.toml`; o `requirements.txt` só
  aponta para ele.
- Código específico de SO mora em `wisprflow/platform/` — não espalhe `if sys.platform`
  pelo resto do código.
- Constantes e paths em `wisprflow/config.py`; carregamento/inferência do modelo em
  `wisprflow/model.py`. Evite duplicar essas rotinas.

## Adicionando suporte a outra tecla de atalho

Edite `_build_key_map()` em `src/wisprflow/platform/hotkey.py` e documente o nome no
`config.HOTKEY`.
