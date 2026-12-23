"""The service of the automations (`AutomationService`): what it validates and saves on create and edit, the Run now,
who may do what, the card of the chat that saved, and the delete of a bot taking its automations along.
Real bot service on a fake agent; the launch and the cancel are recorded."""

from contextlib import closing

import pytest
from bots.conftest import bot_env  # noqa: F401
from bots.test_chats import side_chat
from bots.test_pending_sends import ready_bot
from bots.test_rpc import project
from git_helpers import git, make_repo

from claudio_maestro import db
from claudio_maestro.automations import schedule, store, texts, waits
from claudio_maestro.automations.bot_runs import BotWaitEnds
from claudio_maestro.automations.events import BotNoSource
from claudio_maestro.automations.service import AutomationService, Caller
from claudio_maestro.bots import store as bot_store
from claudio_maestro.bots import texts as bot_texts
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.items_texts import BOT_REPO_UNKNOWN

pytestmark = pytest.mark.anyio

T0 = 1_800_000_000_000
DAY = 24 * 60 * 60 * 1000
DAILY = "FREQ=DAILY;BYHOUR=9;BYMINUTE=0"
PERSON = Caller()


class Canceller:
    """What stands for the dispatcher's `cancel`."""

    def __init__(self, env) -> None:
        self.env = env
        self.calls: list[tuple[str, str]] = []

    async def cancel(self, automation_id: str, run_id: str) -> dict:
        self.calls.append((automation_id, run_id))
        with closing(self.env.conn()) as conn, db.transaction(conn):
            return store.update_run(
                conn, run_id, {"status": "dispatch_failed", "error": texts.RUN_CANCELLED}, now=T0
            )


class Ends(BotWaitEnds):
    """The real ends of a wait, with the cancellations written down."""

    def __init__(self, service) -> None:
        super().__init__(service, clock=lambda: T0)
        self.cancelled_ids: list[str] = []

    def cancelled(self, automation: dict) -> bool:
        self.cancelled_ids.append(automation["id"])
        return super().cancelled(automation)


class Setup:
    def __init__(self, env) -> None:
        self.env = env
        self.now = T0
        self.launched: list[str] = []
        self.changes = 0
        self.running = True
        self.canceller = Canceller(env)
        self.ends = Ends(env.service)
        self.service = AutomationService(
            env.db_path, clock=lambda: self.now, bots=env.service, sessions=env.sessions,
            launch=self.launched.append, canceller=self.canceller, wait_ends=self.ends,
            on_changed=self._changed, running=lambda: self.running,
        )

    def _changed(self) -> None:
        self.changes += 1

    def row(self, automation_id: str) -> dict | None:
        with closing(self.env.conn()) as conn:
            return store.get_automation(conn, automation_id)

    def runs(self, automation_id: str) -> list[dict]:
        with closing(self.env.conn()) as conn:
            return store.runs_page(conn, automation_id=automation_id)[0]

    def count(self) -> int:
        with closing(self.env.conn()) as conn:
            return conn.execute("SELECT COUNT(*) FROM automations").fetchone()[0]

    def project(self, name: str = "alfa") -> int:
        return project(self.env, name)

    def of_bot(self, bot, /, **extra) -> dict:
        return {
            "name": "Lembrete", "prompt": "diga oi", "rrule": DAILY, "dtstart": T0, "bot": {"botId": bot.id},
            **extra,
        }

    def of_project(self, **extra) -> dict:
        return {"name": "Revisão", "prompt": "revise", "rrule": DAILY, "dtstart": T0, "repo": "name:alfa", **extra}


@pytest.fixture
async def setup(bot_env):
    return Setup(bot_env)


def caller_of(bot, session: str | None = None) -> Caller:
    return Caller(session_id=session or bot.chat_session_id, bot_id=bot.id)


async def refused(call, *args, **kwargs) -> BotError:
    with pytest.raises(BotError) as error:
        await call(*args, **kwargs)
    return error.value


def cards(env, chat: str, presentation: str) -> list:
    return [
        item for item in env.sessions.get(chat).builder.items
        if getattr(item, "presentation", None) == presentation
    ]


# --- create ---------------------------------------------------------------------------------------------------


async def test_create_defaults(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(), caller=PERSON)
    assert row["enabled"] is True and row["missed_run_grace_minutes"] == 720
    assert row["timezone"] == schedule.local_zone() and row["timezone_explicit"] is False
    assert row["next_run_at"] == schedule.next_after(DAILY, T0, schedule.local_zone(), T0)
    assert (row["bot_id"], row["bot_target"], row["workspace_path"], row["reuse_session"]) == (None, None, None, False)
    assert (row["created_at"], row["updated_at"], row["dtstart"], row["rrule"]) == (T0, T0, T0, DAILY)
    assert row["once"] is None and row["on_rules"] is None and row["precheck"] is None
    assert setup.row(row["id"]) == row and setup.changes == 1


async def test_an_empty_name_is_untitled_and_a_missing_one_is_refused(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(name="   "), caller=PERSON)
    assert row["name"] == texts.UNTITLED
    fields = setup.of_project()
    del fields["name"]
    assert (await refused(setup.service.create, fields, caller=PERSON)).message == texts.RPC_NAME_MISSING
    assert (await refused(setup.service.create, setup.of_project(prompt=""), caller=PERSON)).message == (
        texts.RPC_PROMPT_MISSING
    )


async def test_creation_key_idempotent(setup):
    setup.project("alfa")
    first = await setup.service.create(setup.of_project(creationKey="k1"), caller=PERSON)
    again = await setup.service.create(setup.of_project(creationKey="k1", name="Outro"), caller=PERSON)
    assert again["id"] == first["id"] and again["name"] == "Revisão"
    assert setup.count() == 1


async def test_the_schedule_is_required_and_checked(setup):
    setup.project("alfa")
    fields = setup.of_project()
    del fields["rrule"], fields["dtstart"]
    assert (await refused(setup.service.create, fields, caller=PERSON)).message == texts.RPC_TRIGGER_MISSING
    fields = setup.of_project()
    del fields["dtstart"]
    assert (await refused(setup.service.create, fields, caller=PERSON)).message == texts.RPC_START_MISSING
    bad = await refused(setup.service.create, setup.of_project(rrule="FREQ=YEARLY"), caller=PERSON)
    assert bad.code == "invalid_argument" and bad.message.startswith(texts.SCHEDULE_REFUSAL_RPC)
    only_event = setup.of_project(rrule="FREQ=DAILY;BYHOUR=0;BYMINUTE=0", dtstart=schedule.EVENT_ONLY[1])
    assert (await refused(setup.service.create, only_event, caller=PERSON)).message == texts.NEEDS_SCHEDULE_OR_EVENT
    assert setup.count() == 0


async def test_an_rrule_is_stored_in_its_canonical_form(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(rrule="freq=daily;byminute=30"), caller=PERSON)
    assert row["rrule"] == "FREQ=DAILY;BYHOUR=9;BYMINUTE=30"


