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
- **Autostart no Windows roda elevado** e executa arquivos que a sua conta pode alterar. Outro
  programa rodando como você poderia usá-lo para ganhar privilégios de Administrador. Evite
  esse recurso em máquina compartilhada ou corporativa; o app funciona sem elevação
  ([detalhes](docs/PLATFORMS.md#windows)).
- **Dependências sem versão fixa.** A instalação traz as versões mais novas do PyPI. Atualize de
  vez em quando com `pip install --upgrade`.
