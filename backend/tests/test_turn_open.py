import json
from contextlib import closing

import anyio
import pytest
from test_sessions import WAIT, by_session, env_cleanup, make_env  # noqa: F401

from claudio_maestro import db
from claudio_maestro.agent.fake import PauseStep, text_turn
from claudio_maestro.sessions import (
    INTERRUPTED_TEXT,
    SessionNotFoundError,
    transcript_path,
)


def turn_open(env, session_id: str) -> int:
    with closing(db.connect(env.db_path)) as conn:
        return conn.execute(
            "SELECT turn_open FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()[0]


async def paused_turn(make_env, env_cleanup):
    """A session whose first turn stops half-way until `pause.release` is set."""
    pause = PauseStep()

    def first(sid):
        turn = text_turn(sid, "resposta")
        return [*turn[:2], pause, *turn[2:]]

    script, ids = by_session(first)
    env = make_env(script=script)
    env_cleanup.append(env.manager)
    session = env.new_session()
    ids.append(session.session_id)
    await session.send("oi")
    with anyio.fail_after(WAIT):
        await pause.reached.wait()
    return env, session, pause


@pytest.mark.anyio
async def test_turn_open_follows_the_turn(make_env, env_cleanup):
    env, session, pause = await paused_turn(make_env, env_cleanup)
    assert turn_open(env, session.session_id) == 1
    pause.release.set()
    with anyio.fail_after(WAIT):
        while session.state != "idle":
            await anyio.sleep(0.001)
    assert turn_open(env, session.session_id) == 0


@pytest.mark.anyio
async def test_final_close_keeps_turn_open_and_marks_interrupted(make_env, env_cleanup):
    env, session, _pause = await paused_turn(make_env, env_cleanup)
    await env.manager.shutdown()
    assert turn_open(env, session.session_id) == 1
    record = env.manager.find_record(session.session_id)
    assert env.manager.describe_record(record)["interrupted"] is True


@pytest.mark.anyio
async def test_user_close_clears_turn_open(make_env, env_cleanup):
    env, session, _pause = await paused_turn(make_env, env_cleanup)
    await session.close()
    assert turn_open(env, session.session_id) == 0


@pytest.mark.anyio
async def test_interrupted_session_shows_notice_on_open(make_env, env_cleanup):
    env = make_env()
    env_cleanup.append(env.manager)
    record = env.manager.create_session(env.project)
    with closing(db.connect(env.db_path)) as conn:
        conn.execute("UPDATE sessions SET turn_open = 1 WHERE session_id = ?",
                     (record.session_id,))
    snapshot = await env.manager.open(record.session_id)
    assert snapshot["interrupted"] is True
    assert any(item.get("text") == INTERRUPTED_TEXT for item in snapshot["items"])


def write_transcript(record, *entries) -> None:
    path = transcript_path(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(entry) + "\n" for entry in entries))


USER = {"type": "user", "message": {"role": "user", "content": "oi"}}
REPLY = {"type": "assistant", "message": {"role": "assistant", "model": "x", "stop_reason": "end_turn",
                                          "content": [{"type": "text", "text": "pronto"}]}}
TOOL = {"type": "assistant", "message": {"role": "assistant", "model": "x", "stop_reason": "tool_use",
                                         "content": [{"type": "tool_use", "id": "t", "name": "Bash",
                                                      "input": {}}]}}


def open_turn_record(env):
    record = env.manager.create_session(env.project)
    with closing(db.connect(env.db_path)) as conn:
        conn.execute("UPDATE sessions SET turn_open = 1 WHERE session_id = ?",
                     (record.session_id,))
    return env.manager.find_record(record.session_id)


@pytest.mark.anyio
async def test_turn_ended_in_the_transcript_is_not_interrupted_on_open(make_env, env_cleanup):
    env = make_env()
    env_cleanup.append(env.manager)
    record = open_turn_record(env)
    write_transcript(record, USER, REPLY)
    snapshot = await env.manager.open(record.session_id)
    assert snapshot["interrupted"] is False
    assert not any(item.get("text") == INTERRUPTED_TEXT for item in snapshot["items"])
    assert turn_open(env, record.session_id) == 0


@pytest.mark.anyio
async def test_turn_open_in_the_transcript_stays_interrupted_on_open(make_env, env_cleanup):
    env = make_env()
    env_cleanup.append(env.manager)
    record = open_turn_record(env)
    write_transcript(record, USER, TOOL)
    snapshot = await env.manager.open(record.session_id)
    assert snapshot["interrupted"] is True
    assert turn_open(env, record.session_id) == 1


@pytest.mark.anyio
async def test_startup_settles_turns_the_transcript_ended(make_env, env_cleanup):
    env = make_env()
    env_cleanup.append(env.manager)
    ended = open_turn_record(env)
    write_transcript(ended, USER, REPLY)
    still_open = open_turn_record(env)
    write_transcript(still_open, USER, TOOL)
    held = open_turn_record(env)
    write_transcript(held, USER, REPLY)

    await env.manager.settle_ended_turns({held.session_id})

    assert turn_open(env, ended.session_id) == 0
    assert env.manager.describe_record(env.manager.find_record(ended.session_id))["interrupted"] is False
    assert turn_open(env, still_open.session_id) == 1
    assert turn_open(env, held.session_id) == 1


@pytest.mark.anyio
async def test_startup_settles_nothing_when_the_agentd_was_not_asked(make_env, env_cleanup):
    env = make_env()
    env_cleanup.append(env.manager)
    record = open_turn_record(env)
    write_transcript(record, USER, REPLY)
    await env.manager.settle_ended_turns(None)
    assert turn_open(env, record.session_id) == 1


@pytest.mark.anyio
async def test_loaded_record_is_memory_only_and_read_record_is_the_database(
    make_env, env_cleanup
):
    env, session, _pause = await paused_turn(make_env, env_cleanup)
    sid = session.session_id
    assert env.manager.loaded_record(sid) is session.record
    assert env.manager.read_record(sid).session_id == sid
    assert env.manager.loaded_record("00000000-0000-4000-8000-000000000000") is None
    with pytest.raises(SessionNotFoundError):
        env.manager.read_record("00000000-0000-4000-8000-000000000000")
