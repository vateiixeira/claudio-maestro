import json

import pytest

from claudio_maestro.orchestration import formatting, texts

LIMIT = 256 * 1024
SEPARATOR = "─" * 60


def message(**columns) -> dict:
    return {
        "id": "msg_aaaaaaaaaaaa",
        "from_address": "dispatch:ctx_1",
        "to_address": "run:run_1",
        "type": "worker_done",
        "priority": "normal",
        "subject": "Pronto",
        "body": "Feito.",
        "payload": None,
        **columns,
    }


def test_banner_matches_literal():
    assert formatting.banner(message(), action_line=None, agent_mail=False) == (
        "──── De: DISPATCH:CTX_1 (dispatch:ctx_1) (worker_done) ────\n"
        "Assunto: Pronto\n"
        "Feito.\n" + SEPARATOR
    )


@pytest.mark.parametrize(
    ("priority", "tag"),
    [("urgent", " [URGENTE]"), ("high", " [ALTA]"), ("normal", "")],
)
def test_banner_priority_tag(priority, tag):
    text = formatting.banner(
        message(priority=priority), action_line=None, agent_mail=False
    )
    assert (
        text.splitlines()[0]
        == f"──── De: DISPATCH:CTX_1 (dispatch:ctx_1){tag} (worker_done) ────"
    )


def test_banner_with_payload_and_reply_line():
    payload = json.dumps({"taskId": "task_1", "dispatchId": "ctx_1"})
    text = formatting.banner(
        message(type="escalation", priority="high", payload=payload),
        action_line=formatting.reply_line("msg_aaaaaaaaaaaa"),
        agent_mail=False,
    )
    assert text == (
        "──── De: DISPATCH:CTX_1 (dispatch:ctx_1) [ALTA] (escalation) ────\n"
        "Assunto: Pronto\n"
        "Feito.\n"
        f"[Payload: {payload}]\n"
        '[Responder: maestro orchestration reply --id msg_aaaaaaaaaaaa --body "..."]\n'
        + SEPARATOR
    )


def test_banner_with_follow_up_line():
    text = formatting.banner(
        message(),
        action_line=formatting.follow_up_line("ctx_1"),
        agent_mail=False,
    )
    assert text.splitlines()[-2] == (
        "[Para dar mais trabalho a este worker: maestro orchestration send --to dispatch:ctx_1 "
        '--subject "..." --body "..."]'
    )


def test_banner_without_a_body_leaves_the_line_out():
    text = formatting.banner(message(body=""), action_line=None, agent_mail=False)
    assert text.splitlines() == [
        "──── De: DISPATCH:CTX_1 (dispatch:ctx_1) (worker_done) ────",
        "Assunto: Pronto",
        SEPARATOR,
    ]


def test_banner_separator_is_sixty_box_characters():
    assert formatting.banner(message(), action_line=None, agent_mail=False).endswith(
        "\n" + "─" * 60
    )


def test_banner_agent_mail_paragraph_follows_a_blank_line():
    plain = formatting.banner(message(), action_line=None, agent_mail=False)
    text = formatting.banner(message(), action_line=None, agent_mail=True)
    assert text == plain + "\n\n" + texts.AGENT_MAIL_PARAGRAPH


def test_agent_mail_paragraph_dropped_first_when_card_too_large():
    def size_of(body_length: int) -> str:
        return formatting.banner(
            message(body="x" * body_length), action_line=None, agent_mail=False
        )

    low, high = 0, LIMIT
    while low < high:  # the biggest body whose banner still fits a card
        middle = (low + high + 1) // 2
        if formatting.fits_card(size_of(middle)):
            low = middle
        else:
            high = middle - 1
    plain = size_of(low)
    assert formatting.fits_card(plain)

    squeezed = formatting.banner(
        message(body="x" * low), action_line=None, agent_mail=True
    )
    assert squeezed == plain  # the paragraph went first, the message stayed whole

    roomy = formatting.banner(
        message(body="x" * (low - 5000)), action_line=None, agent_mail=True
    )
    assert roomy.endswith(texts.AGENT_MAIL_PARAGRAPH)

    too_big = formatting.banner(
        message(body="x" * (low + 1)), action_line=None, agent_mail=True
    )
    assert not formatting.fits_card(
        too_big
    )  # nothing left to drop: the caller points to check


def test_batch_header():
    assert formatting.batch(["um", "dois", "três"]) == (
        "[Maestro: 3 mensagens, da mais antiga para a mais nova; uma mensagem posterior do "
        "mesmo remetente pode substituir uma anterior.]\n\num\n\ndois\n\ntrês"
    )


