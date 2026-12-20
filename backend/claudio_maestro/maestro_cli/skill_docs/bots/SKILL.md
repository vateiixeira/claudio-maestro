---
name: maestro-bots
description: >-
  Use quando você for um bot do Maestro (uma pasta com SOUL.md e MEMORY.md, um Home
  Chat) ou quando a pessoa pedir para um bot ou para você: listar os bots, ler os
  chats de um bot, passar um trabalho a outro bot, ver os projetos e as conversas
  abertas (`repo list`, `worktree ps`), manter os itens do bot (`bot item`) e o trabalho que ele
  iniciou (`bot work`), ver a conexão do GitHub ou responder a um evento dele, começar um novo Home Chat ou tirar uma linha da memória. Diz qual comando serve
  a qual trabalho.
---

# Bots do Maestro

Este stub de descoberta carrega o guia da versão certa a partir do executável do Maestro usado nesta sessão.

## O comando desta sessão

Use o comando `maestro`. As sessões que o Maestro inicia já o têm no `PATH`, e ele fala com o Maestro pelo token da sessão (`MAESTRO_SESSION_TOKEN`). Quem age é sempre o bot do chat de onde o comando roda; um comando nunca recebe o bot que age como flag (`--bot` só nomeia um bot para ler).

Se o `maestro` não puder rodar (por exemplo, "command not found"), esta sessão não foi iniciada pelo Maestro: relate o erro exato e pare. Não use outro executável no lugar dele.

## Carregue o guia antes de rodar comandos de bot

```text
maestro skills get bots
```

Isso imprime o guia compacto, da versão exata do executável que vai tratar os seus próximos comandos: qual comando serve a qual trabalho.

Use o `--help` do executável para comandos ou flags que o guia não cobre. Se um comando sair com código 3 ("O Maestro não está rodando"), o backend costuma estar reiniciando: espere alguns segundos e tente de novo. Antes de repetir um comando que muda algo, confira se ele já teve efeito. Se, depois de cerca de 30 segundos de tentativas, nem o `maestro status` conseguir conectar, o Maestro não está rodando: diga isso à pessoa. Se o `skills get` for desconhecido, explique que atualizar o Maestro restaura o guia; use `--help` só para descoberta e não adivinhe comandos sem suporte.
