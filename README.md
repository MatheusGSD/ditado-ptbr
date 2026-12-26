# Ditado

Ditado por voz em **português** para **Windows**. Segure um atalho, fale e solte: o texto
aparece onde o cursor estiver, em qualquer programa. A voz é transcrita no seu computador.

> Projeto independente, inspirado no Wispr Flow e sem vínculo com a Wispr.

> **A versão em Python mudou de lugar.** Até dezembro de 2026 este repositório trazia outro
> app, em Python (pacote `wisprflow`), com treino adaptativo e suporte experimental a macOS e
> Linux. Ele continua na tag [`python-final`](../../tree/python-final). Os dados de um app não
> são importados pelo outro.

## O que faz

- **Segurar para falar** (`Ctrl+Win`) ou **mãos livres** (`Ctrl+Win+Espaço`). Os atalhos podem
  ser trocados nas Configurações.
- **Revisão por IA, opcional:** servidor seu (vLLM, Ollama, LM Studio, llama.cpp) ou serviço
  externo (OpenRouter, Anthropic, OpenAI, Groq), com a sua chave. Vem desligada.
- **Dicionário, textos prontos, estilos por tipo de programa e transformações** do texto
  selecionado.
- **Reuniões:** transcreve o microfone e o som do computador.
- **Laboratório:** compara os modelos de voz e de IA no seu computador.

## Modelos de voz

O app baixa o que você escolher em "Voz e IA", com 0,5 a 0,8 GB cada:

| Modelo | Idiomas |
|---|---|
| Whisper PT-BR (padrão) e a versão de alta precisão | Português |
| Whisper Turbo | 99 |
| Cohere Transcribe 2 Nano | 14 |
| Parakeet v3 | 25 |

Também dá para procurar outros no Hugging Face ou usar um servidor de voz compatível com a API
da OpenAI. O app roda na placa de vídeo (Vulkan) ou no processador.

## Compilar

Precisa de Windows 10 (1809) ou mais novo, 64 bits, e do [Rust](https://rustup.rs) com as
ferramentas de C++ do Visual Studio.

```powershell
git clone https://github.com/MatheusGSD/ditado-ptbr.git
cd ditado-ptbr
cargo run --release --locked
```

Para gerar o instalador (precisa também do [Inno Setup 6](https://jrsoftware.org/isinfo.php)):

```powershell
powershell -ExecutionPolicy Bypass -File instalador\montar.ps1
```

Ele sai em `instalador\saida\` e instala sem pedir Administrador.

As bibliotecas dos motores de voz já vêm em `vendor/`. As `voz_*.dll` são compiladas do
[whisper.cpp](https://github.com/ggml-org/whisper.cpp) por `native/build.ps1`; as de
`vendor/transcribe` vêm da versão 0.6.0 do
[transcribe.cpp](https://github.com/handy-computer/transcribe.cpp).

## Privacidade

- Com o modelo local, **o áudio não sai do computador**. Se você configurar um servidor de voz,
  o áudio vai para ele.
- Com a revisão por um serviço externo ligada, **o texto** vai para o serviço escolhido.
- Histórico e áudio ficam em `%LOCALAPPDATA%\Ditado`, sem criptografia. O áudio é apagado depois
  de 14 dias. Nas Configurações dá para guardar por 24 horas ou não guardar nada.
- As chaves de API são cifradas pelo Windows para a sua conta.

Veja também [SECURITY.md](SECURITY.md). Próximos passos: [BACKLOG.md](BACKLOG.md).

## Licença

[MIT](LICENSE). Componentes de terceiros em [instalador/LICENCAS.txt](instalador/LICENCAS.txt).
Os modelos são baixados à parte e têm licença própria.
