# Wisprflow PT-BR

Ditado por voz em português: a fala vira texto colado no cursor de qualquer app, e os
ditados corrigidos alimentam o treino que adapta o modelo ao usuário.

## Language

### Ditado

**Ditado**:
Uma fala do usuário, do fim da gravação (ou de um segmento no mãos-livres) até o texto colado.
_Avoid_: gravação, transcrição (para o ciclo inteiro)

**Push-to-talk**:
Gravar um ditado segurando o atalho; soltar a tecla encerra a gravação e manda o áudio para transcrição.
_Avoid_: modo atalho

**Mãos-livres**:
Modo em que a bandeja escuta sem parar e cada pausa na fala fecha um ditado; liga e desliga com um clique no orb.
_Avoid_: hands-free, modo VAD

**Captura**:
Uma gravação de push-to-talk ou uma sessão de mãos-livres inteira; os ditados de uma mesma captura se emendam na colagem.
_Avoid_: sessão (sozinho), gravação (para o mãos-livres)

**Transcrição crua**:
O texto que o modelo de fala devolve para um ditado, antes de qualquer passo do pipeline de ditado.
_Avoid_: texto bruto, saída do ASR

**Pipeline de ditado**:
A sequência que transforma a transcrição crua em uma ação ("desfazer") ou no texto final, com a precedência comando de voz > snippet > ditado normal (polimento → dicionário pessoal → comandos inline).
_Avoid_: fluxo de processamento, processamento do áudio

**Texto final**:
O que o pipeline de ditado entrega para colar; nunca serve de rótulo de treino.
_Avoid_: resultado, texto colado

**Comando de voz**:
Fala com efeito fixo em vez de conteúdo: o ditado inteiro como ação ("apaga isso", "desfazer") ou como quebra ("Parágrafo." dito sozinho), ou um trecho que vira quebra no meio do texto ("novo parágrafo", "nova linha").
_Avoid_: atalho de voz

**Snippet**:
Texto escrito pelo usuário, colado sem alterações quando o ditado inteiro é o seu gatilho.
_Avoid_: atalho, template, macro

**Polimento**:
Limpeza opcional da transcrição crua por um LLM, que volta à transcrição crua em qualquer falha.
_Avoid_: correção, reescrita, limpeza

**Retificação**:
Quando o falante se corrige no meio do ditado ("às 5… não, às 6"); o polimento mantém só a versão retificada.
_Avoid_: correção (é a do Histórico), correção de rumo, autocorreção, backtrack

**Dicionário pessoal**:
Os termos do usuário: substituições que sempre valem e vocabulário repassado ao polimento.
_Avoid_: glossário, vocabulário

### Histórico

**Entrada do histórico**:
O registro de um ditado: as versões do texto (transcrição crua, polida, texto final, correção), o áudio e a entrega.
_Avoid_: linha do metadata, registro

**Correção**:
O texto que o usuário escreve no Histórico para um ditado; é o rótulo de treino e a fonte das sugestões do dicionário pessoal.
_Avoid_: edição, ground truth

**Entrega**:
A colagem do texto final no app em uso e o seu desfecho: pendente, enviada, falhou ou incerta.
_Avoid_: envio, delivery

**Leitura guiada**:
Sessão de treino em que o usuário lê em voz alta frases geradas para ele; não aparece no Histórico.
_Avoid_: ditado guiado, read aloud

### Processos

**Bandeja**:
O processo do ditado em segundo plano — atalho, gravação, transcrição e colagem —, com ícone na área de notificação.
_Avoid_: app (sozinho), daemon, tray

**Janela**:
O processo separado com as telas de Histórico, Dicionário, Snippets e Configurações.
_Avoid_: UI, interface

**Indicador**:
O elemento flutuante sempre visível da bandeja: mostra o estado do ditado, reage à voz e um clique nele liga ou desliga o mãos-livres. Pode ser o orb clássico (um disco colorido) ou partículas (pontos que se juntam numa âncora arrastável).
_Avoid_: widget, bolinha, ícone flutuante

**Estado do app**:
O que a bandeja publica para a janela mostrar: aguardando, gravando, mãos-livres, transcrevendo, polindo, carregando, erro — ou parado, quando a bandeja não está rodando.
_Avoid_: status
