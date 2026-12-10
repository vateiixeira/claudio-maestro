import re

from claudio_maestro.orchestration import texts

# English words that would show a text was left untranslated. Chosen to never be Portuguese.
ENGLISH_MARKERS = re.compile(
    r"\b(the|you|your|and|with|has|have|was|not|worker's|task is|will|when|once|from|this)\b",
    re.IGNORECASE,
)

TEXT_CONSTANTS = {
    name: value
    for name, value in vars(texts).items()
    if name.isupper() and not name.startswith("_") and isinstance(value, str)
}


def test_the_constants_the_brief_names_exist():
    required = [
        "NEXT_AWAIT_WAKE",
        "NEXT_FINISH_MAILBOX",
        "NEXT_MORE_MAIL",
        "NEXT_AWAIT_WORKER_REPORTS",
        "NEXT_WORKER_DONE_RECORDED",
        "NEXT_ASKED",
        "NEXT_ASK_RESUME",
        "NEXT_START_UNOBSERVED",
        "BREAKER_REFUSED",
        "DEPTH_EXCEEDED",
        "SPEC_TOO_LARGE",
        "STATUS_NOTE_RECORDED",
        "STOP_WITHOUT_REPORT",
        "STOP_NEEDS_INPUT",
        "WORKER_ERROR",
        "WORKER_EXITED",
        "DISPATCH_FAILED",
        "DISPATCH_FAILED_BREAKER",
        "USAGE_LIMIT",
        "USAGE_LIMIT_STILL",
        "MODEL_WAIT",
        "BACKGROUND_FINISHED",
        "RESTART_EXITED",
        "RESTART_LOST",
        "START_PENDING",
        "START_QUEUED",
        "START_AGENT_STARTING",
        "NO_PROJECT",
    ]
    assert [name for name in required if name not in TEXT_CONSTANTS] == []


def test_every_text_constant_is_portuguese_and_names_maestro():
    assert TEXT_CONSTANTS, "texts.py has no text constants"
    for name, value in TEXT_CONSTANTS.items():
        assert not re.search(r"orca", value, re.IGNORECASE), f"{name} still says Orca"
        english = ENGLISH_MARKERS.search(value)
        assert english is None, f"{name} has English: {english and english.group(0)!r}"
        if "orchestration" in value:
            assert "maestro orchestration" in value, (
                f"{name} names a CLI that is not maestro"
            )


def test_every_placeholder_is_a_plain_named_field():
    for name, value in TEXT_CONSTANTS.items():
        for field in re.findall(r"\{([^{}]*)\}", value):
            assert re.fullmatch(r"[a-z_]+", field), (
                f"{name} has odd placeholder {field!r}"
            )


def test_fixed_texts_match_the_brief():
    assert texts.NO_PROJECT == (
        "A orquestração precisa de uma conversa de projeto; abra a conversa num projeto."
    )
    assert texts.AGENT_MAIL_ANSWER_RULE == (
        "Quando responder a um correio de agente, responda uma vez e só o que foi perguntado; "
        "nunca mande confirmações nem agradecimentos; escreva frases simples com espaçamento "
        "normal."
    )
    assert texts.AGENT_MAIL_PARAGRAPH == f"[Correio de agente. {texts.AGENT_STATUS_RULE}]"
    assert texts.BATCH_HEADER == (
        "[Maestro: {count} mensagens, da mais antiga para a mais nova; uma mensagem posterior "
        "do mesmo remetente pode substituir uma anterior.]"
    )
    assert texts.POINTER == (
        "Você tem 1 mensagem de orquestração ({message_id}). "
        "Rode `maestro orchestration check{run_flag}`."
    )
    assert texts.FOLLOW_UP_LINE == (
        "Para dar mais trabalho a este worker: maestro orchestration send "
        '--to dispatch:{dispatch_id} --subject "..." --body "..."'
    )
    assert texts.REPLY_LINE == (
        'Responder: maestro orchestration reply --id {message_id} --body "..."'
    )


