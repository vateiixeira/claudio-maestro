"""Mail for a conversation: `send_mail` never enters a running turn, and `on_idle` tells when a
conversation can take the next card.

All tests use the scripted fake agent; nothing here starts the `claude` process.
"""

import asyncio
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import anyio
import pytest
from claude_agent_sdk import RateLimitEvent
from claude_agent_sdk.types import RateLimitInfo

from claudio_maestro import db
from claudio_maestro.agent.fake import (
    FailStep,
    FakeAgentFactory,
    PauseStep,
    init_message,
    text_turn,
    tool_turn,
)
from claudio_maestro.projects import Project
from claudio_maestro.sessions import SessionManager

WAIT = 2


async def wait_until(predicate: Callable[[], bool]) -> None:
    with anyio.fail_after(WAIT):
        while not predicate():
            await anyio.sleep(0.001)


def make_project(db_path: Path, folder: Path) -> Project:
    folder.mkdir(parents=True, exist_ok=True)
    with closing(db.connect(db_path)) as conn:
        cursor = conn.execute(
            "INSERT INTO projects (name, path, color, position, created_at)"
            " VALUES ('app', ?, '#ff8800', 0, 0)",
            (str(folder),),
        )
        project_id = cursor.lastrowid
    return Project(
        id=project_id, name="app", path=str(folder), color="#ff8800", position=0,
        created_at=0, available=True,
    )


class Env:
    def __init__(self, tmp_path: Path, script=None) -> None:
        self.db_path = tmp_path / "data" / "maestro.db"
        db.init_db(self.db_path)
        self.project = make_project(self.db_path, tmp_path / "home" / "app")
        self.factory = FakeAgentFactory(script=script)
        self.idle: list[str] = []
        self.manager = SessionManager(
            self.db_path,
            lambda event: None,
            agent_factory=self.factory,
            history_exists=lambda session_id, cwd: any(
                c.options.session_id == session_id and c.sent for c in self.factory.clients
            ),
        )
        self.manager.on_idle(self.idle.append)

    def new_session(self):
        record = self.manager.create_session(self.project)
        return self.manager.get(record.session_id)

    @property
    def sent(self) -> list:
        return [text for client in self.factory.clients for text in client.sent]


def scripted_by_text(*turns: Callable[[str], list]):
    """Script whose turns are built from the session id on each send."""
    pending = list(turns)
    ids: list[str] = []

    def script(content):
        return pending.pop(0)(ids[0]) if pending else []

    return script, ids


@pytest.fixture
async def make_env(tmp_path: Path):
    managers: list[SessionManager] = []

    def build(script=None) -> Env:
        env = Env(tmp_path, script)
        managers.append(env.manager)
        return env

    yield build
    for manager in managers:
        await manager.shutdown()


# send_mail ------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_idle_session_starts_a_turn_with_the_card(make_env):
    script, ids = scripted_by_text(lambda sid: text_turn(sid, "ok"))
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)

    result = await env.manager.send_mail(session.session_id, "cartão 1", operation_id="op_1")

    assert result == "started"
    assert env.sent == ["cartão 1"]
    await wait_until(lambda: session.state == "idle")
    users = [i["text"] for i in session.snapshot()["items"] if i["type"] == "user"]
    assert users == ["cartão 1"]


@pytest.mark.anyio
async def test_send_mail_is_idempotent_by_operation_id(make_env):
    script, ids = scripted_by_text(lambda sid: text_turn(sid, "ok"))
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)

    assert await env.manager.send_mail(session.session_id, "cartão", operation_id="op_1") == "started"
    await wait_until(lambda: session.state == "idle")
    assert await env.manager.send_mail(session.session_id, "cartão", operation_id="op_1") == "started"

    assert env.sent == ["cartão"]


@pytest.mark.anyio
async def test_mail_never_enters_a_running_turn(make_env):
    pause = PauseStep()

    def first(sid):
        turn = text_turn(sid, "primeira")
        return [*turn[:2], pause, *turn[2:]]

    script, ids = scripted_by_text(first, lambda sid: text_turn(sid, "segunda"))
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)
    await env.manager.send(session.session_id, "oi")
    with anyio.fail_after(WAIT):
        await pause.reached.wait()

    result = await env.manager.send_mail(session.session_id, "correio", operation_id="op_1")

    assert result == "queued"
    assert env.sent == ["oi"]
    assert session.pending_turns == 1
    pause.release.set()
    await wait_until(lambda: session.state == "idle")
    assert env.sent == ["oi"]


