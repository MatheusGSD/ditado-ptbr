# wisprflow-ptbr

Experimentos de transcrição de voz em português usando o modelo [wav2vec2-large-xlsr-53-portuguese](https://huggingface.co/jonatasgrosman/wav2vec2-large-xlsr-53-portuguese), com um clone local do Wisprflow para Windows.

## Wisprflow Local (`wisprflow_local.py`)

App de ditado por voz para Windows. Funciona em qualquer aplicativo — segure uma tecla para gravar, solte para transcrever e colar o texto onde o cursor estiver.

### Requisitos

- Windows 10/11
- Python 3.11+
- GPU NVIDIA recomendada (funciona em CPU, mais lento)
- PowerShell ou terminal **como Administrador** (necessário para hook global de teclado)

### Instalação

```powershell
pip install -r requirements.txt
```

Na primeira execução, o modelo (~1,3 GB) é baixado automaticamente e cacheado pelo Hugging Face.

### Uso

```powershell
# Execute como Administrador
python wisprflow_local.py
```

1. Ícone cinza aparece na bandeja do sistema (verifique o overflow `^` perto do relógio)
2. **Segure `Right Ctrl`** → ícone fica vermelho, microfone ativa
3. Fale em português
4. **Solte `Right Ctrl`** → transcrição (~0,4s com GPU) e o texto é colado automaticamente

Para fechar: clique direito no ícone → **Sair**.

Para trocar a tecla, edite a constante `HOTKEY` no topo do arquivo (nomes aceitos pelo [keyboard](https://github.com/boppreh/keyboard#keyboard.on_press_key)).

---

## Scripts de referência

| Script | Descrição |
|---|---|
| `transcribe.py` | Transcreve um arquivo `.wav` direto pelo terminal |
| `test_pipeline.py` | O mesmo usando a API de alto nível do `transformers` |
| `mic_test.py` | Gravação interativa pelo microfone (ENTER para iniciar/parar) |

```powershell
python transcribe.py audio.wav
python test_pipeline.py audio.wav
python mic_test.py
```
