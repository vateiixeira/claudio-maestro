import asyncio
import json
import sqlite3
import uuid
from contextlib import closing
from types import SimpleNamespace

import pytest

from claudio_maestro import db
from claudio_maestro.bots import look_prompt, turns
from claudio_maestro.maestro_cli import __main__ as cli
from claudio_maestro.runtime_rpc.protocol import PersonCaller, RpcError, SessionCaller

from .test_rpc import call, ready_bot

pytestmark = pytest.mark.anyio


def test_reply_cli_reads_file_and_mints_one_id(tmp_path, monkeypatch, capsys):
    path = tmp_path / "message.txt"
    path.write_text("--not-a-flag\nsegunda linha", encoding="utf-8")
    calls = []

    def send(method, params, **kwargs):
        calls.append((method, params))
        return {"ok": True, "result": {"short": "Posted to owner/repo#12 on GitHub."}}

    monkeypatch.setattr(cli.client, "call", send)
    assert cli.main(["bot", "reply", "--text-file", str(path), "--note", "a.py:2:a:b"]) == 0
    [(method, params)] = calls
    assert method == "bots.reply"
    assert uuid.UUID(params["replyId"]).version == 4
    assert params["text"] == "--not-a-flag\nsegunda linha"
    assert params["notes"] == [{"path": "a.py", "line": 2, "body": "a:b"}]
    assert capsys.readouterr().out == "Posted to owner/repo#12 on GitHub.\n"


def test_look_prompt_mentions_github_only_when_signed_in():
    before = look_prompt.prompt("", {}, [])
    after = look_prompt.prompt("", {}, [], github_signed_in=True)
    assert "gh pr view" not in before
    assert "gh pr view" in after
    assert "checagens" in after


@pytest.mark.parametrize("signed_in", [False, True])
async def test_status_and_offer_only_from_bot_chat(bot_env, monkeypatch, signed_in):
    from claudio_maestro.github import signin, watch

    async def status():
        return "signed-in" if signed_in else "signed-out"

    monkeypatch.setattr(signin, "status", status)

    bot = await ready_bot(bot_env)
    session = SessionCaller(bot.chat_session_id)
    monkeypatch.setattr(watch, "repositories", lambda path, bot_id: ["owner/repo"])
    with pytest.raises(RpcError, match="Run this from a bot's chat"):
        await call(bot_env, PersonCaller(), "bots.connectors")
    looked = await call(bot_env, session, "bots.connectors")
    assert "owner/repo" in looked["short"]
    assert ("Not connected for wakes" in looked["short"]) is not signed_in
    offered = await call(bot_env, session, "bots.connectors.offer", offer="github")
    assert "now sees a card" in offered["short"]
    [row] = bot_env.rows("SELECT id, presentation, payload FROM automation_chat_rows WHERE id = ?", offered["id"])
    assert row["id"].startswith("connector-offer:")
    assert row["presentation"] == "connector-offer"
    assert json.loads(row["payload"])["connectedAtOffer"] is signed_in


@pytest.fixture
def opened_reply(tmp_path):
    path = tmp_path / "replies.db"
    with closing(db.connect(path)) as conn:
        conn.executescript("""
            CREATE TABLE automation_runs (
                id TEXT PRIMARY KEY, place TEXT, trigger TEXT, status TEXT, session_id TEXT
            );
            CREATE TABLE bot_turns (
                id TEXT, session_id TEXT, bot_id TEXT, source TEXT, memory_start TEXT, topics_start TEXT,
                state TEXT, failed INTEGER, reason TEXT, requests TEXT, automation_run_id TEXT, created_at INTEGER,
                parked TEXT
            );
            CREATE TABLE github_replies (reply_id TEXT PRIMARY KEY, url TEXT NOT NULL,
                posted_at INTEGER NOT NULL, bot_id TEXT NOT NULL, turn_id TEXT NOT NULL, summary TEXT);
        """)
        place = {"repo": "owner/repo", "number": 12, "kind": "pr", "commentId": 99,
                 "commentKind": "review_comment", "url": "https://github.com/owner/repo/pull/12"}
        conn.execute(
            "INSERT INTO automation_runs VALUES ('run', ?, 'event', 'dispatching', NULL)",
            (json.dumps(place),),
        )
        conn.execute(
            "INSERT INTO bot_turns VALUES ('turn', 'session', 'bot', ?, NULL, NULL,"
            " 'open', 0, NULL, NULL, 'run', 0, NULL)", (turns.AUTOMATION,),
        )
        conn.commit()
    return path


