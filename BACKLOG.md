# Próximas ondas do Laboratório

A primeira onda já está no aplicativo: o **teste de modelos** (aba Laboratório). A pessoa lê um texto em voz alta, e o Ditado
transcreve com cada modelo de voz baixado (e com o servidor, se houver um). Para cada um, mostra o tempo, as palavras erradas e onde rodou,
e indica o melhor para aquele computador. Depois manda o texto para cada IA configurada e compara do mesmo jeito.

## Onda 2: aproveitar o que já existe

- **Ditar já traduzido.** Um atalho próprio (ou uma transformação pronta) cola o ditado em inglês ou outra língua. Usa a IA de revisão
  que já está configurada. O Whisper Turbo também traduz para inglês sem IA.
- **Transcrever um arquivo.** Arrastar um áudio ou vídeo para a janela e receber o texto, com marcação de tempo. O motor já transcreve
  arquivos WAV por dentro (`--transcrever`); falta o botão, a conversão de outros formatos e a divisão de arquivos longos com barra de progresso.

## Onda 3: quem falou o quê nas reuniões

Hoje as reuniões separam só "Você" (microfone) e "Outros" (som do computador). Separar "Outros" em Pessoa 1, Pessoa 2…, deixar a pessoa
dar nome a cada uma e reconhecer as mesmas vozes na reunião seguinte. Precisa de um modelo de "impressão de voz" pequeno, que roda aqui.
As impressões ficam só neste computador, e dá para apagá-las.

## Onda 4: legendas traduzidas ao vivo

Numa reunião em outra língua, uma janela pequena com legenda em português, quase ao vivo. Junta a captura de reunião que já existe a
transcrições curtas e repetidas, com tradução pela IA. O desafio é o atraso: o alvo é ficar abaixo de 3 segundos.

## Para avaliar depois

- **Clonagem de voz** (ler um texto com a voz da pessoa). Fica de fora por enquanto: não ajuda a ditar, os modelos são grandes e o uso
  indevido (imitar a voz de outra pessoa) é um risco real. Se voltar, só com a própria voz, gravada na hora e guardada aqui.
- **Teste de microfone com nota.** Medir ruído de fundo e volume, e dizer se o microfone atrapalha o reconhecimento.
- **Comparar níveis de limpeza** lado a lado com o mesmo áudio.
