"""Mail reaching the conversations: cards, batches, pointers, coalescing and the "queue if active"
rule (the mail never joins a turn in progress and leaves one card per turn, in order)."""

import asyncio
import base64
import json
from collections.abc import Callable
from contextlib import closing
from types import SimpleNamespace

import anyio
import pytest
from claude_agent_sdk import RateLimitEvent
from claude_agent_sdk.types import RateLimitInfo

from claudio_maestro import db
from claudio_maestro.agent.base import AgentError
from claudio_maestro.agent.fake import (
    FailStep,
    FakeAgentFactory,
    PauseStep,
    init_message,
    text_turn,
    tool_turn,
)
from claudio_maestro.orchestration import (
    OrchestrationService,
    OrchestrationSettings,
    delivery,
    texts,
)
from claudio_maestro.orchestration.store.dispatches import mark_unread_follow_up_mail
from claudio_maestro.orchestration.store.messages import (
    insert_message,
    mark_chat_send,
    queue_chat_send,
)
from claudio_maestro.runtime_rpc.protocol import SessionCaller
from claudio_maestro.sessions import SessionManager
from orchestration.rpc_env import COORD, OTHER, WORKER, RpcEnv

pytestmark = pytest.mark.anyio

WAIT = 2
MISSING = "99999999-9999-4999-8999-999999999999"
PNG = base64.b64encode(b"not really a png, but valid base64").decode()


class MailEnv(RpcEnv):
    """The RPC environment with real conversations on a scripted fake agent."""

    def __init__(self, tmp_path) -> None:
        super().__init__(tmp_path)
        folder = tmp_path / "app"
        folder.mkdir()
        with closing(self.conn()) as conn:
            conn.execute("UPDATE projects SET path = ?", (str(folder),))
            conn.execute("UPDATE sessions SET cwd = ?", (str(folder),))
        self.turns: list[list] = []
        # What sees the events of the sessions (the observation of the workers, in its tests).
        self.on_event: Callable[[dict], None] = lambda event: None
        self.factory = FakeAgentFactory(script=self._script)
        self.sessions = SessionManager(
            self.db_path,
            lambda event: self.on_event(event),
            agent_factory=self.factory,
            history_exists=lambda session_id, cwd: any(
                c.options.session_id == session_id and c.sent for c in self.factory.clients
            ),
        )
        self.service = OrchestrationService(
            self.db_path, self.sessions, lambda: OrchestrationSettings(), clock=self.clock
        )
        self.service.delivery.coalesce_seconds = 0.15
        self.state = SimpleNamespace(orchestration=self.service, sessions=self.sessions)

    def _script(self, content) -> list:
        return self.turns.pop(0) if self.turns else text_turn("s", "ok")

    def sent(self, session_id: str = COORD) -> list:
        return [
            content
            for client in self.factory.clients
            if client.options.session_id == session_id
            for content in client.sent
        ]

    def hold_next_turn(self) -> PauseStep:
        pause = PauseStep()
        done = text_turn("s", "ok")
        self.turns.append([*done[:2], pause, *done[2:]])
        return pause

    def send_states(self, session_id: str = COORD) -> list[str]:
        rows = self.rows(
            "SELECT s.state FROM orch_chat_sends s JOIN orch_messages m ON m.id = s.message_id"
            " WHERE s.session_id = ? ORDER BY m.sequence",
            session_id,
        )
        return [row["state"] for row in rows]

    async def post(self, to: str, subject: str, **fields) -> dict:
        """Write one message and let the delivery see it, as `send` does after its commit."""
        values = {
            "run_id": "run_a", "from_address": "dispatch:ctx_w", "to_address": to,
            "subject": subject, "body": "corpo", "type": "escalation", **fields,
        }

        def write(unit):
            message = insert_message(unit.conn, clock=unit.clock, **values)
            unit.wake.append(message)
            return message

        return await self.service.run(write)

    def post_quietly(self, to: str, subject: str, **fields) -> dict:
        """Write a message and queue its card without waking anyone (a restart's leftovers)."""
        values = {
            "run_id": "run_a", "from_address": "dispatch:ctx_w", "to_address": to,
            "subject": subject, "body": "corpo", "type": "escalation", **fields,
        }
        with closing(self.conn()) as conn, db.transaction(conn):
            message = insert_message(conn, **values)
            queue_chat_send(conn, to, message["id"], COORD)
        return message

    def scenario(self) -> None:
        """Run `run_a` led by COORD, with the Dispatch `ctx_w` held by WORKER."""
        with closing(self.conn()) as conn, db.transaction(conn):
            from orchestration.helpers import insert_dispatch, insert_run, insert_task

            insert_run(conn, "run_a", coordinator_session_id=COORD)
            insert_task(conn, "task_a", status="dispatched")
            insert_dispatch(
                conn, "ctx_w", assignee_session_id=WORKER, status="dispatched", task_id="task_a"
            )