async def test_a_named_zone_is_kept_and_an_unknown_one_refused(setup):
    setup.project("alfa")
    row = await setup.service.create(
        setup.of_project(timezone="America/Sao_Paulo", timezoneExplicit=True), caller=PERSON
    )
    assert (row["timezone"], row["timezone_explicit"]) == ("America/Sao_Paulo", True)
    assert row["next_run_at"] == schedule.next_after(DAILY, T0, "America/Sao_Paulo", T0)
    unknown = await refused(
        setup.service.create, setup.of_project(timezone="Marte/Olympus", timezoneExplicit=True), caller=PERSON
    )
    assert unknown.message == texts.TIMEZONE_UNKNOWN.format(tz="Marte/Olympus")


async def test_a_zone_that_comes_is_the_one_used_and_counts_as_named(setup):
    setup.project("alfa")
    named = await setup.service.create(setup.of_project(timezone="America/Sao_Paulo"), caller=PERSON)
    assert (named["timezone"], named["timezone_explicit"]) == ("America/Sao_Paulo", True)
    assert named["next_run_at"] == schedule.next_after(DAILY, T0, "America/Sao_Paulo", T0)
    # The client may say it filled the zone in itself.
    implicit = await setup.service.create(
        setup.of_project(name="Implícito", timezone="Asia/Tokyo", timezoneExplicit=False), caller=PERSON
    )
    assert (implicit["timezone"], implicit["timezone_explicit"]) == ("Asia/Tokyo", False)
    none = await setup.service.create(setup.of_project(name="Sem"), caller=PERSON)
    assert (none["timezone"], none["timezone_explicit"]) == (schedule.local_zone(), False)
    unknown = await refused(setup.service.create, setup.of_project(timezone="Marte/Olympus"), caller=PERSON)
    assert unknown.message == texts.TIMEZONE_UNKNOWN.format(tz="Marte/Olympus")
    asked = await refused(setup.service.create, setup.of_project(timezoneExplicit=True), caller=PERSON)
    assert asked.message == texts.TIMEZONE_UNKNOWN.format(tz=None)


@pytest.mark.parametrize("grace", [-1, -5, 1.5, "10", True])
async def test_the_grace_is_a_whole_number_of_zero_or_more(setup, grace):
    setup.project("alfa")
    error = await refused(setup.service.create, setup.of_project(missedRunGraceMinutes=grace), caller=PERSON)
    assert error.message == texts.NON_NEGATIVE_INT.format(flag="missed-run-grace-minutes")
    row = await setup.service.create(setup.of_project(missedRunGraceMinutes=45), caller=PERSON)
    assert row["missed_run_grace_minutes"] == 45


async def test_a_grace_of_zero_is_no_tolerance_on_create_and_on_edit(setup):
    """The screen offers "Sem tolerância": only the CLI flag asks for a positive number."""
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(missedRunGraceMinutes=0), caller=PERSON)
    assert row["missed_run_grace_minutes"] == 0
    assert setup.row(row["id"])["missed_run_grace_minutes"] == 0
    raised = await setup.service.update(row["id"], {"missedRunGraceMinutes": 30}, caller=PERSON)
    assert raised["missed_run_grace_minutes"] == 30
    zeroed = await setup.service.update(row["id"], {"missedRunGraceMinutes": 0}, caller=PERSON)
    assert zeroed["missed_run_grace_minutes"] == 0
    bad = await refused(setup.service.update, row["id"], {"missedRunGraceMinutes": -1}, caller=PERSON)
    assert bad.message == texts.NON_NEGATIVE_INT.format(flag="missed-run-grace-minutes")
    assert setup.row(row["id"])["missed_run_grace_minutes"] == 0


async def test_the_precheck_is_normalized(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(precheck={"command": "  test -f x  "}), caller=PERSON)
    assert row["precheck"] == {"command": "test -f x", "timeoutSeconds": 60}
    big = await refused(
        setup.service.create, setup.of_project(precheck={"command": "x", "timeoutSeconds": 601}), caller=PERSON
    )
    assert big.message == texts.RPC_PRECHECK_TIMEOUT_LARGE
    blank = await setup.service.create(setup.of_project(precheck={"command": " "}), caller=PERSON)
    assert blank["precheck"] is None


async def test_disabled_creation_is_kept(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(enabled=False), caller=PERSON)
    assert row["enabled"] is False and row["next_run_at"] is not None


# --- the target of a project ----------------------------------------------------------------------------------


async def test_a_project_is_named_by_id_name_or_path(setup):
    pid = setup.project("alfa")
    folder = str(setup.env.data_dir / "p-alfa")
    for selector in (f"id:{pid}", "name:alfa", f"path:{folder}", "alfa", str(pid), folder):
        row = await setup.service.create(setup.of_project(repo=selector, name=selector), caller=PERSON)
        assert (row["project_id"], row["workspace_path"]) == (pid, None)


async def test_the_project_target_is_checked(setup):
    setup.project("alfa")
    both = setup.of_project(workspace=str(setup.env.data_dir / "p-alfa"))
    assert (await refused(setup.service.create, both, caller=PERSON)).message == texts.REPO_AND_WORKSPACE
    neither = setup.of_project()
    del neither["repo"]
    assert (await refused(setup.service.create, neither, caller=PERSON)).message == texts.NEEDS_REPO_OR_WORKSPACE
    unknown = await refused(setup.service.create, setup.of_project(repo="name:nada"), caller=PERSON)
    assert unknown.message == BOT_REPO_UNKNOWN.format(repo="name:nada")
    bot = await ready_bot(setup.env)
    in_bot = await refused(setup.service.create, setup.of_project(repo=f"path:{setup.env.service.home_of(bot)}"), caller=PERSON)
    assert in_bot.code == "invalid_argument"
    elsewhere = await refused(setup.service.create, setup.of_project(repo="path:/tmp"), caller=PERSON)
    assert elsewhere.code == "invalid_argument"
    assert setup.count() == 0


async def test_a_project_workspace_is_the_project_or_a_linked_worktree(setup, tmp_path):
    repo = make_repo(setup.env.data_dir / "p-git")
    with closing(setup.env.conn()) as conn, conn:
        pid = conn.execute(
            "INSERT INTO projects (name, path, color, position, created_at) VALUES ('git', ?, '#fff', 0, 0)",
            (str(repo),),
        ).lastrowid
    wt = tmp_path / "wt-feature"
    git(repo, "worktree", "add", "-q", str(wt), "-b", "feature")
    root = await setup.service.create(
        {**setup.of_project(), "repo": None, "workspace": str(repo)}, caller=PERSON
    )
    assert (root["project_id"], root["workspace_path"]) == (pid, None)
    row = await setup.service.create(
        {**setup.of_project(name="wt"), "repo": None, "workspace": str(wt)}, caller=PERSON
    )
    assert (row["project_id"], row["workspace_path"]) == (pid, str(wt.resolve()))
    stranger = tmp_path / "stranger"
    stranger.mkdir()
    refused_path = await refused(
        setup.service.create, {**setup.of_project(name="x"), "repo": None, "workspace": str(stranger)}, caller=PERSON
    )
    assert refused_path.code == "invalid_argument"


async def test_a_project_takes_its_own_agent_and_reuse(setup):
    setup.project("alfa")
    row = await setup.service.create(
        setup.of_project(model="haiku", effort="low", reuseSession=True), caller=PERSON
    )
    assert (row["model"], row["effort"], row["reuse_session"]) == ("haiku", "low", True)


