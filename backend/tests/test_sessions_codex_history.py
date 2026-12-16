"""A closed Codex conversation opens complete, from its rollout file, without a process."""

import asyncio
import json
import threading
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_codex_rollout import THREAD, agent, completed, started, user, write_rollout

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.sessions import INTERRUPTED_TEXT, SessionManager

WAIT = 2


async def wait_until(predicate) -> None:
    deadline = time.monotonic() + WAIT
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condição não atingida")
        await asyncio.sleep(0.005)


class Env:
    def __init__(self, tmp_path: Path, script=None, history_limit: int = 500) -> None:
        self.db_path = tmp_path / "data" / "maestro.db"
        db.init_db(self.db_path)
        self.folder = tmp_path / "home" / "app"
        self.folder.mkdir(parents=True)
        self.codex_home = tmp_path / "codex-config"
        with closing(db.connect(self.db_path)) as conn:
            self.project_id = conn.execute(
                "INSERT INTO projects (name, path, color, position, created_at)"
                " VALUES ('app', ?, '#ff8800', 0, 0)",
                (str(self.folder),),
            ).lastrowid
        self.factory = FakeAgentFactory(script=script)
        self.events: list[dict[str, Any]] = []
        self.manager = SessionManager(
            self.db_path, self.events.append, agent_factory=self.factory,
            history_limit=history_limit,
        )

    def add_codex_session(
        self, session_id: str = "cx-1", thread: str | None = THREAD, turn_open: int = 0,
    ) -> str:
        with closing(db.connect(self.db_path)) as conn:
            conn.execute(
                "INSERT INTO sessions (session_id, project_id, cwd, title, created_at,"
                " last_activity_at, last_seen_at, finished, provider, provider_session_id,"
                " turn_open) VALUES (?, ?, ?, 'Codex', 1, 2, 2, 0, 'codex', ?, ?)",
                (session_id, self.project_id, str(self.folder), thread, turn_open),
            )
        return session_id

    def rollout(
        self, events: list[Any], thread: str = THREAD, cwd: str | None = None
    ) -> Path:
        """A rollout of the session's folder (`cwd` replaces it; "" leaves out the meta)."""
        folder = str(self.folder) if cwd is None else cwd
        return write_rollout(self.codex_home, events, thread=thread, cwd=folder or None)


def conversation() -> list[Any]:
    return [
        started("t1"),
        completed(user("liste os arquivos", "u1"), "t1", ms=1_795_841_600_000),
        completed({"type": "CommandExecution", "id": "exec-1", "command": ["ls"], "cwd": "file:///tmp",
                   "status": "completed", "aggregated_output": "a\nb\n", "exit_code": 0},
                  "t1", ms=1_795_841_601_000),
        completed(agent("São dois arquivos.", "a1"), "t1", ms=1_795_841_602_000),
        {"type": "event_msg", "payload": {"type": "token_count", "info": {
            "model_context_window": 1000,
            "last_token_usage": {"total_tokens": 250, "input_tokens": 200, "output_tokens": 50}}}},
    ]


@pytest.fixture
async def make_env(tmp_path: Path):
    envs: list[Env] = []

    def build(**kwargs) -> Env:
        env = Env(tmp_path, **kwargs)
        envs.append(env)
        return env

    yield build
    for env in envs:
        await env.manager.shutdown()


@pytest.mark.anyio
async def test_open_shows_the_whole_conversation_without_starting_a_process(make_env):
    env = make_env()
    sid = env.add_codex_session()
    env.rollout(conversation())

    snapshot = await env.manager.open(sid)

    assert [(i["type"], i.get("text") or i.get("name")) for i in snapshot["items"]] == [
        ("user", "liste os arquivos"), ("tool", "Bash"), ("text", "São dois arquivos."),
    ]
    assert snapshot["items"][1]["result"]["content"] == "a\nb\n"
    assert [i["at"] for i in snapshot["items"]] == [1_795_841_600, 1_795_841_601, 1_795_841_602]
    assert snapshot["state"] == "closed"
    assert snapshot["history_truncated"] is False
    assert snapshot["context"]["used_tokens"] == 250
    await asyncio.sleep(0.05)
    assert env.factory.clients == []  # nothing connected in the background