@pytest.fixture
async def env(tmp_path):
    environment = MailEnv(tmp_path)
    environment.scenario()
    yield environment
    await environment.service.aclose()
    await environment.sessions.shutdown()


async def wait_until(predicate: Callable[[], bool]) -> None:
    with anyio.fail_after(WAIT):
        while not predicate():
            await anyio.sleep(0.001)


async def quiet(env: MailEnv) -> None:
    """Every delivery step in flight is over."""
    await env.service.delivery.settled()
    await asyncio.sleep(0.02)
    await env.service.delivery.settled()


# --- A card as a new turn -----------------------------------------------------------------------


async def test_idle_session_gets_card_as_new_turn(env):
    message = await env.post(
        "run:run_a", "Parsing done", type="worker_done", body="tudo certo",
        payload=json.dumps({"outcome": "succeeded"}),
    )
    await wait_until(lambda: env.sent())

    [card] = env.sent()
    assert card.startswith("──── De: DISPATCH:CTX_W (dispatch:ctx_w) (worker_done) ────")
    assert "Assunto: Parsing done" in card and "tudo certo" in card
    assert 'Payload: {"outcome": "succeeded"}' in card
    # A finished Task's report points at the follow-up, and agent mail carries its paragraph.
    assert "maestro orchestration send --to dispatch:ctx_w" in card
    assert texts.AGENT_MAIL_PARAGRAPH in card
    await wait_until(lambda: env.send_states() == ["delivered"])
    # A card the chat took whole is the message read (Orca: "proven-whole accepted marks M read").
    [row] = env.rows("SELECT read FROM orch_messages WHERE id = ?", message["id"])
    assert row["read"] == 1
    await quiet(env)
    answer = await env.call("check", env.as_session(COORD), run="run_a")
    assert answer["messages"] == []


async def test_a_batch_delivered_whole_marks_every_message_read(env):
    first = env.post_quietly("run:run_a", "um")
    second = env.post_quietly("run:run_a", "dois")

    await env.service.delivery.deliver(COORD)
    await wait_until(lambda: env.send_states() == ["delivered"] * 2)

    rows = env.rows("SELECT read FROM orch_messages WHERE id IN (?, ?)", first["id"], second["id"])
    assert [row["read"] for row in rows] == [1, 1]


async def test_a_card_for_a_worker_leaves_no_follow_up_stamp(env):
    await env.post("dispatch:ctx_w", "Mude", from_address="run:run_a", type="handoff")
    await wait_until(lambda: env.send_states(WORKER) == ["delivered"])

    with closing(env.conn()) as conn, db.transaction(conn):
        mark_unread_follow_up_mail(conn, "ctx_w")
    [row] = env.rows("SELECT follow_up_mail_at FROM orch_dispatches WHERE id = 'ctx_w'")
    assert row["follow_up_mail_at"] is None


