# Corpus de avaliação — desenho (v1)

Data: **24/09/2026** · Status: **desenho + seleção proposta**; revisão da seleção, rotulagem
e coleta de casos novos pendentes. Item A0 de [PLANO_PROXIMOS_PASSOS.md](PLANO_PROXIMOS_PASSOS.md);
protocolo e gates de promoção na seção 6 do plano.

## Por que agora

O histórico tem 223 ditados livres e **nenhuma referência humana**: zero `ground_truth`,
zero leitura guiada. Telemetria e juiz LLM medem velocidade e opinião, não acerto. M2
(polimento) e M3 (ASR) precisam do mesmo conjunto fixo antes de rodar qualquer candidato.

## Princípios

1. **Fixo por ID e versionado.** `v1` é uma lista congelada de IDs de entradas. Mudar a
   lista cria `v2`; todo relatório cita a versão e o tamanho da amostra.
2. **Separado do treino por construção.** Referências de avaliação nunca entram no
   `ground_truth` do `metadata.jsonl`: esse campo é sinal de treino em
   `training/selection.py`, `training/polish_dataset.py` e `training/error_analyzer.py`.
   Os leitores de treino também excluem os IDs do corpus — assim uma correção feita no
   Histórico sobre um caso de avaliação não vaza para o treino.
3. **Privado.** Áudio, IDs, referências e trechos ficam locais. No git entram só este
   desenho, o código e métricas agregadas.
4. **Duas referências distintas.** `ref_asr` é literal (o que foi dito); `ref_polish` é o
   texto limpo esperado. Uma reescrita elegante não é referência de transcrição.

## Seleção v1 proposta

Estratificada por duração; dentro de cada faixa, escolha gulosa pela categoria menos
coberta, com desempate que espalha os casos no tempo (jun → set/2026) e sem quase-duplicatas
(ex.: vários "Novo parágrafo." iguais). Determinística: mesmos dados, mesma lista.

| Faixa | Critério | Casos |
|---|---|---:|
| Longas | ≥30 s — todas | 8 |
| Médias | 10–30 s | 18 |
| Normais | 2–10 s | 22 |
| Curtas | <2 s | 8 |
| **Total** | 12,6 min de áudio | **56** |

Cobertura por categoria (um caso pode ter várias): nomes próprios 21, perguntas 20,
estrangeirismos/termos técnicos 17, negação 16, números/datas/códigos 12, comandos 10,
siglas 10, hesitações 6, autocorreções 6. **Subconjunto de polimento:** 35 casos em que
o polimento alterou o texto. 16 casos são anteriores à telemetria (sem `latency`).

Casos que valem destaque:

- **Falha conhecida:** 38,8 s de fala transcritos como um código curto sem sentido —
  incluída à força; é o tipo de erro que a avaliação precisa pegar.
- **Nomes técnicos errados pelo ASR atual:** Whisper, Docker, GitHub e `.env` saíram
  como palavras parecidas. Servem ao dicionário pessoal e à comparação de ASR (M3).
- **Comandos:** "Parágrafo.", "Novo parágrafo." e "Apague isso." (gravados antes do
  recurso existir) viram casos de regressão do pipeline.

Lista concreta (IDs, faixa, categorias e um trecho para identificação): arquivo local
`bench/inputs/eval_corpus_v1_proposta.jsonl`, ignorado pelo git.

**Lacunas para a coleta futura:** termos do dicionário (vazio hoje), gatilhos de snippet,
falas de 60–120 s (a maior atual tem 49,5 s), ruído/silêncio, moeda/porcentagem e frases
sintéticas de fronteira.

## Protocolo de rotulagem

- Ouvir o áudio e escrever `ref_asr` **do zero**. Partir da saída do Whisper puxa a
  referência para o modelo atual e o favorece contra candidatos. Se usar pós-edição para
  ganhar tempo, marcar `ref_method: "pos-edicao"` e reportar esses casos separados.
- Hesitações entre colchetes (`[é]`, `[hum]`): ficam registradas, mas saem do WER.
- Números na forma escrita natural: dígitos para datas, horas e códigos (`14h30`, `S28`);
  por extenso quando a fala é contagem ("um, dois, três"). O relatório mostra WER bruto
  e WER com números normalizados.
- `critical`: termos que não podem mudar (negações, números, nomes). Alimenta o gate de
  fidelidade: 100% preservados.
- `ref_polish` (só no subconjunto de polimento): texto limpo segundo as regras do
  `SYSTEM_PROMPT` do produto — sem muletas, pontuação corrigida, mesmo registro,
  estrangeirismos mantidos e "novo parágrafo" verbatim.

## Métricas

- **ASR:** WER e CER normalizados (minúsculas, sem pontuação, sem hesitações marcadas),
  por caso e por recorte (faixa e categoria), via `jiwer` (já no extra `training`);
  acerto dos termos `critical`; pontuação medida à parte.
- **Polimento:** preservação dos `critical` (obrigatória), distância à `ref_polish`;
  juiz LLM só como apoio à triagem.
- **Comandos:** regressão exata do texto final ou da ação esperada.

## Armazenamento e separação (a implementar)

- `DATA_DIR/eval/corpus_v1.jsonl`, um caso por linha: `id`, `audio`, `duration_s`,
  `bucket`, `tags`, `ref_asr`, `ref_polish`, `critical`, `ref_method`, `reviewed_at`.
- Áudio copiado para `DATA_DIR/eval/audio/` no congelamento: apagar um ditado no
  Histórico não desfalca o corpus. **Decisão pendente:** "Apagar tudo" precisa tratar
  `eval/` de forma explícita. Recomendação: apagar junto e dizer isso na confirmação.
- Exclusão dos IDs do corpus em `finetune._load_dataset`, `polish_dataset.build_dataset`
  e `error_analyzer.analyze_errors`, com teste. Proposta: implementar junto da A1, que
  centraliza esses leitores. Até lá o LoRA do Whisper não treina (exige `ground_truth`,
  que não existe), mas `wisprflow-export-polish --include-teacher` exportaria casos do
  corpus pelo campo `polished` — não usar essa exportação para treino antes da exclusão.

## Próximos passos

- [x] Desenho e seleção v1 proposta (56 casos).
- [ ] Revisão da seleção pelo usuário.
- [ ] Rotulagem (`ref_asr`, `critical`; `ref_polish` no subconjunto) e congelamento v1.
- [ ] Exclusão no treino, com a A1.
- [ ] Coleta de casos novos (fase 2).
