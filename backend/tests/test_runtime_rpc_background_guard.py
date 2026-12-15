"""The guard of the runtime socket for the conversations of a bot's routines: a Look around passes only the
methods that read (`LOOK_READ_RPC_METHODS`), a tidy-up passes none, any other conversation (and the person)
is not touched. The methods are stand-ins that answer `{"ran": name}`: what is tested is who reaches them."""

from contextlib import closing
from pathlib import Path

import pytest
from test_runtime_server import SESSION_ID, call, db_path, server, tmp_dir  # noqa: F401

from claudio_maestro import db
from claudio_maestro.automations import rpc as automations_rpc
from claudio_maestro.bots import look_policy, look_texts, tidy_texts
from claudio_maestro.bots import rpc as bots_rpc
from claudio_maestro.bots import rpc_items as bots_items_rpc
from claudio_maestro.orchestration import rpc as orchestration_rpc
from claudio_maestro.runtime_rpc import background_guard, identity, methods

pytestmark = pytest.mark.anyio

COMMON = "22222222-2222-4222-8222-222222222222"
LOOK = "33333333-3333-4333-8333-333333333333"
TIDY = "44444444-4444-4444-8444-444444444444"

WRITES = ("bots.items.set", "bots.items.add", "bots.items.done", "bots.items.files.chunk")
OTHER = (
    "automation.create", "automation.runNow", "orchestration.dispatch", "orchestration.reset",
    "bots.chats.open", "bots.chat.reset", "bots.memory.forget", "bots.work.forget",
)


@pytest.fixture
def sessions(db_path: Path) -> dict[str, str]:
    """A common conversation, a Look around and a tidy-up; each one's token."""
    with closing(db.connect(db_path)) as conn, db.transaction(conn):
        for session_id, kind in ((COMMON, None), (LOOK, "look"), (TIDY, "tidy")):
            conn.execute(
                "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at,"
                " background) VALUES (?, 1, '/tmp', 't', 0, 0, ?)",
                (session_id, kind),
            )
    return {
        "common": identity.issue_token(db_path, COMMON),
        "look": identity.issue_token(db_path, LOOK),
        "tidy": identity.issue_token(db_path, TIDY),
    }


@pytest.fixture(autouse=True)
def stand_ins(monkeypatch):
    """Every method the tests name answers by saying it ran."""
    names = {
        *look_policy.LOOK_READ_RPC_METHODS, *WRITES, *OTHER, "bots.suggest", "bots.lookAround.set",
    }
    for name in names:
        async def ran(context, params, name=name):
            return {"ran": name}

        monkeypatch.setitem(methods.METHODS, name, ran)


async def ask(server, token: str | None, method: str, params: dict | None = None) -> dict:
    request = {"id": "1", "method": method, "params": params or {}}
    if token is not None:
        request["token"] = token
    [answer] = await call(server, request)
    return answer


def refused(answer: dict, code: str, text: str) -> None:
    assert answer["ok"] is False
    assert answer["error"]["code"] == code
    assert answer["error"]["message"] == text


async def test_a_look_reaches_every_method_that_reads(server, sessions):
    for name in sorted(look_policy.LOOK_READ_RPC_METHODS):
        answer = await ask(server, sessions["look"], name)
        assert answer["ok"] is True, name
        assert answer["result"] == {"ran": name}


async def test_a_look_may_make_a_suggestion(server, sessions):
    answer = await ask(server, sessions["look"], "bots.suggest")
    assert answer["ok"] is True and answer["result"] == {"ran": "bots.suggest"}


async def test_a_look_is_refused_the_methods_that_write_items_with_the_text_of_the_items(server, sessions):
    for name in WRITES:
        answer = await ask(server, sessions["look"], name)
        refused(answer, "look_around_reads_only", look_texts.BACKGROUND_ITEMS_REFUSAL)


async def test_a_look_is_refused_everything_else_with_the_general_text(server, sessions):
    for name in OTHER:
        answer = await ask(server, sessions["look"], name)
        refused(answer, "look_around_reads_only", look_texts.LOOK_AROUND_REFUSAL)


def test_the_look_around_set_has_its_refusal_registered():
    assert background_guard.LOOK_METHOD_REFUSALS["bots.lookAround.set"] == look_texts.LOOK_SET_REFUSAL
    assert "bots.lookAround.set" not in look_policy.LOOK_READ_RPC_METHODS


async def test_a_method_may_have_its_own_refusal(server, sessions, monkeypatch):
    monkeypatch.setitem(
        background_guard.LOOK_METHOD_REFUSALS, "bots.lookAround.set", look_texts.LOOK_SET_REFUSAL
    )
    refused(
        await ask(server, sessions["look"], "bots.lookAround.set"),
        "look_around_reads_only", look_texts.LOOK_SET_REFUSAL,
    )
    # The others keep the general one.
    refused(
        await ask(server, sessions["look"], "automation.create"),
        "look_around_reads_only", look_texts.LOOK_AROUND_REFUSAL,
    )


async def test_a_tidy_is_refused_every_method(server, sessions):
    for name in ("status", *sorted(look_policy.LOOK_READ_RPC_METHODS), *WRITES, *OTHER):
        answer = await ask(server, sessions["tidy"], name)
        refused(answer, "tidy_up_replies_only", tidy_texts.TIDY_UP_REFUSAL)


async def test_a_tidy_is_not_given_the_per_method_text_of_a_look(server, sessions, monkeypatch):
    monkeypatch.setitem(background_guard.LOOK_METHOD_REFUSALS, "bots.items.set", "so do look")
    refused(
        await ask(server, sessions["tidy"], "bots.items.set"),
        "tidy_up_replies_only", tidy_texts.TIDY_UP_REFUSAL,
    )


async def test_any_other_conversation_and_the_person_are_not_touched(server, sessions):
    for name in ("status", *WRITES, *OTHER, "bots.list"):
        for token in (sessions["common"], None):
            answer = await ask(server, token, name)
            assert answer["ok"] is True, name
            if name != "status":
                assert answer["result"] == {"ran": name}


async def test_an_unknown_method_and_a_bad_token_answer_as_before(server, sessions):
    answer = await ask(server, sessions["look"], "nao.existe")
    assert answer["error"]["code"] == "unknown_method"
    answer = await ask(server, "token-que-nao-existe", "bots.items.set")
    assert answer["error"]["code"] == "invalid_token"


def test_the_read_methods_a_look_may_call_exist_but_for_the_suggestion():
    # `bots.suggest` is made by task 7; every other name must be a method of the socket, or the list is
    # allowing a name nobody serves (and a renamed method would be refused to a look).
    served = {
        *orchestration_rpc.METHODS, *bots_rpc.METHODS, *bots_items_rpc.METHODS, *automations_rpc.METHODS,
        "status",
    }
    assert look_policy.LOOK_READ_RPC_METHODS - served == {"bots.suggest"}
