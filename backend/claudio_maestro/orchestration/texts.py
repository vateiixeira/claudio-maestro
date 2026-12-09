"""Every text the orchestration shows an agent, in one place.

Ported from Orca (see the reference, sections 1.4, 1.9, 2, 3, 4, 5), translated into Portuguese
sentence by sentence with the same meaning: "Orca" is "Maestro", `orca` is `maestro`. Command names,
flags, JSON fields, message types, states and error codes stay in English: agents type them.

Texts with `{name}` fields are templates for `str.format`. Only the constants and the small
builders here are the source of what agents read; tests compare them with the literals.
"""

# Last output of a worker quoted in a report: one screenful (Orca worker-turn-stop-wording.ts:9).
LAST_OUTPUT_MAX_CHARS = 2_000

# How long the agent of a worker may take to start before the start counts as failed (REF 3.1).
AGENT_START_CEILING = "10 minutos"

# --- Rules shared by the preamble and the mail ---------------------------------------------------

# Orca shared/orchestration/mailbox/agent-status-rule.ts:2-3
AGENT_MAIL_ANSWER_RULE = (
    "Quando responder a um correio de agente, responda uma vez e só o que foi perguntado; "
    "nunca mande confirmações nem agradecimentos; escreva frases simples com espaçamento normal."
)

# Orca agent-status-rule.ts:6, without the bot and `--item` mentions (they come in part 3).
AGENT_MAIL_PARAGRAPH = (
    "[Correio de agente. O status nunca acorda: registre na sua tarefa onde o seu trabalho está "
    "e leia lá o dos outros. Para responder a um agente que espera por você, aceitando ou "
    "relatando o resultado, responda à mensagem dele (maestro orchestration reply --id <msg>); "
    "para fazer um agente agir, ou repassar uma decisão ou instrução da pessoa, mande uma "
    "question ou um handoff. " + AGENT_MAIL_ANSWER_RULE + "]"
)

# --- What reaches the coordinator's chat (REF 4.2, 4.3) ------------------------------------------

# Orca structured-mail-batch.ts:84
BATCH_HEADER = (
    "[Maestro: {count} mensagens, da mais antiga para a mais nova; uma mensagem posterior do "
    "mesmo remetente pode substituir uma anterior.]"
)

# Orca message-formatting.ts:222-238 (`{run_flag}` is ` --run <runId>` or nothing)
POINTER = (
    "Você tem 1 mensagem de orquestração ({message_id}). "
    "Rode `maestro orchestration check{run_flag}`."
)

# Orca orchestration-report-follow-up.ts:37-54 (the banner wraps it in brackets)
FOLLOW_UP_LINE = (
    "Para dar mais trabalho a este worker: maestro orchestration send "
    '--to dispatch:{dispatch_id} --subject "..." --body "..."'
)

# Orca message-formatting.ts:181-195, without `--from`
REPLY_LINE = 'Responder: maestro orchestration reply --id {message_id} --body "..."'

# --- `next` hints of the CLI receipts (REF 2.3, 2.7-2.10) ----------------------------------------