async def test_a_send_the_agent_failed_leaves_the_card_in_doubt_and_unread(env):
    await env.sessions.send(COORD, "oi")
    await wait_until(lambda: env.sessions.get(COORD).state == "idle")
    env.factory.clients[-1].failed = True  # the process is gone: `client.send` raises AgentError

    message = await env.post("run:run_a", "talvez nao chegou")
    await wait_until(lambda: env.send_states() == ["offered"])
    await quiet(env)

    assert env.send_states() == ["offered"]
    [row] = env.rows("SELECT read FROM orch_messages WHERE id = ?", message["id"])
    assert row["read"] == 0
    # Doubt is not forgotten as done: the same operation goes out again, as a pointer.
    assert not env.sessions._mail_done


async def test_reply_line_for_other_mail_and_none_for_the_systems_own(env):
    await env.post("run:run_a", "Pergunta", type="question")
    await wait_until(lambda: len(env.sent()) == 1)
    assert 'Responder: maestro orchestration reply --id msg_' in env.sent()[0]
    await wait_until(lambda: env.sessions.get(COORD).state == "idle")

    await env.post("run:run_a", "Aviso", from_address="maestro:watch", type="status", priority="high")
    await wait_until(lambda: len(env.sent()) == 2)
    notice = env.sent()[1]
    assert "Responder:" not in notice and texts.AGENT_MAIL_PARAGRAPH not in notice


async def test_mail_for_a_worker_and_for_a_named_session_reaches_its_conversation(env):
    await env.post("dispatch:ctx_w", "Mude", from_address="run:run_a", type="handoff")
    await env.post(f"maestro_session_id:{OTHER}", "Oi", from_address="run:run_a", type="status")
    await wait_until(lambda: env.sent(WORKER) and env.sent(OTHER))

    assert "Assunto: Mude" in env.sent(WORKER)[0]
    assert "Assunto: Oi" in env.sent(OTHER)[0]
    assert env.sent(COORD) == []


async def test_heartbeats_and_unknown_destinations_open_no_turn(env):
    await env.post("run:run_a", "ping", type="heartbeat")
    await env.post(f"maestro_session_id:{MISSING}", "Oi", from_address="run:run_a", type="status")
    await env.post("run:run_nope", "perdido", run_id="run_a")
    await quiet(env)

    assert env.factory.clients == []
    assert env.rows("SELECT * FROM orch_chat_sends") == []


async def test_a_deleted_session_parks_the_mail_instead_of_opening_a_turn(env):
    env.post_quietly("run:run_a", "ficou")
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("DELETE FROM sessions WHERE session_id = ?", (COORD,))

    await env.service.delivery.deliver(COORD)

    assert env.factory.clients == []
    assert env.rows("SELECT state, session_id FROM orch_chat_sends") == [
        {"state": "queued", "session_id": None}
    ]


async def test_double_delivery_runs_send_the_card_once(env):
    env.post_quietly("run:run_a", "uma vez")

    await asyncio.gather(
        env.service.delivery.deliver(COORD), env.service.delivery.deliver(COORD)
    )
    await quiet(env)

    assert len(env.sent()) == 1
    assert env.send_states() == ["delivered"]


# --- Queue if active -----------------------------------------------------------------------------


async def test_mail_never_enters_running_turn_and_leaves_one_per_turn_in_order(env):
    pause = env.hold_next_turn()
    await env.sessions.send(COORD, "oi")
    with anyio.fail_after(WAIT):
        await pause.reached.wait()

    for number in (1, 2, 3):
        await env.post("run:run_a", f"mensagem {number}")
    await quiet(env)

    # Not one card reached the client while the turn ran.
    assert env.sent() == ["oi"]
    assert env.send_states() == ["queued", "queued", "queued"]

    pause.release.set()
    await wait_until(lambda: len(env.sent()) == 4)
    await wait_until(lambda: env.send_states() == ["delivered"] * 3)
    await quiet(env)

    cards = env.sent()[1:]
    assert len(env.sent()) == 4
    for number, card in enumerate(cards, start=1):
        assert f"Assunto: mensagem {number}" in card
        # One card per turn: no card carries another message, and none is a batch.
        assert card.count("Assunto:") == 1 and "mensagens, da mais antiga" not in card
    assert env.sessions.get(COORD).pending_turns == 0


