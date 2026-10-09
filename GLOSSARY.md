# Wisprflow PT-BR

Ditado por voz em português: a fala vira texto colado no cursor de qualquer app, e os
ditados corrigidos alimentam o treino que adapta o modelo ao usuário.

## Language

### Ditado

**Ditado**:
Uma fala do usuário, do fim da gravação (ou de um segmento no mãos-livres) até o texto colado.
_Avoid_: gravação, transcrição (para o ciclo inteiro)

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
Fala com efeito fixo em vez de conteúdo: o ditado inteiro como ação ("apaga isso", "desfazer") ou um trecho que vira quebra ("novo parágrafo", "nova linha").
_Avoid_: atalho de voz

**Snippet**:
Texto escrito pelo usuário, colado sem alterações quando o ditado inteiro é o seu gatilho.
_Avoid_: atalho, template, macro

**Polimento**:
Limpeza opcional da transcrição crua por um LLM, que volta à transcrição crua em qualquer falha.
_Avoid_: correção, reescrita, limpeza

**Dicionário pessoal**:
Os termos do usuário: substituições que sempre valem e vocabulário repassado ao polimento.
_Avoid_: glossário, vocabulário
