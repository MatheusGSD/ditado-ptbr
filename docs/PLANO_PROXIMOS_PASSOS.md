# Próximos passos imediatos — Wisprflow PT-BR

Data: **16/09/2026** · Base analisada: **`bce9d92`** · Status: **em execução** — reverificado
em 24/09/2026 sobre `7a0a444` (seção 2); entregas marcadas nos checkboxes.

Este documento reúne a fila executável das melhorias de confiabilidade, histórico,
velocidade, manutenção e modelos. Os checkboxes de implementação começam desmarcados.
As constatações vêm da inspeção do código, de testes locais e das fontes oficiais
consultadas nesta data. Modelos candidatos ainda não foram medidos neste ambiente.

## 1. Resultado esperado

Ao ditar uma mensagem, o usuário deve conseguir recuperar o resultado mesmo se a
colagem falhar. Ao abrir o Histórico, deve encontrar o texto final, poder consultar
o original e fazer uma correção sem perder outro ditado salvo naquele momento.
Na bandeja, deve poder alternar rapidamente entre ditado com e sem polimento.

Atualizações de modelos entram em uma avaliação reproduzível de português, tempo
de resposta e memória. A escolha do padrão será consequência dessas medições.

## 2. Ponto de partida verificado

### Aplicativo e ambiente

| Item | Estado observado |
|---|---|
| Versão do projeto | `0.2.0` |
| Sistema/Python | Windows / Python 3.14 |
| Dispositivo no último `runtime.json` | XPU — Intel Arc 140V GPU (16 GB reportados pelo runtime) |
| Bibliotecas instaladas | `torch 2.12.1+xpu`, `transformers 5.4.0`, `huggingface-hub 1.8.0`, `peft 0.19.1` |
| Interface e VAD | `pywebview 6.2.1`, `pythonnet 3.1.0`, `silero-vad 6.2.1` |
| ASR padrão | `freds0/distil-whisper-large-v3-ptbr` + adapter pessoal quando presente |
| Revisão ASR no cache local | `3edf997edaa2a34c233d6f0d0184d9a33ef4132a`; não foi confirmada igualdade com o HEAD remoto |
| Polimento na nuvem | `google/gemini-3.1-flash-lite`, opcional e desligado por padrão |
| Polimento embarcado | `Qwen/Qwen2.5-1.5B-Instruct` por padrão |
| Polimento via servidor local | Endpoint compatível com OpenAI; modelo padrão `qwen2.5:1.5b-instruct` |
| Geração de frases | Padrão `google/gemini-2.0-flash-001` em código e `.env.example` |
| Qualidade do código | 260 testes passaram; Ruff passou; 68 arquivos formatados |
| Limite da validação | Testes sem microfone/modelo real; houve apenas aviso de permissão no cache do pytest |

Recursos já entregues: push-to-talk, prévia ao vivo inclusive no mãos-livres,
orb flutuante, VAD, polimento com três provedores, dicionário com sugestões,
snippets, comandos de voz e telemetria. Eles são a base a reaproveitar.

### Telemetria local

Recorte obtido por `python bench/latency_report.py` durante a análise de 16/09/2026:
**149 ditados**, dos quais **147** têm tempo de polimento OpenRouter.
É um histórico acumulado; não é uma comparação controlada entre modelos.

| Etapa | P50 | P95 |
|---|---:|---:|
| Fila | 0,31 s | 1,10 s |
| Transcrição | 0,82 s | 2,66 s |
| Polimento | 1,53 s | 2,72 s |
| Colagem | 0,21 s | 0,30 s |
| Total até colar | **3,02 s** | **5,65 s** |

Há **4 falas com pelo menos 30 s**, com transcrição P50 de **5,00 s** e total P50 de
**7,29 s**. Isso atualiza o diagnóstico antigo de nenhuma fala longa, mas a amostra
ainda é pequena para justificar uma troca imediata do algoritmo de streaming.
Os percentis das etapas não devem ser somados como se fossem o percentil do total.

Os benchmarks locais anteriores também orientam a fila: no round de 05/07/2026,
Gemini 3.1 Flash-Lite recebeu nota 9 do juiz, enquanto alternativas rápidas
Llama/GPT-OSS perderam fidelidade ou disciplina. São indícios de uma amostra pequena,
não uma avaliação definitiva. O polimento embarcado já apresentou lentidão no Arc.
Reaproveitar esses resultados para selecionar candidatos e ampliar a avaliação.

### Falhas e divergências concretas

1. **Concorrência no histórico:** `DataCollector.save()` acrescenta ao JSONL enquanto
   `Api.update_entry()`/`delete_entry()` leem e substituem o arquivo inteiro. Um
   intercalamento simulado em diretório temporário reduziu duas entradas para uma.
   `os.replace()` evita um arquivo parcialmente substituído, mas não uma edição obsoleta.
2. **Falha de colagem:** `_process_audio()` chama `paste_text()` antes de salvar.
   Uma exceção nessa chamada impede o registro do resultado no histórico.
3. **Texto exibido:** `_display_text()` prefere `ground_truth`, depois `transcription`.
   Não usa `polished`; o resultado de dicionário, snippets e comandos também não é
   armazenado como um texto final próprio.
4. **Manutenção:** README, roadmap e algumas descrições da UI ficaram atrás do código;
   o CI testa 3.11/3.12, mas o ambiente de uso está em 3.14.