async def test_mail_waits_for_a_pending_permission_prompt(env):
    env.turns.append(tool_turn("s", tool_name="Bash", ask_permission=True))
    await env.sessions.send(COORD, "rode ls")
    await wait_until(lambda: env.sessions.get(COORD).state == "awaiting_decision")

    await env.post("run:run_a", "espera")
    await quiet(env)
    assert env.sent() == ["rode ls"]

    session = env.sessions.get(COORD)
    [prompt_id] = list(session.prompts)
    session.resolve_prompt(prompt_id, "allow_once")
    await wait_until(lambda: len(env.sent()) == 2)
    assert "Assunto: espera" in env.sent()[1]


async def test_usage_limited_session_holds_mail(env):
    limit = RateLimitEvent(
        rate_limit_info=RateLimitInfo(status="rejected", resets_at=1790000000, rate_limit_type="five_hour"),
        uuid="r", session_id="s",
    )
    env.turns.append([init_message("s"), limit])
    await env.sessions.send(COORD, "oi")
    await wait_until(lambda: env.sessions.get(COORD).state == "error")

    await env.post("run:run_a", "retida")
    await quiet(env)
    assert env.sent() == ["oi"]
    assert env.send_states() == ["queued"]

    # Someone writes to the conversation: the turn ends and the held mail comes out.
    await env.sessions.send(COORD, "continue")
    await wait_until(lambda: len(env.sent()) == 3)
    assert env.sent()[1] == "continue" and "Assunto: retida" in env.sent()[2]
    await wait_until(lambda: env.send_states() == ["delivered"])


# --- Batches, pointers and doubt -----------------------------------------------------------------


async def test_idle_batch_with_header_and_image_alone(env):
    env.post_quietly("run:run_a", "um")
    env.post_quietly("run:run_a", "dois")
    picture = {"note": "olhe", "images": [{"media_type": "image/png", "data": PNG}]}
    env.post_quietly("run:run_a", "foto", payload=json.dumps(picture))
    env.post_quietly("run:run_a", "quatro")

    await env.service.delivery.deliver(COORD)
    await wait_until(lambda: len(env.sent()) == 3)
    await wait_until(lambda: env.send_states() == ["delivered"] * 4)

    batch, alone, final = env.sent()
    # The idle chat takes the ready mail in one card, oldest first, under the header.
    assert batch.startswith(texts.BATCH_HEADER.format(count=2))
    assert batch.index("Assunto: um") < batch.index("Assunto: dois")
    assert "Assunto: foto" not in batch
    # A message with an image goes alone: its blocks carry the picture, not the base64 in the text.
    assert isinstance(alone, list)
    assert [block["type"] for block in alone] == ["text", "image"]
    assert "Assunto: foto" in alone[0]["text"] and PNG not in alone[0]["text"]
    assert alone[1]["source"]["data"] == PNG
    assert isinstance(final, str) and "Assunto: quatro" in final
    assert "mensagens, da mais antiga" not in final


async def test_large_message_becomes_pointer_and_stays_unread(env):
    message = await env.post("run:run_a", "enorme", body="x" * (300 * 1024))
    await wait_until(lambda: env.sent())

    [card] = env.sent()
    assert card == texts.POINTER.format(message_id=message["id"], run_flag=" --run run_a")
    await wait_until(lambda: env.send_states() == ["delivered"])
    [row] = env.rows("SELECT read FROM orch_messages WHERE id = ?", message["id"])
    assert row["read"] == 0


