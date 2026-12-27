# Ditado

Ditado por voz em **português** para **Windows**. Segure um atalho, fale e solte: o texto
aparece onde o cursor estiver, em qualquer programa. A voz é transcrita no seu computador.

> Projeto independente, inspirado no Wispr Flow e sem vínculo com a Wispr.

## Instalar

Não precisa saber programar nem ter senha de Administrador.

1. **[Baixe o instalador](https://github.com/MatheusGSD/ditado-ptbr/releases/latest)**: na página
   que abrir, em *Assets*, clique no arquivo `Instalar-Ditado-….exe`.
2. **Abra o arquivo baixado** e siga as telas. O instalador não é assinado, então o Windows pode
   mostrar "O Windows protegeu o computador". Nesse caso, clique em **Mais informações** e depois
   em **Executar assim mesmo**.
3. **Baixe um modelo de voz.** No Ditado, abra **Voz e IA** e clique em **Baixar** no *Whisper
   PT-BR* (538 MB). É só na primeira vez; depois, o ditado funciona sem internet.
4. **Dite.** Clique onde quer escrever, segure `Ctrl+Win`, fale e solte.

**Precisa de:** Windows 10 (1809) ou mais novo, 64 bits, e um microfone. Uma placa de vídeo com
Vulkan deixa a transcrição bem mais rápida; sem ela, cada frase pode levar vários segundos.

- **Abrir junto com o Windows:** ligue em Configurações.
- **Atualizar:** feche o Ditado (botão direito no ícone perto do relógio → **Sair**) e abra o
  instalador novo. O histórico e as configurações continuam.
- **Desinstalar:** Configurações do Windows → Aplicativos → Ditado. Ele pergunta se você também
  quer apagar o histórico e os modelos baixados.
- **Algo deu errado?** [Conte o que aconteceu](https://github.com/MatheusGSD/ditado-ptbr/issues/new/choose).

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

## Compilar o código

Só para quem quer mexer no programa. Precisa de Windows 10 (1809) ou mais novo, 64 bits, e do [Rust](https://rustup.rs) com as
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

## Versão antiga, em Python

Até dezembro de 2026 este repositório trazia outro app, em Python (pacote `wisprflow`), com
treino adaptativo e suporte experimental a macOS e Linux. Ele continua na tag
[`python-final`](https://github.com/MatheusGSD/ditado-ptbr/tree/python-final). Os dados de um app
não são importados pelo outro.

## Licença

[MIT](LICENSE). Componentes de terceiros em [instalador/LICENCAS.txt](instalador/LICENCAS.txt).
Os modelos são baixados à parte e têm licença própria.
