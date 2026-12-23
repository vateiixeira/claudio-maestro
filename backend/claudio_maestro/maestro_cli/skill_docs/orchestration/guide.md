---
name: orchestration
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

Se o seu prompt tem um preâmbulo com ids de Task e de Dispatch, você é um worker:
siga o preâmbulo. Para perguntar ao seu coordenador, rode `ask` e termine o turno;
o Maestro acorda você com a resposta.
Ao relatar o seu esforço, tire-o do `--effort` do Dispatch ou do argv do seu processo, não de
um `reasoning_effort` numérico: esse número não está numa escala de 0 a 100
(claude-opus-5-5: low=5, medium=10, high=15, xhigh=40).

## Receita

Escreva texto de várias linhas num arquivo com a sua ferramenta de arquivos e passe esse arquivo: --body-file, --spec-file, git commit -F, gh ... --body-file.
Nunca use heredocs (<<) nem here-strings (<<<); eles podem travar o shell.
Se send, reply ou worker-start falhar, faça só o que o CLI imprimir e mantenha esse arquivo como está. Nunca tente de novo por conta própria nem com um id novo.

```text
maestro orchestration worker-start --spec "<tarefa>" --worktree current --agent <agente>
```

`<agente>` é um agente do Maestro: `claude`, `codex` ou `kimi`. Use o que a pessoa nomeou; senão, o agente
que você mesmo é. O `worker-start` não confere se o CLI do agente está instalado; um
CLI ausente falha como um timeout `agent_readiness`.

- Inicie workers independentes ao mesmo tempo, até cerca de 4 por vez, e inicie
  o resto conforme eles voltarem. Chamadas de ferramenta separadas muitas vezes rodam
  uma depois da outra, então inicie cada grupo com um único comando de shell: carregue
  `references/parallel-start.md` para a forma em shell POSIX.
  Depois **termine o turno**. "Avise quando terminar" e
  "me diga quando acabar" também querem dizer terminar o turno; o Maestro acorda você e você
  relata então.
- Se um recibo trouxer `next`, siga-o. Quando o Maestro não tiver nada para você,
  termine o turno.
- `--worktree current` usa a sua worktree (um projeto sem Git fica em `current` ou
  numa worktree existente; `new-child` e `new-top-level` criam só worktrees Git).
  Para outra worktree que já existe (quando a pessoa a nomeia ou a passa, ou quando
  o trabalho deve continuar numa worktree já em andamento, como uma branch, um PR
  ou uma frente de trabalho sem worker vivo para receber mensagem), passe
  `--worktree <seletor>` (a pasta da worktree, dentro de um projeto registrado)
  e omita `--repo`; mande a mensagem a um worker vivo que já esteja ali em vez de
  iniciar um segundo, e nunca mexa em worktrees ativas que não tenham relação com o trabalho.
  Use uma worktree Git nova só quando a pessoa pedir ou quando compartilhar a sua
  geraria conflito: `--worktree new-child --name <nome-curto>` cria
  `<repo>/.claude/worktrees/<nome-curto>`, numa branch de mesmo nome, a partir do HEAD
  da sua worktree (num projeto que é uma pasta com vários repositórios, acrescente
  `--repo <pasta-do-repositório>`). Para uma a partir do HEAD do repositório, use
  `--worktree new-top-level --name <nome-curto>` (com `--repo <pasta-do-repositório>` para
  outro repositório de um projeto registrado). `--base-branch` troca a base.
- Passe `--model` só se a pessoa nomeou um.
- O worker herda o modo de permissão da preferência da conta, menos `plan`, que vira `default`. Com `auto` ou `bypassPermissions` o worker nunca pede permissão.
- Se o `worker-start` falhar, não o rode de novo; leia `failedStage` e carregue
  `references/recovery-and-cleanup.md`.
- Para falar com um worker, use
  `maestro orchestration send --to dispatch:<dispatch_id> --subject "<assunto>" --body "<mensagem>"`
  em qualquer estado: um worker trabalhando a recebe quando o turno atual dele termina; acrescente
  `--interrupt` para parar o turno atual de um worker ocupado (Claude, Codex ou Kimi)
  para que a mensagem chegue como o próximo turno dele, depois de qualquer prompt já na fila
  (um worker ocioso, ou um interrupt que o provedor recuse, recebe correio normal);
  um worker que terminou ou foi fechado a recebe como uma Task de follow-up e relata com
  `worker_done`. O recibo diz qual foi o caso: `messageId` é correio; `delivery` e `dispatchId`
  são a Task de follow-up, que já existe, então não mande de novo.
  Se o worker relatar antes de ler a mensagem, ela vira o follow-up dele, e o relato diz em qual
  Dispatch ele continua. O que não puder continuar um worker que terminou volta a você num aviso
  "Worker terminou sem ler o correio". Se o início desse follow-up ficar incerto (um reinício do
  Maestro, por exemplo), o aviso é "O briefing do worker pode não ter sido enviado" e lista as
  mensagens: confira a conversa antes de mandar de novo.

