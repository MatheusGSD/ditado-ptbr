# UI — v1 "Fundação" (design brief + prompt)

> Stack e escopo foram decididos em [`ROADMAP.md`](ROADMAP.md) → seção *Interface gráfica
> (UI)*. Este documento detalha as três telas do v1 e traz, no fim, um **prompt pronto para
> copiar** e gerar os mockups com o Claude (artifacts / "Claude design").

## 1. Contexto

App de ditado por voz em **PT-BR**, 100% local (Whisper `freds0/distil-whisper-large-v3-ptbr`),
inspirado na Wispr Flow mas **sem a casca de SaaS**. A UI nova é uma janela `pywebview`
(HTML/CSS/JS com backend Python) e é **opcional** — o app continua funcional só pelo tray.

Dois diferenciais que a UI precisa refletir:

- **Local + privacidade** — nada sai do PC; o status mostra `offline · device` no lugar de
  "palavras restantes".
- **Flywheel de destilação** — o **Histórico** é a matéria-prima do treino (par áudio→texto).

## 2. Inspiração

Prints de referência da Wispr Flow em [`inspiration/wispr-flow/`](inspiration/wispr-flow/).
O que aproveitamos e o que cortamos:

| Da Wispr Flow | Decisão para nós |
|---|---|
| Sidebar + área de conteúdo, tema claro e arejado, cards arredondados | ✅ aproveitar a linguagem visual |
| Settings (atalho, microfone, idiomas) | ✅ vira nossa tela **Configurações** |
| Home com histórico de transcrições por data | ✅ vira nossa tela **Histórico** |
| Style / Transforms / Auto Cleanup | → colapsa em **Polimento (LLM)** (fase 1, pós-v1) |
| Dictionary / Snippets | → fases 4 (pós-v1) |
| Upgrade/Pro, "words remaining", Invite team, Cloud Sync, mobile, billing | ❌ cortar — modelo de negócio deles |
| Insights de vaidade (wpm, medidor "Top 2%", heatmap de streak) | ❌ cortar |

## 3. Identidade visual

- Tema **claro e quente**, minimalista, com bastante respiro (referência: o Settings deles).
- Paleta: fundo papel `#FAF9F6`; sidebar `#F2F0EB`; cards `#FFFFFF` com borda sutil
  `#ECEAE4` e sombra discreta; cantos `~12px`. Texto `#1C1B19`, secundário `#6B6862`.
- **Um único accent calmo** (sugestão: teal `#0E7C66`) para itens ativos, toggles ligados e
  links. Botões primários escuros (`#1A1A1A`, texto branco).
- Tipografia `system-ui` / Inter (sem baixar de CDN). Ícones em SVG inline (sem libs).
- Todas as strings em **PT-BR**.

## 4. Telas do v1

### 4.1 Shell (moldura do app)

- Janela-alvo `~1024×704`; layout aguenta de `~960` a `~1280` de largura.
- **Não desenhar barra de título nem botões min/max/close** — a moldura é nativa do SO via
  `pywebview`.
- **Sidebar** fixa à esquerda (`~224px`):
  - Topo: wordmark com glifo de microfone — placeholder **"Flow PT"** (nome final a definir).
  - Navegação **ativa (v1)**: **Histórico**, **Configurações**.
  - Navegação **futura** (visível, desabilitada, selo "em breve"): **Polimento**,
    **Dicionário**, **Snippets**, **Treino**.
  - Rodapé: status `● offline · XPU` (bolinha verde) e `v0.1`.
- Conteúdo à direita: renderiza a tela ativa (título no topo + padding generoso). Trocar de
  item troca a tela **sem recarregar** (roteamento client-side).

### 4.2 Configurações

Seções no estilo do Settings da Wispr (rótulo + descrição à esquerda, controle/botão à
direita):

1. **Atalho** — "Segure `Ctrl` e fale" + botão **Alterar**.
2. **Microfone** — dropdown ("Auto-detectar" + dispositivos).
3. **Processamento** — dropdown: Automático / CPU / XPU (Intel Arc) / CUDA / MPS.
4. **Modelo** — dropdown ("distil-whisper-large-v3-ptbr") + linha "Adaptador LoRA: —".
5. **Polimento por LLM** *(selo "em breve" — fase 1)* — toggle (desligado/esmaecido) +
   sub-opções "Local" vs "OpenRouter" e campos "Chave da API" e "Modelo". Visual de preview
   desabilitado.
6. **Idioma de transcrição** — "Português" (fixo).
7. **Iniciar com o sistema** — toggle (autostart).
8. **Pasta de dados** — caminho de exemplo + botão **Abrir**.

Rodapé: "Tudo processado e salvo localmente." + "Flow PT v0.1".

> Backend: exige um *store* persistente (`settings.json` em `DATA_DIR`, já que `config.py` é
> const/env) + aplicar (hotkey a quente; device/modelo no próximo start).

### 4.3 Histórico

- Título "Histórico" + campo de busca à direita.
- Lista de transcrições **agrupada por data** ("Hoje", "Ontem", datas). Cada item: horário
  (ex.: `17:08`) + texto transcrito (1–2 linhas) e, ao passar o mouse, ações: **▶ ouvir**,
  **copiar**, **reusar**, **editar**, **excluir**.
- ~8 itens de exemplo plausíveis em PT-BR. Incluir também o **estado vazio**: "Suas
  transcrições aparecem aqui. Tudo fica no seu PC."
- Rodapé/privacidade: "Armazenado localmente. Nada é enviado para a nuvem."

