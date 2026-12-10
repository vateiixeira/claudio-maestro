"""The notes a bot's turn carries before the person's words, and what each session has been given
(RB A.3): the plan, the receipts that move when the agent takes the message, and the block in the message."""

import asyncio
import json
import time
from contextlib import closing

import pytest

from claudio_maestro import botnotes, db
from claudio_maestro.bots import BotService, preamble, store, texts, turn_context

pytestmark = pytest.mark.anyio

NOW = 1_800_000_000.0


async def quiet_bot(env, *, name="Ada", first_run=False, **fields):
    """A bot whose kickoff went out and whose process is closed, so what its conversation was
    given is what `system_prompt` recorded at the last spawn."""
    bot = await env.create(name=name, **fields)
    chat = bot.chat_session_id
    await env.sent(chat)
    await _wait_idle(env, chat)
    await env.sessions.close_silently(chat)
    if not first_run:
        with closing(env.conn()) as conn:
            store.update_bot(conn, bot.id, first_run=False)
    return bot_now(env, bot.id)


def bot_now(env, bot_id):
    with closing(env.conn()) as conn:
        return store.get_bot(conn, bot_id)


def spawn(env, bot):
    """What opening a process does to the record of what the conversation has been given."""
    return env.service.system_prompt(bot.chat_session_id)


def plan(env, bot, *, session_id=None, carried=True, now=NOW, **extra):
    with closing(env.conn()) as conn:
        fresh = store.get_bot(conn, bot.id)
        return turn_context.plan(
            conn, fresh, session_id or fresh.chat_session_id, carried=carried,
            home=env.service.home_of(fresh), now=now, **extra,
        )


def send_notes(env, bot, *, carried=True, session_id=None):
    """What a send does (the plan and its receipt held), without the agent."""
    return env.service.turn_notes(session_id or bot.chat_session_id, carried)


def event(env, session_id, kind, **data):
    env.service.on_session_event({"session_id": session_id, "seq": 1, "type": kind, "data": data})


def accepted(env, session_id):
    """The agent took the message the last notes went with."""
    env.service.turn_notes_accepted(session_id)


def context_row(env, session_id):
    rows = env.rows("SELECT * FROM bot_session_context WHERE session_id = ?", session_id)
    return rows[0] if rows else None


def write(env, bot, name, text):
    path = env.service.home_of(bot) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


# --- The plan ---------------------------------------------------------------------------------------