# --- the target of a bot --------------------------------------------------------------------------------------


async def test_a_bot_automation_defaults_to_a_new_chat_with_the_result_in_the_chat(setup):
    bot = await ready_bot(setup.env)
    row = await setup.service.create(setup.of_bot(bot), caller=PERSON)
    assert row["bot_id"] == bot.id and row["project_id"] is None
    assert row["bot_target"] == {"runsIn": "new", "resultsTo": "chat", "letBotReact": True}


async def test_the_bot_reacts_by_default_only_where_a_result_reaches_the_home_chat(setup):
    bot = await ready_bot(setup.env)

    async def made(name: str, **target) -> dict:
        row = await setup.service.create(
            setup.of_bot(bot, name=name, bot={"botId": bot.id, **target}), caller=PERSON
        )
        return row["bot_target"]

    assert (await made("ligada", letBotReact=True))["letBotReact"] is True
    assert (await made("nula", letBotReact=None))["letBotReact"] is True
    assert await made("desligada", letBotReact=False) == {"runsIn": "new", "resultsTo": "chat"}
    assert await made("sem resultado", resultsTo="none") == {"runsIn": "new", "resultsTo": "none"}
    assert await made("no chat", runsIn="chat") == {"runsIn": "chat", "resultsTo": "chat"}
    assert await made("no chat ligada", runsIn="chat", letBotReact=True) == {"runsIn": "chat", "resultsTo": "chat"}


async def test_an_edit_keeps_the_choice_and_turns_it_on_when_the_result_starts_to_reach_the_home_chat(setup):
    bot = await ready_bot(setup.env)
    off = await setup.service.create(
        setup.of_bot(bot, bot={"botId": bot.id, "letBotReact": False}), caller=PERSON
    )

    async def edit(**changes) -> dict:
        return (await setup.service.update(off["id"], changes, caller=PERSON))["bot_target"]

    # Another field, or a part of the target that does not move where the result goes: still off.
    assert "letBotReact" not in await edit(name="Outro")
    assert "letBotReact" not in await edit(bot={"agentSetup": {"model": "haiku"}})
    assert "letBotReact" not in await edit(bot={"runsIn": "new", "resultsTo": "chat"})
    # Where the bot does not react there is nothing to keep.
    assert await edit(bot={"runsIn": "chat", "agentSetup": None, "letBotReact": True}) == {
        "runsIn": "chat", "resultsTo": "chat",
    }
    assert (await edit(bot={"runsIn": "new"}))["letBotReact"] is True
    assert "letBotReact" not in await edit(bot={"resultsTo": "none"})
    assert (await edit(bot={"resultsTo": "chat"}))["letBotReact"] is True
    await edit(bot={"runsIn": "chat"})
    assert "letBotReact" not in await edit(bot={"runsIn": "new", "letBotReact": False})


async def test_a_bot_is_named_by_name_too(setup):
    bot = await ready_bot(setup.env, "Ana")
    row = await setup.service.create({**setup.of_bot(bot), "bot": {"botId": "ana"}}, caller=PERSON)
    assert row["bot_id"] == bot.id
    missing = await refused(setup.service.create, {**setup.of_bot(bot), "bot": {"botId": "zé"}}, caller=PERSON)
    assert (missing.code, missing.message) == ("bot_not_found", bot_texts.REQUEST_BOT_NOT_FOUND.format(ref="zé"))


async def test_the_bot_target_is_checked(setup):
    bot = await ready_bot(setup.env)
    own = await refused(
        setup.service.create, setup.of_bot(bot, bot={"botId": bot.id, "runsIn": "elsewhere"}), caller=PERSON
    )
    assert own.message == texts.RUNS_IN_VALUES
    results = await refused(
        setup.service.create, setup.of_bot(bot, bot={"botId": bot.id, "resultsTo": "thread"}), caller=PERSON
    )
    assert results.message == texts.RESULTS_TO_VALUES
    with_project = await refused(setup.service.create, setup.of_bot(bot, repo="name:alfa"), caller=PERSON)
    assert with_project.message == texts.BOT_OWN_SETUP
    reuse = await refused(setup.service.create, setup.of_bot(bot, reuseSession=True), caller=PERSON)
    assert reuse.message == texts.BOT_OWN_SETUP
    assert setup.count() == 0


async def test_reuse_session_false_or_none_is_no_project_setup_for_a_bot(setup):
    bot = await ready_bot(setup.env)
    for absent in (False, None):
        row = await setup.service.create(setup.of_bot(bot, name=f"R{absent}", reuseSession=absent), caller=PERSON)
        assert row["reuse_session"] is False and row["bot_id"] == bot.id
        edited = await setup.service.update(row["id"], {"reuseSession": absent}, caller=PERSON)
        assert edited["bot_id"] == bot.id
    refused_true = await refused(setup.service.create, setup.of_bot(bot, reuseSession=True), caller=PERSON)
    assert refused_true.message == texts.BOT_OWN_SETUP
    edit_true = await refused(setup.service.update, row["id"], {"reuseSession": True}, caller=PERSON)
    assert edit_true.message == texts.BOT_OWN_SETUP
    still = await refused(setup.service.create, setup.of_bot(bot, model="haiku"), caller=PERSON)
    assert still.message == texts.BOT_OWN_SETUP


async def test_an_own_model_needs_a_new_chat(setup):
    bot = await ready_bot(setup.env)
    chat = await refused(setup.service.create, setup.of_bot(bot, bot={
        "botId": bot.id, "runsIn": "chat", "agentSetup": {"model": "haiku"},
    }), caller=PERSON)
    assert chat.message == texts.MODEL_NEEDS_NEW
    row = await setup.service.create(setup.of_bot(bot, bot={
        "botId": bot.id, "runsIn": "new", "agentSetup": {"model": "haiku", "effort": "low"},
    }), caller=PERSON)
    assert row["bot_target"]["agentSetup"] == {"model": "haiku", "effort": "low"}


async def test_bot_model_change_keeps_own_model(setup):
    bot = await ready_bot(setup.env)
    row = await setup.service.create(setup.of_bot(bot, bot={
        "botId": bot.id, "runsIn": "new", "agentSetup": {"model": "haiku"},
    }), caller=PERSON)
    await setup.env.service.update_settings(bot.id, {"model": "opus"})
    with closing(setup.env.conn()) as conn:
        assert bot_store.get_bot(conn, bot.id).model == "opus"
    assert setup.row(row["id"])["bot_target"]["agentSetup"] == {"model": "haiku"}
    renamed = await setup.service.update(row["id"], {"name": "Outro"}, caller=PERSON)
    assert renamed["bot_target"]["agentSetup"] == {"model": "haiku"}