> Backend: lê o que já é salvo (`dataset/metadata.jsonl` + áudio). "Editar" (correção) é o
> que alimenta o flywheel.

## 5. Restrições técnicas (entregável)

- **Um único `index.html` autocontido**: CSS e JS inline, **zero dependências externas/CDN**
  (precisa funcionar offline dentro do `pywebview`).
- Fontes do sistema; se usar Inter, com fallback — não baixar de CDN.
- **Navegação client-side** entre as telas; itens futuros desabilitados.
- **Dados mock** em PT-BR. Contraste acessível (AA) e foco visível.
- Comentar no código onde entram dados reais do backend (ex.: `// TODO: ler de settings.json`,
  `// TODO: itens de dataset/metadata.jsonl`).

## 6. Prompt para o Claude design

Copie o bloco abaixo e cole no Claude (artifacts) para gerar os mockups navegáveis das telas
do v1.

```text
Você é um designer de UI. Crie os mockups navegáveis da interface de um app desktop de
DITADO POR VOZ EM PORTUGUÊS (PT-BR), 100% local e focado em privacidade. Entregue um ÚNICO
arquivo index.html autocontido (CSS e JS inline, SEM nenhuma dependência externa nem CDN —
precisa funcionar offline), com navegação client-side entre as telas e dados de exemplo em
português.

CONTEXTO DO PRODUTO
- App de ditado: o usuário segura um atalho, fala, e o texto é transcrito e colado no cursor.
- Roda 100% no PC do usuário (modelo Whisper local). Nada é enviado para a nuvem.
- Inspirado na Wispr Flow, mas SEM nada de SaaS: nada de "Upgrade/Pro", "palavras restantes",
  convidar time, sync de nuvem, mobile, billing ou métricas de vaidade (wpm, medidores,
  heatmap de streak). Não inclua nada disso.
- A janela é nativa: a moldura, o título e os botões min/max/close são do sistema operacional.
  Portanto NÃO desenhe barra de título nem controles de janela no HTML.

IDENTIDADE VISUAL
- Tema claro e quente, minimalista, com bastante respiro.
- Paleta: fundo papel #FAF9F6; sidebar #F2F0EB; cards brancos #FFFFFF com borda sutil #ECEAE4
  e sombra discreta; cantos arredondados ~12px. Texto #1C1B19, secundário #6B6862. Um único
  accent calmo (teal #0E7C66) para itens ativos, toggles ligados e links. Botões primários
  escuros (#1A1A1A com texto branco).
- Tipografia: system-ui / Inter (sem baixar de CDN). Ícones: SVG inline simples (sem libs).
- TODAS as strings em PT-BR.

LAYOUT (SHELL)
- Sidebar fixa à esquerda (~224px): no topo, wordmark com glifo de microfone — use o
  placeholder "Flow PT".
- Navegação ATIVA: "Histórico" e "Configurações".
- Navegação FUTURA (mostre, mas desabilitada, com selo discreto "em breve"): "Polimento",
  "Dicionário", "Snippets", "Treino".
- Rodapé da sidebar: status "● offline · XPU" (bolinha verde) e "v0.1".
- À direita, a área de conteúdo renderiza a tela selecionada, com título no topo e padding
  generoso. Trocar de item troca a tela sem recarregar a página.
- Janela alvo ~1024×704; o layout deve funcionar de ~960 a ~1280px.

TELA 1 — HISTÓRICO (tela inicial)
- Título "Histórico" + campo de busca à direita.
- Lista de transcrições agrupada por data ("Hoje", "Ontem", datas). Cada item: horário
  (ex.: 17:08) + o texto transcrito (1–2 linhas) e, ao passar o mouse, ações: ouvir, copiar,
  reusar, editar, excluir.
- Use ~8 itens de exemplo plausíveis em PT-BR.
- Rodapé discreto: "Armazenado localmente. Nada é enviado para a nuvem."
- Inclua também um estado vazio: "Suas transcrições aparecem aqui."

TELA 2 — CONFIGURAÇÕES
Seções no estilo de uma tela de Settings (rótulo + descrição à esquerda, controle/botão à
direita):
1. Atalho — "Segure Ctrl e fale" + botão "Alterar".
2. Microfone — dropdown ("Auto-detectar" + alguns dispositivos fictícios).
3. Processamento — dropdown: Automático / CPU / XPU (Intel Arc) / CUDA / MPS.
4. Modelo — dropdown ("distil-whisper-large-v3-ptbr") + linha "Adaptador LoRA: —".
5. Polimento por LLM — selo "em breve"; toggle desligado/esmaecido + sub-opções "Local" vs
   "OpenRouter" e campos "Chave da API" e "Modelo" (visual de preview desabilitado).
6. Idioma de transcrição — "Português" (fixo).
7. Iniciar com o sistema — toggle.
8. Pasta de dados — caminho de exemplo + botão "Abrir".
Rodapé: "Tudo processado e salvo localmente." + "Flow PT v0.1".

REQUISITOS TÉCNICOS
- Um único index.html, CSS e JS inline, zero dependências externas/CDN (offline).
- Navegação client-side entre as telas; os itens "futuros" ficam desabilitados.
- Dados mock em PT-BR. Contraste acessível e foco visível.
- Comente no código onde entrariam dados reais do backend (ex.: "// TODO: ler de
  settings.json", "// TODO: itens de dataset/metadata.jsonl").

Entregue o arquivo completo e pronto para abrir no navegador.
```