async def test_offered_in_doubt_comes_back_as_pointer_only(env):
    message = env.post_quietly("run:run_a", "talvez tenha chegado")
    with closing(env.conn()) as conn, db.transaction(conn):
        [row] = conn.execute("SELECT operation_id FROM orch_chat_sends").fetchall()
        mark_chat_send(conn, row["operation_id"], "offered")

    # A send a restart left in doubt waits the 60 s a handover has before it is given up on.
    await env.service.delivery.deliver(COORD)
    assert env.factory.clients == []
    env.clock.now += 60.5
    await env.service.delivery.deliver(COORD)
    await wait_until(lambda: env.sent())

    [card] = env.sent()
    assert card == texts.POINTER.format(message_id=message["id"], run_flag=" --run run_a")
    assert "corpo" not in card
    await wait_until(lambda: env.send_states() == ["delivered"])


# --- Coalescing -----------------------------------------------------------------------------------


async def test_fyi_status_coalesced_2s_action_mail_flushes(env):
    assert delivery.COALESCE_MS == 2000
    assert OrchestrationService(env.db_path, env.sessions).delivery.coalesce_seconds == 2.0

    # A burst of FYIs to an idle coordinator waits and lands in one turn.
    for number in (1, 2):
        await env.post("run:run_a", f"fyi {number}", type="status", priority="normal", body="")
    await asyncio.sleep(0.05)
    assert env.sent() == []
    await wait_until(lambda: env.sent())
    [burst] = env.sent()
    assert burst.startswith(texts.BATCH_HEADER.format(count=2))
    await wait_until(lambda: env.sessions.get(COORD).state == "idle")

    # Mail that asks for action ends the wait and takes the waiting FYI along.
    await env.post("run:run_a", "fyi 3", type="status", priority="normal")
    await asyncio.sleep(0.03)
    assert len(env.sent()) == 1
    await env.post("run:run_a", "preciso de você", type="question")
    await wait_until(lambda: len(env.sent()) == 2)
    flushed = env.sent()[1]
    assert flushed.startswith(texts.BATCH_HEADER.format(count=2))
    assert "Assunto: fyi 3" in flushed and "Assunto: preciso de você" in flushed


async def test_status_to_a_worker_and_non_fyi_status_never_wait(env):
    env.service.delivery.coalesce_seconds = 30  # a wait would outlast the test
    await env.post("dispatch:ctx_w", "ajuste", from_address="run:run_a", type="status")
    await env.post("run:run_a", "resposta", type="status", thread_id="msg_x")
    await wait_until(lambda: env.sent(WORKER) and env.sent(COORD))


# --- Finished and discarded coordinators ----------------------------------------------------------


@pytest.mark.parametrize("how", ["person_sends", "unfinish"])
async def test_finished_or_discarded_coordinator_parks_until_reopened(env, how):
    await env.sessions.update(COORD, finished=True)
    await env.post("run:run_a", "estacionada")
    await quiet(env)
    assert env.factory.clients == []
    assert env.send_states() == ["queued"]
    assert env.sessions.get(COORD).record.finished is True

    if how == "person_sends":
        await env.sessions.send(COORD, "voltei")
        await wait_until(lambda: len(env.sent()) == 2)
        assert env.sent()[0] == "voltei" and "Assunto: estacionada" in env.sent()[1]
    else:
        await env.sessions.update(COORD, finished=False)
        await wait_until(lambda: env.sent())
        assert "Assunto: estacionada" in env.sent()[0]
    await wait_until(lambda: env.send_states() == ["delivered"])


async def test_discarded_coordinator_parks_until_the_discard_is_taken_off(env):
    await env.sessions.update(COORD, mark="discarded")
    await env.post("run:run_a", "estacionada")
    await quiet(env)
    assert env.sent() == [] and env.send_states() == ["queued"]

    await env.sessions.update(COORD, mark=None)
    await wait_until(lambda: env.sent())
    assert "Assunto: estacionada" in env.sent()[0]