async def test_a_chosen_chat_must_be_an_open_chat_of_the_bot(setup):
    bot = await ready_bot(setup.env)
    chat = side_chat(setup.env, bot, title="Revisões")
    row = await setup.service.create(setup.of_bot(bot, bot={
        "botId": bot.id, "runsIn": "chat", "chat": {"sessionId": chat, "homeIfGone": True},
    }), caller=PERSON)
    # `homeIfGone` is the Maestro's to set, never the client's.
    assert row["bot_target"]["chat"] == {"sessionId": chat, "title": "Revisões"}
    gone = await refused(setup.service.create, setup.of_bot(bot, bot={
        "botId": bot.id, "runsIn": "chat", "chat": {"sessionId": "nao-existe"},
    }), caller=PERSON)
    assert (gone.code, gone.message) == ("bot_chat_gone", texts.BOT_CHAT_GONE.format(bot=bot.name, id="nao-existe"))
    other = await ready_bot(setup.env, "Bia")
    foreign = await refused(setup.service.create, setup.of_bot(bot, bot={
        "botId": bot.id, "runsIn": "chat", "chat": {"sessionId": other.chat_session_id},
    }), caller=PERSON)
    assert foreign.code == "bot_chat_gone"


async def test_a_recurring_run_made_in_a_side_chat_runs_there(setup):
    bot = await ready_bot(setup.env)
    chat = side_chat(setup.env, bot, title="Revisões")
    made = await setup.service.create(setup.of_bot(bot), caller=Caller(session_id=chat, bot_id=bot.id))
    assert made["bot_target"]["runsIn"] == "chat"
    assert made["bot_target"]["chat"] == {"sessionId": chat, "homeIfGone": True}
    home = await setup.service.create(setup.of_bot(bot, name="Casa"), caller=caller_of(bot))
    assert home["bot_target"] == {"runsIn": "new", "resultsTo": "chat", "letBotReact": True}
    assert "letBotReact" not in made["bot_target"]
    told = await setup.service.create(
        setup.of_bot(bot, name="Dito", bot={"botId": bot.id, "runsIn": "new"}), caller=Caller(session_id=chat, bot_id=bot.id)
    )
    assert told["bot_target"]["runsIn"] == "new"  # the person said where: the chat does not move it
    flagged = await setup.service.create(
        setup.of_bot(bot, name="Padrão", runsInDefault=True, bot={"botId": bot.id, "runsIn": "new"}),
        caller=Caller(session_id=chat, bot_id=bot.id),
    )
    assert flagged["bot_target"]["runsIn"] == "chat"  # a client that filled the default in says so
    separate = await setup.service.create(
        setup.of_bot(bot, name="Próprio", bot={"botId": bot.id, "agentSetup": {"model": "haiku"}}),
        caller=Caller(session_id=chat, bot_id=bot.id),
    )
    assert separate["bot_target"]["runsIn"] == "new"  # an own agent needs its own conversation


async def test_a_bot_that_is_being_deleted_takes_no_automation(setup):
    bot = await ready_bot(setup.env)
    setup.env.service._deleting.add(bot.id)
    error = await refused(setup.service.create, setup.of_bot(bot), caller=PERSON)
    assert error.code == "bot_not_found"


# --- waits and reminders --------------------------------------------------------------------------------------


def reminder(setup, bot, **extra) -> dict:
    return {
        "name": "Lembrete", "prompt": "olhe isso", "bot": {"botId": bot.id}, "once": {"by": T0 + 3_600_000},
        "rrule": "FREQ=DAILY;BYHOUR=0;BYMINUTE=0", "dtstart": schedule.EVENT_ONLY[1], **extra,
    }


async def test_a_reminder_is_a_wait_in_the_home_chat(setup):
    bot = await ready_bot(setup.env)
    row = await setup.service.create(reminder(setup, bot), caller=PERSON)
    assert row["once"] == {"by": T0 + 3_600_000}
    assert (row["rrule"], row["dtstart"], row["next_run_at"]) == ("", schedule.EVENT_ONLY[1], None)
    assert row["bot_target"] == {"runsIn": "chat", "resultsTo": "chat"}
    assert waits.due_at(row) == T0 + 3_600_000


async def test_a_reminder_made_in_a_side_chat_runs_there(setup):
    bot = await ready_bot(setup.env)
    chat = side_chat(setup.env, bot)
    row = await setup.service.create(reminder(setup, bot), caller=Caller(session_id=chat, bot_id=bot.id))
    assert row["bot_target"]["chat"] == {"sessionId": chat, "homeIfGone": True}


async def test_a_reminder_needs_no_schedule_fields(setup):
    bot = await ready_bot(setup.env)
    fields = reminder(setup, bot)
    del fields["rrule"], fields["dtstart"]
    row = await setup.service.create(fields, caller=PERSON)
    assert (row["rrule"], row["dtstart"]) == ("", schedule.EVENT_ONLY[1])


async def test_the_rules_of_a_wait(setup):
    bot = await ready_bot(setup.env)
    setup.project("alfa")
    only_bots = await refused(setup.service.create, {**setup.of_project(), "once": {"by": T0 + DAY}}, caller=PERSON)
    assert only_bots.message == texts.ONCE_ONLY_BOTS
    scheduled = await refused(setup.service.create, setup.of_bot(bot, once={"by": T0 + DAY}), caller=PERSON)
    assert scheduled.message == texts.ONCE_NOT_SCHEDULE
    no_start = await refused(setup.service.create, reminder(setup, bot, once={}), caller=PERSON)
    assert no_start.message == texts.ONCE_NEEDS_START
    past = await refused(setup.service.create, reminder(setup, bot, once={"by": T0 - 1}), caller=PERSON)
    assert past.message == texts.ONCE_BY_AFTER_MADE
    far = await refused(setup.service.create, reminder(setup, bot, once={"by": T0 + 361 * DAY}), caller=PERSON)
    assert far.message == texts.ONCE_BY_WITHIN_YEAR
    assert (await setup.service.create(reminder(setup, bot, once={"by": T0 + 360 * DAY}), caller=PERSON))["once"]
    assert setup.count() == 1


# --- events ---------------------------------------------------------------------------------------------------


async def test_a_rule_is_refused_for_a_bot_without_github_and_nothing_is_saved(setup):
    bot = await ready_bot(setup.env, "ranger")
    fields = reminder(setup, bot, on=["github.ci_failed subject=o/r#1"])
    error = await refused(setup.service.create, fields, caller=PERSON)
    assert isinstance(error, BotNoSource)
    assert error.message.startswith(texts.NO_GITHUB_REFUSAL.format(bot="ranger", events="github.ci_failed"))
    assert "`gh auth login`" in error.message
    assert setup.count() == 0
    setup.project("alfa")
    only_bots = await refused(setup.service.create, setup.of_project(on=["github.ci_failed"]), caller=PERSON)
    assert only_bots.message == texts.ON_ONLY_BOTS
    syntax = await refused(setup.service.create, reminder(setup, bot, on=["slack.mentioned"]), caller=PERSON)
    assert syntax.message == texts.ON_UNKNOWN_EVENT.format(head="slack.mentioned")
    empty = await setup.service.create(reminder(setup, bot, on=[]), caller=PERSON)
    assert empty["on_rules"] is None


# --- edit -----------------------------------------------------------------------------------------------------