async def test_review_reserves_before_post_and_replays_same_receipt(opened_reply, monkeypatch):
    from claudio_maestro.github import gh, reply

    entered = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def run(args, *, idempotent, stdin, before_spawn):
        calls.append((args, idempotent, json.loads(stdin)))
        entered.set()
        await release.wait()
        return SimpleNamespace(ok=True, stdout='{"html_url":"https://github.com/owner/repo/pull/12#pullrequestreview-3"}')

    monkeypatch.setattr(gh, "run_gh", run)
    request = {"replyId": str(uuid.uuid4()), "text": "Review", "notes": [{"path": "a.py", "line": 2, "body": "line"}]}
    task = asyncio.create_task(reply.post(opened_reply, "session", "bot", "Ana", request))
    await asyncio.wait_for(entered.wait(), 2)
    with pytest.raises(RpcError, match="same replyId"):
        await reply.post(opened_reply, "session", "bot", "Ana", request)
    release.set()
    first = await task
    assert await reply.post(opened_reply, "session", "bot", "Ana", request) == first
    replay = await reply.post(opened_reply, "session", "bot", "Ana", {"replyId": request["replyId"], "react": "👍"})
    assert replay == first
    [(args, idempotent, data)] = calls
    assert args == ["api", "--method", "POST", "repos/owner/repo/pulls/12/reviews", "--input", "-"]
    assert idempotent is False
    assert data == {"event": "COMMENT", "body": "Review\n\n— Ana, via Cláudio Maestro",
                    "comments": [{"path": "a.py", "line": 2, "body": "line"}]}
    with sqlite3.connect(opened_reply) as conn:
        conn.execute("UPDATE bot_turns SET state = 'ended'")
    with pytest.raises(RpcError) as closed:
        await reply.post(opened_reply, "session", "bot", "Ana", request)
    assert closed.value.code == "no_current_turn"


async def test_reaction_targets_review_comment_and_never_retries_ambiguous_send(opened_reply, monkeypatch):
    from claudio_maestro.github import gh, reply

    async def run(args, *, idempotent, stdin, before_spawn):
        assert args[3] == "repos/owner/repo/pulls/comments/99/reactions"
        assert idempotent is False
        assert json.loads(stdin) == {"content": "+1"}
        return SimpleNamespace(ok=False, stdout="")

    monkeypatch.setattr(gh, "run_gh", run)
    request = {"replyId": str(uuid.uuid4()), "react": ":thumbsup:"}
    with pytest.raises(RpcError) as failed:
        await reply.post(opened_reply, "session", "bot", "Ana", request)
    assert failed.value.code == "github_reply_unconfirmed"
    with pytest.raises(RpcError, match="same replyId"):
        await reply.post(opened_reply, "session", "bot", "Ana", request)


@pytest.mark.parametrize(
    ("args", "flag"),
    [(["reply", "--file", "a.txt"], "--file"), (["connectors", "--workspace=acme"], "--workspace"), (["reply", "--full"], "--full")],
)
def test_unsupported_cli_options_explain_the_refusal(args, flag, capsys):
    with pytest.raises(SystemExit) as failed:
        cli.main(["bot", *args])
    assert failed.value.code == 2
    assert f"estas opções não existem no Maestro: {flag}" in capsys.readouterr().err