# Orca receipt-next.ts:10
NEXT_AWAIT_WAKE = "O Maestro acorda você quando os workers relatarem; encerre o turno quando terminar."
# receipt-next.ts:11
NEXT_FINISH_MAILBOX = "Termine o resto do seu correio."
# receipt-next.ts:12
NEXT_MORE_MAIL = "Há mais correio esperando: rode check de novo."
# receipt-next.ts:13-14
NEXT_AWAIT_WORKER_REPORTS = (
    "O Maestro acorda você quando um worker relatar. Quando todos os workers de que você precisa "
    "estiverem iniciados, encerre o turno. Não faça polling."
)
# receipt-next.ts:15
NEXT_WORKER_DONE_RECORDED = "Registrado. Encerre o seu turno."
# question-answer-delivery.ts:33
NEXT_ASKED = "Encerre o turno; o Maestro acorda você com a resposta."
# cli/orchestration/messages/ask-agent-view.ts:75 (`{command}` is the `ask --resume` command)
NEXT_ASK_RESUME = "Volte a esperar; não pergunte de novo: {command}"
# cli/orchestration/workers/worker-start-agent-view.ts:121-122 (chat: the task is delivered, not typed)
NEXT_START_UNOBSERVED = (
    "A tarefa foi entregue, mas o worker ainda não foi visto começando; não reenvie nem abandone. "
    "Encerre o turno; o Maestro acorda você quando ele relatar. Se nada chegar, rode {command}."
)
# finished-worker-mail.ts:85
NEXT_FINISHED_WORKER_MAIL = (
    "Entregue ao seu coordenador como mensagem; a sua tarefa já terminada continua como está. "
    "Encerre o turno."
)
# worker-status-note.ts:148
STATUS_NOTE_RECORDED = (
    "Registrado como nota passiva de progresso na tarefa {task_id}; NÃO foi entregue como correio "
    'e não acordou o seu coordenador. Use `maestro orchestration task-update --note "..."` para '
    "atualizações passivas, ou mande `--type question`, `--type escalation` ou "
    "`--type worker_done` quando o seu coordenador precisar agir."
)

# --- Refusals (REF 1.4, 1.9) ---------------------------------------------------------------------

# Orca task-start-claim.ts:74-82
BREAKER_REFUSED = (
    "A Task {task_id} falhou {failures} vezes, então o Maestro não vai tentar de novo "
    "(último erro: {last_error}). Relate a falha à pessoa em vez de tentar de novo."
)
# Orca nested-worker-depth.ts:19-25 (`{levels}` is `nível` or `níveis`; see `depth_exceeded`)
DEPTH_EXCEEDED = (
    "Os workers podem se aninhar em no máximo {max_depth} {levels} de profundidade, então este "
    "worker não pode iniciar outro (profundidade {depth}). Termine esta tarefa aqui."
)
# nested-worker-depth.ts:27-30
DEPTH_NEXT_FINISH = "Termine a tarefa nesta conversa em vez de iniciar outro worker."
DEPTH_NEXT_RAISE = (
    'Para permitir mais aninhamento, peça à pessoa que aumente "Profundidade de workers" em '
    "Preferências → Orquestração do Maestro."
)
# worker-start-prompt-budget.ts:13
SPEC_TOO_LARGE = (
    "O spec da Task do worker passa do limite de {max_bytes} bytes do worker-start. Encurte o "
    "spec ou coloque o contexto grande num arquivo da pasta do projeto e cite o caminho dele. "
    "Nenhum efeito de Task, Dispatch, worktree ou conversa foi aplicado."
)
SPEC_TOO_LARGE_NEXT = "Encurte o spec da Task ou guarde o contexto grande na pasta do projeto e cite o caminho."
# SPEC 8.5
NO_PROJECT = (
    "A orquestração precisa de uma conversa de projeto; abra a conversa num projeto."
)

# --- Receipts of the worker start (REF 3.1) ------------------------------------------------------

# Orca deliver-worker-dispatch-preamble.ts:109-112
START_AGENT_STARTING = (
    "O agente do worker ainda não terminou de iniciar. O Maestro segura a tarefa e a entrega "
    "quando o agente estiver de pé. Se o início falhar, ou se o agente não estiver de pé em "
    "10 minutos, o Maestro manda um relato de erro."
)
# deliver-worker-dispatch-preamble.ts:166-171 (chatTaskTurnStart, case pending)
START_PENDING = (
    "A tarefa foi aceita, mas o agente da conversa ainda não começou a pegá-la. Se o worker "
    "relatar depois, este Dispatch se liquida normalmente."
)
# deliver-worker-dispatch-preamble.ts:174-181 (chatTaskTurnStart, case queued)
START_QUEUED = (
    "A tarefa está esperando como um cartão na fila da conversa e é enviada quando a fila "
    "chegar a ela. Se o worker relatar depois, este Dispatch se liquida normalmente. O "
    "worker-abandon liquida o Dispatch, mas não tira o cartão da conversa."
)

