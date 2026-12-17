# Changelog

Mudanças relevantes para quem usa o app. Formato
[Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/); versões
[SemVer](https://semver.org/lang/pt-BR/) (antes da 1.0, uma versão menor pode mudar
comportamento). Termos como definidos em [GLOSSARY.md](GLOSSARY.md).

## [Não lançado]

### Novidades

- **Indicador de partículas** (issue #16): ao segurar o atalho ou ligar o mãos-livres,
  dezenas de pontos surgem perto do indicador e se juntam nele; a voz os espalha, presos a um
  ponto gravitacional; no processamento giram e mudam de cor por etapa (transcrevendo →
  polindo → colado) e depois se dispersam. Em repouso sobra uma semente de 5 pontos, que
  continua arrastável e clicável.
- **Configurações → Indicador**: estilo (Gravidade, Órbitas, Membrana ou Orb clássico), cor
  (Neutra, Discreta, Viva), tamanho e quantidade de pontos, reação à voz e gravidade. Vale na
  hora, sem reiniciar.
- **Polimento pela Anthropic**: quarto provedor do polimento, com o Claude Haiku 5.5 pela
  API da Anthropic (Configurações → Polimento por LLM → Anthropic; chave própria, pelo
  campo da janela ou `ANTHROPIC_API_KEY`). O padrão continua o OpenRouter com
  `google/gemini-3.1-flash-lite`: no bench do corpus os dois empataram em qualidade, com
  o Haiku cerca de 19% mais rápido.

### Mudanças

- No Windows o indicador ganhou borda suave e fica nítido em telas com escala de 125–200 %. O
  orb clássico continua disponível, e é o único estilo no macOS e no Linux por enquanto.
- **Windows sem elevação por padrão.** O atalho do `wisprflow-launcher` não abre mais como
  Administrador, e "Iniciar com o sistema" virou um atalho na pasta Inicializar, que qualquer
  conta liga pela janela. Para ditar em janelas elevadas, use `--admin` nos dois comandos.
  **Quem já usava:** rode `wisprflow-launcher` de novo para trocar o atalho e
  `wisprflow-autostart` para trocar a tarefa antiga; nesta, o Windows pede Administrador uma
  última vez.

### Correções

- O polimento não cola mais uma resposta "de assistente" do tamanho do ditado: se a maior
  parte das palavras da resposta não veio do ditado, o texto sai sem polimento (motivo
  "resposta alheia ao ditado").
- **Segurança:** o autostart no Windows executava, elevado, um `.bat` que qualquer programa da
  sua conta podia alterar. Instalar de novo ou remover o autostart apaga a tarefa e o `.bat`.
- No Windows, `wisprflow-autostart` não abre mais um console junto com o app.
- Quando o atalho de teclado não liga, o aviso orienta conforme o sistema. No Windows ele não
  manda mais rodar como Administrador, o que não resolvia.
- **Privacidade:** o executável empacotado gravava o texto de cada ditado no arquivo de log,
  que o "Apagar tudo" não alcança. Agora o log registra só o tamanho do texto. Quem já usou o
  `.exe` pode apagar o log antigo em `%LOCALAPPDATA%\wisprflow\wisprflow\Logs`.

### Documentação

- Arquivo `LICENSE` (MIT), `SECURITY.md` com os limites conhecidos e formulário de issue.
- README para quem chega agora: instalação do zero, o que já foi testado, privacidade e
  licenças dos modelos.
- No Windows, Administrador passa a constar como opcional: o atalho global funciona sem
  elevação, que só é necessária para ditar em janelas elevadas.

### Avaliação de modelos

- Rodada de 11/11/2026 no corpus (53 casos, 3 repetições): `gemini-3.1-flash-lite` contra
  o Claude Haiku 5.5 com e sem raciocínio. Resultado e regra em
  `docs/PLANO_PROXIMOS_PASSOS.md` (M2).

## [0.3.0] - 2026-10-16

Primeira versão numerada desde a reorganização em pacote (0.2.0, junho/2026). Reúne os
PRs #1–#14.

### Novidades

- **Janela** ligada ao app de verdade: Histórico, Configurações, Dicionário e Snippets,
  estado do app ao vivo, onboarding, painel de privacidade e o áudio de cada ditado
  (#1, #6).
- **Polimento por LLM**, opcional e desligado por padrão, com três provedores:
  embarcado (modelo dentro do app), servidor nesta máquina (Ollama, llama-server) e
  OpenRouter. Qualquer falha cola a transcrição crua com o motivo; o ditado nunca trava.
  Liga e desliga pelo "Modo de ditado" na bandeja (#1, #2, #11).
- **Dicionário pessoal**: substituições sempre ligadas e offline, vocabulário no prompt
  do polimento e sugestões tiradas das correções do Histórico, aceitas com um clique (#8).
- **Comandos de voz**: "apaga isso" ou "desfazer" como ditado inteiro desfazem no app em
  foco; "novo parágrafo" e "nova linha" no meio do texto viram quebras (#9).
- **Snippets**: um gatilho falado cola o texto-modelo como está, sem polimento nem
  dicionário (#9).
- **Mãos-livres** com o **orb** flutuante: um clique liga a captura por frase (Silero
  VAD); o orb mostra o estado pela cor e pulsa com a voz, sem tirar o foco da janela
  onde você digita (#9).
- **Prévia ao vivo** do texto num balão, no push-to-talk e no mãos-livres (#9, #10).
- **Atalho do push-to-talk** configurável (combinações só de modificadores), trocado sem
  reiniciar (#8).
- **Atalho na Área de Trabalho e no Menu Iniciar** (`wisprflow-launcher`, elevado no
  Windows) e um único ícone de microfone para bandeja, atalho e `.exe` (#1).
- **Progresso do preparo do modelo** na janela: download com bytes, velocidade e tempo
  restante; carregamento por etapas (#10).
- **Entrega recuperável**: o ditado é salvo antes de colar. Se a colagem falha, ou o app
  cai no meio dela, a entrada aparece no Histórico com "Tentar colar novamente"; a
  bandeja tem "Copiar último ditado" (#11).
- **Versões no Histórico**: Original → Polido → Final → Correção. Editar sempre parte do
  original ou da última correção (#11).
- **Latência por etapa** de cada ditado, com P50/P95 no rodapé do Histórico, por modo e
  por provedor · modelo (#9, #11).
- `wisprflow-export-polish` exporta pares cru → limpo para um LoRA de polimento (#2).

### Mudanças

- Padrão do polimento: `google/gemini-3.1-flash-lite`, escolhido por bench (antes
  `google/gemma-3-4b-it`) (#2).
- Padrão do gerador de frases adaptativas: `google/gemini-3.5-flash-lite` (o
  `gemini-2.0-flash-001` foi aposentado; um ID antigo escrito no `.env` segue valendo,
  com aviso) (#11).
- A janela diz "online", e para onde vai o texto, quando o polimento usa a nuvem;
  "offline" só quando nada sai da máquina (#12).
- Microfone guardado pelo **nome**, não pelo índice (que muda ao ligar ou tirar um USB).
  A lista mostra só os que gravam a 16 kHz; se o escolhido sumir, grava pelo padrão do
  sistema e avisa uma vez (#13).
- `settings.json` guarda só o que difere do padrão, então um padrão novo chega a quem
  não escolheu outro. Bandeja e janela gravam com lock (#11).
- Histórico (`metadata.jsonl`) coordenado entre bandeja e janela por um lock; o formato
  dos registros não mudou (#11).

### Correções

- Fala de mais de 30 s era cortada sem aviso; agora é transcrita inteira (#2).
- Numa máquina sem cache, o primeiro download do Whisper e do modelo embarcado não
  acontecia (#10, #11).
- Mãos-livres: colagens seguidas grudavam ("esperava.O deploy") (#10).
- AltGr do teclado ABNT2 não valia como "Alt direito" (#1).
- Aberta pelo atalho elevado ou pelo autostart, a janela lia outra pasta de dados e o
  Histórico aparecia vazio (#6, #7).
- Reclicar o atalho empilhava instâncias do app (#6).
- O polimento apagava "apague isso" dito no fim da fala e respondia como assistente a
  entradas curtas (#11).
- Vírgula antes de "nova linha" ou "novo parágrafo" sobrava no texto final (#12).
- O dispositivo no rodapé da janela ficava "—" até reabrir (#12).
- "Segure <atalho>" mostrava sempre o atalho de fábrica (#13).
- Endereço inválido do servidor local era aceito; agora é recusado com o motivo (#13).
- Depois de uma queda, a bandeja reaberta recusava subir ("já está em execução") (#14).
- Gravações simultâneas do `dictionary.json` falhavam (#11).

### Avaliação de modelos

- **Polimento: mantido** `gemini-3.1-flash-lite` (M2 rodada 1: 56 casos, juiz às cegas).
  O `gemini-3.5-flash-lite` empatou pela regra (P50 18% menor, abaixo dos 20% exigidos,
  e limpeza pior). O `gemini-3.8-flash` teve as melhores notas, mas 30% das chamadas
  passam do teto do app e o custo é 8,7×: fora como padrão. Provedores de inferência
  rápida (Cerebras, Groq) reprovados em qualidade.
- **Gerador: aprovado** `gemini-3.5-flash-lite` (M1).
- **ASR: mantido** o `distil-whisper-large-v3-ptbr`. Nemotron streaming (POC) recusado:
  roda em CPU, mas perde em qualidade e pontuação. Parakeet recusado (PT-BR).
- **Tempo real F2 (LocalAgreement): parada.** Nos ditados reais nenhuma fala passou de
  30 s; reavaliar com `bench/latency_report.py` se o uso mudar.
- **Sugestão removida:** `qwen/qwen3-8b` saiu do catálogo do OpenRouter (out/2026) e
  deixou de aparecer entre os modelos de nuvem sugeridos na janela.
- **Sem dados ainda:** candidatos locais de polimento (M2) e Qwen3-ASR (M3).

### Interno

- Arquitetura aprofundada em módulos com um dono cada: pipeline de ditado, entrada do
  histórico, sessão de ditado, canal bandeja ↔ janela, provedor de polimento (contrato
  único), esquema de preferências, carregador único do Hugging Face e telemetria.
  `GLOSSARY.md` com os termos do domínio. Testes: 96 → 670.
- CI no Windows, macOS e Ubuntu (Python 3.11 e 3.12, mais 3.14 no Windows) e vigilância
  semanal dos modelos de nuvem (`bench/check_models.py`) contra o catálogo do OpenRouter.
- `bench/`: avaliação do polimento e do gerador, corpus fixo, relatório de latência e
  baseline.
- `.exe` sem as dependências de treino e bench.