async def test_first_turn_after_spawn_sends_nothing(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    spawn(env, bot)
    assert plan(env, bot) is None


async def test_soul_change_sent_once(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    chat = bot.chat_session_id
    spawn(env, bot)
    write(env, bot, "SOUL.md", "# Ada\n\nAgora só fala de café.\n")

    first = plan(env, bot)
    assert first.kinds == ["soul"]
    assert first.text == texts.SOUL_UPDATE_HEAD + "\n\n# Ada\n\nAgora só fala de café."
    assert "soul" in first.receipt

    notes = send_notes(env, bot)
    assert notes == first.text
    accepted(env, chat)
    assert plan(env, bot) is None
    assert send_notes(env, bot) is None


async def test_receipt_only_after_the_agent_took_the_message(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    spawn(env, bot)
    write(env, bot, "SOUL.md", "# Ada\n\nNova alma.\n")

    assert send_notes(env, bot) is not None
    # The agent did not take it (yet): it may not have it, so the next turn says it again.
    again = send_notes(env, bot)
    assert again is not None and again.startswith(texts.SOUL_UPDATE_HEAD)
    row = context_row(env, bot.chat_session_id)
    new_soul = turn_context._fingerprint("# Ada\n\nNova alma.\n")
    assert row["pending"] is not None and json.loads(row["given"])["soul"] != new_soul

    accepted(env, bot.chat_session_id)
    row = context_row(env, bot.chat_session_id)
    assert row["pending"] is None and json.loads(row["given"])["soul"] == new_soul
    assert send_notes(env, bot) is None


async def test_a_new_process_resets_what_was_given(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    spawn(env, bot)
    write(env, bot, "SOUL.md", "# Ada\n\nNova alma.\n")
    send_notes(env, bot)
    accepted(env, bot.chat_session_id)
    write(env, bot, "SOUL.md", "# Ada\n\nOutra alma.\n")
    # The new process reads the files as they are now, so it has this soul already.
    spawn(env, bot)
    assert plan(env, bot) is None


async def test_memory_diff_and_whole(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    write(env, bot, "MEMORY.md", "# Memória\n\n- 2026-01-02 Gosta de café.\n- 2026-01-03 Mora em Recife.\n")
    spawn(env, bot)

    write(env, bot, "MEMORY.md",
          "# Memória\n\n- 2026-02-01 Trocou de time.\n- 2026-01-02 Gosta de café.\n- 2026-01-03 Mora em Recife.\n")
    one = plan(env, bot)
    assert one.kinds == ["memory"]
    assert one.text == (
        texts.MEMORY_DIFF_HEAD + "\n" + texts.MEMORY_ADDED_LABEL + "\n"
        + texts.fence("- 2026-02-01 Trocou de time.")
    )

    # A line taken out comes under "Removidas:".
    write(env, bot, "MEMORY.md", "# Memória\n\n- 2026-01-03 Mora em Recife.\n")
    gone = plan(env, bot)
    assert texts.MEMORY_REMOVED_LABEL + "\n" + texts.fence("- 2026-01-02 Gosta de café.") in gone.text
    assert texts.MEMORY_ADDED_LABEL not in gone.text

    # 300 new lines do not fit as a diff: the whole file goes, labelled, cut at 200 lines.
    many = "# Memória\n\n" + "\n".join(f"- 2026-03-01 Fato {i}" for i in range(300)) + "\n"
    write(env, bot, "MEMORY.md", many)
    whole = plan(env, bot)
    assert whole.text.startswith(texts.MEMORY_WHOLE_HEAD + "\n\n" + texts.MEMORY_LABEL + "\n<<<\n")
    assert whole.text == texts.MEMORY_WHOLE_HEAD + "\n\n" + preamble.quoted_memory(many)
    assert "(102 linhas a mais no MEMORY.md não carregadas)" in whole.text


async def test_a_changed_heading_sends_the_whole_memory(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    write(env, bot, "MEMORY.md", "# Memória\n\n- 2026-01-02 Gosta de café.\n")
    spawn(env, bot)
    write(env, bot, "MEMORY.md", "# Notas de Ada\n\n- 2026-01-02 Gosta de café.\n")
    assert plan(env, bot).text.startswith(texts.MEMORY_WHOLE_HEAD)


async def test_memory_edits_that_change_no_fact_say_nothing(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    write(env, bot, "MEMORY.md", "# Memória\n\n- 2026-01-02 Gosta de café.\n")
    spawn(env, bot)
    write(env, bot, "MEMORY.md", "# Memória\n\n\n- 2026-01-02 Gosta de café.\n\n\n")
    assert plan(env, bot) is None


async def test_memory_diff_is_told_once_and_builds_on_what_the_agent_knows(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    write(env, bot, "MEMORY.md", "# Memória\n\n- 2026-01-02 A.\n")
    spawn(env, bot)
    write(env, bot, "MEMORY.md", "# Memória\n\n- 2026-01-02 A.\n- 2026-01-03 B.\n")
    send_notes(env, bot)
    accepted(env, bot.chat_session_id)
    write(env, bot, "MEMORY.md", "# Memória\n\n- 2026-01-02 A.\n- 2026-01-03 B.\n- 2026-01-04 C.\n")
    # Only C: B was already told.
    assert plan(env, bot).text == (
        texts.MEMORY_DIFF_HEAD + "\n" + texts.MEMORY_ADDED_LABEL + "\n" + texts.fence("- 2026-01-04 C.")
    )


async def test_rules_update_on_rename(bot_env):
    env = bot_env
    bot = await quiet_bot(env, name="Ada")
    spawn(env, bot)
    assert plan(env, bot) is None
    await env.service.rename(bot.id, "Bia")

    renamed = plan(env, bot)
    assert renamed.kinds == ["rules"]
    assert renamed.text == texts.RULES_UPDATE_HEAD + "\n\n" + preamble.rules_block("Bia")
    assert renamed.text.startswith(texts.RULES_UPDATE_HEAD + "\n\nSeu nome é Bia.")
    assert renamed.receipt["rules"] == preamble.rules_key("Bia")

    send_notes(env, bot)
    accepted(env, bot.chat_session_id)
    assert plan(env, bot) is None


async def test_rules_update_goes_first_whatever_else_changed(bot_env):
    env = bot_env
    bot = await quiet_bot(env, first_run=True)
    spawn(env, bot)
    write(env, bot, "SOUL.md", "# Ada\n\nOutra.\n")
    await env.service.rename(bot.id, "Bia")
    found = plan(env, bot)
    assert found.kinds == ["rules", "first_run", "soul"]
    positions = [
        found.text.index(texts.RULES_UPDATE_HEAD), found.text.index(texts.FIRST_RUN_RULES),
        found.text.index(texts.SOUL_UPDATE_HEAD),
    ]
    assert positions == sorted(positions)


async def test_topic_files_are_told_by_name_and_once(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    write(env, bot, "memory/cafe.md", "Torra média.\n")
    # A chat with no record of what it was given starts from the files that exist.
    with closing(env.conn()) as conn, conn:
        conn.execute("DELETE FROM bot_session_context WHERE session_id = ?", (bot.chat_session_id,))
    spawn(env, bot)
    assert plan(env, bot) is None  # what was there at the first spawn is not news

    write(env, bot, "memory/viagens.md", "Lisboa em maio.\n")
    write(env, bot, "memory/cafe.md", "Torra média.\nSem açúcar.\n")
    found = plan(env, bot)
    assert found.kinds == ["topics"]
    assert found.text.startswith(texts.TOPICS_HEAD + "\n")
    assert "Novo: memory/viagens.md, leia se for relevante" in found.text
    assert "Alterado: memory/cafe.md\nAdicionadas:\n<<<\nSem açúcar.\n>>>" in found.text

    send_notes(env, bot)
    accepted(env, bot.chat_session_id)
    assert plan(env, bot) is None
    (env.service.home_of(bot) / "memory" / "viagens.md").unlink()
    assert "Apagado: memory/viagens.md" in plan(env, bot).text


async def test_other_chats_listed_when_the_list_changes_not_when_time_passes(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    spawn(env, bot)
    assert plan(env, bot) is None  # no other chat

    side = await _side_chat(env, bot, "Revisar PR 12")
    first = plan(env, bot, now=time.time())
    assert first.kinds == ["chats"]
    assert first.text.startswith(texts.RECENT_CHATS_HEAD + "\n<<<\n")
    assert f'chat:{side}  "Revisar PR 12"  há 0 min' in first.text
    assert first.text.endswith("\n>>>")

    send_notes_at(env, bot, time.time())
    accepted(env, bot.chat_session_id)
    # Twenty minutes later the line reads differently but the list is the same: nothing is sent.
    assert plan(env, bot, now=time.time() + 1200) is None

    await env.service.sessions.update(side, title="Revisar PR 13")
    again = plan(env, bot, now=time.time() + 1200)
    assert 'Revisar PR 13"  há 20 min' in again.text


async def test_other_chats_never_list_the_chat_that_asks(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    spawn(env, bot)
    side = await _side_chat(env, bot, "Lateral")
    env.service.system_prompt(side)
    found = plan(env, bot, session_id=side, now=time.time())
    # From the side chat the Home Chat is the other one.
    assert f"chat:{side}" not in found.text
    assert f"chat:{bot.chat_session_id}" in found.text and '"Home Chat"' in found.text


async def _side_chat(env, bot, title):
    from claudio_maestro.bots import chats

    return await chats.start_side_chat(env.service, bot, title=title, first_message=None)


def send_notes_at(env, bot, now):
    with closing(env.conn()) as conn:
        planned = turn_context.plan(
            conn, store.get_bot(conn, bot.id), bot.chat_session_id, carried=True,
            home=env.service.home_of(bot), now=now,
        )
        with db.transaction(conn):
            turn_context.hold(conn, bot.id, bot.chat_session_id, planned.receipt if planned else {}, now)


# --- First run ----------------------------------------------------------------------------------------


async def test_first_run_only_home_until_owner_turn(bot_env):
    env = bot_env
    bot = await quiet_bot(env, first_run=True)
    chat = bot.chat_session_id
    spawn(env, bot)

    home = plan(env, bot)
    assert home.kinds == ["first_run"] and home.text == texts.FIRST_RUN_RULES
    side = await _side_chat(env, bot, "Lateral")
    env.service.system_prompt(side)
    assert plan(env, bot, session_id=side) is None

    # The kickoff is not the owner's turn: it does not end the first run.
    env.service._kicking_off.add(chat)
    send_notes(env, bot)
    env.service._kicking_off.discard(chat)
    accepted(env, chat)
    event(env, chat, "turn.result", is_error=False)
    assert bot_now(env, bot.id).first_run is True

    # A turn the owner opens does.
    send_notes(env, bot)
    accepted(env, chat)
    assert bot_now(env, bot.id).first_run is True
    event(env, chat, "turn.result", is_error=False)
    assert bot_now(env, bot.id).first_run is False
    assert plan(env, bot) is None


async def test_first_run_does_not_end_on_a_failed_turn_or_in_a_side_chat(bot_env):
    env = bot_env
    bot = await quiet_bot(env, first_run=True)
    chat = bot.chat_session_id
    spawn(env, bot)
    send_notes(env, bot)
    accepted(env, chat)
    event(env, chat, "turn.result", is_error=True)
    assert bot_now(env, bot.id).first_run is True

    side = await _side_chat(env, bot, "Lateral")
    spawn_side = env.service.system_prompt(side)
    assert spawn_side
    send_notes(env, bot, session_id=side)
    accepted(env, side)
    event(env, side, "turn.result", is_error=False)
    assert bot_now(env, bot.id).first_run is True


async def test_mail_turn_carries_only_rules_and_first_run(bot_env):
    env = bot_env
    bot = await quiet_bot(env, first_run=True)
    spawn(env, bot)
    write(env, bot, "SOUL.md", "# Ada\n\nOutra.\n")
    write(env, bot, "MEMORY.md", "# Memória\n\n- 2026-01-02 Novo.\n")
    await _side_chat(env, bot, "Lateral")
    await env.service.rename(bot.id, "Bia")

    mail = plan(env, bot, carried=False)
    assert mail.kinds == ["rules", "first_run"]
    assert texts.SOUL_UPDATE_HEAD not in mail.text and texts.MEMORY_DIFF_HEAD not in mail.text
    assert texts.RECENT_CHATS_HEAD not in mail.text

    # And a mail turn is not the owner's: it never ends the first run.
    send_notes(env, bot, carried=False)
    accepted(env, bot.chat_session_id)
    event(env, bot.chat_session_id, "turn.result", is_error=False)
    assert bot_now(env, bot.id).first_run is True
    # The rules it carried are given; what it did not carry waits for a turn of the person.
    after = plan(env, bot, now=time.time())
    assert after.kinds == ["first_run", "soul", "memory", "chats"]


# --- Receipts and the record ---------------------------------------------------------------------------


async def test_survives_restart(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    spawn(env, bot)
    write(env, bot, "SOUL.md", "# Ada\n\nNova.\n")
    send_notes(env, bot)
    accepted(env, bot.chat_session_id)

    fresh = BotService(env.db_path, env.data_dir, env.sessions, env.orchestration)
    assert fresh.turn_notes(bot.chat_session_id, True) is None
    write(env, bot, "SOUL.md", "# Ada\n\nMais nova.\n")
    assert fresh.turn_notes(bot.chat_session_id, True).startswith(texts.SOUL_UPDATE_HEAD)


async def test_the_record_keeps_what_other_features_wrote(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    chat = bot.chat_session_id
    with closing(env.conn()) as conn:
        conn.execute(
            "UPDATE bot_session_context SET closed_at = 77, config_pending = '{\"model\": \"haiku\"}'"
            " WHERE session_id = ?", (chat,),
        )
    before = context_row(env, chat)["turns_ended"]
    spawn(env, bot)
    write(env, bot, "SOUL.md", "# Ada\n\nNova.\n")
    send_notes(env, bot)
    accepted(env, chat)
    event(env, chat, "turn.result", is_error=False)
    row = context_row(env, chat)
    assert row["closed_at"] == 77 and json.loads(row["config_pending"]) == {"model": "haiku"}
    assert row["bot_id"] == bot.id and row["turns_ended"] == before + 1


async def test_turns_ended_counts_only_good_turns_of_bot_sessions(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    chat = bot.chat_session_id
    before = context_row(env, chat)["turns_ended"]
    spawn(env, bot)
    event(env, chat, "turn.result", is_error=False)
    event(env, chat, "turn.result", is_error=False)
    event(env, chat, "turn.result", is_error=True)
    assert context_row(env, chat)["turns_ended"] == before + 2

    plain = env.regular_session()
    accepted(env, plain)
    event(env, plain, "turn.result", is_error=False)
    assert context_row(env, plain) is None


async def test_late_parts_are_skipped_without_a_receipt(bot_env):
    env = bot_env
    bot = await quiet_bot(env, first_run=True)
    spawn(env, bot)
    write(env, bot, "SOUL.md", "# Ada\n\nNova.\n")
    await env.service.rename(bot.id, "Bia")

    late = plan(env, bot, deadline=time.monotonic() - 1)
    assert late.kinds == ["rules", "first_run"]
    assert set(late.receipt) == {"rules"}
    with closing(env.conn()) as conn, db.transaction(conn):
        turn_context.hold(conn, bot.id, bot.chat_session_id, late.receipt, NOW)
    accepted(env, bot.chat_session_id)
    # The soul was not read in time: it is still owed.
    assert plan(env, bot).kinds == ["first_run", "soul"]


async def test_a_send_the_agent_refused_gives_the_notes_back(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    spawn(env, bot)
    write(env, bot, "SOUL.md", "# Ada\n\nNova.\n")
    send_notes(env, bot)
    env.service.turn_notes_refused(bot.chat_session_id)
    row = context_row(env, bot.chat_session_id)
    assert row["pending"] is None
    # Nothing was given: the same plan comes again, and the rest of what was given stays.
    assert plan(env, bot).kinds == ["soul"]
    accepted(env, bot.chat_session_id)  # nothing pending: nothing moves
    assert plan(env, bot).kinds == ["soul"]


async def test_turn_started_gives_nothing(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    spawn(env, bot)
    write(env, bot, "SOUL.md", "# Ada\n\nNova.\n")
    send_notes(env, bot)
    event(env, bot.chat_session_id, "turn.started")
    assert context_row(env, bot.chat_session_id)["pending"] is not None
    assert plan(env, bot).kinds == ["soul"]


async def test_a_turn_that_ends_while_the_next_message_is_not_taken_yet_is_not_the_owners(bot_env):
    env = bot_env
    bot = await quiet_bot(env, first_run=True)
    chat = bot.chat_session_id
    spawn(env, bot)
    # Turn A, not the person's (mail), is running.
    send_notes(env, bot, carried=False)
    accepted(env, chat)
    # The person sends B; A ends before the agent has taken B.
    send_notes(env, bot)
    event(env, chat, "turn.result", is_error=False)
    assert bot_now(env, bot.id).first_run is True
    # B is taken and its turn ends: the first run may not end here (B's turn cannot be told apart
    # from A's end), only on the next turn the person opens, which is safe.
    accepted(env, chat)
    assert turn_context.OWNER_TURN not in json.loads(context_row(env, chat)["given"])
    event(env, chat, "turn.result", is_error=False)
    assert bot_now(env, bot.id).first_run is True
    send_notes(env, bot)
    accepted(env, chat)
    assert json.loads(context_row(env, chat)["given"]).get(turn_context.OWNER_TURN) is True
    event(env, chat, "turn.result", is_error=False)
    assert bot_now(env, bot.id).first_run is False
    assert turn_context.OWNER_TURN not in json.loads(context_row(env, chat)["given"])


async def test_a_late_acceptance_does_not_leak_the_owner_mark_to_a_mail_turn(bot_env):
    env = bot_env
    bot = await quiet_bot(env, first_run=True)
    chat = bot.chat_session_id
    spawn(env, bot)
    # The person's message is held; its turn ends before the acceptance is recorded.
    send_notes(env, bot)
    event(env, chat, "turn.result", is_error=False)
    accepted(env, chat)
    assert bot_now(env, bot.id).first_run is True
    # The next turn is mail: it is not the person's and never ends the first run.
    send_notes(env, bot, carried=False)
    accepted(env, chat)
    event(env, chat, "turn.result", is_error=False)
    assert bot_now(env, bot.id).first_run is True


async def test_a_memory_over_200_lines_tells_only_what_changed(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    lines = [f"- 2026-03-01 Fato {i}" for i in range(250)]
    big = "# Memória\n\n" + "\n".join(lines) + "\n"
    write(env, bot, "MEMORY.md", big)
    spawn(env, bot)

    write(env, bot, "MEMORY.md", "# Memória\n\n\n" + "\n".join(lines) + "\n")
    assert plan(env, bot) is None

    write(env, bot, "MEMORY.md", "# Memória\n\n" + "\n".join([*lines, "- 2026-04-01 Novo"]) + "\n")
    found = plan(env, bot)
    assert found.text == (
        texts.MEMORY_DIFF_HEAD + "\n" + texts.MEMORY_ADDED_LABEL + "\n" + texts.fence("- 2026-04-01 Novo")
    )


async def test_the_agent_knows_its_own_memory_writes(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    write(env, bot, "MEMORY.md", "# Memória\n\n- 2026-01-02 A.\n")
    spawn(env, bot)
    mine = "# Memória\n\n- 2026-01-05 B, que eu mesmo anotei.\n- 2026-01-02 A.\n"
    write(env, bot, "MEMORY.md", mine)
    with closing(env.conn()) as conn, db.transaction(conn):
        turn_context.mark_memory_known(conn, bot.id, bot.chat_session_id, mine, NOW)
    assert plan(env, bot) is None


async def test_a_memory_the_agent_wrote_over_200_lines_is_known_whole(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    many = "# Memória\n\n" + "\n".join(f"- 2026-03-01 Fato {i}" for i in range(250)) + "\n"
    write(env, bot, "MEMORY.md", many)
    with closing(env.conn()) as conn, db.transaction(conn):
        turn_context.mark_memory_known(conn, bot.id, bot.chat_session_id, many, NOW)
    assert plan(env, bot) is None
    write(env, bot, "MEMORY.md", many + "- 2026-04-01 Novo\n")
    assert plan(env, bot).text == (
        texts.MEMORY_DIFF_HEAD + "\n" + texts.MEMORY_ADDED_LABEL + "\n" + texts.fence("- 2026-04-01 Novo")
    )


# --- The message --------------------------------------------------------------------------------------


async def test_the_block_goes_to_the_agent_and_not_to_the_screen(bot_env):
    env = bot_env
    bot = await quiet_bot(env)
    chat = bot.chat_session_id
    write(env, bot, "SOUL.md", "# Ada\n\nNova alma.\n")
    # The process opens with the old soul in its preamble? No: it opens now, so give it time to be old.
    await env.sessions.send(chat, "primeira")
    await env.sent(chat, 2)
    write(env, bot, "SOUL.md", "# Ada\n\nSó café.\n")
    await _wait_idle(env, chat)

    await env.sessions.send(chat, "segunda")
    sent = await env.sent(chat, 3)
    assert sent[-1] == (
        f"{botnotes.NOTES_OPEN}\n{texts.SOUL_UPDATE_HEAD}\n\n# Ada\n\nSó café.\n{botnotes.NOTES_CLOSE}\n\nsegunda"
    )
    shown = [item for item in env.sessions.get(chat).builder.items if item.type == "user"]
    assert [item.text for item in shown][-2:] == ["primeira", "segunda"]
    # What was given is held: the next message carries no block.
    await _wait_idle(env, chat)
    await env.sessions.send(chat, "terceira")
    assert (await env.sent(chat, 4))[-1] == "terceira"


async def _wait_idle(env, chat):
    async with asyncio.timeout(5):
        while env.sessions.get(chat).state != "idle" or env.sessions.get(chat).pending_turns:
            await asyncio.sleep(0.02)


async def test_the_kickoff_carries_the_first_run_rules(bot_env):
    env = bot_env
    bot = await env.create(name="Ada")
    sent = (await env.sent(bot.chat_session_id))[0]
    assert sent == botnotes.wrap(texts.FIRST_RUN_RULES, texts.KICKOFF)
    # The kickoff is not the person's turn: nothing but the rules and the first run came with it.
    assert texts.SOUL_UPDATE_HEAD not in sent and texts.RECENT_CHATS_HEAD not in sent
    shown = [item.text for item in env.sessions.get(bot.chat_session_id).builder.items if item.type == "user"]
    assert shown == [texts.KICKOFF]


async def test_the_first_message_of_the_owner_ends_the_first_run(bot_env):
    env = bot_env
    bot = await env.create(name="Ada")
    chat = bot.chat_session_id
    await env.sent(chat)
    await _wait_idle(env, chat)
    assert bot_now(env, bot.id).first_run is True

    await env.sessions.send(chat, "Cuide dos meus PRs.")
    sent = await env.sent(chat, 2)
    assert sent[1] == botnotes.wrap(texts.FIRST_RUN_RULES, "Cuide dos meus PRs.")
    async with asyncio.timeout(5):
        while bot_now(env, bot.id).first_run:
            await asyncio.sleep(0.02)
    await _wait_idle(env, chat)
    await env.sessions.send(chat, "E agora?")
    assert (await env.sent(chat, 3))[2] == "E agora?"


async def test_other_conversations_are_not_touched(bot_env):
    env = bot_env
    plain = env.regular_session()
    await env.sessions.send(plain, "oi")
    assert (await env.sent(plain))[0] == "oi"


async def test_a_message_of_images_only_keeps_its_images_with_the_block(bot_env):
    env = bot_env
    bot = await quiet_bot(env, first_run=True)
    chat = bot.chat_session_id
    image = {"media_type": "image/png", "data": "aGk="}
    await env.sessions.send(chat, "", [image])
    content = (await env.sent(chat, 2))[-1]
    assert content[0] == {"type": "text", "text": botnotes.wrap(texts.FIRST_RUN_RULES, "")}
    assert content[1]["type"] == "image"


async def test_a_process_the_agentd_kept_is_not_a_spawn(bot_env):
    from claudio_maestro.agent.base import AttachInfo

    env = bot_env
    bot = await quiet_bot(env)
    chat = bot.chat_session_id
    spawn(env, bot)
    write(env, bot, "SOUL.md", "# Ada\n\nNova.\n")
    # Reattaching to the process started before reads no preamble: it keeps the one it had, and
    # what the record says it was given must stay what it really was.
    env.sessions.get(chat)._new_client(True, attach=AttachInfo("agentd-1", 0, None))
    assert env.clients(chat)[-1].options.system_prompt_append is None
    assert plan(env, bot).kinds == ["soul"]


@pytest.mark.parametrize("failure", [RuntimeError("falha"), asyncio.CancelledError()])
async def test_a_send_that_fails_in_any_way_leaves_nothing_pending(bot_env, monkeypatch, failure):
    from claudio_maestro.agent.fake import FakeAgentClient

    env = bot_env
    bot = await quiet_bot(env)
    chat = bot.chat_session_id
    write(env, bot, "SOUL.md", "# Ada\n\nPrimeira.\n")
    await env.sessions.send(chat, "a")
    await env.sent(chat, 2)
    await _wait_idle(env, chat)
    write(env, bot, "SOUL.md", "# Ada\n\nSegunda.\n")

    async def broken(self, content, **kwargs):
        raise failure

    monkeypatch.setattr(FakeAgentClient, "send", broken)
    task = asyncio.ensure_future(env.sessions.send(chat, "b"))
    with pytest.raises(type(failure)):
        await task
    assert context_row(env, chat)["pending"] is None
    monkeypatch.undo()
    # The soul was not given: the next message carries it.
    assert plan(env, bot).kinds == ["soul"]


async def test_cancelling_the_send_gives_the_notes_back(bot_env, monkeypatch):
    from claudio_maestro.agent.fake import FakeAgentClient

    env = bot_env
    bot = await quiet_bot(env)
    chat = bot.chat_session_id
    write(env, bot, "SOUL.md", "# Ada\n\nPrimeira.\n")
    await env.sessions.send(chat, "a")
    await env.sent(chat, 2)
    await _wait_idle(env, chat)
    write(env, bot, "SOUL.md", "# Ada\n\nSegunda.\n")

    inside = asyncio.Event()

    async def hanging(self, content, **kwargs):
        inside.set()
        await asyncio.sleep(3600)

    monkeypatch.setattr(FakeAgentClient, "send", hanging)
    task = asyncio.ensure_future(env.sessions.send(chat, "b"))
    async with asyncio.timeout(5):
        await inside.wait()
    assert context_row(env, chat)["pending"] is not None
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert context_row(env, chat)["pending"] is None
    monkeypatch.undo()
    assert plan(env, bot).kinds == ["soul"]