async def test_a_message_whose_wake_was_lost_still_has_its_card_after_a_restart(env):
    # The backend dies after the commit and before `_accept` ran: the card was queued with the
    # message, so the next start hands it over.
    delivery_ = env.service.delivery
    delivery_.notify = lambda message, card=None: None
    message = await env.post("run:run_a", "escrita antes da queda", type="escalation")
    del delivery_.notify
    assert env.rows("SELECT state FROM orch_chat_sends WHERE message_id = ?", message["id"]) == [
        {"state": "queued"}
    ]
    assert env.sent() == []

    await delivery_.start()
    await wait_until(lambda: env.sent())

    assert "Assunto: escrita antes da queda" in env.sent()[0]
    await wait_until(lambda: env.send_states() == ["delivered"])


async def test_a_message_with_no_reader_or_a_heartbeat_queues_no_card(env):
    await env.post("run:run_nope", "perdido", run_id="run_a")
    await env.post("run:run_a", "ping", type="heartbeat")
    assert env.rows("SELECT * FROM orch_chat_sends") == []


async def test_run_use_by_another_session_hands_it_the_unread_mail(env):
    await env.sessions.update(COORD, finished=True)  # the old coordinator keeps its cards parked
    first = await env.post("run:run_a", "ainda nao lida", type="escalation")
    await quiet(env)
    assert env.send_states() == ["queued"] and env.sent(OTHER) == []

    await env.call("runUse", env.as_session(OTHER), id="run_a")

    await wait_until(lambda: env.sent(OTHER))
    assert "Assunto: ainda nao lida" in env.sent(OTHER)[0]
    await wait_until(lambda: env.send_states(OTHER) == ["delivered"])
    # The old coordinator's card is taken back and the message is the new one's.
    assert env.rows(
        "SELECT state FROM orch_chat_sends WHERE session_id = ? AND message_id = ?", COORD, first["id"]
    ) in ([{"state": "retracted"}], [{"state": "queued"}])
    assert env.sent(COORD) == []
    [row] = env.rows("SELECT read FROM orch_messages WHERE id = ?", first["id"])
    assert row["read"] == 1


async def test_run_use_does_not_queue_mail_that_was_read_or_a_heartbeat(env):
    await env.post("run:run_a", "ping", type="heartbeat")
    done = await env.post("run:run_a", "lida", type="escalation")
    await wait_until(lambda: env.send_states() == ["delivered"])
    await quiet(env)

    await env.call("runUse", env.as_session(OTHER), id="run_a")
    await quiet(env)

    assert env.sent(OTHER) == [] and env.rows(
        "SELECT * FROM orch_chat_sends WHERE session_id = ?", OTHER
    ) == []
    assert done["id"]


# --- check retracts, restart resumes ---------------------------------------------------------------


async def test_check_consumes_and_retracts_pending_card(env):
    pause = env.hold_next_turn()
    await env.sessions.send(COORD, "oi")
    with anyio.fail_after(WAIT):
        await pause.reached.wait()
    await env.post("run:run_a", "lida antes")
    await env.post("run:run_a", "fica")
    await quiet(env)
    assert env.send_states() == ["queued", "queued"]

    # Reading the first through `check` takes both (a batch of up to 50): the cards are obsolete.
    answered = await env.call("check", SessionCaller(COORD))
    assert answered["count"] == 2
    assert env.send_states() == ["retracted", "retracted"]

    pause.release.set()
    await wait_until(lambda: env.sessions.get(COORD).state == "idle")
    await quiet(env)
    assert env.sent() == ["oi"]


async def test_peek_does_not_retract(env):
    env.post_quietly("run:run_a", "ainda vale")
    await env.call("check", SessionCaller(COORD), peek=True)
    assert env.send_states() == ["queued"]


async def test_a_card_whose_message_was_read_by_another_way_is_dropped_not_sent(env):
    message = env.post_quietly("run:run_a", "lida por fora")
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_messages SET read = 1 WHERE id = ?", (message["id"],))

    await env.service.delivery.deliver(COORD)

    assert env.factory.clients == []
    assert env.send_states() == ["retracted"]


