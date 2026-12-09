# Recuperação e limpeza

Aja só com prova. `worker-list --run <run_id>` dá a liveness e o `next` de cada
worker; siga-o.

Tente de novo uma tentativa que falhou ou foi parada na mesma Task; `--spec` criaria uma
nova. O destino não é herdado:

```text
maestro orchestration worker-start --task <task_id> --retry-of <dispatch_id> --worktree <destino> --agent <agente>
```

`--retry-of` nomeia a tentativa falha mais nova. Tente de novo só depois que a causa
mudar; o mesmo início contra uma falha que não mudou falha do mesmo jeito,
então relate-a em vez de repetir.

O `worker-stop` sai com 1 e `stop_unknown` quando não consegue provar que o agente
parou; confira o `worker-show` antes de agir de novo.

O `orchestration reset` apaga o estado de coordenação; rode-o só quando a pessoa
abrir mão desse estado.

## Recuperação dirigida pela pessoa depois do breaker

Depois de três inícios falhos numa mesma cadeia de `--retry-of`, o Dispatch dispara o circuit breaker
e a Task falha. O relato de falha do próprio worker não avança essa contagem.
Relate a falha e pare as tentativas automáticas; nunca contorne o breaker
com um Run ou uma Task novos, nem zere a contagem, inclusive ao reiniciar.

Só quando a pessoa pedir explicitamente para tentar de novo ou reatribuir esta Task, o coordenador
atual do Run dela pode reabrir a **mesma Task**. Use o `worker-list` acima para achar
toda tentativa retida e depois inspecione cada uma:

```text
maestro orchestration worker-show --dispatch <dispatch_id>
maestro orchestration worker-read --dispatch <dispatch_id>
```

Silêncio, um timeout de início ou a liveness `unverifiable` sozinhos nunca provam a saída nem
autorizam parar, abandonar, tentar de novo ou liberar por conta própria.

Para o cancelamento explícito pela pessoa de uma tentativa não liquidada, inclusive um
início desconhecido, peça `maestro orchestration worker-stop --dispatch <dispatch_id>`.
Não é preciso que ela já tenha saído: a parada guardada pode tentar cancelar um agente vivo
que é exatamente o dono, ou um com identidade exata mas liveness não verificável.
Respeite as recusas de identidade, de custódia e de Manter aberta; nunca feche nem reaproveite um
processo desconhecido ou da pessoa. Só diga que cancelou quando o resultado confirmar que parou.
Em `stop_unknown`, inspecione o `worker-show` e o recibo, depois relate o bloqueio
que ficou sem solução; não repita a parada, não tente de novo nem inicie do zero às cegas.

Para um abandono intencional explícito, use
`maestro orchestration worker-abandon --dispatch <dispatch_id>` para isolar e
liquidar a atribuição mantendo os recursos possivelmente vivos. Isso não
cancela o trabalho físico nem prova a saída; nunca o use em silêncio no lugar do cancelamento.
Uma parada em andamento no mesmo runtime precisa terminar antes. Só reabra depois que o Dispatch
estiver liquidado; nunca reaproveite um antecessor sem prova ou ainda ocupado.

Um início que já falhou ainda pode ter uma sessão viva; parar ou abandonar não a fecha.
Para a sessão de um início falho recuperável que você está substituindo, use
`maestro orchestration worker-release --dispatch <dispatch_id>`; siga a ação de recuperação exata
do recibo para `release_pending` ou `release_unknown`. Mantenha aberta, com
`worker-keep-open` pelo ID do Dispatch, a conversa do worker que vale reaproveitar; preserve as
sessões sem prova. Um início
novo sem `--retry-of` não limpa a sessão do antecessor.

Reabra e inicie a mesma Task no Run dono dela:

```text
maestro orchestration task-update --id <task_id> --status ready --run <id_do_run_dono>
maestro orchestration worker-start --task <task_id> --run <id_do_run_dono> --worktree <destino> --agent <agente>
```

Esta série nova começa em zero. O Dispatch quebrado e a contagem de falhas dele
ficam no histórico; `--retry-of` desse Dispatch continua recusado depois de reabrir.

Depois de iniciar trabalho independente, termine o turno; o Maestro acorda você. Siga a ação
`next` de um recibo.