@pytest.mark.anyio
async def test_sending_connects_without_replaying_what_the_file_already_showed(make_env):
    env = make_env(script=lambda content: text_turn("cx-1", "feito"))
    sid = env.add_codex_session()
    env.rollout(conversation())
    await env.manager.open(sid)

    assert await env.manager.get(sid).send("e agora?")
    await wait_until(lambda: env.manager.get(sid).state == "idle")

    [client] = env.factory.clients
    assert client.options.replay_history is False
    assert client.options.resume is True
    snapshot = await env.manager.open(sid)
    assert [i["type"] for i in snapshot["items"]] == ["user", "tool", "text", "user", "text"]


@pytest.mark.anyio
async def test_opening_again_loads_the_file_once(make_env):
    env = make_env()
    sid = env.add_codex_session()
    path = env.rollout(conversation())

    first = await env.manager.open(sid)
    path.write_text("")  # a second read would find nothing
    second = await env.manager.open(sid)

    assert len(first["items"]) == len(second["items"]) == 3


@pytest.mark.anyio
async def test_without_a_rollout_the_process_still_replays_on_open(make_env):
    env = make_env()
    sid = env.add_codex_session()

    snapshot = await env.manager.open(sid)

    assert snapshot["items"] == []
    await wait_until(lambda: len(env.factory.clients) == 1)
    assert env.factory.clients[0].options.replay_history is True


@pytest.mark.anyio
@pytest.mark.parametrize("events", [
    [completed({"type": "FuturePiece", "id": "x"}), "not json at all"],
    [started("t1"), completed({"type": "Extension", "kind": "clock.sleep", "id": "s"})],
    [],
])
async def test_an_unrecognized_file_falls_back_to_the_replay(make_env, events):
    env = make_env()
    sid = env.add_codex_session()
    env.rollout(events)

    snapshot = await env.manager.open(sid)

    assert snapshot["items"] == []
    await wait_until(lambda: len(env.factory.clients) == 1)
    assert env.factory.clients[0].options.replay_history is True


@pytest.mark.anyio
async def test_a_session_without_a_thread_id_or_of_an_agent_does_not_read_files(make_env):
    env = make_env()
    no_thread = env.add_codex_session("cx-none", thread=None)
    env.rollout(conversation())

    assert (await env.manager.open(no_thread))["items"] == []
    session = env.manager.get(no_thread)
    assert session._history_from_disk is False


@pytest.mark.anyio
async def test_the_history_is_cut_to_the_last_items(make_env):
    env = make_env(history_limit=2)
    sid = env.add_codex_session()
    env.rollout(conversation())

    snapshot = await env.manager.open(sid)

    assert [i["type"] for i in snapshot["items"]] == ["tool", "text"]
    assert snapshot["history_truncated"] is True


@pytest.mark.anyio
async def test_a_turn_left_open_by_the_app_gets_the_interrupted_notice(make_env):
    env = make_env()
    sid = env.add_codex_session(turn_open=1)
    env.rollout(conversation())

    snapshot = await env.manager.open(sid)

    last = snapshot["items"][-1]
    assert (last["type"], last["text"]) == ("notice", INTERRUPTED_TEXT)


@pytest.mark.anyio
async def test_unreadable_lines_leave_a_warning_after_the_conversation(make_env):
    env = make_env()
    sid = env.add_codex_session()
    env.rollout([*conversation(), '{"payload": {"type": "item_completed", "item": {BROKEN'])

    snapshot = await env.manager.open(sid)

    assert [i["type"] for i in snapshot["items"]] == ["user", "tool", "text", "notice"]


@pytest.mark.anyio
async def test_a_rollout_outside_the_codex_folders_is_never_read(make_env, tmp_path: Path):
    env = make_env()
    sid = env.add_codex_session()
    outside = tmp_path / "elsewhere" / f"rollout-2026-11-28T01-53-21-{THREAD}.jsonl"
    outside.parent.mkdir()
    outside.write_text("".join(json.dumps(e) + "\n" for e in conversation() if isinstance(e, dict)))
    link = env.codex_home / "sessions" / "2026" / "11" / "28" / outside.name
    link.parent.mkdir(parents=True)
    link.symlink_to(outside)

    snapshot = await env.manager.open(sid)

    assert snapshot["items"] == []


