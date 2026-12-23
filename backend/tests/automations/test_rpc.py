"""The methods `automation.*` of the runtime socket: who the caller is (never an argument), what they answer and what
they refuse. Real bot service on a fake agent; the methods are called as the server does."""

import contextlib
from types import SimpleNamespace

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_chats import side_chat
from bots.test_pending_sends import ready_bot

from automations.test_service import DAILY, PERSON, T0, Setup, cards, reminder
from claudio_maestro import db
from claudio_maestro.automations import events, store, texts
from claudio_maestro.automations import rpc as automations_rpc
from claudio_maestro.automations.views import OUTPUT_LIMIT, automation_view, run_view
from claudio_maestro.runtime_rpc import methods
from claudio_maestro.runtime_rpc.protocol import PersonCaller, RpcError, SessionCaller

pytestmark = pytest.mark.anyio

ALL = (
    "automation.list", "automation.show", "automation.create", "automation.update", "automation.delete",
    "automation.runNow", "automation.cancelRun", "automation.runs", "automation.triggerOptions",
)


@pytest.fixture
async def setup(bot_env):
    return Setup(bot_env)


def context(setup, caller, *, automations=True):
    env = setup.env
    state = SimpleNamespace(sessions=env.sessions, orchestration=env.orchestration, bots=env.service)
    if automations:
        state.automations = setup.service
    return methods.MethodContext(caller, state, "rt", env.db_path)


async def call(setup, caller, method, **params):
    return await methods.METHODS[method](context(setup, caller), params)


async def refused(setup, caller, method, **params) -> RpcError:
    with pytest.raises(RpcError) as error:
        await call(setup, caller, method, **params)
    return error.value


def bot_fields(bot, **extra) -> dict:
    return {"name": "Lembrete", "prompt": "diga oi", "rrule": DAILY, "dtstart": T0, "bot": {"botId": bot.id}, **extra}


def test_every_method_is_registered():
    for name in ALL:
        assert name in methods.METHODS


# --- what they answer ---------------------------------------------------------------------------------------


async def test_person_can_do_all(setup):
    ana = await ready_bot(setup.env, "Ana")
    setup.project("alfa")
    person = PersonCaller()
    made = await call(setup, person, "automation.create", **bot_fields(ana))
    automation = made["automation"]
    assert automation["bot"] == {"botId": ana.id, "runsIn": "new", "resultsTo": "chat", "letBotReact": True}
    assert (automation["name"], automation["enabled"], automation["rrule"]) == ("Lembrete", True, DAILY)
    assert automation["schedule"] and automation["nextRunAt"] is not None and "next_run_at" not in automation
    project = (await call(setup, person, "automation.create", **setup.of_project()))["automation"]
    assert project["bot"] is None and project["projectId"] is not None
    assert (await call(setup, person, "automation.show", id=automation["id"]))["automation"] == automation
    listing = await call(setup, person, "automation.list")
    assert [a["id"] for a in listing["automations"]] == [automation["id"], project["id"]] and listing["firedWaits"] == []
    renamed = await call(setup, person, "automation.update", id=project["id"], updates={"name": "Nova", "enabled": False})
    assert (renamed["automation"]["name"], renamed["automation"]["enabled"]) == ("Nova", False)
    ran = await call(setup, person, "automation.runNow", id=automation["id"])
    assert ran["run"]["trigger"] == "manual" and ran["run"]["automationId"] == automation["id"]
    assert setup.launched == [ran["run"]["id"]]
    page = await call(setup, person, "automation.runs", automationId=automation["id"])
    assert [r["id"] for r in page["runs"]] == [ran["run"]["id"]] and page["nextCursor"] is None
    one = await call(setup, person, "automation.runs", automationId=automation["id"], runId=ran["run"]["id"])
    assert one == {"run": ran["run"]}
    gone = await call(setup, person, "automation.delete", id=automation["id"])
    assert gone == {"removed": True, "id": automation["id"]}
    assert (await refused(setup, person, "automation.show", id=automation["id"])).code == "automation_not_found"


async def test_an_ordinary_chat_acts_as_a_person(setup):
    ana = await ready_bot(setup.env, "Ana")
    chat = SessionCaller(setup.env.regular_session())
    made = await call(setup, chat, "automation.create", **bot_fields(ana))
    assert made["automation"]["bot"]["botId"] == ana.id
    assert (await call(setup, chat, "automation.list"))["automations"]