Nunca:

- Fazer polling nem rodar scripts de espera: o `check` simples de um script leva o seu correio, então
  ele fica escondido de você e o Maestro não tem como acordar você. O Maestro acorda você.
- Conduzir nem ler um worker por um terminal: um worker é uma conversa do Maestro, sem terminal.
  Use `send` para conduzir e
  `maestro orchestration worker-read --dispatch <dispatch_id>` para ler a saída recente dele;
  os dois funcionam com todo worker.
- Fazer checkouts você mesmo; deixe o `worker-start` criar a worktree do worker.

## Quando o Maestro acorda você

- Numa conversa, cada mensagem chega inteira como uma mensagem própria: aja sobre ela. Um aviso
  que cita um comando `check` (uma mensagem grande demais para uma mensagem da conversa) quer dizer
  que você deve rodar esse comando. Responda a uma `question` com
  `maestro orchestration reply --id <message_id> --body "<resposta>"` quando a resposta
  decorrer da tarefa ou das instruções da pessoa; do contrário, pergunte antes à pessoa.
- Uma `escalation` com `stopReason` quer dizer que o worker parou sem `worker_done`: para `lost`,
  inspecione `worker-show` primeiro — o agente original ainda pode estar rodando, e a
  liveness `unverifiable` não autoriza mandar correio nem tentar de novo (relate a incerteza);
  para `exited`, a saída do processo está confirmada — pare-o se preciso, depois tente de novo ou
  avise a pessoa; para os outros `stopReason`, conduza-o com `send`, pare-o e tente de novo, ou avise
  a pessoa.
- Um `worker_done` liquida a Task dele; nunca marque como concluída uma falha que ele relatou.
- Quando todos os workers tiverem liquidado, relate à pessoa, por Task: resultado,
  evidência, bloqueios em aberto.
- Perdeu o fio? `maestro orchestration inbox --run <run_id> --limit 50`
  mostra o correio que o `check` já tratou.

Workers que terminaram fecham sozinhos, a menos que o `worker-list` dê um `next` a um deles; siga-o.
Workers mantidos abertos, inclusive os de worktree nova, ficam abertos para a pessoa.
O `send` reabre um worker fechado quando você precisa dele de novo.
Inicie um worker na sua worktree com `--keep-open` quando a pessoa for continuar usando a
conversa dele depois de ele relatar: ela quer acompanhá-lo ou falar com ele. Para manter aberto um que
já começou, rode
`maestro orchestration worker-keep-open --dispatch <dispatch_id>`.

## Spec da Task

Faça cada spec se bastar sozinha: o alvo, a mudança, as restrições, o que o worker
pode editar e a evidência que prova que acabou. Diga qual é a entrega. Um comando ou
uma verificação que falha e que o worker roda é um resultado a relatar (succeeded), não uma
Task falha, a não ser que o impeça de terminar. Uma Task que dá certo destrava os dependentes dela mesmo
quando o relato lista problemas; se uma Task seguinte deve começar só com bons resultados, inicie-a
você mesmo depois de ler o relato, em vez de fazê-la depender desta.
Mande as correções a um worker, a não ser que a pessoa as tenha dado a você.

Busque este guia uma vez. Resuma a evidência do worker; rode as verificações de novo só
por uma lacuna ou contradição.

## Segurança

Silêncio, um timeout ou a liveness `unverifiable` sozinhos nunca provam a saída nem autorizam
a recuperação autônoma. Para o cancelamento explícito pela pessoa ou o abandono de uma atribuição,
carregue `references/recovery-and-cleanup.md`: pedir uma parada guardada ou isolar uma
atribuição não prova que o agente parou.

## Referências

`maestro skills get orchestration --reference references/<arquivo>.md`

| Situação                                                         | Referência                           |
| ---------------------------------------------------------------- | ------------------------------------ |
| DAGs de Tasks, vários Runs                                       | `references/coordinator-loop.md`     |
| Mensagens para grupos                                            | `references/messaging-and-gates.md`  |
| Um worker que falhou ou é desconhecido; tentar de novo, parar, reset | `references/recovery-and-cleanup.md` |
| Como um worker termina: liquidado, encerrado, destruído          | `references/worker-teardown.md`      |
| Vários workers independentes ao mesmo tempo                      | `references/parallel-start.md`       |
