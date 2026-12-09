---
name: maestro-orchestration
description: >-
  Rode trabalho em workers separados do Maestro e receba os resultados de volta.
  Use quando a pessoa invocar /maestro-orchestration, pedir workers do Maestro
  ou supervisão (monitor, DAGs de Tasks, ask/reply, gates de decisão), ou pedir
  para dividir, paralelizar ou distribuir mudanças de código entre agentes,
  worktrees ou branches; use workers do Maestro para isso. Use também quando o
  trabalho precisar de outro agente (como o Codex a partir do Claude) ou de uma
  worktree própria: "Peça ao Codex (ou ao Claude) para revisar isto e me
  avisar" quer dizer um worker do Maestro desse agente. Use também quando você
  for um worker despachado (um prompt com ids de Task e de Dispatch: ask,
  worker_done). A não ser que a pessoa peça workers do Maestro ou nomeie um
  agente, buscas, leituras e pesquisas no seu espaço de trabalho ficam com os
  seus próprios subagentes, mesmo em paralelo.
---

# Orquestração do Maestro

Este stub de descoberta carrega o guia da versão certa a partir do executável do Maestro usado nesta sessão.

Nunca troque por uma ferramenta de subagente que não seja do Maestro quando a pessoa pediu a orquestração do Maestro.

## O comando desta sessão

Use o comando `maestro`. As sessões que o Maestro inicia já o têm no `PATH`, e ele fala com o Maestro pelo token da sessão (`MAESTRO_SESSION_TOKEN`).

Se o `maestro` não puder rodar (por exemplo, "command not found"), esta sessão não foi iniciada pelo Maestro: relate o erro exato e pare. Não use outro executável no lugar dele.

## Carregue o guia antes de rodar comandos do Maestro

```text
maestro skills get orchestration
```

Isso imprime o guia compacto, da versão exata do executável que vai tratar os seus próximos comandos. Ele cobre o laço normal do coordenador e as obrigações de um worker despachado. Para uma porta de ação condicional, como a recuperação de uma liberação incerta ou o trabalho ampliado com DAGs, carregue só a referência que essa porta cita com `maestro skills get orchestration --reference references/<arquivo>.md` (`--references` lista os nomes). Se esse executável rejeitar `--reference`, rode `maestro skills get orchestration --full` e leia a referência citada antes de agir.

Use o `--help` do executável para comandos ou flags que o guia não cobre. Se um comando sair com código 3 ("O Maestro não está rodando"), o backend costuma estar reiniciando: espere alguns segundos e tente de novo. Antes de repetir um comando que muda algo, confira se ele já teve efeito. Se, depois de cerca de 30 segundos de tentativas, nem o `maestro status` conseguir conectar, o Maestro não está rodando: diga isso à pessoa. Se o sandbox da sua sessão bloqueou a conexão com o socket do Maestro, rode o comando de novo com permissões elevadas. Se o `skills get` for desconhecido, explique que atualizar o Maestro restaura o guia; use `--help` só para descoberta e não adivinhe comandos sem suporte.