async def test_edit_keeps_next_run_when_schedule_same(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(), caller=PERSON)
    setup.now = T0 + 5 * DAY
    renamed = await setup.service.update(row["id"], {"name": "Novo", "prompt": "outro"}, caller=PERSON)
    assert (renamed["name"], renamed["prompt"]) == ("Novo", "outro")
    assert renamed["next_run_at"] == row["next_run_at"] and renamed["updated_at"] == setup.now
    same = await setup.service.update(row["id"], {"rrule": DAILY, "dtstart": T0, "timezone": row["timezone"]}, caller=PERSON)
    assert same["next_run_at"] == row["next_run_at"]
    moved = await setup.service.update(
        row["id"], {"rrule": "FREQ=DAILY;BYHOUR=10;BYMINUTE=0", "dtstart": setup.now}, caller=PERSON
    )
    assert moved["next_run_at"] == schedule.next_after(
        "FREQ=DAILY;BYHOUR=10;BYMINUTE=0", setup.now, row["timezone"], setup.now
    )
    assert moved["rrule"] == "FREQ=DAILY;BYHOUR=10;BYMINUTE=0"


async def test_resume_recomputes_from_now(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(enabled=False), caller=PERSON)
    stale = row["next_run_at"]
    setup.now = T0 + 10 * DAY
    paused = await setup.service.update(row["id"], {"name": "Pausada"}, caller=PERSON)
    assert paused["next_run_at"] == stale  # a pause is not replayed, and not moved by an unrelated save
    resumed = await setup.service.update(row["id"], {"enabled": True}, caller=PERSON)
    assert resumed["enabled"] is True
    assert resumed["next_run_at"] == schedule.next_after(DAILY, T0, row["timezone"], setup.now)
    assert resumed["next_run_at"] > stale
    again = await setup.service.update(row["id"], {"enabled": True}, caller=PERSON)
    assert again["next_run_at"] == resumed["next_run_at"]


async def test_a_named_zone_is_not_replaced_by_a_save_without_one(setup):
    setup.project("alfa")
    row = await setup.service.create(
        setup.of_project(timezone="America/Sao_Paulo", timezoneExplicit=True), caller=PERSON
    )
    kept = await setup.service.update(row["id"], {"name": "Só o nome"}, caller=PERSON)
    assert (kept["timezone"], kept["timezone_explicit"]) == ("America/Sao_Paulo", True)
    assert kept["next_run_at"] == row["next_run_at"]
    # A zone that comes is used and named, with or without the flag.
    changed = await setup.service.update(row["id"], {"timezone": "UTC"}, caller=PERSON)
    assert (changed["timezone"], changed["timezone_explicit"]) == ("UTC", True)
    assert changed["next_run_at"] == schedule.next_after(DAILY, T0, "UTC", T0)
    again = await setup.service.update(row["id"], {"timezone": "Asia/Tokyo", "timezoneExplicit": True}, caller=PERSON)
    assert (again["timezone"], again["timezone_explicit"]) == ("Asia/Tokyo", True)
    loose = await setup.service.update(row["id"], {"timezone": "UTC", "timezoneExplicit": False}, caller=PERSON)
    assert (loose["timezone"], loose["timezone_explicit"]) == ("UTC", False)
    implicit = await setup.service.update(row["id"], {"name": "x"}, caller=PERSON)
    assert implicit["timezone"] == schedule.local_zone()  # not named: it follows the machine
    bad = await refused(setup.service.update, row["id"], {"timezone": "Marte/X", "timezoneExplicit": True}, caller=PERSON)
    assert bad.message == texts.TIMEZONE_UNKNOWN.format(tz="Marte/X")


async def test_edit_clears_with_null_and_ignores_missing(setup):
    setup.project("alfa")
    row = await setup.service.create(
        setup.of_project(precheck={"command": "true"}, model="haiku", effort="low"), caller=PERSON
    )
    kept = await setup.service.update(row["id"], {"name": "Só o nome"}, caller=PERSON)
    assert (kept["precheck"], kept["model"], kept["effort"]) == (row["precheck"], "haiku", "low")
    cleared = await setup.service.update(row["id"], {"precheck": None, "model": None, "effort": None}, caller=PERSON)
    assert (cleared["precheck"], cleared["model"], cleared["effort"]) == (None, None, None)
    retimed = await setup.service.update(row["id"], {"precheck": {"command": "false", "timeoutSeconds": 5}}, caller=PERSON)
    assert retimed["precheck"] == {"command": "false", "timeoutSeconds": 5}


async def test_edit_of_an_unknown_automation_and_a_bad_field(setup):
    setup.project("alfa")
    missing = await refused(setup.service.update, "nao-existe", {"name": "x"}, caller=PERSON)
    assert (missing.code, missing.message) == ("automation_not_found", texts.AUTOMATION_NOT_FOUND)
    row = await setup.service.create(setup.of_project(), caller=PERSON)
    bad = await refused(setup.service.update, row["id"], {"missedRunGraceMinutes": -1}, caller=PERSON)
    assert bad.message == texts.NON_NEGATIVE_INT.format(flag="missed-run-grace-minutes")
    assert setup.row(row["id"])["missed_run_grace_minutes"] == 720
    blank = await setup.service.update(row["id"], {"name": " "}, caller=PERSON)
    assert blank["name"] == texts.UNTITLED


async def test_kind_fixed(setup):
    bot = await ready_bot(setup.env)
    setup.project("alfa")
    mine = await setup.service.create(setup.of_bot(bot), caller=PERSON)
    plain = await setup.service.create(setup.of_project(), caller=PERSON)
    to_project = await refused(setup.service.update, mine["id"], {"repo": "name:alfa"}, caller=PERSON)
    assert to_project.message == texts.BOT_OWN_SETUP
    to_bot = await refused(setup.service.update, plain["id"], {"bot": {"botId": bot.id}}, caller=PERSON)
    assert to_bot.message == texts.NO_MOVE_BOT_PROJECT
    assert setup.row(mine["id"])["project_id"] is None and setup.row(plain["id"])["bot_id"] is None


async def test_the_bot_target_is_edited_in_parts(setup):
    bot = await ready_bot(setup.env)
    chat = side_chat(setup.env, bot, title="Revisões")
    row = await setup.service.create(setup.of_bot(bot, bot={
        "botId": bot.id, "runsIn": "new", "agentSetup": {"model": "haiku"},
    }), caller=PERSON)
    to_chat = await setup.service.update(
        row["id"], {"bot": {"runsIn": "chat", "chat": {"sessionId": chat}, "agentSetup": None}}, caller=PERSON
    )
    assert to_chat["bot_target"] == {
        "runsIn": "chat", "resultsTo": "chat", "chat": {"sessionId": chat, "title": "Revisões"},
    }
    with_setup = await setup.service.update(
        row["id"], {"bot": {"runsIn": "new", "agentSetup": {"model": "haiku"}}}, caller=PERSON
    )
    assert with_setup["bot_target"]["agentSetup"] == {"model": "haiku"}
    back_to_chat = await refused(setup.service.update, row["id"], {"bot": {"runsIn": "chat"}}, caller=PERSON)
    assert back_to_chat.message == texts.MODEL_NEEDS_NEW
    back = await setup.service.update(
        row["id"], {"bot": {"runsIn": "new", "agentSetup": None, "resultsTo": "none"}}, caller=PERSON
    )
    assert back["bot_target"] == {"runsIn": "new", "resultsTo": "none"}  # `runsIn` cleared the chosen chat
    reacting = await setup.service.update(
        row["id"], {"bot": {"resultsTo": "chat", "letBotReact": True}}, caller=PERSON
    )
    assert reacting["bot_target"]["letBotReact"] is True