# --- Reports to the coordinator when a worker stops (REF 5) --------------------------------------

# Subjects: Orca worker-turn-stop-wording.ts:11-22 and worker-turn-stop-report.ts:178-188
SUBJECT_STOP_WITHOUT_REPORT = "Worker parou sem relatar"
SUBJECT_STOP_ON_ERROR = "Worker parou num erro sem relatar"
SUBJECT_STOP_NEEDS_INPUT = "Worker está esperando um pedido"
SUBJECT_WORKER_EXITED = "Worker saiu sem relatar"
SUBJECT_WORKER_LOST = "Worker perdido sem relatar"
SUBJECT_START_UNCONFIRMED = "O briefing do worker pode não ter sido enviado"
SUBJECT_START_FAILED = "Worker não conseguiu iniciar"
SUBJECT_BACKGROUND_WAIT = "Worker ainda espera uma tarefa em segundo plano"
SUBJECT_USAGE_LIMIT = "Worker bateu no limite de uso"
SUBJECT_USAGE_LIMIT_STILL = "Worker continua no limite de uso"
SUBJECT_MODEL_WAIT = "Worker sem progresso"
SUBJECT_MODEL_RETRYING = "Worker está tentando de novo a API do modelo"
SUBJECT_BACKGROUND_FINISHED = "A sua tarefa em segundo plano terminou"

# Orca worker-turn-stop-wording.ts:165,172-175,189 (REF 5.2). `{task}` is `"<title>" (<taskId>)`.
STOP_WITHOUT_REPORT_HEAD = (
    "O worker {worker} encerrou o turno sem mandar worker_done para a tarefa {task}."
)
STOP_ON_ERROR_HEAD = "O worker {worker} encerrou o turno num erro sem mandar worker_done para a tarefa {task}."
# worker-turn-stop-wording.ts:300
STOP_OPEN_DISPATCH = (
    "O Dispatch continua aberto. Responda com `maestro orchestration send --to "
    'dispatch:{dispatch_id} --subject "<assunto>" --body "<orientação>"`, tente de novo ou '
    "pare o worker."
)
# worker-turn-stop-wording.ts:174
STOP_IDLE_ON_PURPOSE = (
    "Se ele está parado de propósito, deixe: os próximos turnos parados dele não são "
    "relatados até você escrever a ele."
)
# worker-turn-stop-wording.ts:177-185,189
LAST_OUTPUT_LABEL = "Última saída:"
FULL_OUTPUT_LINE = (
    "Saída completa: maestro orchestration worker-read --dispatch {dispatch_id}"
)
# The whole report as one template, for reference and for the tests
STOP_WITHOUT_REPORT = "\n".join(
    [
        STOP_WITHOUT_REPORT_HEAD,
        STOP_OPEN_DISPATCH,
        STOP_IDLE_ON_PURPOSE,
        LAST_OUTPUT_LABEL,
        "{last_output}",
        FULL_OUTPUT_LINE,
    ]
)

# worker-turn-stop-wording.ts:158,294-297 (REF 5.2, `needs-input` without an approval)
STOP_NEEDS_INPUT = (
    "O worker {worker} está parado num pedido que precisa de uma pessoa (permissão ou pergunta) "
    "ao rodar a tarefa {task}."
)
STOP_NEEDS_INPUT_NEXT = (
    "Uma mensagem não responde a isso: uma pessoa precisa responder, na conversa do worker. "
    "O Dispatch continua aberto; tente de novo ou pare o worker se ele continuar travado."
)

# worker-turn-stop-wording.ts:110-127 (REF 5.3)
WORKER_ERROR = "O worker {worker} teve um erro ao rodar a tarefa {task}."
WORKER_ERROR_LINE = "Erro: {error}"
WORKER_ERROR_DETAIL = "Detalhes do agente: {detail}"
# worker-turn-stop-wording.ts:120
WORKER_ERROR_KEPT = (
    "A tarefa continua atribuída a esta conversa, que mantém o histórico."
)

