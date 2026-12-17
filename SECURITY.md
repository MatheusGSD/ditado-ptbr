# Segurança

## Como relatar uma falha

Use **Security → Report a vulnerability** neste repositório (relato privado do GitHub). Não abra
uma issue pública para isso. O projeto é mantido por uma pessoa, sem prazo garantido de
resposta. Só a versão mais recente recebe correções.

## O que o app acessa

| Recurso | Para quê |
|---|---|
| Teclado (hook global) | Detectar o atalho de ditado; as outras teclas não são gravadas nem enviadas |
| Microfone | Gravar enquanto você segura o atalho ou durante o modo mãos-livres |
| Área de transferência | Colar o texto; o conteúdo anterior é restaurado em seguida |
| Internet | Baixar modelos do Hugging Face e, só com o polimento na nuvem ligado, enviar o texto do ditado |

## Limites conhecidos

- **Histórico sem criptografia.** Textos e áudios ficam em arquivos comuns na pasta de dados:
  quem acessa a sua conta no computador consegue lê-los.
- **Chaves de API em texto puro**, no `.env` ou no `settings.json` da pasta de dados. Se essa
  pasta é sincronizada (OneDrive, Dropbox), prefira a variável de ambiente.
- **Servidor local de polimento em `http://`.** O endereço é configurável; se ele apontar para
  outra máquina, o texto trafega sem criptografia.
- **`wisprflow-autostart --admin` (Windows, opcional)** inicia o app elevado a partir de
  arquivos que a sua conta pode alterar: outro programa rodando como você poderia trocá-los e
  ganhar privilégios de Administrador. O padrão não eleva. Até a 0.3.0 o autostart era sempre
  assim; instale-o de novo, ou remova-o, para apagar a tarefa antiga
  ([detalhes](docs/PLATFORMS.md#windows)).
- **Dependências sem versão fixa.** A instalação traz as versões mais novas do PyPI. Atualize de
  vez em quando com `pip install --upgrade`.