async def test_a_wait_edit_checks_its_deadline(setup):
    bot = await ready_bot(setup.env)
    row = await setup.service.create(reminder(setup, bot), caller=PERSON)
    setup.now = T0 + 1000
    later = await setup.service.update(row["id"], {"once": {"by": T0 + 2 * 3_600_000}}, caller=PERSON)
    assert later["once"] == {"by": T0 + 2 * 3_600_000} and later["next_run_at"] is None
    past = await refused(setup.service.update, row["id"], {"once": {"by": T0}}, caller=PERSON)
    assert past.message == texts.ONCE_BY_AFTER_MADE
    scheduled = await refused(setup.service.update, row["id"], {"rrule": DAILY, "dtstart": setup.now}, caller=PERSON)
    assert scheduled.message == texts.ONCE_NOT_SCHEDULE


async def test_on_none_removes_the_rules_and_a_new_rule_is_refused(setup):
    bot = await ready_bot(setup.env)
    row = await setup.service.create(setup.of_bot(bot), caller=PERSON)
    error = await refused(setup.service.update, row["id"], {"on": ["github.comment subject=o/r#1"]}, caller=PERSON)
    assert isinstance(error, BotNoSource)
    assert (await setup.service.update(row["id"], {"on": []}, caller=PERSON))["on_rules"] is None


# --- run now --------------------------------------------------------------------------------------------------


async def test_run_now_ignores_enabled_and_precheck(setup):
    setup.project("alfa")
    row = await setup.service.create(
        setup.of_project(enabled=False, precheck={"command": "exit 1"}), caller=PERSON
    )
    setup.now = T0 + 3 * DAY
    run = await setup.service.run_now(row["id"], caller=PERSON)
    assert (run["status"], run["trigger"], run["scheduled_for"]) == ("pending", "manual", setup.now)
    assert run["precheck_result"] is None and run["event"] is None
    assert setup.launched == [run["id"]]
    after = setup.row(row["id"])
    assert (after["next_run_at"], after["enabled"]) == (row["next_run_at"], False)
    assert after["last_run_at"] == setup.now


async def test_run_now_is_refused_when_the_automations_are_off(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(), caller=PERSON)
    setup.running = False
    error = await refused(setup.service.run_now, row["id"], caller=PERSON)
    assert (error.code, error.message) == ("automationsOff", texts.AUTOMATIONS_OFF)
    assert setup.launched == [] and setup.runs(row["id"]) == []
    # The rest keeps working.
    assert (await setup.service.update(row["id"], {"name": "Outro"}, caller=PERSON))["name"] == "Outro"
    assert await setup.service.get(row["id"])
    assert await setup.service.list()
    await setup.service.delete(row["id"], caller=PERSON)


async def test_run_now_goes_through_the_dispatcher_without_the_precheck(setup, tmp_path):
    from automations.test_dispatch import FakeNotices, FakeRunner
    from claudio_maestro.automations.dispatch import Dispatcher

    setup.project("alfa")
    row = await setup.service.create(
        setup.of_project(enabled=False, precheck={"command": "exit 1"}), caller=PERSON
    )
    project_runner = FakeRunner(tmp_path, "project")
    dispatcher = Dispatcher(
        setup.env.db_path, bot_runner=FakeRunner(tmp_path, "bot"), project_runner=project_runner,
        notices=FakeNotices(), clock=lambda: T0,
    )
    run = await setup.service.run_now(row["id"], caller=PERSON)
    await dispatcher.launch(run["id"])
    assert setup.runs(row["id"])[0]["status"] == "dispatched"
    assert len(project_runner.sent) == 1


async def test_run_now_does_not_spend_a_wait(setup):
    bot = await ready_bot(setup.env)
    row = await setup.service.create(reminder(setup, bot), caller=PERSON)
    run = await setup.service.run_now(row["id"], caller=PERSON)
    assert run["trigger"] == "manual"
    assert waits.claimed(setup.runs(row["id"])) is False
    assert setup.row(row["id"]) is not None


async def test_run_now_applies_the_latest_event_of_an_automation_with_rules(setup):
    bot = await ready_bot(setup.env)
    event = {"source": "github", "event": "ci_failed", "key": "k1"}
    with closing(setup.env.conn()) as conn, db.transaction(conn):
        automation = store.insert_automation(conn, {
            "name": "Ouve", "prompt": "p", "timezone": "UTC", "rrule": "", "dtstart": schedule.EVENT_ONLY[1],
            "bot_id": bot.id, "on_rules": [{"id": "on-1", "source": "github", "event": "ci_failed"}],
        }, now=T0)
        store.create_run(conn, automation, trigger="event", scheduled_for=T0, event=event, now=T0)
    run = await setup.service.run_now(automation["id"], caller=PERSON)
    assert (run["trigger"], run["event"]) == ("manual", event)


async def test_run_now_of_an_unknown_automation(setup):
    error = await refused(setup.service.run_now, "nao-existe", caller=PERSON)
    assert (error.code, error.message) == ("automation_not_found", texts.AUTOMATION_NOT_FOUND)
    assert setup.launched == []


# --- cancel a run, show, list, runs ---------------------------------------------------------------------------


async def test_cancel_run_uses_the_dispatcher_and_maps_its_refusals(setup):
    from claudio_maestro.automations.dispatch import RunStillStarting

    setup.project("alfa")
    row = await setup.service.create(setup.of_project(), caller=PERSON)
    run = await setup.service.run_now(row["id"], caller=PERSON)
    with closing(setup.env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, run["id"], {"status": "dispatched"}, now=T0)
    done = await setup.service.cancel_run(row["id"], run["id"], caller=PERSON)
    assert done["status"] == "dispatch_failed" and done["error"] == texts.RUN_CANCELLED
    assert setup.canceller.calls == [(row["id"], run["id"])]
    missing = await refused(setup.service.cancel_run, row["id"], "nao-existe", caller=PERSON)
    assert (missing.code, missing.message) == ("run_not_found", texts.RUN_NOT_FOUND)
    unknown = await refused(setup.service.cancel_run, "nao-existe", run["id"], caller=PERSON)
    assert unknown.code == "automation_not_found"

    async def starting(automation_id, run_id):
        raise RunStillStarting

    setup.canceller.cancel = starting
    still = await refused(setup.service.cancel_run, row["id"], run["id"], caller=PERSON)
    assert (still.code, still.message) == ("run_still_starting", texts.RUN_STILL_STARTING)


