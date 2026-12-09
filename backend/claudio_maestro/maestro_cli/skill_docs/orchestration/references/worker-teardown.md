# Fim do worker

Um worker tem três fins distintos: **liquidado** (resultado da tentativa e da Task),
**encerrado** (sessão adormecida) e **destruído** (processo comprovadamente encerrado). Mantenha
separados o resultado da Task, a tentativa do Dispatch e a liveness do processo e dos recursos.
Silêncio, um timeout ou a liveness `unverifiable` não dão prova de saída; uma Task liquidada
ainda pode ter recursos vivos ou não verificáveis.

## Liquidado: resultado da tentativa e da Task

- O `worker_done` liquida o Dispatch e a Task dele: `succeeded` conclui os dois,
  `failed` falha os dois. Uma falha relatada é uma conclusão; nunca a marque como
  concluída.
- Se a pessoa finaliza a conversa de um worker que não relatou, o Maestro falha o Dispatch (a Task
  em geral volta a `ready`, ou vira `failed` no circuit breaker) e avisa o coordenador.
  Se o processo de um worker sai sem relatar, o Dispatch continua aberto, o coordenador é
  avisado e uma mensagem reinicia o worker. Uma parada pendente ou desconhecida segue outro
  caminho e pode suprimir o aviso de saída.
- `exited` e `lost` são valores de `stopReason`; `unverifiable` é um veredito de liveness. `exited` confirma
  a saída do processo. `lost` não é exaustivo — pode vir de um fechamento deliberado da conversa,
  de uma recuperação depois de reinício que não consegue confirmar a saída nem a continuação,
  de um início falho ou de uma queda do agentd. O agente original pode ainda estar rodando: inspecione
  o `worker-show` antes de mandar correio ou tentar de novo, e se a liveness continuar
  `unverifiable`, pare a recuperação automática e relate a incerteza em vez de
  lançar um segundo agente.
- Três falhas consecutivas de Dispatch numa mesma cadeia de `--retry-of` disparam
  `circuit_broken` e falham a Task (o relato `worker_done --outcome
  failed` do próprio worker não avança essa contagem); veja
  [Recuperação e limpeza](recovery-and-cleanup.md).

## Encerrado: a sessão está adormecida, não destruída

- Um relato aceito pode armar a liberação automática quando houver suporte; o fechamento automático roda
  só enquanto o agente repousa, e um agente trabalhando ou esperando resposta mantém a sua
  sessão. `--keep-open` (ou `worker-keep-open`) impede o fechamento automático.
  O fechamento automático e o manter aberta nunca mudam o resultado da Task.
- Os registros persistem depois do fechamento. Um `send --to dispatch:<id>` simples
  pode reaproveitar um agente aberto elegível, reabrir uma sessão retomável,
  começar do zero com o contexto anterior, ou recusar quando falta a worktree ou o agente
  reiniciável; o recibo diz o que ocorreu.
- Um Dispatch liquidado pode recusar com o código `dispatch_inactive`; siga o próximo passo que a
  recusa nomeia.

## Destruído: o processo está comprovadamente encerrado

- O `worker-stop` liquida um worker não liquidado quando a parada é confirmada ou a saída é observada
  (um `dispatch` só de contexto é isolado com `processAction: none`). Do contrário
  ele sai com 1 e `stop_unknown`. Uma saída observada depois, ou a recuperação
  de um reinício, pode reconciliar uma parada pendente; leia o recibo e o `worker-show` antes de agir
  de novo.
- O `worker-release` faz a limpeza depois da conclusão de um worker liquidado
  e também pode recuperar a sessão viva que sobrou de um início falho (que
  `worker-stop` / `worker-abandon` não fecham), respeitando a custódia e
  devolvendo `retained` ou `already_released` quando não fecha nada.
  `release_pending` sai com 0 e a recuperação tenta de novo depois do inventário ou da reconexão.
  `release_unknown` sai com 1: inspecione o `worker-show` e tente de novo.
- O `worker-abandon` isola e liquida a atribuição mantendo os recursos
  possivelmente vivos; não faz nenhuma ação sobre processo ou sistema de arquivos, recusa
  uma parada em andamento no mesmo runtime e pode deixar a Task bloqueada.
- A varredura de workers liquidados só libera diante de uma saída de processo comprovada; um
  processo vivo ou não verificável mantém a sessão.

`maestro orchestration worker-list --run <run_id>` (paginado) informa a liveness de cada worker
(`live`, `exited`, `unverifiable`) e a ação `next` condicional; siga-a.