async def test_a_card_for_a_run_the_session_no_longer_leads_is_dropped(env):
    env.post_quietly("run:run_a", "do outro run")
    with closing(env.conn()) as conn, db.transaction(conn):
        conn.execute("UPDATE orch_runs SET coordinator_session_id = ? WHERE id = 'run_a'", (OTHER,))

    await env.service.delivery.deliver(COORD)

    assert env.factory.clients == []
    assert env.send_states() == ["retracted"]


async def test_start_delivers_what_the_queue_kept_across_a_restart(env):
    env.post_quietly("run:run_a", "sobreviveu ao reinício")
    assert env.factory.clients == []

    await env.service.delivery.start()
    await wait_until(lambda: env.sent())

    assert "Assunto: sobreviveu ao reinício" in env.sent()[0]
    await wait_until(lambda: env.send_states() == ["delivered"])


# --- Holds that end without the conversation going idle -------------------------------------------


async def test_closing_a_running_session_does_not_strand_the_mail(env):
    pause = env.hold_next_turn()
    await env.sessions.send(COORD, "oi")
    with anyio.fail_after(WAIT):
        await pause.reached.wait()
    await env.post("run:run_a", "presa")
    await quiet(env)
    assert env.send_states() == ["queued"]

    await env.sessions.get(COORD).close()

    await wait_until(lambda: env.send_states() == ["delivered"])
    assert "Assunto: presa" in env.sent()[-1]


async def test_a_crash_error_lets_the_mail_run_as_the_next_turn(env):
    # The process dies with no result; Orca lets mail restart the worker (only the usage limit holds it).
    env.turns.append([init_message("s"), FailStep()])
    await env.sessions.send(COORD, "oi")
    await wait_until(lambda: env.sessions.get(COORD).state == "error")

    await env.post("run:run_a", "para o processo morto")

    await wait_until(lambda: env.send_states() == ["delivered"])
    assert "Assunto: para o processo morto" in env.sent()[-1]


async def test_a_subagent_hold_that_expires_does_not_strand_the_mail(env):
    env.service.delivery.poll_seconds = 0.05
    session = env.sessions.get(COORD)
    session._subagent_hold = asyncio.get_running_loop().call_later(0.2, session._release_subagent_hold)
    await env.post("run:run_a", "depois do aviso")
    await asyncio.sleep(0.05)
    assert env.sent() == [] and env.send_states() == ["queued"]

    await wait_until(lambda: env.send_states() == ["delivered"])
    assert "Assunto: depois do aviso" in env.sent()[0]


async def test_a_terminal_claude_turn_that_ends_does_not_strand_the_mail(env):
    import time

    env.service.delivery.poll_seconds = 0.05
    env.sessions.note_cli_turn(COORD, open=True, activity_at=time.time())
    await env.post("run:run_a", "enquanto o terminal roda")
    await asyncio.sleep(0.1)
    assert env.sent() == [] and env.send_states() == ["queued"]

    env.sessions.forget_cli_turn(COORD)

    await wait_until(lambda: env.send_states() == ["delivered"])