async def test_issue_notes_are_signed_and_only_current_turn_can_replay(opened_reply, monkeypatch):
    from claudio_maestro.github import gh, reply

    calls = []

    async def run(args, *, idempotent, stdin, before_spawn):
        calls.append((args[3], json.loads(stdin)))
        return SimpleNamespace(ok=True, stdout='{"id":34}')

    monkeypatch.setattr(gh, "run_gh", run)
    with sqlite3.connect(opened_reply) as conn:
        conn.execute(
            "UPDATE automation_runs SET place = ?",
            (json.dumps({"repo": "owner/repo", "number": 12, "kind": "issue"}),),
        )
    request = {"replyId": str(uuid.uuid4()), "notes": [{"path": "a.py", "line": 2, "body": "line"}]}
    with pytest.raises(RpcError) as refused:
        await reply.post(opened_reply, "session", "other-bot", "Outro", request)
    assert refused.value.code == "no_current_turn"
    result = await reply.post(opened_reply, "session", "bot", "Ana", request)
    assert result["url"] == "https://github.com/owner/repo/issues/12#issuecomment-34"
    assert calls == [("repos/owner/repo/issues/12/comments", {"body": "a.py:2: line\n\n— Ana, via Cláudio Maestro"})]
    with sqlite3.connect(opened_reply) as conn:
        conn.execute("UPDATE bot_turns SET id = 'different-turn'")
    with pytest.raises(RpcError, match="belongs to another turn"):
        await reply.post(opened_reply, "session", "bot", "Ana", request)
    with sqlite3.connect(opened_reply) as conn:
        conn.execute("UPDATE bot_turns SET automation_run_id = NULL")
    with pytest.raises(RpcError) as refused:
        await reply.post(opened_reply, "session", "bot", "Ana", request)
    assert refused.value.code == "not_a_cloud_conversation"


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ("turn", "no_current_turn"),
        ("replacement", "no_current_turn"),
        ("place", "not_a_cloud_conversation"),
        ("closed", "forbidden"),
        ("paused", "forbidden"),
        ("deleted", "forbidden"),
        ("disabled", "forbidden"),
    ],
)
async def test_post_rechecks_original_turn_after_github_slot_is_available(bot_env, monkeypatch, change, code):
    from claudio_maestro.bots import store
    from claudio_maestro.github import gh

    bot = await ready_bot(bot_env)
    session = SessionCaller(bot.chat_session_id)
    place = {"repo": "owner/repo", "number": 12, "kind": "pr"}
    with closing(bot_env.conn()) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO automations (id, name, prompt, bot_id, timezone, dtstart, created_at, updated_at)"
            " VALUES ('automation', 'Test', 'Review', ?, 'UTC', 0, 0, 0)", (bot.id,),
        )
        conn.execute(
            "INSERT INTO automation_runs (id, automation_id, run_number, title, trigger, status, place, created_at)"
            " VALUES ('run', 'automation', 1, 'Test', 'event', 'dispatched', ?, 0)", (json.dumps(place),),
        )
        turns.open_turn(conn, session.session_id, turns.start_of(turns.AUTOMATION, None, None, "run"), 1)

    waiting = asyncio.Event()

    class ExhaustedSlots(asyncio.Semaphore):
        async def acquire(self):
            waiting.set()
            await super().acquire()

    slots = ExhaustedSlots(0)
    monkeypatch.setattr(gh, "_slots", slots)
    spawned = []

    async def spawn(*args, **kwargs):
        spawned.append(args)
        raise FileNotFoundError("fake gh")

    monkeypatch.setattr(gh.asyncio, "create_subprocess_exec", spawn)
    reply_id = str(uuid.uuid4())
    task = asyncio.create_task(call(bot_env, session, "bots.reply", replyId=reply_id, text="Review"))
    try:
        await asyncio.wait_for(waiting.wait(), 2)
        with closing(bot_env.conn()) as conn, db.transaction(conn):
            if change in ("turn", "replacement"):
                conn.execute("UPDATE bot_turns SET state = 'ended' WHERE session_id = ?", (session.session_id,))
                if change == "replacement":
                    turns.open_turn(conn, session.session_id, turns.start_of(turns.AUTOMATION, None, None, "run"), 2)
            elif change == "place":
                conn.execute("UPDATE automation_runs SET place = ?", (json.dumps({**place, "number": 13}),))
            elif change == "closed":
                conn.execute("UPDATE sessions SET finished = 1 WHERE session_id = ?", (session.session_id,))
            elif change == "paused":
                conn.execute("UPDATE bots SET paused = 1 WHERE id = ?", (bot.id,))
            elif change == "deleted":
                store.delete_bot_row(conn, bot.id)
            elif change == "disabled":
                store.save_bots_settings(conn, {"enabled": False})
    finally:
        slots.release()
    with pytest.raises(RpcError) as exc:
        await asyncio.wait_for(task, 2)
    assert exc.value.code == code
    assert not spawned
    assert not bot_env.rows("SELECT reply_id FROM github_replies WHERE reply_id = ?", reply_id)