# worker-turn-stop-wording.ts:160,164,234-237 (REF 5.4): the process is gone, the Dispatch stays open
WORKER_EXITED = (
    "O worker {worker} saiu ({cause}) sem mandar worker_done para a tarefa {task}."
)
WORKER_EXITED_NEXT = (
    "O Dispatch continua aberto e a conversa dele mantém o histórico. Uma mensagem a reinicia: "
    '`maestro orchestration send --to dispatch:{dispatch_id} --subject "<assunto>" '
    '--body "<orientação>"`. Ou pare o worker e depois tente de novo ou avise a pessoa.'
)
WORKER_EXITED_DEFAULT_CAUSE = "o processo terminou"
WORKER_LOST = (
    "O worker {worker} sumiu ({cause}) sem mandar worker_done para a tarefa {task}."
)
WORKER_LOST_DEFAULT_CAUSE = "causa desconhecida"

# worker-turn-stop-wording.ts:216-232 (REF 5.4). `{start}` is the `worker-start` command to retry
DISPATCH_FAILED = (
    "O Dispatch dele foi encerrado como falho. Inicie de novo com `{start}`, com a mesma worktree "
    "e o mesmo agente, ou avise a pessoa."
)
DISPATCH_FAILED_BREAKER = (
    "O Dispatch dele foi encerrado como falho, e a tarefa dele falhou vezes demais para ser "
    "repetida automaticamente. Avise a pessoa."
)

# worker-turn-stop-wording.ts:149,246-259 (REF 5; chat variant of the start that was not seen)
START_UNCONFIRMED = (
    "O briefing do seu worker pode não ter sido enviado. O Maestro nunca viu o worker {worker} "
    "começar a tarefa {task}. Confira a conversa antes de tentar de novo."
)
START_UNCONFIRMED_SHOW = "Veja onde ele está com `maestro orchestration worker-show --dispatch {dispatch_id}`."
START_UNCONFIRMED_STOP = (
    "Se ele estiver travado, pare-o com `maestro orchestration worker-stop --dispatch "
    "{dispatch_id}` e depois tente de novo ou avise a pessoa."
)
START_UNCONFIRMED_SETTLES = (
    "Se ele começar ou relatar, este Dispatch se liquida normalmente e você não será avisado "
    "deste início de novo."
)
# worker-turn-stop-wording.ts:162
START_FAILED = "O worker {worker} não conseguiu iniciar a tarefa {task}: {cause}"
START_FAILED_DEFAULT_CAUSE = "o início falhou"

# worker-turn-stop-wording.ts:205-207 (REF 5.8; `{named}` and `{more}` are `` `cmd` `` and ` (e mais N)`)
BACKGROUND_WAIT = (
    "O worker {worker} está esperando a tarefa em segundo plano{named}{more} na tarefa {task}; "
    "confira ou pare.\n"
    "O turno dele terminou{ended_at} e nenhum começou desde então. Ele continua rodando; nada "
    "foi parado.\n"
    "Confira com `maestro orchestration worker-read --dispatch {dispatch_id}`, ou pare com "
    "`maestro orchestration worker-stop --dispatch {dispatch_id}`."
)

# worker-model-wait-report.ts:127-140 (REF 5.7). `{seen}` is empty or ` Visto por último: …`.
MODEL_WAIT_SEEN = " Visto por último: {line}"
MODEL_WAIT = (
    "O worker {worker} está sem progresso na tarefa {task} há {minutes} min. Ele pode estar "
    "esperando uma resposta lenta, preso numa ferramenta, ou a máquina pode estar ocupada."
    "{seen} Ele continua rodando; nada foi parado."
)
MODEL_WAIT_TOOL_RETURNED = (
    "O worker {worker} está sem progresso na tarefa {task} há {minutes} min. A transcrição dele "
    "não registra nenhum pedido ao modelo desde que a ferramenta voltou em {at}, então ele "
    "parece preso depois de uma chamada de ferramenta.{seen} Ele continua rodando; nada foi "
    "parado."
)
MODEL_WAIT_RETRYING = (
    "O worker {worker} está tentando de novo um erro da API do modelo na tarefa {task}.{seen} "
    "Ele continua trabalhando; nada foi parado."
)
# worker-model-wait-report.ts:143-147 (the passive progress note of a first retry)
MODEL_WAIT_RETRY_NOTE = "Tentando de novo a API do modelo: {line}"
MODEL_WAIT_RETRY_NOTE_BARE = "Tentando de novo a API do modelo"