async def test_a_card_the_session_refused_for_a_short_hold_is_tried_again(env):
    env.service.delivery.poll_seconds = 0.05
    real = env.sessions.send_mail
    calls = []

    async def refuse_once(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            session = env.sessions.get(COORD)
            session._followup_owed = 1  # a turn the CLI is about to open
            asyncio.get_running_loop().call_later(0.1, lambda: setattr(session, "_followup_owed", 0))
            return "queued"
        return await real(*args, **kwargs)

    env.sessions.send_mail = refuse_once
    await env.post("run:run_a", "de novo")

    await wait_until(lambda: env.send_states() == ["delivered"])
    assert len(calls) >= 2


async def test_the_usage_limit_still_holds_while_a_plain_error_does_not(env):
    limit = RateLimitEvent(
        rate_limit_info=RateLimitInfo(status="rejected", resets_at=1790000000, rate_limit_type="five_hour"),
        uuid="r", session_id="s",
    )
    env.turns.append([init_message("s"), limit])
    await env.sessions.send(WORKER, "oi")
    await wait_until(lambda: env.sessions.get(WORKER).state == "error")
    env.turns.append([init_message("s"), FailStep()])
    await env.sessions.send(OTHER, "oi")
    await wait_until(lambda: env.sessions.get(OTHER).state == "error")

    await env.post("dispatch:ctx_w", "limitado", from_address="run:run_a", type="handoff")
    await env.post(f"maestro_session_id:{OTHER}", "comum", from_address="run:run_a", type="status")
    await wait_until(lambda: len(env.sent(OTHER)) == 2)
    await quiet(env)

    assert env.sent(WORKER) == ["oi"]
    assert env.rows(
        "SELECT state FROM orch_chat_sends WHERE session_id = ?", WORKER
    ) == [{"state": "queued"}]


# --- A conversation that cannot connect never makes the delivery spin ------------------------------


def copies(env: MailEnv, text: str, session_id: str = COORD) -> int:
    return sum(text in str(item) for item in env.sessions.get(session_id).builder.items)


def error_lines(env: MailEnv, session_id: str = COORD) -> int:
    return sum(
        getattr(item, "level", None) == "error" for item in env.sessions.get(session_id).builder.items
    )


async def test_an_errored_session_whose_connection_keeps_failing_is_given_up_on(env):
    env.turns.append([init_message("s"), FailStep()])
    await env.sessions.send(COORD, "oi")
    await wait_until(lambda: env.sessions.get(COORD).state == "error")
    before = len(env.factory.clients)
    lines = error_lines(env)
    env.factory.connect_error = AgentError("falha ao conectar")
    env.service.delivery.retry_seconds = 0.05

    await env.post("run:run_a", "para o processo morto")
    await asyncio.sleep(0.5)
    await quiet(env)

    attempts = len(env.factory.clients) - before
    assert attempts == delivery.RETRY_LIMIT
    # The card is written to the conversation only once the connection is up, and a failure
    # of the delivery's own connection leaves no line of error in the chat.
    assert copies(env, "para o processo morto") == 0
    assert error_lines(env) == lines
    assert env.send_states() == ["queued"]
    assert env.sessions.get(COORD).state == "error"

    # No clock brings it back: several "cycles" later, still no new attempt and no new line.
    for _ in range(5):
        env.clock.now += 3600
        await env.service.delivery.deliver(COORD)
        await asyncio.sleep(0.05)
    assert len(env.factory.clients) - before == attempts
    assert error_lines(env) == lines

    # The person writes, the turn works, and the mail goes out right after it.
    env.factory.connect_error = None
    await env.sessions.send(COORD, "voltei")
    await wait_until(lambda: env.send_states() == ["delivered"])
    assert env.sent()[-2] == "voltei" and "Assunto: para o processo morto" in env.sent()[-1]
    assert copies(env, "para o processo morto") == 1


async def test_new_mail_gives_a_given_up_session_another_try(env):
    env.factory.connect_error = AgentError("pasta sumiu")
    env.service.delivery.retry_seconds = 0.05
    await env.post("run:run_a", "primeira")
    await asyncio.sleep(0.5)
    first = len(env.factory.clients)
    assert first == delivery.RETRY_LIMIT

    await env.post("run:run_a", "segunda")
    await asyncio.sleep(0.5)

    assert len(env.factory.clients) == 2 * delivery.RETRY_LIMIT
    assert copies(env, "primeira") == 0 and copies(env, "segunda") == 0


async def test_a_closed_session_that_cannot_connect_is_given_up_on(env):
    env.factory.connect_error = AgentError("pasta sumiu")
    env.service.delivery.retry_seconds = 0.05

    await env.post("run:run_a", "para o fechado")
    await asyncio.sleep(0.5)
    await quiet(env)

    assert len(env.factory.clients) == delivery.RETRY_LIMIT
    assert copies(env, "para o fechado") == 0
    assert error_lines(env) == 0
    assert env.send_states() == ["queued"]