5. **Modelo antigo de geração:** Gemini 2.0 ainda aparece como padrão. A Google informa
   encerramento em **01/06/2026**. A disponibilidade de uma página no OpenRouter não
   comprova que a rota continuará aceitando chamadas. [Fonte oficial de descontinuações](https://ai.google.dev/gemini-api/docs/deprecations).

### Reverificação em 24/09/2026 (HEAD `7a0a444`)

O HEAD avançou com `b3eb4d4` (este plano) e `7a0a444` (progresso de download/carregamento
do modelo; o primeiro download passa a baixar só `MODEL_FILES`, ~3 GB). Nenhum dos dois
mexeu em histórico, colagem ou gerador de frases.

- As constatações 1–5 continuam válidas: `ui/api.py` regrava o arquivo inteiro sem
  bloqueio, com temporário de nome fixo (`metadata.jsonl.tmp`), enquanto
  `DataCollector.save()` faz append; `app.py:407` cola antes do `save()` (`app.py:420`) e
  atualiza `_handsfree_tail` antes da colagem (`app.py:406`); `_display_text()` ignora
  `polished`; o CI segue em 3.11/3.12 com `requires-python >=3.10`; o Gemini 2.0 segue
  como padrão em `adaptive_generator.py:17` e `.env.example:12`.
- Agravante da constatação 1: `_read_metadata()` para na primeira linha inválida e
  devolve só o prefixo; `update_entry`/`delete_entry` regravariam esse prefixo e
  apagariam o restante.
- O `.env` local fixa `OPENROUTER_MODEL=google/gemini-2.0-flash-001`: trocar só o
  padrão do código não muda a geração nesta máquina (tratado em M1).
- `tests/conftest.py` usava `setdefault`: com `WISPRFLOW_DATA_DIR` já definido — a janela
  exporta essa variável para o próprio processo —, a suíte apontava para a pasta externa.
  Corrigido em A0.
- Números novos: 277 testes no HEAD (eram 260); 223 ditados, 152 com telemetria (150 com
  polimento); total P50/P95 **3,06 s / 5,87 s**; 5 falas ≥30 s na telemetria (8 pela
  duração dos `.wav`, 3 delas anteriores à telemetria); nenhuma correção humana
  (`ground_truth`) no histórico. A revisão do ASR em cache é o HEAD remoto e o SHA-256
  dos pesos confere com o objeto publicado — antes não confirmado.

## 3. Ordem de execução e dependências

Esforço relativo: **P** = alteração concentrada; **M** = vários módulos e regressões;
**G** = experimento com integração de runtime. Não são promessas de prazo.

| ID | Entrega | Prioridade | Esforço | Depende de |
|---|---|---|---|---|
| A0 | Preservar baseline e preparar validação | P0 | P | — |
| A1 | Coordenar acesso ao histórico entre processos | P0 | M | A0 |
| A2 | Salvar resultado antes da colagem e permitir recuperação | P0 | M | A1 |
| A3 | Exibir texto final e distinguir original/correção | P1 | M | A2 |
| A4 | Alternância rápida de polimento e medição por modelo | P1 | P–M | A2 |
| A5 | Corrigir documentação e ampliar CI | P1 | P–M | A0; finalizar após A1–A4 |
| M1 | Retirar o padrão Gemini 2.0 da geração | P0 | P | A0 |
| M2 | Benchmark Gemini 3.5 Flash-Lite e polimento local | P1 | M | A0; usar telemetria de A4 |
| M3 | POC Qwen3-ASR com runtime isolado | P2 | G | A0 e corpus de avaliação |
| M4 | Vigilância contínua de modelos (catálogo × IDs em uso) | P1 | P | — ; CI na A5 |
| R1 | Validação conjunta, registro de decisões e entrega | P1 | M | A1–A5, M1; incorporar apenas modelos aprovados |

M1 e a preparação dos benchmarks podem avançar independentemente das correções de
histórico. R1 não precisa esperar uma POC de modelo que não tenha demonstrado ganho.

```mermaid
flowchart LR
    A0[Baseline] --> A1[Histórico coordenado]
    A1 --> A2[Resultado recuperável]
    A2 --> A3[Histórico fiel]
    A2 --> A4[Polimento rápido]
    A0 --> M1[Migrar gerador de frases]
    A0 --> M2[Benchmark de polimento]
    A0 --> M3[POC de ASR]
    A3 --> R1[Validar e entregar]
    A4 --> R1
    M1 --> R1
    M2 -. Somente se aprovado .-> R1
    M3 -. Somente se aprovado .-> R1
```

## 4. TODO de implementação

### A0 — Baseline e preparação

Reutilizar `bench/latency_report.py`, a suíte existente e o isolamento de dataset em
`tests/conftest.py`.

- [x] Registrar versões, revisão Git, revisão dos pesos, dispositivo, presença do
  adapter e configurações relevantes em um relatório local sem chaves de API.
  *Evidência (`6a4a553`):* `bench/baseline_report.py` (novo) → `bench/results/baseline_20260924-095854`
  (`.md`/`.json`, locais). Base `7a0a444`; Python 3.14.0, torch 2.12.1+xpu,
  transformers 5.4.0, huggingface-hub 1.8.0, peft 0.19.1; ASR `3edf997e` = HEAD remoto;
  SHA-256 de `model.safetensors` `41417bda…` = objeto LFS publicado; XPU Intel Arc 140V;
  adapter ausente. Conferido que o valor da chave não aparece nos relatórios.
- [x] Antes da primeira alteração de armazenamento, criar backup consistente do
  metadata e dos arquivos referenciados, com o app sem escrever durante a cópia.
  *Evidência (`6a4a553`):* `scripts/backup_dataset.py` (novo; recusa com o app aberto, manifesto
  SHA-256, descarta a cópia se o metadata mudar durante ela) →
  `backups/dataset-20260924-095521` (local, fora do git): 223 entradas, 224 arquivos,
  67,3 MB, sem faltantes, órfãos ou linhas inválidas. Bandeja e janela fechadas antes.
- [x] Guardar o relatório agregado da telemetria e uma cópia da configuração de modelos.
  *Evidência (`6a4a553`):* incluídos no baseline acima — saída do `latency_report.py` (152 ditados;
  total P50 3,06 s / P95 5,87 s) e configuração de modelos (settings sem chave, padrões
  do código, valores explícitos do `.env`, gold/juiz/candidatos do bench).
- [x] Definir um corpus fixo de avaliação e separar dados de treino e de avaliação.
  *Evidência (`6a4a553`):* desenho em [AVALIACAO.md](AVALIACAO.md); seleção v1 proposta com 56 casos
  (12,6 min, 4 faixas de duração, 9 categorias), mantida local. A separação está
  desenhada; falta aplicá-la:
  - [ ] Revisar a seleção e rotular as referências (`ref_asr`, `critical`, `ref_polish`).
  - [x] Excluir os IDs do corpus nos leitores de treino (feito na A1:
    `HistoryStore.training_entries()` lê `DATA_DIR/eval/corpus_v*.jsonl`; sem efeito
    até o corpus existir).
- [x] Confirmar que os testes continuam usando pasta temporária, inclusive quando
  `WISPRFLOW_DATA_DIR` já existir no ambiente que executa a suíte.
  *Evidência (`6a4a553`):* não usavam — `setdefault` mantinha a pasta externa. `conftest.py` agora
  sobrescreve a variável; `tests/test_isolation.py` cobre o caso (reprovaria o conftest
  antigo). O risco era latente: com uma pasta-sentinela populada, a suíte antiga passou
  sem escrever nela nem depender do conteúdo.

**Concluído quando:** baseline reproduzível registrado e restauração da cópia de
teste demonstrada sem modificar o dataset de uso.
*✔ 24/09/2026 (`6a4a553`):* backup restaurado em pasta de teste e conferido por hash; o
`DataCollector` leu as 223 entradas e o `latency_report.py` saiu idêntico ao do dataset
real; a impressão digital do dataset real (hash, tamanhos, mtimes) ficou igual antes e
depois.

### A1 — Histórico consistente entre processos

Reutilizar o JSONL atual e a interface de `DataCollector`. Criar uma camada pequena
de armazenamento, proposta em `src/wisprflow/storage.py`, compartilhada por UI,
coletor e consumidores do dataset.

**Decisão proposta:** manter JSONL neste ciclo, com bloqueio entre processos em
arquivo separado e estável, por exemplo `metadata.lock`, usando
[Portalocker](https://portalocker.readthedocs.io/en/latest/). Toda operação de
ler–alterar–gravar deve ocorrer sob o mesmo bloqueio. Usar apenas `threading.Lock`
seria insuficiente, pois bandeja e janela rodam em processos diferentes.

**Decisões de 24/09/2026**, a partir de um protótipo (portalocker 4.4.0, Python 3.14,
Windows): sem pywin32 só existe lock **exclusivo** (`LOCK_SH` falha), então leitura e
escrita usam o mesmo lock; `os.replace` com outro processo lendo o arquivo falha com
`PermissionError`, então os leitores também passam pelo lock. Aprovadas com o usuário:
linha ilegível é preservada e avisada; "Apagar tudo" leva linhas ilegíveis e áudios
órfãos; IDs `<ms>-<8 hex>`; sem fsync no append (medido); exclusão do corpus de
avaliação já na A1.

- [x] Centralizar leitura, append, atualização por ID e exclusão na camada compartilhada.
  *Evidência (`f2bc0e9`):* `src/wisprflow/storage.py` (`HistoryStore`: `snapshot`, `append`, `update`,
  `delete`, `delete_all`, `training_entries`); `DataCollector` mantém a interface e
  delega; `ui/api.py` não abre mais o arquivo.
- [x] Abrir o metadata somente depois de obter o bloqueio; reler o estado atual
  dentro dele, evitando regravar um snapshot obsoleto da UI.
  *Evidência (`f2bc0e9`):* `update`/`delete` releem sob o lock; teste `test_edicao_nao_regrava_retrato_antigo`.
- [x] Usar arquivo temporário com nome único, flush e substituição atômica nas regravações.
  *Evidência (`f2bc0e9`):* `metadata.jsonl.<pid>.<hex>.tmp` + flush + fsync + `os.replace` com novas
  tentativas curtas em `PermissionError`; falha → original intacto e temporário removido
  (testes de falha de disco e de arquivo preso por instantes).
- [x] Adotar IDs novos resistentes a colisões, como UUID, preservando os IDs legados.
  *Evidência (`f2bc0e9`):* `<ms>-<8 hex>`; o WAV é criado em modo exclusivo e nunca sobrescreve outro.
  Dois processos com o relógio fixo no mesmo milissegundo: 40 IDs e 40 WAVs distintos.
- [x] Fazer leituras consistentes também no treino, análise de erros e exportação;
  adaptar os leitores de `bench/` ao mesmo contrato de snapshot.
  *Evidência (`f2bc0e9`):* `finetune`, `error_analyzer` e `polish_dataset` leem `training_entries()`
  (snapshot sem o corpus de avaliação); `latency_report`, `eval_polish`,
  `verify_longform` e `baseline_report` leem pelo snapshot.
- [x] Definir comportamento para linha inválida: preservar o arquivo e informar erro;
  não permitir que uma leitura parcial seguida de edição apague o restante silenciosamente.
  *Evidência (`f2bc0e9`):* a leitura pula a linha e segue (a antiga parava nela e a edição truncava o
  resto); regravações a mantêm verbatim; `Snapshot.invalid` vai para o log e para a seção
  de privacidade da janela. Append depois de linha parcial insere a quebra antes.
- [x] Coordenar `delete_entry` e `delete_all` com metadados e áudios. Um ditado salvo
  após a exclusão deve permanecer; a limpeza não pode apagar o áudio de uma entrada nova.
  *Evidência (`f2bc0e9`):* WAV e linha gravados sob o mesmo lock; `delete` apaga só o WAV da entrada
  (nunca fora do dataset); `delete_all` sob o lock. Teste com um processo gravando 60
  ditados enquanto outro apaga tudo: nenhum WAV sem linha, e os seguintes ficam.
- [x] Delimitar a região crítica: inferência e chamadas de rede ficam fora do bloqueio.
  *Evidência (`f2bc0e9`):* só I/O de arquivo sob o lock. Na cópia do dataset real (223 entradas):
  leitura 6,9 ms, edição 4,5 ms, append com WAV de 6 s 15 ms (mediana aquecida).
- [x] Testar dois processos com ordem controlada: append + editar, append + excluir,
  append + apagar tudo, falha de escrita e colisão de horário.
  *Evidência (`f2bc0e9`):* `tests/test_storage.py` (20 testes; 5 com processos reais via `spawn`,
  ordem por eventos). Checagem de mutação: o mesmo cenário de append + edição com o
  código antigo perdeu **49 de 51** entradas; com a camada nova, nenhuma.

**Arquivos:** `training/data_collector.py`, `ui/api.py`, leitores de `training/`,
`bench/`, `pyproject.toml`; novo módulo de armazenamento e testes de concorrência.

**Concluído quando:** nenhum registro não selecionado é perdido nos cenários
concorrentes; o arquivo continua legível após falhas simuladas e preserva dados antigos.
*✔ 24/09/2026 (`f2bc0e9`):* 333 testes passando; validado numa cópia restaurada do dataset real (só a
linha editada muda, CRLF preservado nas 223 linhas). O build `.exe` não foi refeito
(empacotamento parkeado); `portalocker` e `wisprflow.storage` entraram no `.spec`.

**Evolução posterior:** SQLite com transações permanece uma opção se volume, consultas
ou complexidade justificarem a migração. Exige plano próprio para importação, exportação
e localização dos dados; o diretório atual fica no OneDrive. Não criar dois armazenamentos
autoritativos simultâneos. [Referência de transações SQLite](https://docs.python.org/3/library/sqlite3.html#transaction-control).

### A2 — Resultado recuperável quando a colagem falhar

Reutilizar `_process_audio()`, `DataCollector.save()` e `Api.reuse()`.

**Decisões de 24/09/2026:** o salvamento antes da colagem espera o lock por no máximo
1 s (`PENDING_SAVE_TIMEOUT_S`). Se não conseguir, cola assim mesmo e salva depois,
porque o histórico nunca pode travar o ditado. O texto recolado é o `final_text`, sem o
espaço de emenda do mãos-livres, que só fazia sentido na sessão original. A bandeja
ganhou "Copiar último ditado" (lido da memória), o acesso ao texto quando nem o
histórico funcionou.

- [x] Persistir áudio, texto original, resultado final e estado `pending` antes de colar.
  *Evidência (`7204c08`):* `app._save_pending` grava WAV, `transcription`, `polished`, `final_text`
  (também nos snippets e comandos de texto), `paste_payload` (só quando difere do
  final) e `delivery` (`storage.delivery_record`). O `final_text` não vira rótulo de
  treino: `selection.py` segue lendo só `ground_truth`.
- [x] Atualizar a mesma entrada após a tentativa, sem duplicar o ditado.
  *Evidência (`7204c08`):* `app._finish_entry` chama `DataCollector.update(id, …)` com `delivery` e a
  latência completa. Na cópia do dataset real, 25 ditados geraram 25 entradas novas, sem
  duplicata, e as 223 linhas antigas ficaram byte a byte iguais (CRLF).
- [x] Em exceção, registrar `failed`, manter o resultado acessível e mostrar uma
  mensagem curta: “Texto salvo. Não foi possível colar.”
  *Evidência (`7204c08`):* a exceção de `paste_text` vira `delivery.state = "failed"` com o erro. O
  worker segue vivo e o aviso da bandeja traz exatamente essa frase
  (`test_falha_na_colagem_fica_salva_como_failed_e_avisa`).
- [x] Na UI, disponibilizar “Copiar” e “Tentar colar novamente” para a entrada.
  *Evidência (`7204c08`):* o Histórico mostra os selos "Não colado" e "Colagem incerta". Nessas
  entradas, as ações ficam à vista sem hover e "Reusar" vira "Tentar colar novamente"
  (`Api.retry_paste`: cola o `final_text` e soma a tentativa em `delivery`).
- [x] Executar nova colagem apenas por ação explícita; não reenviar automaticamente
  depois de reinício, pois a primeira tentativa pode ter chegado ao aplicativo.
  *Evidência (`7204c08`):* só o botão chama `retry_paste`; a partida apenas reclassifica.
- [x] Representar como `unknown` tentativas interrompidas por encerramento inesperado.
  *Evidência (`7204c08`):* `HistoryStore.mark_interrupted()` roda na partida da bandeja, antes do
  worker, e transforma `pending` em `unknown` numa única regravação (15,6 ms na cópia do
  dataset real). As demais linhas, inclusive as ilegíveis, ficam intactas.
- [x] Atualizar `_handsfree_tail` após envio bem-sucedido, evitando contaminar o
  espaçamento dos segmentos seguintes com uma tentativa que falhou.
  *Evidência (`7204c08`):* `test_colagem_que_falhou_nao_vira_referencia_do_espacamento`.
- [x] Restaurar clipboard em caminho de exceção quando possível, sem sobrescrever
  uma cópia nova feita pelo usuário durante a operação.
  *Evidência (`7204c08`):* `paste_text` restaura num `finally`, e só se o clipboard ainda contiver o
  texto colado (tolera CRLF). Coberto por `tests/test_clipboard.py`, com pyperclip e
  pynput falsos.
- [x] Se o próprio salvamento falhar, manter acesso ao texto em memória e comunicar
  a falha; não informar “salvo” sem confirmação de escrita.
  *Evidência (`7204c08`):* sem gravação confirmada, os avisos dizem "Texto colado, mas não foi
  possível salvá-lo no Histórico." ou "Não foi possível colar nem salvar o texto.". No
  segundo caso, o texto vai para a área de transferência. O último resultado fica em
  memória para "Copiar último ditado".
- [x] Medir persistência separadamente e preservar a definição de latência até colar.
  *Evidência (`7204c08`):* novo estágio `latency.persist`. O `total` continua soltar→colar e agora o
  inclui. `latency_report.py` e o rodapé da janela mostram o `persist`, e o relatório
  conta as entregas por estado. Na cópia local do dataset real, salvar antes de colar
  (WAV de 6 s + linha) levou 13,7 ms de mediana (máx. 19,7 ms), cerca de +0,4% no P50
  total de 3,06 s. Registrar a entrega, já depois da colagem, levou 14,8 ms.
- [x] Testar exceção de clipboard/teclado, falha de atualização do estado, retry manual,
  encerramento intermediário e erro de disco com dependências de SO substituídas nos testes.
  *Evidência (`7204c08`):* `tests/test_app_delivery.py` (11), `tests/test_clipboard.py` (6), testes
  novos em `test_storage.py` (prazo por chamada, inclusive contra outro processo, e
  `mark_interrupted`), `test_data_collector.py` e `test_api.py` (`retry_paste`, selo e
  `persist`). No total, 374 testes.

**Arquivos:** `app.py`, `platform/clipboard.py`, `training/data_collector.py`,
`ui/api.py`, `ui/web/index.html`; testes de pipeline, armazenamento e clipboard.

**Concluído quando:** falha de colagem não elimina o resultado; reiniciar o app não
provoca colagem duplicada. `sent` significa atalho enviado sem exceção, não confirmação
de que um aplicativo externo inseriu o texto.
*✔ 24/09/2026 (`7204c08`) na lógica e numa cópia do dataset real.* Falta o ensaio manual com o app
aberto (colagem falhando de verdade, reinício no meio): fica para o R1, junto dos
demais ensaios. O Histórico ainda exibe o cru ou a correção; exibir o `final_text` é
a A3.

### A3 — Histórico fiel ao resultado

Reutilizar `Api.list_history()`, `_display_text()`, edição existente e componentes
do Histórico. O esquema abaixo é uma proposta de campos adicionais, compatível
com leitores que ignoram chaves desconhecidas.

| Campo | Significado |
|---|---|
| `transcription` | Texto original do ASR, preservado |
| `polished` | Saída do LLM quando houver; permanece distinta de correção humana |
| `final_text` | Conteúdo após polimento, dicionário, snippet ou comandos inline |
| `paste_payload` | Texto exato preparado para a última tentativa, incluindo espaço de emenda |
| `ground_truth` | Correção explicitamente gravada pelo usuário; sem preenchimento automático |
| `delivery` | Estado, número de tentativas, horário e código de erro da entrega |
| `model_info` | Identificação de ASR/polimento, revisão, adapter e dispositivo |

**Decisão de 24/09/2026:** "Editar" corrige a **transcrição original** (ou a correção
anterior), nunca o texto polido exibido. A correção vira `ground_truth`, que é rótulo de
treino do ASR e fonte das sugestões do dicionário; partir do polido tiraria o rótulo do
que foi dito no áudio. A janela avisa ao abrir o editor. `model_info` fica para a A4,
junto do registro de modelo/provedor do polimento.

- [x] Salvar `final_text` em todos os caminhos de texto, incluindo snippets e quebras de linha.
  *Evidência (`2626fe0`):* feito na A2 (`7204c08`), inclusive nos snippets e em "Parágrafo." dito
  sozinho (`"\n\n"`). Testes novos: `test_paragrafo_sozinho_salva_a_quebra_como_final`
  e `test_final_reflete_polish_dicionario_e_comandos_inline`.
- [x] Exibir por padrão correção humana, depois `final_text`, depois `polished`,
  depois `transcription`; para campos de texto, verificar presença/`None`, sem
  descartar quebras de linha significativas por uma normalização genérica.
  *Evidência (`2626fe0`):* `ui/api._display_version`: campo presente e não vazio, sem `strip`. Um
  final `"\n\n"` aparece como "¶ Novo parágrafo", e as quebras dentro do texto
  aparecem (`white-space: pre-wrap`).
- [x] Em registros antigos, identificar a versão exibida e não afirmar que é o
  texto exato colado quando esse dado não existe.
  *Evidência (`2626fe0`):* `list_history` informa `versao` (dica no texto) e `final_registrado`. O
  painel das antigas diz: "Entrada antiga: o texto exato que foi colado não ficou
  registrado."
- [x] Oferecer detalhes “Original”, “Polido” e “Final”, somente quando disponíveis;
  mostrar falha/pendência de colagem sem apresentar texto pendente como entregue.
  *Evidência (`2626fe0`):* botão "Versões do texto", que só aparece com 2 ou mais versões
  distintas. Iguais em sequência se juntam ("Polido · Final"); a exibida fica
  destacada. Com a colagem falha ou incerta, o "Final" ganha o estado ("não colado").
- [x] Fazer busca, cópia e reutilização seguirem a versão selecionada de forma consistente.
  *Evidência (`2626fe0`):* busca, "Copiar" e "Reusar" da linha usam a versão exibida; cada versão
  do painel tem o próprio "Copiar". "Tentar colar novamente" usa o `final_text`.
- [x] Manter a ação de correção explícita: exibir/copiar/recuperar não cria `ground_truth`.
  *Evidência (`2626fe0`):* só `update_entry` grava `ground_truth` (testes
  `test_listar_nao_escreve_nada` e `test_retry_paste_nao_cria_correcao`).
- [x] Preservar a seleção de treino em `training/selection.py`; `final_text` e
  `paste_payload` não passam a ser rótulos humanos automaticamente.
  *Evidência (`2626fe0`):* `selection.py` intocado; `test_resultado_entregue_nunca_vira_rotulo`.
- [x] Manter comandos de ação, como “desfazer”, fora do histórico de conteúdo.
  *Evidência (`2626fe0`):* o desfazer continua saindo antes de salvar
  (`test_comando_inteiro_envia_undo_sem_colar_nem_salvar`).
- [x] Testar dados legados, final sem polish, snippet, parágrafo, correção humana,
  espaço entre segmentos e invariância do sinal de treino.
  *Evidência (`2626fe0`):* testes novos em `test_api.py` (ordem de exibição, quebra pura, versões,
  base da edição), `test_app_delivery.py` e `test_training_selection.py`; 383 testes.
  Na janela em modo maquete, conferidos no Chrome: selo, painel de versões, cópia por
  versão e edição a partir do original, com Esc devolvendo o texto exibido.

**Concluído quando:** o usuário recupera o resultado final sem perder acesso à fala
original; registros antigos continuam utilizáveis e o treino mantém sua semântica.
*✔ 24/09/2026 (`2626fe0`).* Leitura, sem gravação, do histórico real (223 ditados, metadata com o
mesmo hash antes e depois): 121 passam a exibir o texto polido, com o botão de versões,
e 102 seguem no original. Nenhum registra ainda o texto colado, porque são anteriores
à A2.

### A4 — Alternância rápida e diagnóstico de latência

Reutilizar `settings.polish_enabled`, leitura de configuração em `_maybe_polish()`,
menu da bandeja e estatísticas existentes.

- [x] Adicionar item marcado “Polimento” na bandeja, sincronizado com Configurações.
  *Evidência (`6c48ad8`):* submenu "Modo de ditado" com dois itens de rádio, que gravam
  `polish_enabled` no mesmo `settings.json` da janela. A sincronia vale nos dois
  sentidos: a janela recebe um `settings_token` no status e a chave do Polimento
  acompanha, sem sobrescrever campos em edição; a bandeja redesenha o menu quando o
  observador do arquivo vê o modo mudar. No Windows, o pystray só redesenha o menu
  depois de uma ação dele. Por isso, "Copiar último ditado" (A2) ficou sempre ativo e
  avisa quando ainda não há ditado, e a marca de "Modo mãos-livres" passou a seguir o
  clique no orb.
- [x] Apresentar a diferença em linguagem simples: “Rápido” usa ASR, dicionário e
  comandos; “Com polimento” acrescenta a limpeza pelo provedor escolhido.
  *Evidência (`6c48ad8`):* na bandeja, os itens "Rápido: transcrição, dicionário e comandos" e
  "Com polimento: + limpeza por <provedor>"; a janela explica os dois modos, o custo de
  tempo e o fallback. Ao ligar o polimento sem a chave do OpenRouter, a bandeja avisa.
- [x] Tornar a preferência efetiva no próximo item processado, sem reiniciar o app;
  não alterar uma requisição já em andamento.
  *Evidência (`6c48ad8`):* `_maybe_polish` lê as preferências no começo de cada item; a chamada em
  andamento segue com o que leu (`test_troca_de_modo_vale_no_proximo_item_da_fila`).
- [x] Evitar que a alteração pela bandeja sobrescreva outra preferência salva pela
  janela: coordenar também o ler–mesclar–gravar de `settings.json` entre processos.
  *Evidência (`6c48ad8`):* `save_settings` relê o arquivo sob um lock entre processos
  (`settings.lock`) e grava por temporário único, com novas tentativas. Se o arquivo
  estiver preso, a gravação falha em vez de apagar as outras escolhas. Checagem de
  mutação com dois processos e 60 gravações cada, 5 rodadas: o código antigo perdeu
  gravações em 2 rodadas e teve de 44 a 62 falhas de E/S por rodada; o novo, nenhuma
  (`test_dois_processos_gravando_nao_perdem_mudancas`).
- [x] Registrar modelo/provedor, modo escolhido e motivo de fallback; distinguir
  texto legitimamente inalterado de falha/timeout na resposta do polimento.
  *Evidência (`6c48ad8`):* cada ditado grava `model_info` com o ASR, o dispositivo, se o adapter
  estava carregado e o polimento: `mode` (`rapido`/`polimento`/`direto`), `provider`,
  `model` e `outcome`. O `outcome` é `changed`, `unchanged` ou `fallback`, este com
  `reason`: `sem chave`, `prazo total`, `tempo esgotado`, `HTTP 5xx`, `sem conexão`,
  `resposta inesperada`, `resposta vazia`, `comando de voz perdido` ou `saída
  desproporcional` (`polish.polish_with_reason`/`polish_local.polish_with_reason`).
- [x] Separar P50/P95 por modo e modelo. Não misturar candidatos no mesmo baseline.
  *Evidência (`6c48ad8`):* `wisprflow.telemetry` (novo, puro) classifica cada ditado e é usado pelo
  `latency_stats` da janela e pelo `latency_report.py`. Saem o total por modo, o
  polimento por "provedor · modelo" e os desfechos. Os 150 ditados antigos aparecem
  como "openrouter · modelo não registrado", sem inventar o modelo.
- [x] Conferir o orçamento de espera: atualmente nuvem usa 4 s e local/embarcado 30 s.
  Antes de expor limites menores, validar deadline total; timeout de socket e
  interrupção de geração não garantem, sozinhos, um teto para carregamento + inferência.
  *Evidência (`6c48ad8`):* nos provedores HTTP (nuvem 4 s, servidor local 30 s), o prazo agora é
  total. A chamada roda numa thread e, passado o prazo, o ditado segue com o cru
  (`prazo total`). Antes, o timeout valia por operação de socket e a resolução de nome
  ficava de fora (`test_prazo_total_vale_mesmo_com_o_socket_parado`).
  - [x] Embarcado: a geração tem teto (30 s), mas o **carregamento** do modelo não. O
    1º ditado depois de ligá-lo, ou de trocar o modelo, espera o carregamento inteiro.
    Proposta: pré-carregar fora do caminho do ditado. Até lá, nada de expor limites
    menores para o embarcado.
    *Evidência (`a811b03`):* `polish_local.preload()` carrega o modelo numa thread na partida da
    bandeja e quando o polimento embarcado é ligado. O app chama o provedor com
    `wait_load=False`: enquanto o modelo sobe, ele cola o cru com o motivo "carregando
    modelo". Um carregamento que falhou (ex.: download sem rede) só é retentado depois
    de 60 s ("modelo indisponível"), não a cada ditado. Testado com carregamento falso,
    sem baixar modelo.
- [x] Testar alternância com item na fila, offline, erro de provedor e fallback cru.
  *Evidência (`6c48ad8`):* `tests/test_app_mode.py` (servidor local fora do ar → `sem conexão`;
  HTTP 503; fila com troca de modo; bandeja), `tests/test_telemetry.py`, testes novos
  em `test_polish.py`, `test_settings.py` e `test_api.py`; 410 testes no total.

**Concluído quando:** alternar pela bandeja funciona sem reinício e as medições
permitem atribuir lentidão ao modelo/modo correto. Atalho global adicional fica para
uma segunda etapa, se a opção da bandeja não atender ao uso.
*✔ 24/09/2026 (`6c48ad8`) na lógica.* O menu da bandeja só pode ser conferido com o app aberto:
fica para o ensaio manual do R1. No `settings.json` real, as 5 escolhas de fato ficam, e
13 valores iguais ao padrão saem na próxima gravação, inclusive o `openrouter_model`
congelado.

### A5 — Documentação e CI alinhados ao produto

- [x] Atualizar README com os três provedores, padrão real, orb, mãos-livres, prévia,
  dicionário e snippets; revisar instruções que descrevem comportamento antigo.
  *Evidência (`cfa5e0c`):* o README dizia que o provedor era só o OpenRouter, com padrão
  `gemma-3-4b-it`, e dava um exemplo de polimento que troca as palavras do falante (o
  prompt proíbe). Agora cobre os três provedores e o padrão real, a janela, o orb, a
  prévia, o mãos-livres, os comandos de voz, o dicionário, os snippets, o Histórico com
  recuperação, o "Modo de ditado", os prazos e fallbacks do polimento e o
  `check_models.py`. A estrutura do projeto lista os módulos atuais.
- [x] Reconciliar `ROADMAP.md` e `TEMPO_REAL.md`: marcar entregas já feitas, retirar
  decisões já resolvidas e registrar as quatro falas longas do novo recorte.
  *Evidência (`cfa5e0c`):* no ROADMAP, as entregas do plano foram para "Feito", "AI auto-edits" virou
  ✅ na comparação com a Wispr, o polimento deixou de aparecer como trabalho futuro (o
  padrão antigo `gemma` foi corrigido) e "o app é tray-only" saiu. No TEMPO_REAL entrou o
  recorte de 24/09. Em vez de 4, já eram **5 falas ≥30 s** em 152 ditados, com total P50
  de 7,2 s. A F2 segue parkeada, com uma proposta de critério de reabertura, e as 4
  "decisões em aberto" viraram resolvidas.
- [x] Atualizar `ARCHITECTURE.md` com armazenamento, campos e ordem salvar–colar.
  *Evidência (`cfa5e0c`):* reescrito. Traz o mapa de módulos atual, a plataforma com o orb e
  `copy_text`/`send_undo`, as threads (prévia, VAD, observador de preferências), a seção
  "Ditado, histórico e entrega" (ordem salvar → colar → registrar, estados, tabela de
  campos, lock) e a seção de preferências. A ordem de busca do `DATA_DIR` estava errada e
  foi corrigida.
- [x] Conferir instruções da UI contra código, inclusive aplicação do microfone na
  próxima gravação e reinício necessário para mudanças de dispositivo/modelo.
  *Evidência (`cfa5e0c`):* o microfone vale na próxima gravação (a bandeja relê o arquivo), mas a
  janela não dizia; agora diz, na descrição e no aviso. "Processamento" passou a informar
  que vale ao reiniciar, e o modelo, que o adapter é carregado ao iniciar. Prévia ("vale na
  próxima gravação"), orb ("vale ao reiniciar") e atalho (na hora) já batiam com o código.
- [x] Adicionar Python 3.14 ao CI inicialmente em Windows; manter 3.11/3.12 existentes
  e ampliar outras combinações após confirmar dependências nos respectivos sistemas.
  *Evidência (`cfa5e0c`):* `ci.yml` ganhou `windows-latest` / 3.14 em `include`. **Ainda não
  executado:** o CI roda no GitHub e não houve push.
- [x] Resolver a promessa `requires-python >=3.10`: verificar instalação/testes em 3.10
  ou documentar e ajustar a versão mínima conforme o resultado, sem adivinhar suporte.
  *Evidência (`cfa5e0c`):* não há Python 3.10 nesta máquina e o CI nunca testou o 3.10, então a versão
  mínima passou a **3.11**, a menor que o CI roda (`pyproject`, README, CONTRIBUTING).
  Checagem local de apoio: os 87 arquivos compilam no Python 3.11.9 e a gramática do 3.10
  passa (`ast` com `feature_version`); só dependências e comportamento no 3.10 seguem sem
  prova.
- [x] Manter Ruff na versão já fixada e dependências no `pyproject.toml`.
  *Evidência (`cfa5e0c`):* `ruff==0.15.18` segue fixado no extra `dev`; a exceção à regra de não
  fixar versões está explicada no CONTRIBUTING.
- [x] Registrar combinação conhecida de bibliotecas para reproduzir experimentos;
  atualizar dependências por necessidade comprovada, em ambiente isolado.
  *Evidência (`cfa5e0c`):* o CONTRIBUTING ganhou a seção "Reprodutibilidade", com a tabela da
  combinação de 24/09 (Python 3.14.0, torch 2.12.1+xpu, transformers 5.4.0,
  huggingface-hub 1.8.0, peft 0.19.1, pywebview 6.2.1, pythonnet 3.1.0, silero-vad 6.2.1,
  portalocker 4.4.0, ASR `3edf997e`). Aponta o `baseline_report.py` como registro e fixa
  a regra: atualizar em venv separado e registrar um baseline novo depois.

**Concluído quando:** instruções reproduzem o comportamento entregue e CI cobre o
Python do ambiente de uso. Um teste local em Windows não comprova suporte nos três SOs.
*✔ 24/09/2026 (`cfa5e0c`) nas instruções.* A parte do CI (3.14 e o vigia semanal) só se confirma
na primeira execução no GitHub, depois do push.

## 5. Modelos: o que atualizar e o que avaliar

### M1 — Migração imediata do gerador de frases

**Recomendação:** trocar o padrão da geração para `google/gemini-3.1-flash-lite`,
já usado pelo projeto no polimento, após um teste específico de geração. Preservar
`OPENROUTER_MODEL` como escolha explícita do usuário. O sucessor 3.5 participa de M2.

- [x] Atualizar o default em `training/adaptive_generator.py` e `.env.example`.
  *Evidência (`547edcd`):* `DEFAULT_MODEL = "google/gemini-3.5-flash-lite"`, lido na hora da chamada
  (`resolve_model()`), não mais na importação. **Desvio da recomendação acima, decidido
  por teste:** a pedido ("os modelos seguem evoluindo"), o 3.1 virou controle e os
  lançamentos mais novos entraram na disputa. `bench/eval_generator.py` (novo) usa o
  prompt, a validação e o cliente da produção, com 8 palavras sintéticas e 10 frases por
  chamada. Regra fixada antes do reteste: o 3.5 só vira padrão se empatar em validade,
  cobertura e ponto final e não piorar a latência mediana.

  | Rodada (24/09/2026) | Modelo | Válidas | Cobertura | Sem ponto final | Mediana | Custo/chamada |
  |---|---|---:|---:|---:|---:|---:|
  | 1ª (2 chamadas cada) | 3.1 Flash-Lite | 100% | 100% | 0 | 2,55 s | US$ 0,00031 |
  | 1ª | 3.5 Flash-Lite | 100% | 100% | 10 de 20 | 1,76 s | US$ 0,00042 |
  | 1ª | 3.8 Flash | 100% | 100% | 0 | 16,45 s | US$ 0,00822 |
  | Reteste (3 chamadas cada) | 3.1 Flash-Lite | 100% | 100% | 0 | 2,27 s | US$ 0,00029 |
  | Reteste | **3.5 Flash-Lite** | 100% | 100% | 0 | **1,85 s** | US$ 0,00044 |

  Entre as rodadas, o prompt passou a exigir pontuação final e a validação passou a
  completá-la: a leitura guiada calcula o WER **com** pontuação (`read_aloud.py:117`) e
  a frase vira `ground_truth`. O 3.8 Flash saiu: raciocínio ligado por padrão (3.938
  tokens em 2 chamadas), 6,5× mais lento, sem ganho nesta tarefa. O custo maior do 3.5
  (+50%) é irrisório em valor absoluto (< US$ 0,001 por geração de 20 frases). O
  polimento continua no 3.1 até a M2. No `.env.example` a linha ficou **comentada**:
  instalação nova segue o padrão do código, e um ID fixado ali não prende ninguém a um
  modelo que depois sai do ar, como aconteceu com o 2.0.
- [x] Documentar como reconhecer e substituir configuração explícita antiga, sem
  sobrescrever silenciosamente o `.env` existente.
  *Evidência (`547edcd`):* `RETIRED_MODELS` + `retired_model_warning()`: o ID antigo explícito
  continua sendo usado, com aviso e a troca sugerida; o `.env` nunca é reescrito.
  Instruções no `.env.example`, README e CLAUDE.md. O `.env` desta máquina fixava
  `google/gemini-2.0-flash-001`, ausente do catálogo; a linha foi apagada em 24/09/2026
  com autorização (arquivo fora do git), e a geração passou ao padrão novo.
- [x] Validar retorno não vazio, quantidade de frases, palavras-alvo e instruções
  de formato; evitar adicionar respostas inválidas à fila.
  *Evidência (`547edcd`):* `validate_sentences()` descarta linha sem palavra-alvo (normalizada como
  sai do `error_analyzer`), fora de 5–18 palavras (pedido 8–15, folga 3), com símbolo,
  repetida ou além das `n`; tolera numeração, marcador e aspas e completa a pontuação
  final. Zero válidas → `GenerationError` (não herda de `ValueError`, que os chamadores
  leem como "falta a chave"). Chamada com timeout de 60 s e 1 nova tentativa (antes:
  padrão do SDK, 600 s).
- [x] Cobrir modelo indisponível, timeout e resposta sem conteúdo em testes isolados.
  *Evidência (`547edcd`):* `tests/test_adaptive_generator.py` (20 testes, cliente falso, sem rede):
  404 e 400 "not a valid model ID" com exceções reais do SDK, `APITimeoutError`,
  conteúdo `None`/vazio/sem `choices` e resposta sem frase válida — em todos a fila
  continua igual.
- [x] Fazer uma chamada de validação com palavras sintéticas e registrar o resultado.
  *Evidência (`547edcd`; 24/09/2026, autorizada):* `request_sentences()` com 6 palavras sintéticas,
  `n=5`, `google/gemini-3.1-flash-lite` → servido pelo mesmo ID, `finish_reason` `stop`,
  2,13 s, 165 + 88 tokens, US$ 0,000173; **5/5 frases válidas**; fila e `.env`
  intocados. Depois, as 12 chamadas da comparação acima (também autorizadas), todas
  sem erro: o padrão novo passou nas 5 chamadas que fez. Total do dia: 13 chamadas,
  ≈ US$ 0,02.
- [x] Revisar também os IDs de gold/juiz em `bench/lineup.py` antes do próximo benchmark.
  *Evidência (`547edcd`):* catálogo público do OpenRouter em 24/09/2026 (consulta sem chave). Gold e
  juiz `google/gemini-3.1-pro-preview` seguem ativos, sem data de expiração; mantidos
  pela continuidade com os rounds anteriores. Todos os candidatos do lineup estão
  ativos. A reserva `deepseek/deepseek-v3.2` saiu da lista (expira em 28/09/2026).

**Concluído quando:** nenhuma instalação nova depende do padrão Gemini 2.0 e a geração
com o substituto funciona; escolhas explícitas do usuário são respeitadas.
*✔ 24/09/2026 (`547edcd`)*; o `.env` desta máquina foi corrigido no mesmo dia.

### M2 — Candidatos de polimento

Disponibilidade foi verificada em páginas do mantenedor/provedor. A coluna de ação
é recomendação para este projeto, não um resultado de benchmark.

| Candidato | Evidência e adequação | Ação proposta |
|---|---|---|
| `google/gemini-3.1-flash-lite` | Padrão atual, com resultados locais prévios | Manter como controle |
| `google/gemini-3.5-flash-lite` | Versão estável documentada pela Google em julho/2026 e listada no OpenRouter | Primeiro desafiante na nuvem |
| `Qwen/Qwen3.5-0.8B` | Checkpoint compacto oficial | Triagem local de velocidade/qualidade |
| `Qwen/Qwen3.5-2B` | Checkpoint oficial entre os tamanhos pequenos | Primeiro candidato local de equilíbrio |
| `Qwen/Qwen3.5-4B` | Checkpoint maior da mesma família | Avaliar se 2B perder qualidade e houver memória |
| `google/gemma-4-E2B-it` | Família atual; existe também quantização oficial GGUF | Segundo candidato local, começando pelo servidor compatível |

Fontes: [Gemini 3.5 — Google](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite),
[Gemini 3.5 — OpenRouter](https://openrouter.ai/google/gemini-3.5-flash-lite),
[Qwen 0.8B](https://huggingface.co/Qwen/Qwen3.5-0.8B),
[Qwen 2B](https://huggingface.co/Qwen/Qwen3.5-2B),
[Qwen 4B](https://huggingface.co/Qwen/Qwen3.5-4B),
[Gemma E2B](https://huggingface.co/google/gemma-4-E2B-it),
[GGUF oficial](https://huggingface.co/google/gemma-4-E2B-it-qat-q4_0-gguf).

**Atualização de 24/09/2026 (catálogo do OpenRouter e teste do gerador na M1):** preços
de 3.1 e 3.5 Flash-Lite confirmados. Há lançamentos que a tabela acima não cobre:
`google/gemini-3.6-flash`, `3.7-flash` e `3.8-flash` (jul–set/2026, US$ 0,75 / US$ 3,75).
Eles vêm com raciocínio ligado; no gerador, o 3.8 levou ~16 s por chamada. Para o
polimento, que tem teto de 4 s, só entram na triagem com raciocínio desligado ou mínimo,
se a rota permitir — medir isso antes de descartar.

**Custo da nuvem consultado em 16/09/2026:** valores padrão por milhão de tokens,
entrada/saída: 3.1 Flash-Lite **US$ 0,25 / US$ 1,50**; 3.5 Flash-Lite
**US$ 0,30 / US$ 2,50**. A versão nova pode custar mais; comparar custo por ditado
com consumo real, sem assumir economia. [3.1](https://openrouter.ai/google/gemini-3.1-flash-lite),
[3.5](https://openrouter.ai/google/gemini-3.5-flash-lite).

**Compatibilidade:** o loader embarcado atual usa `AutoModelForCausalLM` e tokenizer.
Os exemplos oficiais de Qwen3.5/Gemma 4 incluem interfaces multimodais; trocar somente
o ID pode não funcionar. Preferir primeiro o provedor `local` existente com runtime
compatível e quantização identificada. Depois avaliar integração embarcada, templates,
modo sem raciocínio e memória compartilhada com Whisper. “E2B” não deve ser tratado
como estimativa automática de RAM de um modelo denso de 2 bilhões de parâmetros.

Existe família **Qwen3.8** mais recente, incluindo 27B e variantes muito maiores.
Ela fica fora da primeira rodada por adequação ao hardware e à tarefa; Qwen3.5 foi
selecionado pelos tamanhos compactos disponíveis, não por ser a família mais nova.
[Releases oficiais Qwen](https://github.com/QwenLM/Qwen3.8).

**Regra da rodada 1 na nuvem (fixada em 24/09/2026, antes de rodar; deriva da seção 6).**
Um desafiante só substitui o controle `3.1-flash-lite` se: (1) não tiver mais casos
marcados de fidelidade que o controle e a revisão humana dos marcados não achar alteração
crítica; (2) a nota geral do juiz não cair mais que 0,3 e a de fidelidade não cair; (3)
reduzir o P50 em ≥ 20% sem piorar o P95 em mais de 10% nem aumentar a fração acima de
4 s — e repetir isso numa 2ª rodada; (4) não tiver mais erros. Passar em 1, 2 e 4 sem 3
é empate: fica o controle. O `3.8-flash` é exploratório — só seria utilizável com o app
enviando `reasoning.effort=minimal`, que ele ainda não envia.

**Rodada 1 na nuvem (24/09/2026, autorizada até US$ 2).** `bench/eval_polish_corpus.py`
(novo) roda os 56 casos do corpus v1 proposto, com o texto cru do histórico e o prompt de
produção. Cada caso tem 3 repetições intercaladas em ordem sorteada (semente `24092026`).
Gold e juiz: `gemini-3.1-pro-preview`; o juiz vê os candidatos lado a lado, às cegas.
Latência e custo vêm de 168 chamadas por modelo; as notas avaliam a 1ª saída de cada caso.
Custo: US$ 1,56, mais US$ 0,08 do piloto de 2 casos.

| Modelo | Geral | Fidelidade | Limpeza | P50 | P95 | > 4 s | Marcados | US$/mil ditados |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 3.1 Flash-Lite (controle) | 8,79 | 8,91 | 9,61 | 1,60 s | 2,06 s | 1,2% | 4 | 0,15 |
| 3.5 Flash-Lite | 8,68 | 9,73 | 8,77 | 1,31 s | 1,70 s | 0,6% | 0 | 0,20 |
| 3.8 Flash (`effort: minimal`) | 9,29 | 9,57 | 9,48 | 2,90 s | 14,65 s | 30,4% | 2 | 1,31 |

Nenhuma chamada falhou, e cada resposta veio do ID pedido. O P50 do controle bate com a
telemetria do app (polimento P50 1,53 s). Três casos do corpus não chegam ao polimento no
app: "Novo parágrafo.", "Parágrafo." e "Apague isso.", que `commands` intercepta antes.

Nos 53 que chegam, a nota geral fica em 8,91 (3.1), 8,60 (3.5) e 9,25 (3.8). A perda do 3.5
se concentra nas falas médias (7,94 contra 8,83) e longas (7,50 contra 8,50) e vem da
limpeza. Em 30 casos o gold editou o texto: o 3.5 devolveu 12 deles sem mudança
(manteve "né", "e tal", pergunta sem "?"); o 3.1, só 1.

**Veredito pela regra: fica o 3.1.** O 3.5 passa em (1) (nenhum caso marcado) e em (4)
(nenhum erro). Passa em (2) no corpus inteiro (−0,11; fidelidade +0,82), mas falha em
(3): o P50 caiu 18%, abaixo dos 20% exigidos. Pela regra, é empate. Nos 53 que chegam ao
polimento, (2) também falha (−0,31). O 3.8 teve as melhores notas, mas `effort: minimal`
não desliga o raciocínio (39.282 tokens). Em 30% das chamadas ele passa do teto do app,
onde o ditado cairia no cru, e custa 8,7 vezes o controle. Fica fora como padrão.

**Achados no controle** (revisão humana dos marcados):
- O 3.1 apagou "apague isso" dito no fim da fala nos dois casos do corpus: "Teste 1, 2,
  3. Apague isso." virou "Teste 1, 2, 3.". Como a fala inteira não é o comando, o app não
  intercepta, e o polimento executa parte da instrução; sem polimento, o texto sai
  inteiro. O 3.5 e o 3.8 preservaram a frase. É alteração de intenção: reprova o gate
  de fidelidade até ser corrigida.
- Para "Novo parágrafo." sozinho, o 3.1 respondeu como assistente ("aguardo a próxima
  entrada"). No app esse caso é interceptado antes, mas mostra o risco em entradas curtas.
- Os 2 casos marcados do 3.8 são falsos positivos. A "negação a menos" vinha de uma
  autocorreção do tipo "no X não, no Y", resolvida corretamente.

- [x] Bench do polimento sobre o corpus fixo, na nuvem.
  *Evidência (`7c573f8`):* `bench/eval_polish_corpus.py` e `tests/test_eval_polish_corpus.py`;
  relatório local `bench/results/polish_corpus_20260924-145547` (`.md`/`.json`).
  - [ ] Provedor `local` no mesmo bench (hoje só OpenRouter); o `bench/eval_polish.py`
    antigo continua cobrindo `embedded`.
- [x] Rodar primeiro 3.1 × 3.5 na nuvem. *Evidência (`7c573f8`):* rodada 1 acima, com o
  3.8 como exploratório.
  - [ ] Depois, Qwen3.5-0.8B/2B e Gemma E2B locais.
- [ ] Verificar disponibilidade real dos IDs/rotas e suporte do runtime antes de baixar
  pesos. *Nuvem feita:* catálogo conferido com `check_models.py` e o modelo servido
  registrado em cada chamada. Falta o runtime local.
- [ ] Usar somente texto para polimento, sem raciocínio quando suportado e com saída
  limitada. *Nuvem:* 3.1 e 3.5 não raciocinam (0 tokens); no 3.8, a rota não deixa
  desligar. Falta limitar a saída: hoje nem o app nem o bench mandam `max_tokens`.
- [ ] Medir carregamento frio, execução quente, memória, erros, fallback e contenção
  com Whisper/prévias; throughput de servidor não equivale a latência deste app.
- [ ] Reavaliar 4B somente se a rodada menor justificar o custo.
- [ ] Registrar vencedor ou manutenção do padrão, com configuração e resultado
  reproduzíveis. *Nuvem:* manutenção do 3.1, com script, semente, modelos, gold e juiz
  registrados acima. Falta a rodada local.
- [x] Corrigir o apagamento de "apague isso" no fim da fala: o prompt deve manter
  comandos de voz verbatim, como já faz com "novo parágrafo". Revalidar os casos marcados.
  *Evidência (`49f7949`):* regra nova no `SYSTEM_PROMPT` e um 6º exemplo few-shot com "apaga isso" no
  fim da fala, preservado. Além do prompt, `polish.guard_output()` passa a valer para os
  três provedores: saída vazia, comando perdido (`commands.lost_command`) ou saída
  desproporcional ao ditado fazem o app colar o cru. Para "novo parágrafo" vale o efeito:
  virar a própria quebra de linha não conta como perda.
  - Validação (24/09/2026, dentro do orçamento da M2): 3.1 com o prompt novo, 53 casos ×
    3 repetições, sem juiz, US$ 0,027. Os dois casos passaram a manter "apague isso" nas
    3 repetições, e um terceiro, que a rodada 1 não tinha marcado, também (um "apaga
    isso" no meio da frase tinha sumido). O prompt novo mudou 16 das 53 saídas; o ruído
    entre repetições do mesmo prompt foi de 3. Das 16, 3 são os comandos e 3 são "novo
    parágrafo", que agora fica como frase em vez de já virar quebra (efeito final igual).
    Outras 4 ficaram mais fiéis ao cru: o 3.1 parou de trocar "tu" por "você" e de
    expandir ou inserir palavras, e agora deixa como o gold uma sigla ditada letra a
    letra, que antes juntava. Mais 3 são neutras. **Possível regressão em 1 caso:** tirou um "tipo de" que
    era conteúdo, não muleta, nas 3 repetições. A lista de muletas do prompt cita "tipo";
    confirmar na rodada 2 com juiz antes de mexer. P50 1,63 s (antes, 1,60 s). Houve 1
    erro de conexão em 159 chamadas.
  - Guarda repetida offline sobre as saídas já salvas: na rodada 1, disparou em 4 saídas
    do 3.1 (os 3 comandos e um "novo parágrafo" final engolido), em 1 do 3.5 ("novo
    parágrafo" virou quebra simples) e em 1 do 3.8 (resposta de assistente em vez do
    texto). Sobre as 159 saídas do prompt novo, nenhuma. Nenhum disparo indevido.
- [x] Preparar o bench para a rodada 2: pular os casos que o app intercepta, guardar
  cada repetição e contar à parte as respostas vazias (hoje contam como "inalterado").
  *Evidência (`49f7949`):* `eval_polish_corpus.py` espelha os curtos-circuitos do app (comando,
  comando de texto, snippet), usa o vocabulário do dicionário e registra cada repetição
  (texto, latência, custo, marcas, o que o app colaria). Também conta respostas vazias,
  estabilidade entre repetições e disparos da guarda, grava a impressão digital do
  prompt (`prompt_id`) e aceita `--no-judge` para checagens baratas. Testes novos em
  `tests/test_eval_polish_corpus.py`.
- [x] Definir como um padrão novo chega a quem já salvou preferências: `save_settings()`
  grava **todas** as chaves, inclusive `openrouter_model`, então o valor da época fica
  congelado (visto em 24/09/2026 no `settings.json` desta máquina, a mesma armadilha do
  `.env`). Opções: gravar só o que o usuário escolheu, ou migrar valores iguais ao
  padrão anterior. Coordenar com o ler–mesclar–gravar da A4. Sem urgência enquanto o
  padrão do polimento não mudar.
  *Evidência (`6c48ad8`):* resolvido na A4. O arquivo guarda só o que difere do padrão; valores
  iguais ao padrão, inclusive os gravados por versões antigas, saem na gravação
  seguinte. Assim, um padrão novo chega a quem nunca escolheu outro valor
  (`test_valor_da_epoca_nao_congela_o_padrao`). Quem escolheu explicitamente o mesmo
  valor do padrão também passa a seguir o padrão; é o comportamento esperado para
  escolha de modelo.

**Rodada 2 na nuvem: Claude Haiku 5.5 pela API da Anthropic (11/11/2026).** Pedida pelo
usuário, que tem créditos na Anthropic e planeja o lançamento público. Mesma regra da
rodada 1 (fixada em 24/09/2026), mesmo corpus (53 casos que chegam ao polimento), 3
repetições intercaladas, semente `24092026`, prompt `42719d6e3477`. Gold e juiz desta vez:
`claude-opus-5-5` com esforço alto (créditos da Anthropic em vez do OpenRouter) — é da
mesma família de um candidato; como o candidato não venceu, o viés possível não muda o
veredito. Custo: US$ 0,98 (mais US$ 0,04 do piloto de 2 casos). O Haiku foi chamado direto
na API, com o pedido de produção (`polish.anthropic_params`).

| Modelo | Geral | Fidelidade | Limpeza | P50 | P95 | > 4 s | Marcados | Estáveis | US$/mil ditados |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 3.1 Flash-Lite (controle) | 8,79 | 9,13 | 9,40 | 1,36 s | 1,86 s | 0,6% | 1 | 51/53 | 0,17 |
| Haiku 5.5, raciocínio desligado | 8,45 | 8,85 | 9,00 | 1,18 s | 1,83 s | 0% | 2 | 28/53 | 0,11 |
| Haiku 5.5, raciocínio adaptativo, esforço baixo | 8,68 | 9,25 | 9,21 | 1,10 s | 1,59 s | 0% | 1 | 39/53 | 0,11 |

**Veredito pela regra: fica o 3.1 Flash-Lite como padrão.** O Haiku com esforço baixo
passa em (1) (1 caso marcado, como o controle — o mesmo, uma autocorreção "no PDF não, no
HTML"), em (2) (geral −0,11; fidelidade +0,12) e em (4) (nenhum erro), mas não em (3): o
P50 caiu 19%, abaixo dos 20% exigidos. É empate. Caso a caso, na nota geral: vence 14,
perde 16, empata 23. Ele varia mais entre repetições do mesmo ditado (a API não aceita
`temperature` neste modelo).

**O raciocínio desligado reprova.** Num ditado em forma de pergunta ("Eu quero saber
exatamente…") o Haiku respondeu como assistente nas 3
repetições ("sou um editor de texto, não tenho acesso ao seu projeto…"), com 1,4 a 2 vezes
o tamanho do ditado — abaixo do limite da guarda de tamanho, então o app colaria a
resposta. Com esforço baixo o modelo raciocina só nesses casos (698 tokens de raciocínio em
159 chamadas) e devolve o ditado; nesse caso leva de 1,6 a 3,1 s.

- [x] Provedor `anthropic` no app. *Evidência (`dd813bb`):* catálogo, chave própria, janela,
  motivos "resposta cortada" e "recusado pelo modelo"; `tests/test_polish_anthropic.py`.
- [x] Bench do corpus com modelos da Anthropic e vigilância de catálogo. *Evidência
  (`a1a1978`):* `anthropic:<modelo>[@low|@off]` em candidatos, `--gold` e `--judge`;
  relatório local `bench/results/polish_corpus_20261111-105845` (`.md`/`.json`).
- [x] Padrão do pedido à Anthropic = raciocínio adaptativo com esforço baixo. *Evidência
  (`5d322c9`):* `polish.ANTHROPIC_REQUEST_DEFAULTS`.
- [x] Guarda para resposta de assistente do tamanho do ditado. *Evidência (`a5206e0`):*
  `polish.check_output` descarta a resposta em que a maior parte das palavras não veio do
  ditado (8 ou mais). Nas 807 respostas salvas das rodadas de 24/09 e 11/11 pega as 3 que
  passavam e nenhuma edição legítima.
- [x] O ditado não espera o SDK carregar. Medido em 11/11/2026 com a máquina carregada e o
  antivírus em tempo real: `import anthropic` levou de 37 a 60 s (2.345 módulos; ~25 ms por
  arquivo frio) e a 1ª chamada de um processo, de 1,4 a 2,0 s contra 1,1 s com a conexão
  já aberta. O adaptador sobe o SDK em segundo plano e abre a conexão; até lá o ditado sai
  cru com "carregando modelo". *Evidência (`049f177`):*
  (`tests/test_polish_anthropic.py`, quatro testes de pré-carga).
  - [ ] Medir o import com a máquina livre e decidir se o custo justifica trocar o SDK por
    `urllib` (o adaptador HTTP não tem esse custo e cabe no `.exe` sem dependência nova).
- [ ] Repetir a rodada (a regra pede 2ª rodada para trocar o padrão) e, se o resultado
  apertar, confirmar com o juiz Gemini (~US$ 1,40 no OpenRouter, precisa de ok).
- [ ] Decidir o provedor padrão do lançamento público (decisão de produto: quem instala
  precisa de uma chave de qualquer forma).

### M3 — Candidato novo de transcrição

O checkpoint atual continua sendo o controle especializado em PT-BR. Não foi
confirmado um sucessor direto desse mesmo fine-tune nesta pesquisa; uma eventual
nova revisão deve ser comparada com o cache antes de qualquer atualização.
[Model card atual](https://huggingface.co/freds0/distil-whisper-large-v3-ptbr).

**Candidato prioritário:** `Qwen/Qwen3-ASR-0.6B-hf`; considerar
`Qwen/Qwen3-ASR-1.7B-hf` depois da triagem. A família declara português e inferência
offline/streaming. A versão nativa HF exige **Transformers >=5.13.0**; o ambiente
atual está em **5.4.0**. O caminho original via pacote `qwen-asr` é uma alternativa
distinta, não uma atualização transparente do loader Whisper.
[Integração HF oficial](https://huggingface.co/Qwen/Qwen3-ASR-0.6B-hf),
[pacote original](https://huggingface.co/Qwen/Qwen3-ASR-0.6B).

- [ ] Criar POC em `bench/`, em ambiente isolado, sem substituir o Python/torch do app.
- [ ] Confirmar viabilidade real de Python 3.14 + Windows + XPU, e identificar
  explicitamente fallback para CPU; suporte CUDA não comprova suporte Intel Arc.
- [ ] Implementar adaptação de processor, carregamento, geração e decodificação na POC.
  Não reutilizar cegamente parâmetros específicos do Whisper.
- [ ] Comparar Whisper atual com e sem adapter pessoal; avaliar Qwen inicialmente sem adapter.
- [ ] Medir WER/CER contra referências humanas, nomes, siglas, pontuação, comandos,
  silêncio, ruído, frases curtas e falas de 30–120 s.
- [ ] Medir latência final, primeira prévia, memória e custo de atualizar o runtime.
- [ ] Se aprovado, propor backend ASR opcional com seleção explícita, mantendo Whisper
  recuperável e carregando adapter somente se compatível com base e arquitetura.
- [ ] Registrar decisão antes de implementar seleção de modelos no aplicativo.

O Nemotron já possui POC local e veredito em `bench/nemotron-poc.md`; não repetir a
mesma rodada sem uma versão/configuração nova que justifique. F2 LocalAgreement
permanece condicionado a mais falas longas e melhoria demonstrável.

### M4 — Vigilância contínua de modelos

Incluído em 24/09/2026 a pedido: os modelos seguem sendo lançados e aposentados, e o
padrão precisa ser o modelo certo, atual **e** testado. O Gemini 2.0 saiu do catálogo
sem que nada no projeto avisasse.

- [x] Script que confronta os IDs de nuvem em uso com o catálogo público.
  *Evidência (`7064d4c`):* `bench/check_models.py` (novo; GET sem chave). Reúne padrões do código,
  sugestões da UI, `settings.json`, `OPENROUTER_MODEL` e benches; aponta ID ausente,
  expiração em até 30 dias (`--strict` sai com código 1) e versões mais novas da mesma
  família (preview/data não mudam a família; `:batch` não conta). Primeira rodada
  (24/09/2026): 10 IDs, **1 problema** — o `.env` desta máquina fixa o 2.0, ausente — e
  3 com versão mais nova: `gemini-3.1-flash-lite` (padrão do polimento e escolha no
  `settings.json`) → 3.5 Flash-Lite; `gemini-3-flash-preview` (sugestão da UI e bench)
  → 3.5–3.8 Flash; e o próprio 2.0. Com o `.env` corrigido, `--strict` passou: 0
  problemas, 2 com versão mais nova (ambos da M2).
- [ ] Rodar `bench/check_models.py` antes de cada benchmark e entrega (entra no R1).
- [x] Agendar no CI (semanal, sem chave) junto da A5, abrindo aviso em vez de quebrar o
  build por versão nova.
  *Evidência (`cfa5e0c`):* `.github/workflows/modelos.yml` (segundas, 12:00 UTC, ou manual) roda o
  `check_models.py --strict`. Instala só o que o script importa (medido: `portalocker` e
  `python-dotenv`) e publica o relatório no resumo da execução. Falha, e avisa por
  e-mail, só com ID ausente ou expirando; versão nova aparece no resumo e não quebra o CI
  de testes. Rodado localmente: 9 IDs, 0 problemas. O relatório agora só chama de "sua
  escolha" o que está gravado no `settings.json`. **Ainda não executado no GitHub**, por
  falta de push.
- [x] Na M2, decidir as sugestões da UI (`polish.SUGGESTED_MODELS`) com base no mesmo
  resultado; versão nova só vira padrão depois do bench correspondente.
  *Evidência (`01e255c`):* com a rodada 1, o `gemini-3.5-flash-lite` entrou nas sugestões como
  alternativa testada: mais rápido e mais literal, mas limpa menos. O padrão segue o 3.1.
  As demais sugestões ficam até serem medidas. O `gemini-3-flash-preview` não entrou na
  rodada, e os sucessores da família (3.5–3.8 Flash) vêm com raciocínio ligado: na rodada,
  o 3.8 passou do teto de 4 s em 30% das chamadas.

## 6. Protocolo e critérios para promover um modelo

### Corpus e execução

- [ ] Separar pelo menos 50 casos PT-BR revisados: fala cotidiana, nomes/siglas,
  números/datas, negação, autocorreções, hesitações, comandos e termos do dicionário.
- [ ] Incluir casos sintéticos de fronteira e amostras longas; coletar mais longas
  se as quatro atuais forem insuficientes.
- [ ] Reservar referências humanas de ASR e resultados esperados de polimento
  separadamente. Uma reescrita elegante não é referência literal de transcrição.
- [ ] Usar juiz LLM como apoio à triagem; decisão de fidelidade inclui revisão humana.
- [ ] Executar candidatos com a mesma entrada, prompt e política de timeout;
  começar com triagem curta e ampliar apenas os finalistas.
- [ ] Fazer pelo menos três repetições por caso para finalistas de nuvem; medir
  execuções frias e quentes separadamente nos locais e publicar o tamanho da amostra.
- [ ] Registrar ID, revisão/quantização, runtime, dispositivo, provedor, parâmetros,
  tokens, custo e taxa de falhas. Não versionar áudios/textos pessoais nos relatórios públicos.

### Gates propostos

Metas abaixo são critérios de decisão a validar, não ganhos já obtidos.

| Dimensão | Critério |
|---|---|
| Fidelidade | Nenhuma alteração crítica observada em negação, números, nomes ou intenção no corpus de aceitação; todo caso crítico revisado |
| ASR | WER/CER sem piora material no conjunto e nos recortes; tolerância inicial de até 0,5 ponto percentual absoluto em WER, com revisão dos erros |
| Comandos/snippets | Todos os casos de regressão passam; zero expansão indevida do gatilho no corpus |
| Velocidade | Para substituir padrão por rapidez, buscar redução >=20% no P50 da etapa, sem piora >10% no P95, repetida em nova rodada |
| Qualidade como ganho | Se mais lento, só manter como opção explícita quando a melhora qualitativa justificar; não promover como padrão de velocidade |
| Memória | Coexistência com Whisper e prévias sem OOM, paginação severa ou fallback de dispositivo não identificado |
| Resiliência | Taxa de timeout/erro/fallback não piora; limites e resultados truncados testados |
| Custo | Publicar custo por mil ditados e diferença contra controle; aumento de custo exige benefício registrado |
| Reversibilidade | Voltar ao modelo anterior sem perder histórico, preferências ou adapter |

Modelos que não passarem permanecem experimentais. O relatório deve aceitar também
o resultado “manter o padrão atual”.

## 7. R1 — Validação, entrega e retomada

- [x] Rodar testes focados após cada mudança e suíte completa/lint/formatação ao
  integrar o conjunto; não executar downloads de modelo no CI de lógica pura.
  *Evidência (`d9fb0ff`):* suíte inteira com 670 testes passando, `ruff check` e
  `ruff format --check` limpos no topo da entrega 0.3.0; os testes cobrem só lógica pura,
  e o CI não baixa modelo.
- [x] Rodar `python bench/check_models.py --strict` e, havendo versão nova de um modelo
  padrão, o bench correspondente antes de fechar a entrega (M4).
  *Evidência (`2d0e67f`):* rodado em 16/10/2026 num checkout limpo, só com as dependências
  do workflow. O `modelos.yml` semanal estava quebrado desde 12/10 (`platformdirs` e
  `numpy` faltando), consertado nesse commit. Catálogo com 466 modelos; os dois padrões
  existem (polimento `gemini-3.1-flash-lite`, gerador `gemini-3.5-flash-lite`). A versão
  mais nova do padrão do polimento é o `gemini-3.5-flash-lite`, já avaliado na M2 rodada 1
  (fica o 3.1). **Ausente:** `qwen/qwen3-8b`, só sugestão da UI (`polish.py`), não
  padrão — removido das sugestões em `b23a8b3`; depois disso o `--strict` sai com 0.
- [ ] Fazer ensaio manual: push-to-talk, mãos-livres, editar enquanto dita, falha de
  colagem, recuperação, snippets, parágrafos, alternância de polimento e reinício.
  *Parcial (ensaios de ponta a ponta de 10/10, voz TTS; achados nos PRs #12–#14):*
  cobertos push-to-talk, mãos-livres (pausas, parar no meio, religar rápido), falha de
  colagem e "Tentar colar novamente", recuperação após reinício no meio da colagem
  (`pending` → `unknown` → recolar → `sent`), snippets, "nova linha"/"novo parágrafo",
  polimento ligado/desligado/fallback e o menu da bandeja. **Falta:** editar no
  Histórico enquanto dita (concorrência da A1, coberta só por teste automático),
  polimento embarcado e desconectar o microfone fisicamente.
- [ ] Testar funcionamento offline com pesos em cache e fallback dos provedores.
- [ ] Repetir telemetria em corpus controlado, registrando overhead de persistência;
  evitar comparar apenas médias de históricos com usos diferentes.
- [x] Atualizar versão/changelog na entrega e registrar quais candidatos foram
  aprovados, recusados ou ficaram sem dados suficientes.
  *Evidência (`d9fb0ff`):* 0.2.0 → 0.3.0 (`pyproject.toml`, `__init__.py`, texto estático
  da janela); [CHANGELOG.md](../CHANGELOG.md) novo. A seção "Avaliação de modelos" registra
  o aprovado (gerador 3.5 Flash-Lite), os mantidos (polimento 3.1 Flash-Lite, Whisper),
  os recusados ou parados (3.5 e 3.8 no polimento, Cerebras/Groq, Nemotron, Parakeet,
  F2) e os sem dados (locais da M2, M3).
- [ ] Confirmar leitura pelo app novo de registros antigos e preservação de
  `transcription`, `ground_truth`, áudio e adapter no retorno à versão anterior.
- [ ] Atualizar os checkboxes deste documento com evidência e commit de cada entrega.

Comandos existentes para validação:

```powershell
python -m pytest
python -m ruff check .
python -m ruff format --check .
python bench/latency_report.py
```

## 8. Limites deste ciclo e decisões adotadas

- **Formato:** documento Markdown versionável no repositório; este arquivo é a fila
  de trabalho detalhada, e `ROADMAP.md` mantém a visão de produto.
- **Armazenamento imediato:** JSONL coordenado, preservando consumidores existentes;
  migração SQLite recebe tarefa própria somente se necessária.
- **UX rápida:** opção na bandeja primeiro; um novo atalho global fica para depois.
- **Modelos:** manutenção urgente do gerador e benchmark do polimento primeiro;
  ASR novo é POC separada e não bloqueia correções.
- **Dependências:** testar versões exigidas pelos candidatos isoladamente; manter
  o ambiente XPU funcional enquanto se valida a atualização.
- **Distribuição:** `.exe`, instaladores, notarização e novos backends móveis ficam
  após estabilização e demanda de distribuição, conforme o roadmap existente.
- **Pesquisa concluída nesta etapa:** disponibilidade e documentação consultadas;
  nenhuma inferência nova de benchmark, instalação de runtime, troca de modelo,
  retreino, alteração de `.env` ou migração de dataset foi executada.

## 9. Primeiro lote recomendado

1. **A0 + M1:** registrar baseline e preparar migração do gerador antigo.
2. **A1:** centralizar e coordenar armazenamento com testes de concorrência.
3. **A2 + A3:** tornar resultados recuperáveis e o histórico fiel ao texto final.
4. **A4 + A5:** alternância rápida, telemetria identificável, documentação e CI.
5. **M2:** comparar 3.1 × 3.5 e candidatos locais; promover apenas aprovados.
6. **R1:** validar e entregar o conjunto; seguir M3 como experimento independente.

Próxima ação concreta: iniciar A0 e M1, mantendo este documento como checklist de execução.