async def test_bot_cannot_target_other_bot(setup):
    ana = await ready_bot(setup.env, "Ana")
    bia = await ready_bot(setup.env, "Bia")
    setup.project("alfa")
    as_ana = SessionCaller(ana.chat_session_id)
    other = await refused(setup, as_ana, "automation.create", **bot_fields(bia))
    assert (other.code, other.message) == ("forbidden", texts.BOT_OWN_AUTOMATIONS_ONLY)
    project = await refused(setup, as_ana, "automation.create", **setup.of_project())
    assert project.message == texts.BOT_OWN_AUTOMATIONS_ONLY
    mine = (await call(setup, as_ana, "automation.create", **bot_fields(ana)))["automation"]
    theirs = (await call(setup, PersonCaller(), "automation.create", **bot_fields(bia)))["automation"]
    for method, params in (
        ("automation.update", {"id": theirs["id"], "updates": {"name": "x"}}),
        ("automation.delete", {"id": theirs["id"]}),
        ("automation.runNow", {"id": theirs["id"]}),
        ("automation.cancelRun", {"automationId": theirs["id"], "runId": "r"}),
    ):
        assert (await refused(setup, as_ana, method, **params)).message == texts.BOT_OWN_AUTOMATIONS_ONLY
    # The bot of the call is the chat's, never a parameter: a `callerBotId` is not read.
    sneaky = await refused(setup, as_ana, "automation.create", **bot_fields(bia, callerBotId=bia.id, botId=bia.id))
    assert sneaky.code == "forbidden"
    # Reading is open to every bot.
    read = await call(setup, as_ana, "automation.list")
    assert {a["id"] for a in read["automations"]} == {mine["id"], theirs["id"]}
    assert (await call(setup, as_ana, "automation.show", id=theirs["id"]))["automation"]["id"] == theirs["id"]


async def test_saved_card_in_caller_chat(setup):
    ana = await ready_bot(setup.env, "Ana")
    chat = side_chat(setup.env, ana, title="Revisões")
    setup.env.sessions.get(chat)
    made = await call(setup, SessionCaller(chat), "automation.create", **bot_fields(ana, enabled=False))
    [card] = cards(setup.env, chat, "automation-saved")
    assert card.automation_card["automation"]["id"] == made["automation"]["id"]
    assert card.automation_card["kind"] == "created"
    await call(setup, SessionCaller(chat), "automation.update", id=made["automation"]["id"], updates={"enabled": True})
    assert [c.automation_card["kind"] for c in cards(setup.env, chat, "automation-saved")] == ["created", "updated"]
    assert cards(setup.env, ana.chat_session_id, "automation-saved") == []
    await call(setup, PersonCaller(), "automation.create", **bot_fields(ana, name="Sem chat"))
    assert len(cards(setup.env, chat, "automation-saved")) == 2


async def test_wait_from_side_chat_runs_there(setup):
    ana = await ready_bot(setup.env, "Ana")
    chat = side_chat(setup.env, ana, title="Revisões")
    made = await call(setup, SessionCaller(chat), "automation.create", **reminder(setup, ana))
    assert made["automation"]["bot"] == {
        "botId": ana.id, "runsIn": "chat", "resultsTo": "chat", "chat": {"sessionId": chat, "homeIfGone": True},
    }
    assert made["automation"]["once"] == {"by": T0 + 3_600_000} and made["automation"]["schedule"] is None
    home = await call(setup, SessionCaller(ana.chat_session_id), "automation.create", **reminder(setup, ana, name="Casa"))
    assert "chat" not in home["automation"]["bot"]


async def test_runs_paging(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(), caller=PERSON)
    made = []
    with contextlib.closing(setup.env.conn()) as conn:
        for number in range(5):
            with db.transaction(conn):
                made.append(store.create_run(
                    conn, row, trigger="scheduled", scheduled_for=T0 + number, now=T0 + number
                )[0]["id"])
    person = PersonCaller()
    first = await call(setup, person, "automation.runs", automationId=row["id"], limit=2)
    assert [r["id"] for r in first["runs"]] == made[::-1][:2] and first["nextCursor"]
    second = await call(setup, person, "automation.runs", automationId=row["id"], limit=2, cursor=first["nextCursor"])
    third = await call(setup, person, "automation.runs", automationId=row["id"], limit=2, cursor=second["nextCursor"])
    assert [r["id"] for p in (first, second, third) for r in p["runs"]] == made[::-1]
    assert third["nextCursor"] is None
    assert len((await call(setup, person, "automation.runs"))["runs"]) == 5
    assert (await refused(setup, person, "automation.runs", limit=0)).message == texts.POSITIVE_INT.format(flag="limit")
    assert (await refused(setup, person, "automation.runs", runId=made[0])).message == texts.RUN_ID_NEEDS_AUTOMATION
    missing = await refused(setup, person, "automation.runs", automationId=row["id"], runId="nao-existe")
    assert (missing.code, missing.message) == ("run_not_found", texts.RUN_NOT_FOUND)


async def test_cancel_run_answers_the_run(setup):
    setup.project("alfa")
    person = PersonCaller()
    row = (await call(setup, person, "automation.create", **setup.of_project()))["automation"]
    run = (await call(setup, person, "automation.runNow", id=row["id"]))["run"]
    with contextlib.closing(setup.env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, run["id"], {"status": "dispatched"}, now=T0)
    cancelled = await call(setup, person, "automation.cancelRun", automationId=row["id"], runId=run["id"])
    assert cancelled["run"]["status"] == "dispatch_failed" and cancelled["run"]["error"] == texts.RUN_CANCELLED


# --- the arguments ------------------------------------------------------------------------------------------