async def test_get_and_list(setup):
    bot = await ready_bot(setup.env)
    setup.project("alfa")
    zed = await setup.service.create(setup.of_project(name="zeta"), caller=PERSON)
    alfa = await setup.service.create(setup.of_bot(bot, name="Alfa"), caller=PERSON)
    wait = await setup.service.create(reminder(setup, bot, name="beta"), caller=PERSON)
    assert (await setup.service.get(zed["id"]))["id"] == zed["id"]
    missing = await refused(setup.service.get, "nao-existe")
    assert missing.code == "automation_not_found"
    listing = await setup.service.list()
    assert [row["name"] for row in listing["automations"]] == ["Alfa", "beta", "zeta"]
    assert listing["firedWaits"] == []
    with closing(setup.env.conn()) as conn, db.transaction(conn):
        store.create_run(conn, wait, trigger="scheduled", scheduled_for=wait["once"]["by"], now=T0)
        store.create_run(conn, alfa, trigger="scheduled", scheduled_for=T0, now=T0)
    assert (await setup.service.list())["firedWaits"] == [wait["id"]]


async def test_runs_paging(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(), caller=PERSON)
    other = await setup.service.create(setup.of_project(name="Outra"), caller=PERSON)
    made = []
    with closing(setup.env.conn()) as conn:
        for number in range(5):
            with db.transaction(conn):
                made.append(store.create_run(
                    conn, row, trigger="scheduled", scheduled_for=T0 + number, now=T0 + number
                )[0])
        with db.transaction(conn):
            store.create_run(conn, other, trigger="manual", scheduled_for=T0, now=T0)
    everything = await setup.service.runs(automation_id=row["id"])
    assert [r["id"] for r in everything["runs"]] == [r["id"] for r in reversed(made)]
    assert everything["nextCursor"] is None
    first = await setup.service.runs(automation_id=row["id"], limit=2)
    assert len(first["runs"]) == 2 and first["nextCursor"] is not None
    second = await setup.service.runs(automation_id=row["id"], limit=2, cursor=first["nextCursor"])
    last = await setup.service.runs(automation_id=row["id"], limit=2, cursor=second["nextCursor"])
    seen = [r["id"] for page in (first, second, last) for r in page["runs"]]
    assert seen == [r["id"] for r in reversed(made)] and last["nextCursor"] is None
    all_of_all = await setup.service.runs()
    assert len(all_of_all["runs"]) == 6
    one = await setup.service.runs(automation_id=row["id"], run_id=made[2]["id"])
    assert one == {"run": made[2]}
    no_automation = await refused(setup.service.runs, run_id=made[2]["id"])
    assert no_automation.message == texts.RUN_ID_NEEDS_AUTOMATION
    elsewhere = await refused(setup.service.runs, automation_id=other["id"], run_id=made[2]["id"])
    assert (elsewhere.code, elsewhere.message) == ("run_not_found", texts.RUN_NOT_FOUND)
    bad = await refused(setup.service.runs, limit=0)
    assert bad.message == texts.POSITIVE_INT.format(flag="limit")
    big = await setup.service.runs(automation_id=row["id"], limit=1000)
    assert len(big["runs"]) == 5


# --- delete ---------------------------------------------------------------------------------------------------


async def test_delete_removes_the_automation_and_its_runs(setup):
    setup.project("alfa")
    row = await setup.service.create(setup.of_project(), caller=PERSON)
    await setup.service.run_now(row["id"], caller=PERSON)
    assert await setup.service.delete(row["id"], caller=PERSON) is None
    assert setup.row(row["id"]) is None and setup.runs(row["id"]) == []
    assert setup.ends.cancelled_ids == []
    gone = await refused(setup.service.delete, row["id"], caller=PERSON)
    assert gone.code == "automation_not_found"


async def test_deleting_a_waiting_wait_records_it_as_cancelled_first(setup):
    bot = await ready_bot(setup.env)
    row = await setup.service.create(reminder(setup, bot), caller=PERSON)
    await setup.service.delete(row["id"], caller=PERSON)
    assert setup.ends.cancelled_ids == [row["id"]] and setup.row(row["id"]) is None


async def test_delete_bot_deletes_automations(setup):
    ana = await ready_bot(setup.env, "Ana")
    bia = await ready_bot(setup.env, "Bia")
    setup.env.service.before_delete = setup.service.delete_for_bot
    mine = [await setup.service.create(setup.of_bot(ana, name=f"A{n}"), caller=PERSON) for n in range(2)]
    theirs = await setup.service.create(setup.of_bot(bia), caller=PERSON)
    flying = await setup.service.run_now(mine[0]["id"], caller=PERSON)
    with closing(setup.env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, flying["id"], {"status": "dispatched"}, now=T0)
    await setup.env.service.delete(ana.id)
    assert [setup.row(row["id"]) for row in mine] == [None, None]
    assert setup.row(theirs["id"]) is not None
    assert setup.canceller.calls == [(mine[0]["id"], flying["id"])]  # the run in flight was cancelled, then gone
    with closing(setup.env.conn()) as conn:
        assert bot_store.get_bot(conn, ana.id) is None
        assert conn.execute("SELECT COUNT(*) FROM automation_runs WHERE automation_id = ?", (mine[0]["id"],)).fetchone()[0] == 0


async def test_a_create_written_while_the_bot_is_being_deleted_leaves_nothing(setup):
    """The create got past the look at the bot before the delete began, and wrote its row after the delete had read the
    list: the removal is made in the transaction that reads, so the row goes too."""
    ana = await ready_bot(setup.env, "Ana")
    mine = await setup.service.create(setup.of_bot(ana, name="Antiga"), caller=PERSON)
    flying = await setup.service.run_now(mine["id"], caller=PERSON)
    with closing(setup.env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, flying["id"], {"status": "dispatched"}, now=T0)
    late: list[dict] = []
    real_cancel = setup.canceller.cancel

    async def cancel_while_a_create_lands(automation_id: str, run_id: str) -> dict:
        # The window between the delete's first read and its removal: a create writes its row now.
        with closing(setup.env.conn()) as conn, db.transaction(conn):
            late.append(store.insert_automation(conn, {
                "name": "Tardia", "prompt": "p", "timezone": "UTC", "rrule": DAILY, "dtstart": T0, "bot_id": ana.id,
                "bot_target": {"runsIn": "new", "resultsTo": "chat"},
            }, now=T0))
        return await real_cancel(automation_id, run_id)

    setup.canceller.cancel = cancel_while_a_create_lands
    await setup.service.delete_for_bot(ana.id)
    assert len(late) == 1
    assert setup.row(mine["id"]) is None and setup.row(late[0]["id"]) is None
    assert setup.count() == 0


async def test_a_create_that_wins_the_race_after_the_look_is_refused(setup, monkeypatch):
    ana = await ready_bot(setup.env, "Ana")
    answers = iter([False, True])  # not deleting at the look at the bot, deleting by the time of the write
    monkeypatch.setattr(setup.env.service, "is_deleting", lambda bot_id: next(answers, True))
    error = await refused(setup.service.create, setup.of_bot(ana), caller=PERSON)
    assert error.code == "bot_not_found" and setup.count() == 0


