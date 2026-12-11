---
name: maestro-automations
description: >-
  Use quando a pessoa pedir uma automação do Maestro: algo que roda sozinho numa agenda
  (toda manhã, de hora em hora, em dias úteis), um lembrete para um horário, uma espera por
  um pull request, ou quando for preciso listar, editar, ligar, rodar ou remover as
  automações existentes e ver o histórico dos runs. Diz qual comando serve a qual trabalho.
---

# Automações do Maestro

Este stub de descoberta carrega o guia da versão certa a partir do executável do Maestro usado nesta sessão.

## O comando desta sessão

Use o comando `maestro`. As sessões que o Maestro inicia já o têm no `PATH`, e ele fala com o Maestro pelo token da sessão (`MAESTRO_SESSION_TOKEN`). Quem age é sempre a sessão de onde o comando roda; um comando nunca recebe quem age como flag.

Se o `maestro` não puder rodar (por exemplo, "command not found"), esta sessão não foi iniciada pelo Maestro: relate o erro exato e pare. Não use outro executável no lugar dele.

## Carregue o guia antes de criar ou mudar uma automação

```text
maestro skills get automations
```

Isso imprime o guia compacto, da versão exata do executável que vai tratar os seus próximos comandos.

Use o `--help` do executável para comandos ou flags que o guia não cobre (`maestro automations create --help`). Se um comando sair com código 3 ("O Maestro não está rodando"), o backend costuma estar reiniciando: espere alguns segundos e tente de novo. Antes de repetir um comando que muda algo, confira se ele já teve efeito. Se, depois de cerca de 30 segundos de tentativas, nem o `maestro status` conseguir conectar, o Maestro não está rodando: diga isso à pessoa. Se o `skills get` for desconhecido, explique que atualizar o Maestro restaura o guia; use `--help` só para descoberta e não adivinhe comandos sem suporte.