def test_stop_without_report_matches_the_brief():
    body = texts.stop_without_report(
        worker="maestro_session_id:w1",
        task='"Corrigir o login" (task_1)',
        dispatch_id="ctx_1",
        last_output="Terminei o que pude.",
    )
    assert body == (
        "O worker maestro_session_id:w1 encerrou o turno sem mandar worker_done para a tarefa "
        '"Corrigir o login" (task_1).\n'
        "O Dispatch continua aberto. Responda com `maestro orchestration send --to "
        'dispatch:ctx_1 --subject "<assunto>" --body "<orientação>"`, tente de novo ou pare o '
        "worker.\n"
        "Se ele está parado de propósito, deixe: os próximos turnos parados dele não são "
        "relatados até você escrever a ele.\n"
        "Última saída:\n"
        "Terminei o que pude.\n"
        "Saída completa: maestro orchestration worker-read --dispatch ctx_1"
    )
    assert texts.SUBJECT_STOP_WITHOUT_REPORT == "Worker parou sem relatar"


def test_stop_without_report_keeps_only_the_last_2000_characters():
    long_output = "a" * 5000 + "FIM"
    body = texts.stop_without_report(
        worker="w", task="t", dispatch_id="ctx_1", last_output=long_output
    )
    quoted = body.split("Última saída:\n")[1].split("\nSaída completa:")[0]
    assert quoted == "…" + long_output[-2000:]
    assert len(quoted) == 2001


def test_stop_without_report_without_output_drops_the_output_block():
    body = texts.stop_without_report(
        worker="w", task="t", dispatch_id="ctx_1", last_output="  "
    )
    assert "Última saída" not in body
    assert body.endswith(
        "Saída completa: maestro orchestration worker-read --dispatch ctx_1"
    )


def test_depth_exceeded_pluralizes_the_levels():
    assert texts.depth_exceeded(depth=5, max_depth=4) == (
        "Os workers podem se aninhar em no máximo 4 níveis de profundidade, então este worker "
        "não pode iniciar outro (profundidade 5). Termine esta tarefa aqui."
    )
    assert "no máximo 1 nível de profundidade" in texts.depth_exceeded(
        depth=2, max_depth=1
    )


def test_templates_format_with_their_placeholders():
    assert texts.BREAKER_REFUSED.format(
        task_id="task_1", failures=3, last_error="boom"
    ) == (
        "A Task task_1 falhou 3 vezes, então o Maestro não vai tentar de novo "
        "(último erro: boom). Relate a falha à pessoa em vez de tentar de novo."
    )
    assert "1214464 bytes" in texts.SPEC_TOO_LARGE.format(max_bytes=1214464)
    assert texts.STATUS_NOTE_RECORDED.format(task_id="task_1").startswith(
        "Registrado como nota passiva de progresso na tarefa task_1;"
    )
    assert texts.NEXT_START_UNOBSERVED.format(
        command="maestro orchestration worker-show --dispatch ctx_1"
    ).endswith("rode maestro orchestration worker-show --dispatch ctx_1.")


def test_usage_limit_says_the_maestro_does_not_continue_by_itself():
    body = texts.usage_limit(
        worker="w",
        task="t",
        error="limite atingido",
        detail=None,
        resets_at="2026-12-08T20:00:00Z",
        task_id="task_1",
        dispatch_id="ctx_1",
    )
    assert body.splitlines()[0] == "O worker w teve um erro ao rodar a tarefa t."
    assert "Erro: limite atingido" in body
    assert "O Maestro não continua sozinho este worker" in body
    assert "o limite é reposto em 2026-12-08T20:00:00Z" in body
    assert "maestro orchestration worker-stop --dispatch ctx_1" in body
    assert (
        "maestro orchestration worker-start --task task_1 --retry-of ctx_1 --agent <outro>"
        in body
    )
    no_time = texts.usage_limit(
        worker="w",
        task="t",
        error="e",
        detail="mais detalhe",
        resets_at=None,
        task_id="task_1",
        dispatch_id="ctx_1",
    )
    assert "o agente não informou o horário de reposição" in no_time
    assert "Detalhes do agente: mais detalhe" in no_time