async def test_the_arguments_are_checked(setup):
    person = PersonCaller()
    for method in ("automation.show", "automation.delete", "automation.runNow", "automation.update"):
        error = await refused(setup, person, method)
        assert (error.code, error.message) == ("invalid_argument", texts.RPC_ID_MISSING)
    bad = await refused(setup, person, "automation.update", id="x", updates=["name"])
    assert bad.code == "invalid_argument"
    cancel = await refused(setup, person, "automation.cancelRun", runId="r")
    assert cancel.message == texts.RPC_ID_MISSING
    cancel = await refused(setup, person, "automation.cancelRun", automationId="a")
    assert cancel.message == texts.RUN_NOT_FOUND
    assert (await refused(setup, person, "automation.create")).message == texts.RPC_NAME_MISSING
    typed = await refused(setup, person, "automation.show", id=5)
    assert typed.code == "invalid_argument"


async def test_without_the_service_the_methods_say_so(setup):
    for method in ALL:
        with pytest.raises(RpcError) as error:
            await methods.METHODS[method](context(setup, PersonCaller(), automations=False), {})
        assert (error.value.code, error.value.message) == ("automations_unavailable", texts.AUTOMATIONS_UNAVAILABLE)


async def test_a_refusal_of_the_service_leaves_with_its_code(setup):
    ana = await ready_bot(setup.env, "ranger")
    error = await refused(
        setup, PersonCaller(), "automation.create", **reminder(setup, ana, on=["github.ci_failed subject=o/r#1"])
    )
    assert error.code == "bot_no_source"
    assert error.message.startswith(texts.NO_GITHUB_REFUSAL.format(bot="ranger", events="github.ci_failed"))
    assert "`gh auth login`" in error.message


# --- trigger options ----------------------------------------------------------------------------------------


async def test_trigger_options(setup):
    ana = await ready_bot(setup.env, "Ana")
    person = PersonCaller()
    anyone = await call(setup, person, "automation.triggerOptions")
    assert anyone == events.trigger_options(None, None, status="missing")
    for_bot = await call(setup, person, "automation.triggerOptions", bot="ana")
    assert for_bot == events.trigger_options("Ana", None, status="missing")
    assert (await call(setup, person, "automation.triggerOptions", bot=ana.id)) == for_bot
    unknown = await refused(setup, person, "automation.triggerOptions", bot="zé")
    assert unknown.code == "bot_not_found"
    source = await refused(setup, person, "automation.triggerOptions", source="slack")
    assert source.message == texts.SOURCE_VALUES


# --- the views ----------------------------------------------------------------------------------------------


async def test_the_views_are_camel_case_and_cut_the_output(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(), caller=PERSON)
    view = automation_view(row)
    assert set(view) >= {"id", "projectId", "nextRunAt", "missedRunGraceMinutes", "timezoneExplicit", "createdAt"}
    assert not any("_" in key for key in view)
    with contextlib.closing(setup.env.conn()) as conn, db.transaction(conn):
        run, _ = store.create_run(conn, row, trigger="manual", scheduled_for=T0, now=T0)
        long = store.update_run(conn, run["id"], {"output_snapshot": "x" * (OUTPUT_LIMIT + 5)}, now=T0)
    shown = run_view(long)
    assert len(shown["outputSnapshot"]) == OUTPUT_LIMIT and shown["outputTruncated"] is True
    assert not any("_" in key for key in shown)
    short = run_view({**long, "output_snapshot": "curto"})
    assert (short["outputSnapshot"], short["outputTruncated"]) == ("curto", False)
    assert run_view({**long, "output_snapshot": None})["outputSnapshot"] is None
    assert automation_view(row)["schedule"]


# --- the look-around and tidy-up marks come from the conversation ------------------------------------------


async def test_the_marks_of_a_routine_come_from_its_conversation(setup):
    from bots.test_background import make_background

    ana = await ready_bot(setup.env, "Ana")
    look = make_background(setup.env, ana, "look").session_id
    tidy = make_background(setup.env, ana, "tidy").session_id
    chat = ana.chat_session_id

    async def caller_of(session_id):
        return await automations_rpc._caller(context(setup, SessionCaller(session_id)))

    found = await caller_of(look)
    assert (found.look, found.tidy, found.bot_id, found.session_id) == (True, False, ana.id, look)
    found = await caller_of(tidy)
    assert (found.look, found.tidy, found.bot_id) == (False, True, ana.id)
    found = await caller_of(chat)
    assert (found.look, found.tidy, found.bot_id) == (False, False, ana.id)
    found = await automations_rpc._caller(context(setup, PersonCaller()))
    assert (found.look, found.tidy, found.bot_id) == (False, False, None)


async def test_the_service_refuses_a_look_that_writes_and_a_tidy_that_reads(setup):
    from bots.test_background import make_background

    ana = await ready_bot(setup.env, "Ana")
    look = SessionCaller(make_background(setup.env, ana, "look").session_id)
    tidy = SessionCaller(make_background(setup.env, ana, "tidy").session_id)
    assert (await call(setup, look, "automation.list"))["automations"] == []
    error = await refused(setup, look, "automation.create", **bot_fields(ana))
    assert texts.LOOK_AROUND_REFUSAL in error.message
    error = await refused(setup, tidy, "automation.list")
    assert texts.TIDY_UP_REFUSAL in error.message