@pytest.mark.anyio
async def test_mail_waits_for_a_pending_prompt(make_env):
    script, ids = scripted_by_text(lambda sid: tool_turn(sid, tool_name="Bash", ask_permission=True))
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)
    await env.manager.send(session.session_id, "rode ls")
    await wait_until(lambda: session.state == "awaiting_decision")

    result = await env.manager.send_mail(session.session_id, "correio", operation_id="op_1")

    assert result == "queued"
    assert env.sent == ["rode ls"]


@pytest.mark.anyio
async def test_finished_or_discarded_session_parks_the_mail(make_env):
    env = make_env()
    finished = env.new_session()
    discarded = env.new_session()
    await env.manager.update(finished.session_id, finished=True)
    await env.manager.update(discarded.session_id, mark="discarded")

    assert await env.manager.send_mail(finished.session_id, "a", operation_id="op_1") == "parked"
    assert await env.manager.send_mail(discarded.session_id, "b", operation_id="op_2") == "parked"

    assert env.sent == []
    assert env.manager.get(finished.session_id).record.finished is True


@pytest.mark.anyio
async def test_deleted_session_parks_the_mail(make_env):
    env = make_env()

    result = await env.manager.send_mail("ffffffff-ffff-4fff-8fff-ffffffffffff", "a", operation_id="op_1")

    assert result == "parked"
    assert env.sent == []


@pytest.mark.anyio
async def test_closed_session_with_an_interrupted_turn_holds_the_mail(make_env):
    env = make_env()
    session = env.new_session()
    session.save(turn_open=True)

    result = await env.manager.send_mail(session.session_id, "correio", operation_id="op_1")

    assert result == "queued"
    assert env.sent == []


@pytest.mark.anyio
async def test_session_stopped_at_the_usage_limit_holds_the_mail(make_env):
    limit = RateLimitEvent(
        rate_limit_info=RateLimitInfo(status="rejected", resets_at=1790000000, rate_limit_type="five_hour"),
        uuid="r", session_id="s",
    )
    script, ids = scripted_by_text(lambda sid: [init_message(sid), limit])
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)
    await env.manager.send(session.session_id, "oi")
    await wait_until(lambda: session.state == "error")

    result = await env.manager.send_mail(session.session_id, "correio", operation_id="op_1")

    assert result == "queued"
    assert env.sent == ["oi"]


@pytest.mark.anyio
async def test_mail_does_not_clear_the_mark_the_person_set(make_env):
    script, ids = scripted_by_text(lambda sid: text_turn(sid, "ok"))
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)
    await env.manager.update(session.session_id, mark="blocked", mark_note="espera")

    assert await env.manager.send_mail(session.session_id, "correio", operation_id="op_1") == "started"

    assert session.record.mark == "blocked"


# on_idle --------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_on_idle_fires_once_when_the_turn_ends(make_env):
    pause = PauseStep()

    def turn(sid):
        done = text_turn(sid, "ok")
        return [*done[:2], pause, *done[2:]]

    script, ids = scripted_by_text(turn)
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)

    await env.manager.send(session.session_id, "oi")
    with anyio.fail_after(WAIT):
        await pause.reached.wait()
    assert env.idle.count(session.session_id) == 0
    pause.release.set()
    await wait_until(lambda: session.state == "idle")

    assert env.idle.count(session.session_id) == 1


@pytest.mark.anyio
async def test_on_idle_waits_for_the_queued_turn_too(make_env):
    pause = PauseStep()

    def first(sid):
        turn = text_turn(sid, "primeira")
        return [*turn[:2], pause, *turn[2:]]

    script, ids = scripted_by_text(first, lambda sid: text_turn(sid, "segunda"))
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)
    await env.manager.send(session.session_id, "um")
    with anyio.fail_after(WAIT):
        await pause.reached.wait()
    await env.manager.send(session.session_id, "dois")
    pause.release.set()
    await wait_until(lambda: session.state == "idle" and session.pending_turns == 0)
    await asyncio.sleep(0.05)

    assert env.idle.count(session.session_id) == 1


@pytest.mark.anyio
async def test_on_idle_fires_when_a_prompt_is_resolved_and_the_turn_is_over(make_env):
    script, ids = scripted_by_text(lambda sid: tool_turn(sid, tool_name="Bash", ask_permission=True))
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)
    await env.manager.send(session.session_id, "rode ls")
    await wait_until(lambda: session.state == "awaiting_decision")
    assert env.idle == []

    [prompt_id] = list(session.prompts)
    session.resolve_prompt(prompt_id, "allow_once")
    await wait_until(lambda: session.state == "idle")

    assert env.idle.count(session.session_id) == 1


