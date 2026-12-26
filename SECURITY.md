# Segurança

## Como relatar uma falha

Use **Security → Report a vulnerability** neste repositório (relato privado do GitHub). Não abra
uma issue pública para isso. O projeto é mantido por uma pessoa, sem prazo garantido de
resposta. Só a versão mais recente recebe correções; a versão em Python (tag `python-final`)
não recebe mais.

## O que o app acessa

| Recurso | Para quê |
|---|---|
| Teclado e mouse (atalho global) | Detectar os atalhos |
| Microfone | Gravar durante o ditado e as reuniões |
| Som do computador | Transcrever os outros participantes, só nas reuniões |
| Programa em foco | Saber se há um campo de texto e ajustar o estilo |
| Área de transferência | Colar o texto |
| Internet | Buscar e baixar modelos no Hugging Face e falar com os servidores que você configurar |

## Limites conhecidos

- **Histórico sem criptografia** em `%LOCALAPPDATA%\Ditado`: quem acessa a sua conta no
  computador consegue lê-lo.
- **Servidores em `http://`**: se o endereço for de outra máquina, os dados trafegam sem
  criptografia.
- **O programa e o instalador não são assinados**: o Windows pode mostrar um aviso.