def test_pointer_with_and_without_run():
    assert formatting.pointer("msg_1", "run_9") == (
        "Você tem 1 mensagem de orquestração (msg_1). "
        "Rode `maestro orchestration check --run run_9`."
    )
    assert formatting.pointer("msg_1", None) == (
        "Você tem 1 mensagem de orquestração (msg_1). Rode `maestro orchestration check`."
    )


def test_follow_up_and_reply_lines():
    assert formatting.follow_up_line("ctx_9") == (
        "Para dar mais trabalho a este worker: maestro orchestration send --to dispatch:ctx_9 "
        '--subject "..." --body "..."'
    )
    assert formatting.reply_line("msg_9") == (
        'Responder: maestro orchestration reply --id msg_9 --body "..."'
    )


def test_fits_card_limit_is_256_kib_of_json():
    assert formatting.fits_card("a" * (LIMIT - 2))  # two quotes from json.dumps
    assert not formatting.fits_card("a" * (LIMIT - 1))


def test_fits_card_counts_utf8_bytes_of_the_json_text():
    assert formatting.fits_card("ó" * ((LIMIT - 2) // 2))
    assert not formatting.fits_card("ó" * ((LIMIT - 2) // 2 + 1))
    # a newline is two bytes in JSON (backslash, n)
    assert formatting.fits_card("\n" * ((LIMIT - 2) // 2))
    assert not formatting.fits_card("\n" * ((LIMIT - 2) // 2 + 1))


def test_agent_view_quotes_and_none():
    result = {
        "runId": "run_1",
        "objective": "corrigir o login",
        "plain": "ok",
        "nothing": None,
        "empty": [],
        "ids": ["a", "b c"],
        "quote": 'diz "oi"',
        "comma": "a,b",
        "equals": "k=v",
        "unicode": "olá",
        "empty_text": "",
        "yes": True,
        "no": False,
        "count": 3,
        "skipped": "fora",
    }
    text = formatting.agent_view(
        result,
        fields=[
            "runId",
            "objective",
            "plain",
            "nothing",
            "empty",
            "ids",
            "quote",
            "comma",
            "equals",
            "unicode",
            "empty_text",
            "yes",
            "no",
            "count",
            "absent",
        ],
        next="Rode check.",
    )
    assert text == (
        'runId=run_1 objective="corrigir o login" plain=ok nothing=none empty=none '
        'ids=a,"b c" quote="diz \\"oi\\"" comma="a,b" equals="k=v" unicode=olá empty_text="" '
        "yes=true no=false count=3\n"
        "Next: Rode check."
    )


def test_agent_view_without_next_or_fields():
    assert formatting.agent_view({"a": "b"}, fields=["a"], next=None) == "a=b"
    assert formatting.agent_view({}, fields=["a"], next=None) == "none"
    assert (
        formatting.agent_view({}, fields=["a"], next="Faça isto.")
        == "none\nNext: Faça isto."
    )


def test_agent_view_puts_list_rows_on_their_own_lines_and_flattens_records():
    result = {
        "runId": "run_1",
        "tasks": [
            {"id": "task_1", "status": "ready", "title": "Primeira tarefa"},
            {"id": "task_2", "status": "pending", "title": None},
        ],
        "run": {"id": "run_1", "objective": "x y"},
    }
    text = formatting.agent_view(result, fields=["runId", "tasks", "run"], next="fim")
    assert text == (
        'runId=run_1 run.id=run_1 run.objective="x y"\n'
        'id=task_1 status=ready title="Primeira tarefa"\n'
        "id=task_2 status=pending title=none\n"
        "Next: fim"
    )


def test_quote_matches_the_agent_view_rules():
    assert formatting.quote("simples") == "simples"
    assert formatting.quote("com espaço") == '"com espaço"'
    assert formatting.quote(None) == "none"
    assert formatting.quote([]) == "none"
    assert formatting.quote(["a", "b"]) == "a,b"
    assert formatting.quote(7) == "7"
    assert formatting.quote("a\nb") == '"a\\nb"'
    # control bytes never reach the terminal raw
    assert formatting.quote("x\x1by") == "x\\x1by"
    assert formatting.quote("x\x7fy") == "x\\x7fy"


def test_quote_quotes_a_value_that_ends_in_a_line_break():
    # Python's `$` also matches before a final "\n"; the JavaScript regex of Orca does not.
    assert formatting.quote("abc\n") == '"abc\\n"'


def test_agent_view_keeps_a_value_ending_in_a_line_break_on_one_line():
    text = formatting.agent_view({"a": "x\n", "b": "y"}, fields=["a", "b"], next=None)
    assert text == 'a="x\\n" b=y'
    assert "\n" not in text