def test_worker_error_lines_in_order():
    body = texts.worker_error(worker="w", task="t", error="falhou", detail="d")
    assert body == (
        "O worker w teve um erro ao rodar a tarefa t.\n"
        "Erro: falhou\n"
        "Detalhes do agente: d\n"
        "A tarefa continua atribuída a esta conversa, que mantém o histórico."
    )


def test_the_reports_of_the_observation_say_what_the_reference_says():
    worker, task = "maestro_session_id:w1", '"Corrigir o login" (task_1)'

    exited = texts.worker_exited(worker=worker, task=task, cause=None, dispatch_id="ctx_1")
    assert exited.splitlines()[0] == (
        f"O worker {worker} saiu (o processo terminou) sem mandar worker_done para a tarefa {task}."
    )
    assert "Uma mensagem a reinicia" in exited and "--to dispatch:ctx_1" in exited

    closed = texts.worker_closed(
        worker=worker, task=task, task_id="task_1", dispatch_id="ctx_1", breaker=False
    )
    assert texts.OPERATOR_CLOSE_CAUSE in closed
    assert "maestro orchestration worker-start --task task_1 --retry-of ctx_1" in closed
    assert texts.DISPATCH_FAILED_BREAKER in texts.worker_closed(
        worker=worker, task=task, task_id="task_1", dispatch_id="ctx_1", breaker=True
    )

    assert texts.model_wait(worker=worker, task=task, minutes=10, last_line=None) == (
        f"O worker {worker} está sem progresso na tarefa {task} há 10 min. Ele pode estar "
        "esperando uma resposta lenta, preso numa ferramenta, ou a máquina pode estar ocupada. "
        "Ele continua rodando; nada foi parado."
    )
    assert "Visto por último: Bash" in texts.model_wait(
        worker=worker, task=task, minutes=10, last_line="Bash"
    )
    assert texts.background_finished().startswith(
        "Maestro: a tarefa em segundo plano que você deixou rodando terminou."
    )
    assert texts.utc_time(1790000000) == "2026-09-21 14:13 UTC"
    assert texts.task_label("Corrigir o login", "task_1") == task


def test_the_unconfirmed_start_and_the_lost_worker_point_at_what_to_check():
    unconfirmed = texts.start_unconfirmed(worker="w", task="t", dispatch_id="ctx_1")
    assert "worker-show --dispatch ctx_1" in unconfirmed and "worker-stop --dispatch ctx_1" in unconfirmed
    lost = texts.worker_lost(worker="w", task="t", cause=None, dispatch_id="ctx_1")
    assert "sumiu (causa desconhecida)" in lost and "worker-show --dispatch ctx_1" in lost


def test_agent_status_rule_mentions_bot_and_item():
    rule = texts.AGENT_STATUS_RULE
    assert rule == (
        "O status nunca acorda: registre onde o seu trabalho está no seu item (bot) ou na sua "
        "tarefa (worker) e leia lá o deles. Para responder a um agente que espera por você, "
        "aceitando ou relatando o resultado, responda à mensagem dele (maestro orchestration "
        "reply --id <msg>); para fazer um agente agir, ou repassar a decisão do seu dono ou uma "
        "instrução, mande uma question ou um handoff (--item <n> só para o item do destinatário "
        "a que ele se refere). " + texts.AGENT_MAIL_ANSWER_RULE
    )
    assert "(bot)" in rule and "--item <n>" in rule
    assert "Orca" not in rule and "orca" not in rule
    # The paragraph of agent mail carries the complete rule.
    assert texts.AGENT_MAIL_PARAGRAPH == f"[Correio de agente. {rule}]"