# Orca chat-worker-background-wake.ts:57-58 (REF 5.8); `{commands}` is empty or a bullet list
BACKGROUND_FINISHED = (
    "Maestro: a tarefa em segundo plano que você deixou rodando terminou.{commands}\n\n"
    "Leia a saída dela e continue a sua tarefa; se a saída não puder mais ser lida, diga isso "
    "em vez de adivinhar o que ela imprimiu. Isto não é correio do coordenador; não responda."
)

# Orca restart-worker-stop-report.ts:51-55,107,133 (REF 5.9)
RESTART_CUT_CRASH = "o Maestro caiu durante o turno dele"
RESTART_CUT_QUIT = "o Maestro foi fechado durante o turno dele"
RESTART_CUT_UPDATE = "o Maestro reiniciou para atualizar durante o turno dele"
RESTART_EXITED = "{cut}; a conversa dele foi mantida e pode continuar"
RESTART_LOST = "{cut}; o agente dele pode ainda estar rodando"

# --- Usage limit (REF 5.6; SPEC 8.4: the Maestro does not continue by itself) --------------------

# Orca worker-turn-stop-wording.ts:63-107. Times are UTC, as in Orca.
USAGE_LIMIT_NEXT = (
    "O Maestro não continua sozinho este worker ({reset}). Para mover a tarefa, {move}, ou "
    "espere até o limite ser reposto."
)
USAGE_LIMIT_RESET_AT = "o limite é reposto em {at}"
USAGE_LIMIT_RESET_UNKNOWN = "o agente não informou o horário de reposição"
USAGE_LIMIT_MOVE = (
    "pare o worker com `maestro orchestration worker-stop --dispatch {dispatch_id}` e tente a "
    "tarefa em outro agente com `maestro orchestration worker-start --task {task_id} "
    "--retry-of {dispatch_id} --agent <outro>`"
)
USAGE_LIMIT = "\n".join(
    [
        WORKER_ERROR,
        WORKER_ERROR_LINE,
        WORKER_ERROR_KEPT,
        USAGE_LIMIT_NEXT,
    ]
)

# Reminder when it is still stopped (Orca worker-turn-stop-wording.ts:70-89,116-118; REF 5.6)
USAGE_LIMIT_STILL_HEAD = (
    "O worker {worker} continua parado no limite de uso, na tarefa {task}."
)
USAGE_LIMIT_STILL_ERROR = "Último erro: {error}"
USAGE_LIMIT_STILL_STOPPED = (
    "Ele parou no limite de uso em {since}. O Maestro não continua sozinho, e ele ainda está "
    "parado. {reminder}"
)
USAGE_LIMIT_STILL_AGAIN = (
    "Se ele ainda estiver parado 30 minutos depois, o Maestro avisa você mais uma vez."
)
USAGE_LIMIT_STILL_LAST = "O Maestro não manda mais lembretes."
USAGE_LIMIT_STILL_RETRY = (
    "Pare e tente de novo em outro agente, ou espere. Para tentar de novo, {move}."
)
USAGE_LIMIT_STILL = "\n".join(
    [
        USAGE_LIMIT_STILL_HEAD,
        USAGE_LIMIT_STILL_ERROR,
        WORKER_ERROR_KEPT,
        USAGE_LIMIT_STILL_STOPPED,
        USAGE_LIMIT_STILL_RETRY,
    ]
)


# --- Builders: the reports with optional lines ---------------------------------------------------