@pytest.mark.anyio
async def test_reattaching_an_agentd_process_starts_from_an_empty_conversation(make_env):
    env = make_env()
    sid = env.add_codex_session()
    env.rollout(conversation())
    await env.manager.open(sid)
    session = env.manager.get(sid)
    assert session._history_from_disk and session.builder.items
    child = SimpleNamespace(
        id="fake-child", pid=123, ack=0, init=None, wire="codex", next_pos=0,
        turn_pos=None, turn_id=None, turn_status=None,
    )

    assert await session.reattach(child)

    # The process replays what it holds; the file's copy must not be there too.
    assert session._history_from_disk is False
    assert session.builder.items == []
    assert any(event["type"] == "conversation.reset" for event in env.events)


@pytest.mark.anyio
@pytest.mark.parametrize("cwd", ["/tmp", ""])
async def test_a_conversation_of_another_folder_is_left_to_the_replay(make_env, cwd):
    # The Codex client refuses it on connect and says so; the file must not hide that.
    env = make_env()
    sid = env.add_codex_session()
    env.rollout(conversation(), cwd=cwd)

    snapshot = await env.manager.open(sid)

    assert snapshot["items"] == []
    assert env.manager.get(sid)._history_from_disk is False
    await wait_until(lambda: len(env.factory.clients) == 1)
    assert env.factory.clients[0].options.replay_history is True


@pytest.mark.anyio
async def test_a_connect_that_starts_during_the_read_is_not_duplicated(make_env):
    env = make_env()
    sid = env.add_codex_session()
    env.rollout(conversation())
    session = env.manager.get(sid)
    reading, release = threading.Event(), threading.Event()
    real = session._read_codex_history

    def slow(thread_id, model):
        found = real(thread_id, model)
        reading.set()
        assert release.wait(WAIT)
        return found

    session._read_codex_history = slow
    opening = asyncio.create_task(env.manager.open(sid))
    await wait_until(reading.is_set)
    # A process connects (and will replay the conversation) while the file is being read.
    async with session._lock:
        await session._connect(enable_remote=False)
    release.set()
    snapshot = await opening

    [client] = env.factory.clients
    assert client.options.replay_history is True
    assert session._history_from_disk is False
    # The replay is the only source: what the file read found was discarded.
    assert snapshot["items"] == []
    assert session._has_connected


@pytest.mark.anyio
async def test_a_forgotten_session_reads_the_file_again_and_still_does_not_replay(make_env):
    env = make_env(script=lambda content: text_turn("cx-1", "feito"))
    sid = env.add_codex_session()
    env.rollout(conversation())
    first = await env.manager.open(sid)
    assert len(first["items"]) == 3

    env.manager.forget_closed()
    assert sid not in env.manager.active_ids()
    again = await env.manager.open(sid)

    assert [i["type"] for i in again["items"]] == ["user", "tool", "text"]
    assert any(e["type"] == "conversation.reset" and e["session_id"] == sid for e in env.events)
    await asyncio.sleep(0.05)
    assert env.factory.clients == []
    assert await env.manager.get(sid).send("e agora?")
    await wait_until(lambda: env.manager.get(sid).state == "idle")
    assert env.factory.clients[0].options.replay_history is False
    assert len((await env.manager.open(sid))["items"]) == 5


@pytest.mark.anyio
async def test_automation_lines_come_back_in_a_closed_codex_conversation(make_env):
    env = make_env()
    sid = env.add_codex_session()
    env.rollout(conversation())
    assert env.manager.add_automation_card(sid, "k", {"presentation": "wait-ended"}, "A espera acabou.") is False
    with closing(db.connect(env.db_path)) as conn:
        conn.execute("UPDATE automation_chat_rows SET at = 1795841601")

    snapshot = await env.manager.open(sid)

    # After the command that ran at the same second, before the answer.
    assert [i["type"] for i in snapshot["items"]] == ["user", "tool", "notice", "text"]
    assert (snapshot["items"][2]["id"], snapshot["items"][2]["text"]) == ("automation-card:k", "A espera acabou.")