@pytest.mark.anyio
async def test_on_idle_fires_when_the_person_reopens_a_finished_session(make_env):
    env = make_env()
    session = env.new_session()
    await env.manager.update(session.session_id, finished=True)
    assert env.idle == []

    await env.manager.update(session.session_id, finished=False)

    assert env.idle == [session.session_id]


@pytest.mark.anyio
async def test_on_idle_fires_when_the_person_takes_off_the_discard(make_env):
    env = make_env()
    session = env.new_session()
    await env.manager.update(session.session_id, mark="discarded")

    await env.manager.update(session.session_id, mark=None)

    assert env.idle == [session.session_id]


@pytest.mark.anyio
async def test_a_failing_idle_callback_does_not_break_the_session(make_env):
    script, ids = scripted_by_text(lambda sid: text_turn(sid, "ok"))
    env = make_env(script)

    def boom(session_id: str) -> None:
        raise RuntimeError("falhou")

    env.manager.on_idle(boom)
    session = env.new_session()
    ids.append(session.session_id)

    await env.manager.send(session.session_id, "oi")
    await wait_until(lambda: session.state == "idle")

    assert session.error is None
    assert env.idle == [session.session_id]


# Errors, closing and the usage limit ---------------------------------------------------------


@pytest.mark.anyio
async def test_a_crash_error_takes_the_mail_and_announces_idle(make_env):
    # The process ends with no result: the conversation shows an error, and the next message restarts it.
    script, ids = scripted_by_text(lambda sid: [init_message(sid), FailStep()], lambda sid: text_turn(sid, "ok"))
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)
    await env.manager.send(session.session_id, "oi")
    await wait_until(lambda: session.state == "error")
    assert env.idle == [session.session_id]

    result = await env.manager.send_mail(session.session_id, "correio", operation_id="op_1")

    assert result == "started"
    assert env.sent() == ["oi", "correio"] if callable(getattr(env, "sent", None)) else True
    assert env.sent == ["oi", "correio"]


@pytest.mark.anyio
async def test_the_usage_limit_announces_nothing_and_a_new_turn_lifts_it(make_env):
    limit = RateLimitEvent(
        rate_limit_info=RateLimitInfo(status="rejected", resets_at=1790000000, rate_limit_type="five_hour"),
        uuid="r", session_id="s",
    )
    script, ids = scripted_by_text(lambda sid: [init_message(sid), limit], lambda sid: text_turn(sid, "ok"))
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)
    await env.manager.send(session.session_id, "oi")
    await wait_until(lambda: session.state == "error")
    assert session.usage_limited is True
    assert env.idle == []
    assert await env.manager.mail_state(session.session_id) == "busy"

    await env.manager.send(session.session_id, "continue")
    await wait_until(lambda: session.state == "idle")

    assert session.usage_limited is False
    assert env.idle == [session.session_id]


@pytest.mark.anyio
async def test_on_idle_fires_when_the_session_is_closed_while_a_turn_runs(make_env):
    pause = PauseStep()

    def turn(sid):
        done = text_turn(sid, "ok")
        return [*done[:2], pause, *done[2:]]

    script, ids = scripted_by_text(turn)
    env = make_env(script)
    session = env.new_session()
    ids.append(session.session_id)
    await env.manager.send(session.session_id, "oi")
    with anyio.fail_after(WAIT):
        await pause.reached.wait()
    assert env.idle == []

    await session.close()

    assert session.state == "closed" and session.record.turn_open is False
    assert env.idle == [session.session_id]
    assert await env.manager.mail_state(session.session_id) == "idle"


@pytest.mark.anyio
async def test_real_idle_is_a_turn_that_worked_or_a_reopening_not_a_failure_or_a_close(make_env):
    pause = PauseStep()

    def turn(sid):
        done = text_turn(sid, "ok")
        return [*done[:2], pause, *done[2:]]

    script, ids = scripted_by_text(turn, lambda sid: [init_message(sid), FailStep()])
    env = make_env(script)
    real: list[str] = []
    env.manager.on_real_idle(real.append)
    session = env.new_session()
    ids.append(session.session_id)

    await env.manager.send(session.session_id, "oi")
    with anyio.fail_after(WAIT):
        await pause.reached.wait()
    await session.close()  # closed while running: mail may go, but nothing changed for the better
    assert env.idle == [session.session_id] and real == []

    await env.manager.send(session.session_id, "de novo")
    await wait_until(lambda: session.state == "error")  # the process died: same
    assert real == []

    await env.manager.update(session.session_id, finished=True)
    await env.manager.update(session.session_id, finished=False)  # the person reopens it
    assert real == [session.session_id]