async def test_delete_for_bot_gives_up_cancelling_after_a_few_passes(setup):
    ana = await ready_bot(setup.env, "Ana")
    row = await setup.service.create(setup.of_bot(ana), caller=PERSON)
    run = await setup.service.run_now(row["id"], caller=PERSON)
    with closing(setup.env.conn()) as conn, db.transaction(conn):
        store.update_run(conn, run["id"], {"status": "dispatched"}, now=T0)

    async def never_ends(automation_id: str, run_id: str) -> dict:
        raise RuntimeError("o cancelamento falhou")

    setup.canceller.cancel = never_ends
    await setup.service.delete_for_bot(ana.id)
    assert setup.row(row["id"]) is None


# --- who calls ------------------------------------------------------------------------------------------------


async def test_a_bot_may_only_save_its_own_automations(setup):
    ana = await ready_bot(setup.env, "Ana")
    bia = await ready_bot(setup.env, "Bia")
    setup.project("alfa")
    as_ana = caller_of(ana)
    other = await refused(setup.service.create, setup.of_bot(bia), caller=as_ana)
    assert other.message == texts.BOT_OWN_AUTOMATIONS_ONLY and other.code == "forbidden"
    plain = await refused(setup.service.create, setup.of_project(), caller=as_ana)
    assert plain.message == texts.BOT_OWN_AUTOMATIONS_ONLY
    own = await setup.service.create(setup.of_bot(ana), caller=as_ana)
    assert own["bot_id"] == ana.id
    theirs = await setup.service.create(setup.of_bot(bia), caller=PERSON)
    for call in (
        lambda: setup.service.update(theirs["id"], {"name": "x"}, caller=as_ana),
        lambda: setup.service.delete(theirs["id"], caller=as_ana),
        lambda: setup.service.run_now(theirs["id"], caller=as_ana),
        lambda: setup.service.cancel_run(theirs["id"], "r", caller=as_ana),
        lambda: setup.service.update(own["id"], {"bot": {"botId": bia.id}}, caller=as_ana),
    ):
        with pytest.raises(BotError) as error:
            await call()
        assert error.value.message == texts.BOT_OWN_AUTOMATIONS_ONLY
    assert setup.row(theirs["id"])["name"] == "Lembrete"
    # What a bot only reads is not restricted.
    assert (await setup.service.get(theirs["id"]))["id"] == theirs["id"]
    assert len((await setup.service.list())["automations"]) == 2


async def test_person_can_do_all(setup):
    ana = await ready_bot(setup.env, "Ana")
    setup.project("alfa")
    rows = [
        await setup.service.create(setup.of_bot(ana), caller=PERSON),
        await setup.service.create(setup.of_project(), caller=PERSON),
    ]
    chat = setup.env.regular_session()  # an ordinary chat of a project: it too may do everything
    ordinary = Caller(session_id=chat, bot_id=None)
    third = await setup.service.create(setup.of_bot(ana, name="Outra"), caller=ordinary)
    run = await setup.service.run_now(third["id"], caller=ordinary)
    await setup.service.update(rows[1]["id"], {"name": "Nova"}, caller=ordinary)
    assert run["trigger"] == "manual"
    await setup.service.delete(rows[0]["id"], caller=ordinary)
    assert setup.row(rows[0]["id"]) is None


async def test_looking_around_only_reads(setup):
    ana = await ready_bot(setup.env, "Ana")
    setup.project("alfa")
    row = await setup.service.create(setup.of_bot(ana), caller=PERSON)
    looking = Caller(session_id=ana.chat_session_id, bot_id=ana.id, look=True)
    for call in (
        lambda: setup.service.create(setup.of_bot(ana, name="x"), caller=looking),
        lambda: setup.service.update(row["id"], {"name": "x"}, caller=looking),
        lambda: setup.service.delete(row["id"], caller=looking),
        lambda: setup.service.run_now(row["id"], caller=looking),
        lambda: setup.service.cancel_run(row["id"], "r", caller=looking),
    ):
        with pytest.raises(BotError) as error:
            await call()
        assert error.value.message == texts.LOOK_AROUND_REFUSAL
    assert (await setup.service.get(row["id"], caller=looking))["id"] == row["id"]
    assert (await setup.service.list(caller=looking))["automations"]
    assert setup.row(row["id"])["name"] == "Lembrete" and setup.launched == []


async def test_a_tidy_up_only_replies(setup):
    ana = await ready_bot(setup.env, "Ana")
    setup.project("alfa")
    row = await setup.service.create(setup.of_bot(ana), caller=PERSON)
    tidy = Caller(session_id=ana.chat_session_id, bot_id=ana.id, tidy=True)
    for call in (
        lambda: setup.service.create(setup.of_bot(ana, name="x"), caller=tidy),
        lambda: setup.service.update(row["id"], {"name": "x"}, caller=tidy),
        lambda: setup.service.delete(row["id"], caller=tidy),
        lambda: setup.service.run_now(row["id"], caller=tidy),
        lambda: setup.service.cancel_run(row["id"], "r", caller=tidy),
        lambda: setup.service.get(row["id"], caller=tidy),
        lambda: setup.service.list(caller=tidy),
        lambda: setup.service.runs(caller=tidy),
    ):
        with pytest.raises(BotError) as error:
            await call()
        assert error.value.message == texts.TIDY_UP_REFUSAL


# --- the card of the chat that saved --------------------------------------------------------------------------


async def test_saved_card_in_caller_chat(setup):
    bot = await ready_bot(setup.env)
    chat = side_chat(setup.env, bot, title="Revisões")
    setup.env.sessions.get(chat)  # in memory, as a chat in use is
    caller = Caller(session_id=chat, bot_id=bot.id)
    row = await setup.service.create(setup.of_bot(bot, enabled=False), caller=caller)
    [created] = cards(setup.env, chat, "automation-saved")
    card = created.automation_card
    assert card["kind"] == "created" and card["automation"]["id"] == row["id"]
    assert card["automation"]["name"] == "Lembrete" and card["automation"]["enabled"] is False
    assert created.text == texts.SAVED_CARD_CREATED.format(name="Lembrete")
    await setup.service.update(row["id"], {"enabled": True}, caller=caller)
    kinds = [item.automation_card["kind"] for item in cards(setup.env, chat, "automation-saved")]
    assert kinds == ["created", "updated"]
    assert cards(setup.env, chat, "automation-saved")[1].text == texts.SAVED_CARD_UPDATED.format(name="Lembrete")
    # A person with no chat has none to show it in; the other chats of the bot are left alone.
    await setup.service.create(setup.of_bot(bot, name="Sem chat"), caller=PERSON)
    assert len(cards(setup.env, chat, "automation-saved")) == 2
    assert cards(setup.env, bot.chat_session_id, "automation-saved") == []


async def test_a_saved_card_that_cannot_be_shown_does_not_fail_the_save(setup):
    bot = await ready_bot(setup.env)
    row = await setup.service.create(setup.of_bot(bot), caller=Caller(session_id="nao-esta-na-memoria", bot_id=None))
    assert setup.row(row["id"]) is not None


async def test_a_repeated_create_shows_no_second_card(setup):
    bot = await ready_bot(setup.env)
    caller = caller_of(bot)
    await setup.service.create(setup.of_bot(bot, creationKey="k"), caller=caller)
    await setup.service.create(setup.of_bot(bot, creationKey="k"), caller=caller)
    assert len(cards(setup.env, bot.chat_session_id, "automation-saved")) == 1