def depth_exceeded(*, depth: int, max_depth: int) -> str:
    """The refusal of a worker that would nest too deep, with `nível`/`níveis` in agreement."""
    return DEPTH_EXCEEDED.format(
        max_depth=max_depth,
        levels="nível" if max_depth == 1 else "níveis",
        depth=depth,
    )


def last_output_tail(text: str) -> str:
    """The end of an agent's output, at most `LAST_OUTPUT_MAX_CHARS`, with `…` when cut."""
    if len(text) > LAST_OUTPUT_MAX_CHARS:
        return "…" + text[-LAST_OUTPUT_MAX_CHARS:]
    return text


def stop_without_report(
    *, worker: str, task: str, dispatch_id: str, last_output: str | None
) -> str:
    """The report of a worker that ended its turn without `worker_done` (REF 5.2).

    The last output block is left out when there is none.
    """
    output = (last_output or "").strip()
    lines = [
        STOP_WITHOUT_REPORT_HEAD.format(worker=worker, task=task),
        STOP_OPEN_DISPATCH.format(dispatch_id=dispatch_id),
        STOP_IDLE_ON_PURPOSE,
    ]
    if output:
        lines += [LAST_OUTPUT_LABEL, last_output_tail(output)]
    lines.append(FULL_OUTPUT_LINE.format(dispatch_id=dispatch_id))
    return "\n".join(lines)


def worker_error(*, worker: str, task: str, error: str, detail: str | None) -> str:
    """The report of a worker whose turn hit a request error; the Dispatch stays open (REF 5.3)."""
    lines = [
        WORKER_ERROR.format(worker=worker, task=task),
        WORKER_ERROR_LINE.format(error=error),
    ]
    if detail:
        lines.append(WORKER_ERROR_DETAIL.format(detail=detail))
    lines.append(WORKER_ERROR_KEPT)
    return "\n".join(lines)


def usage_limit_move(*, task_id: str, dispatch_id: str) -> str:
    """How to move the Task to another agent, as the usage-limit reports say it."""
    return USAGE_LIMIT_MOVE.format(task_id=task_id, dispatch_id=dispatch_id)


def usage_limit(
    *,
    worker: str,
    task: str,
    error: str,
    detail: str | None,
    resets_at: str | None,
    task_id: str,
    dispatch_id: str,
) -> str:
    """The report of a worker stopped on its usage limit (REF 5.6).

    `resets_at` is the reset time in UTC when the SDK told it, else None.
    """
    reset = (
        USAGE_LIMIT_RESET_AT.format(at=resets_at)
        if resets_at
        else USAGE_LIMIT_RESET_UNKNOWN
    )
    return (
        worker_error(worker=worker, task=task, error=error, detail=detail)
        + "\n"
        + USAGE_LIMIT_NEXT.format(
            reset=reset, move=usage_limit_move(task_id=task_id, dispatch_id=dispatch_id)
        )
    )


def usage_limit_still(
    *,
    worker: str,
    task: str,
    error: str,
    detail: str | None,
    since: str,
    another_reminder: bool,
    task_id: str,
    dispatch_id: str,
) -> str:
    """The reminder that a worker is still stopped on its usage limit (REF 5.6).

    `since` is the time it stopped, in UTC; `another_reminder` says whether one more will come.
    """
    lines = [
        USAGE_LIMIT_STILL_HEAD.format(worker=worker, task=task),
        USAGE_LIMIT_STILL_ERROR.format(error=error),
    ]
    if detail:
        lines.append(WORKER_ERROR_DETAIL.format(detail=detail))
    lines += [
        WORKER_ERROR_KEPT,
        USAGE_LIMIT_STILL_STOPPED.format(
            since=since,
            reminder=USAGE_LIMIT_STILL_AGAIN
            if another_reminder
            else USAGE_LIMIT_STILL_LAST,
        ),
        USAGE_LIMIT_STILL_RETRY.format(
            move=usage_limit_move(task_id=task_id, dispatch_id=dispatch_id)
        ),
    ]
    return "\n".join(lines)
