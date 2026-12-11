import asyncio
from pathlib import Path

import pytest

from claudio_maestro.automations import dispatch, precheck, store, texts
from claudio_maestro.automations.dispatch import (
    Gate,
    LaunchWithdrawn,
    Refusal,
    Sent,
    Target,
)

T0 = 1_800_000_000_000
LIMIT_S = 120


class FakeSleep:
    """The deadlines' clock: nothing sleeps, a test moves time with `advance`."""

    def __init__(self) -> None:
        self.now = 0.0
        self.waiters: list[tuple[float, asyncio.Future]] = []

    async def __call__(self, seconds: float) -> None:
        future = asyncio.get_running_loop().create_future()
        self.waiters.append((self.now + seconds, future))
        await future

    def advance(self, seconds: float) -> None:
        """Wakes, in order, whoever is due at the new time (one at a time: a later wake-up sees the earlier work)."""
        self.now += seconds
        due = sorted((w for w in self.waiters if w[0] <= self.now), key=lambda w: w[0])
        self.waiters = [w for w in self.waiters if w not in due]
        for _, future in due:
            if not future.done():
                future.set_result(None)


class FakeNotices:
    def __init__(self) -> None:
        self.refused_calls: list[tuple[dict, Refusal]] = []
        self.not_launched_calls: list[dict] = []
        self.not_launched_runs: list[dict | None] = []
        self.could_not_finish_calls: list[tuple] = []

    def refused(self, automation: dict, refusal: Refusal) -> None:
        self.refused_calls.append((automation, refusal))

    def not_launched(self, automation: dict, run: dict | None = None) -> None:
        self.not_launched_calls.append(automation)
        self.not_launched_runs.append(run)

    def could_not_finish(self, bot_id: str, automation: dict, session_id: str) -> None:
        self.could_not_finish_calls.append((bot_id, automation, session_id))


class FakeRunner:
    def __init__(self, cwd: Path, kind: str = "bot") -> None:
        self.cwd = cwd
        self.kind = kind
        self.resolves = 0
        self.on_resolve = None  # (n, automation) -> Target | None; may raise Refusal or change the world
        self.behavior = None  # async (run, gate) -> Sent
        self.sent: list[dict] = []
        self.gates: list[Gate] = []

    def target(self, automation: dict) -> Target:
        if self.kind == "bot":
            return Target(cwd=self.cwd, kind="bot", bot_id=automation["bot_id"], runs_in="chat")
        return Target(cwd=self.cwd, kind="project", project_id=automation["project_id"])

    def resolve(self, automation: dict) -> Target:
        self.resolves += 1
        if self.on_resolve is not None:
            override = self.on_resolve(self.resolves, automation)
            if override is not None:
                return override
        return self.target(automation)

    async def send(self, run: dict, automation: dict, target: Target, gate: Gate) -> Sent:
        self.sent.append({"run": run, "automation": automation, "target": target})
        self.gates.append(gate)
        if self.behavior is not None:
            return await self.behavior(run, gate)
        return Sent(session_id="session-1", message_id="message-1")


@pytest.fixture
def db_path(conn, tmp_path: Path) -> Path:
    return tmp_path / "automations.db"


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    path = tmp_path / "work"
    path.mkdir()
    return path


@pytest.fixture
def sleeper() -> FakeSleep:
    return FakeSleep()


@pytest.fixture
def notices() -> FakeNotices:
    return FakeNotices()


@pytest.fixture
def bot_runner(workdir) -> FakeRunner:
    return FakeRunner(workdir, "bot")


@pytest.fixture
def project_runner(workdir) -> FakeRunner:
    return FakeRunner(workdir, "project")


@pytest.fixture
def dispatcher(db_path, bot_runner, project_runner, notices, sleeper) -> dispatch.Dispatcher:
    return dispatch.Dispatcher(
        db_path, bot_runner=bot_runner, project_runner=project_runner, notices=notices, clock=lambda: T0 + 5_000,
        sleep=sleeper,
    )


def make(conn, **extra) -> dict:
    row = {
        "id": "a1", "name": "Sweep", "prompt": "Sweep", "timezone": "UTC", "rrule": "* * * * *", "dtstart": T0,
        "created_at": T0, "next_run_at": T0 + 60_000, "bot_id": "b1",
    }
    row.update(extra)
    return store.insert_automation(conn, row, now=T0)


def add_project(conn, project_id: int = 7) -> None:
    conn.execute(
        "INSERT INTO projects (id, name, path, color, position, created_at) VALUES (?, 'p', ?, 'red', 0, 0)",
        (project_id, f"/projects/{project_id}"),
    )


def pending(conn, automation: dict, scheduled_for: int = T0 + 60_000, *, trigger: str = "scheduled") -> dict:
    return store.create_run(conn, automation, trigger=trigger, scheduled_for=scheduled_for, now=T0 + 61_000)[0]


def row_of(conn, run_id: str) -> dict:
    return store.get_run(conn, run_id)


def go(coroutine):
    return asyncio.run(coroutine)


async def settle() -> None:
    for _ in range(40):
        await asyncio.sleep(0)


def launch(dispatcher, run_id: str) -> None:
    go(dispatcher.launch(run_id))


def refusing(message: str = "Fixer is paused", *, on=None):
    """An `on_resolve` that refuses (always, or on the calls listed in `on`)."""

    def hook(n: int, automation: dict) -> None:
        if on is None or n in on:
            raise Refusal("botPaused", message)

    return hook


# --- the happy path -----------------------------------------------------------------------------------


def test_launch_writes_dispatching_then_dispatched_and_sends_once(conn, dispatcher, bot_runner, notices):
    run = pending(conn, make(conn))
    launch(dispatcher, run["id"])
    done = row_of(conn, run["id"])
    assert done["status"] == "dispatched"
    assert (done["session_id"], done["message_id"], done["error"]) == ("session-1", "message-1", None)
    assert done["started_at"] == T0 + 5_000 and done["dispatched_at"] == T0 + 5_000
    [sent] = bot_runner.sent
    assert sent["run"]["status"] == "dispatching" and sent["target"].kind == "bot" and sent["automation"]["id"] == "a1"
    assert bot_runner.resolves == 3  # the claim, after `dispatching`, and the last look before the send
    assert notices.refused_calls == [] and notices.not_launched_calls == []


def test_the_runner_follows_the_owner_of_the_automation(conn, dispatcher, bot_runner, project_runner):
    add_project(conn)
    run = pending(conn, make(conn, id="p1", name="Project sweep", bot_id=None, project_id=7))
    launch(dispatcher, run["id"])
    assert row_of(conn, run["id"])["status"] == "dispatched"
    assert bot_runner.sent == [] and [s["target"].kind for s in project_runner.sent] == ["project"]
    assert project_runner.sent[0]["target"].project_id == 7


def test_the_gate_stays_open_after_the_run_is_dispatched(conn, dispatcher, bot_runner):
    run = pending(conn, make(conn))
    launch(dispatcher, run["id"])
    gate = bot_runner.gates[0]
    assert row_of(conn, run["id"])["status"] == "dispatched"
    assert gate.open() is True
    gate.check()  # a late look of the runner, after the hand-off, is no withdrawal


def test_a_run_that_is_not_pending_is_left_alone(conn, dispatcher, bot_runner):
    automation = make(conn)
    first = pending(conn, automation, T0 + 60_000)
    store.update_run(conn, first["id"], {"status": "dispatched"}, now=T0)
    second = pending(conn, automation, T0 + 120_000)
    store.update_run(conn, second["id"], {"status": "completed"}, now=T0)
    for run in (first, second):
        launch(dispatcher, run["id"])
    assert [row_of(conn, r["id"])["status"] for r in (first, second)] == ["dispatched", "completed"]
    assert bot_runner.sent == [] and bot_runner.resolves == 0


def test_an_unexpected_error_before_the_hand_off_fails_the_run_and_never_raises(conn, dispatcher, bot_runner, notices):
    run = pending(conn, make(conn))

    def boom(n, automation):
        if n == 2:
            raise RuntimeError("disk on fire")

    bot_runner.on_resolve = boom
    launch(dispatcher, run["id"])
    failed = row_of(conn, run["id"])
    assert (failed["status"], failed["error"]) == ("dispatch_failed", "disk on fire")
    # The owner is told, with no card: the run never reached a chat to leave one in (reference L 5.3).
    assert [a['id'] for a in notices.not_launched_calls] == [run['automation_id']] and notices.not_launched_runs == [None]


def test_an_unexpected_error_before_the_claim_does_not_leave_the_run_pending(conn, dispatcher, bot_runner, notices):
    automation = make(conn)
    first, second = pending(conn, automation, T0 + 60_000), pending(conn, automation, T0 + 120_000)

    def boom(n, current):
        if n == 1:
            raise RuntimeError("first look failed")

    bot_runner.on_resolve = boom
    launch(dispatcher, first["id"])
    failed = row_of(conn, first["id"])
    assert (failed["status"], failed["error"]) == ("dispatch_failed", "first look failed")
    assert bot_runner.resolves == 1 and [a['id'] for a in notices.not_launched_calls] == [automation['id']]
    assert notices.not_launched_runs == [None]
    launch(dispatcher, second["id"])  # the queue behind it is not held
    assert row_of(conn, second["id"])["status"] == "dispatched"


# --- the service stopped, or the automation or the run is gone --------------------------------------------


def test_a_removed_run_or_automation_writes_nothing(conn, dispatcher, bot_runner, notices):
    launch(dispatcher, "no-such-run")
    run = pending(conn, make(conn))
    store.delete_automation(conn, "a1")
    launch(dispatcher, run["id"])
    assert bot_runner.resolves == 0 and bot_runner.sent == [] and notices.refused_calls == []
    assert store.runs_page(conn)[0] == []


def test_a_closed_dispatcher_does_nothing(conn, dispatcher, bot_runner):
    run = pending(conn, make(conn))

    async def scenario():
        await dispatcher.aclose()
        await dispatcher.launch(run["id"])

    go(scenario())
    assert row_of(conn, run["id"])["status"] == "pending" and bot_runner.resolves == 0


def test_the_automation_removed_during_the_precheck_ends_the_launch_silently(conn, dispatcher, bot_runner, notices):
    automation = make(conn, precheck={"command": "true", "timeoutSeconds": 5})
    run = pending(conn, automation)

    def remove(n, current):
        if n == 2:
            store.delete_automation(conn, "a1")

    bot_runner.on_resolve = remove
    launch(dispatcher, run["id"])
    assert bot_runner.sent == [] and store.runs_page(conn)[0] == [] and notices.not_launched_calls == []


# --- a refusal ---------------------------------------------------------------------------------------


def test_refusal_becomes_skip_and_folds(conn, dispatcher, bot_runner, notices):
    automation = make(conn)
    bot_runner.on_resolve = refusing()
    first = pending(conn, automation, T0 + 60_000)
    launch(dispatcher, first["id"])
    skip = row_of(conn, first["id"])
    assert (skip["status"], skip["error"], skip["error_code"], skip["scheduled_for"]) == (
        "skipped_unavailable", "Fixer is paused", "botPaused", T0 + 60_000,
    )
    assert bot_runner.sent == [] and bot_runner.resolves == 1  # refused before `dispatching`
    assert [r.message for _, r in notices.refused_calls] == ["Fixer is paused"]
    # The same refusal on the next occurrence is counted on the first row, without a new notice.
    second = pending(conn, automation, T0 + 120_000)
    launch(dispatcher, second["id"])
    folded = row_of(conn, first["id"])
    assert (folded["occurrence_count"], folded["last_occurrence_at"]) == (2, T0 + 120_000)
    assert row_of(conn, second["id"]) is None
    assert len(notices.refused_calls) == 1


def test_a_refusal_with_another_text_is_a_new_row_and_a_new_notice(conn, dispatcher, bot_runner, notices):
    automation = make(conn)
    messages = iter(["Fixer is paused", "The bot is gone"])

    def refuse_differently(n, automation):
        raise Refusal("x", next(messages))

    bot_runner.on_resolve = refuse_differently
    for at in (T0 + 60_000, T0 + 120_000):
        launch(dispatcher, pending(conn, automation, at)["id"])
    assert len(notices.refused_calls) == 2 and len(store.runs_page(conn)[0]) == 2


def test_a_refused_wait_run_frees_its_occurrence(conn, dispatcher, bot_runner, notices):
    wait = make(conn, id="w1", name="Reminder", rrule="", once={"by": T0 + 60_000}, next_run_at=None)
    deadline = pending(conn, wait, T0 + 60_000)
    bot_runner.on_resolve = refusing()
    launch(dispatcher, deadline["id"])
    skip = row_of(conn, deadline["id"])
    assert (skip["status"], skip["scheduled_for"]) == ("skipped_unavailable", None)
    assert len(notices.refused_calls) == 1
    # The deadline run is made again once the bot is back, and the next refusal folds into the skip.
    retry = pending(conn, wait, T0 + 60_000)
    assert retry["id"] != deadline["id"] and retry["status"] == "pending"
    launch(dispatcher, retry["id"])
    assert row_of(conn, retry["id"]) is None
    assert row_of(conn, deadline["id"])["last_occurrence_at"] == T0 + 5_000
    assert len(notices.refused_calls) == 1


def test_a_refused_manual_run_becomes_its_own_skip(conn, dispatcher, bot_runner, notices):
    automation = make(conn)
    bot_runner.on_resolve = refusing()
    manual = pending(conn, automation, T0 + 1_000, trigger="manual")
    launch(dispatcher, manual["id"])
    skip = row_of(conn, manual["id"])
    assert (skip["status"], skip["trigger"], skip["scheduled_for"]) == ("skipped_unavailable", "manual", T0 + 1_000)
    assert len(notices.refused_calls) == 1


def test_changed_definition_refuses(conn, dispatcher, bot_runner, notices):
    automation = make(conn)
    run = pending(conn, automation)

    def edit(n, current):
        if n == 1:  # between the claim and the second look
            store.update_automation(conn, "a1", {"prompt": "Sweep harder"}, now=T0 + 2_000)

    bot_runner.on_resolve = edit
    launch(dispatcher, run["id"])
    skip = row_of(conn, run["id"])
    assert (skip["status"], skip["error"]) == ("skipped_unavailable", texts.AUTOMATION_CHANGED)
    assert bot_runner.sent == []
    [(_, refusal)] = notices.refused_calls
    assert (refusal.code, refusal.message) == ("automationChanged", texts.AUTOMATION_CHANGED)


def test_what_the_scheduler_writes_is_not_a_change(conn, dispatcher, bot_runner):
    run = pending(conn, make(conn))

    def advance(n, current):
        if n == 1:  # the tick moves `next_run_at`; a run touches `last_run_at` and `updated_at`
            store.update_automation(conn, "a1", {"next_run_at": T0 + 120_000, "last_run_at": T0 + 3}, now=T0 + 9_000)

    bot_runner.on_resolve = advance
    launch(dispatcher, run["id"])
    assert row_of(conn, run["id"])["status"] == "dispatched"


def test_destination_changed_refuses(conn, dispatcher, bot_runner, notices, tmp_path):
    run = pending(conn, make(conn))
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    def move(n, automation):
        if n == 2:
            return Target(cwd=elsewhere, kind="bot", bot_id=automation["bot_id"], runs_in="chat")

    bot_runner.on_resolve = move
    launch(dispatcher, run["id"])
    skip = row_of(conn, run["id"])
    assert (skip["status"], skip["error"]) == ("skipped_unavailable", texts.DESTINATION_CHANGED)
    assert bot_runner.sent == [] and notices.refused_calls[0][1].code == "destinationChanged"


def test_paused_during_precheck_is_skip(conn, dispatcher, bot_runner, notices):
    run = pending(conn, make(conn, precheck={"command": "true", "timeoutSeconds": 5}))
    bot_runner.on_resolve = refusing(on=(3,))
    launch(dispatcher, run["id"])
    skip = row_of(conn, run["id"])
    assert (skip["status"], skip["error"]) == ("skipped_unavailable", "Fixer is paused")
    assert bot_runner.resolves == 3 and bot_runner.sent == []
    assert len(notices.refused_calls) == 1 and notices.not_launched_calls == []


def test_a_project_run_refused_after_the_precheck_fails_instead_of_skipping(conn, dispatcher, project_runner, notices):
    add_project(conn)
    automation = make(conn, id="p1", name="Project sweep", bot_id=None, project_id=7,
                      precheck={"command": "true", "timeoutSeconds": 5})
    run = pending(conn, automation)

    def edit(n, current):
        if n == 2:  # during the precheck, as far as the last look can tell
            store.update_automation(conn, "p1", {"prompt": "Sweep harder"}, now=T0 + 2_000)

    project_runner.on_resolve = edit
    launch(dispatcher, run["id"])
    failed = row_of(conn, run["id"])
    assert (failed["status"], failed["error"], failed["error_code"]) == (
        "dispatch_failed", texts.AUTOMATION_CHANGED, "automationChanged",
    )
    assert project_runner.sent == [] and notices.refused_calls == [] and notices.not_launched_calls == []


def test_paused_between_the_claim_and_the_second_look_is_skip(conn, dispatcher, bot_runner, notices):
    run = pending(conn, make(conn))
    bot_runner.on_resolve = refusing(on=(2,))
    launch(dispatcher, run["id"])
    assert row_of(conn, run["id"])["status"] == "skipped_unavailable" and bot_runner.sent == []


# --- the precheck ------------------------------------------------------------------------------------


def test_precheck_only_on_scheduled(conn, dispatcher, bot_runner):
    automation = make(conn, precheck={"command": "exit 1", "timeoutSeconds": 5})
    manual = pending(conn, automation, T0 + 1_000, trigger="manual")
    launch(dispatcher, manual["id"])
    assert row_of(conn, manual["id"])["status"] == "dispatched"
    assert row_of(conn, manual["id"])["precheck_result"] is None
    scheduled = pending(conn, automation, T0 + 60_000)
    launch(dispatcher, scheduled["id"])
    skip = row_of(conn, scheduled["id"])
    assert skip["status"] == "skipped_precheck"
    assert skip["error"] == texts.PRECHECK_EXIT.format(code=1)
    assert (skip["precheck_result"]["exitCode"], skip["precheck_result"]["command"]) == (1, "exit 1")
    assert len(bot_runner.sent) == 1  # only the manual run


def test_a_precheck_that_passes_is_kept_on_the_dispatched_run(conn, dispatcher, bot_runner, workdir):
    automation = make(conn, precheck={"command": "pwd", "timeoutSeconds": 5})
    run = pending(conn, automation)
    launch(dispatcher, run["id"])
    done = row_of(conn, run["id"])
    assert done["status"] == "dispatched"
    assert done["precheck_result"]["exitCode"] == 0
    assert Path(done["precheck_result"]["stdout"].strip()).resolve() == workdir.resolve()


def test_precheck_that_does_not_exit_fails_the_run_and_kills_it(conn, dispatcher, bot_runner, notices, sleeper, monkeypatch):
    run = pending(conn, make(conn, precheck={"command": "sleep 999", "timeoutSeconds": 30}))
    seen = {}

    async def hung(command, *, cwd, clock):
        seen["cwd"] = cwd
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            seen["cancelled"] = True
            raise

    monkeypatch.setattr(precheck, "run", hung)

    async def scenario():
        task = asyncio.create_task(dispatcher.launch(run["id"]))
        await settle()
        sleeper.advance(44)  # the precheck's own 30 s and 15 s of margin: not yet
        await settle()
        assert row_of(conn, run["id"])["status"] == "dispatching"
        sleeper.advance(1)
        await task

    go(scenario())
    failed = row_of(conn, run["id"])
    assert (failed["status"], failed["error"]) == ("dispatch_failed", texts.PRECHECK_DID_NOT_EXIT.format(seconds=45))
    assert (failed["error_code"], failed["error_params"]) == ("precheckDidNotExit", {"seconds": "45"})
    assert seen["cancelled"] is True and seen["cwd"] == bot_runner.cwd
    assert len(notices.not_launched_calls) == 1 and bot_runner.sent == []
    # A step that ran out of time gives the notice alone: no run is passed, so no card is left.
    assert notices.not_launched_runs == [None]


# --- the hand-off, its deadline and the gate -----------------------------------------------------------------


def test_send_timeout_withdraws_gate(conn, dispatcher, bot_runner, notices, sleeper):
    run = pending(conn, make(conn))
    late = {}

    async def slow(run_row, gate):
        await sleeper(130)
        try:
            gate.check()
        except LaunchWithdrawn as error:
            late["error"] = error
            raise
        late["sent"] = True
        return Sent("s", "m")

    bot_runner.behavior = slow

    async def scenario():
        task = asyncio.create_task(dispatcher.launch(run["id"]))
        await settle()
        sleeper.advance(LIMIT_S)
        await task
        assert row_of(conn, run["id"])["status"] == "dispatch_failed"
        late["withdrawn_at_once"] = bot_runner.gates[0].withdrawn  # before anyone looked at the gate
        sleeper.advance(10)  # the runner wakes up late
        await settle()

    go(scenario())
    failed = row_of(conn, run["id"])
    assert (failed["status"], failed["error"]) == ("dispatch_failed", texts.CHAT_DID_NOT_TAKE_RUN.format(seconds=120))
    assert (failed["error_code"], failed["error_params"]) == ("chatDidNotTakeRun", {"seconds": "120"})
    assert late["withdrawn_at_once"] is True and bot_runner.gates[0].accepted is False
    assert isinstance(late.get("error"), LaunchWithdrawn) and str(late["error"]) == texts.LAUNCH_WITHDRAWN
    assert "sent" not in late
    assert len(notices.not_launched_calls) == 1 and notices.not_launched_runs == [None]  # the notice alone, no card
    assert row_of(conn, run["id"])["status"] == "dispatch_failed"  # the late end changed nothing


def test_accepted_late_queue_counts(conn, dispatcher, bot_runner, notices, sleeper):
    run = pending(conn, make(conn))

    async def accepted_then_slow(run_row, gate):
        await sleeper(10)
        gate.accept()
        await sleeper(130)
        gate.check()  # still open: the chat took the prompt
        return Sent("s-late", "m-late")

    bot_runner.behavior = accepted_then_slow

    async def scenario():
        task = asyncio.create_task(dispatcher.launch(run["id"]))
        await settle()
        sleeper.advance(10)
        await settle()
        sleeper.advance(110)  # the 120 s run out; the chat had already taken it
        await task
        assert row_of(conn, run["id"])["status"] == "dispatched"
        assert row_of(conn, run["id"])["session_id"] is None
        sleeper.advance(30)  # the send finishes: the ids it ends with are recorded
        await settle()

    go(scenario())
    done = row_of(conn, run["id"])
    assert (done["status"], done["session_id"], done["message_id"], done["error"]) == (
        "dispatched", "s-late", "m-late", None,
    )
    assert notices.not_launched_calls == []


def test_accept_with_the_sent_data_is_what_the_deadline_records(conn, dispatcher, bot_runner, sleeper):
    run = pending(conn, make(conn))

    async def accepts_with_ids(run_row, gate):
        gate.accept(Sent("s-early", "m-early"))
        await sleeper(500)
        return Sent("s-early", "m-early")

    bot_runner.behavior = accepts_with_ids

    async def scenario():
        task = asyncio.create_task(dispatcher.launch(run["id"]))
        await settle()
        sleeper.advance(LIMIT_S)
        await task

    go(scenario())
    done = row_of(conn, run["id"])
    assert (done["status"], done["session_id"], done["message_id"]) == ("dispatched", "s-early", "m-early")


def test_a_send_that_raises_fails_the_run_with_its_message(conn, dispatcher, bot_runner, notices):
    run = pending(conn, make(conn))

    async def gone(run_row, gate):
        raise Refusal("botChatGone", "The chat is gone")

    bot_runner.behavior = gone
    launch(dispatcher, run["id"])
    failed = row_of(conn, run["id"])
    assert (failed["status"], failed["error"]) == ("dispatch_failed", "The chat is gone")
    assert failed["error_code"] == "botChatGone"
    assert notices.refused_calls == [] and len(notices.not_launched_calls) == 1
    # A send that failed before the chat took the prompt leaves the card: the run as it was left is passed.
    [told] = notices.not_launched_runs
    assert (told["id"], told["status"], told["error"]) == (run["id"], "dispatch_failed", "The chat is gone")


def test_a_refusal_after_the_chat_took_the_prompt_does_not_tell_the_owner(conn, dispatcher, bot_runner, notices):
    run = pending(conn, make(conn))

    async def took_then_refused(run_row, gate):
        gate.accept()
        raise Refusal("botChatGone", "The chat is gone")

    bot_runner.behavior = took_then_refused
    launch(dispatcher, run["id"])
    assert row_of(conn, run["id"])["status"] == "dispatch_failed" and notices.not_launched_calls == []


def test_a_send_that_raises_without_a_message_names_the_error(conn, dispatcher, bot_runner, notices):
    run = pending(conn, make(conn))

    async def broken(run_row, gate):
        raise KeyError

    bot_runner.behavior = broken
    launch(dispatcher, run["id"])
    # Any error of the send before the chat took the prompt is "did not start": the owner is told, with the card.
    assert row_of(conn, run["id"])["error"] == "KeyError" and len(notices.not_launched_calls) == 1
    assert [told["error"] for told in notices.not_launched_runs] == ["KeyError"]


def test_a_generic_error_of_the_send_before_the_accept_is_told_with_its_card(conn, dispatcher, bot_runner, notices):
    automation = make(conn)
    for offset, error in enumerate((RuntimeError("boom"), OSError("disco cheio"))):
        run = pending(conn, automation, T0 + 60_000 * (offset + 1))

        async def broken(run_row, gate, error=error):
            raise error

        bot_runner.behavior = broken
        launch(dispatcher, run["id"])
        failed = row_of(conn, run["id"])
        assert (failed["status"], failed["error"]) == ("dispatch_failed", str(error))
        assert notices.refused_calls == []
        told = notices.not_launched_runs[-1]
        assert (told["id"], told["status"], told["error"]) == (run["id"], "dispatch_failed", str(error))
    assert len(notices.not_launched_calls) == 2


def test_a_withdrawn_launch_is_not_told_as_an_error_of_the_send(conn, dispatcher, bot_runner, notices):
    run = pending(conn, make(conn))

    async def withdrawn(run_row, gate):
        raise LaunchWithdrawn

    bot_runner.behavior = withdrawn
    launch(dispatcher, run["id"])
    assert row_of(conn, run["id"])["status"] == "dispatch_failed" and notices.not_launched_calls == []


def test_a_runner_that_accepts_only_after_the_deadline_changes_nothing(conn, dispatcher, bot_runner, notices, sleeper):
    run = pending(conn, make(conn))
    state = {}

    async def accepts_too_late(run_row, gate):
        await sleeper(130)
        gate.accept(Sent("s-late", "m-late"))
        state["accepted"] = gate.accepted
        return Sent("s-late", "m-late")

    bot_runner.behavior = accepts_too_late

    async def scenario():
        task = asyncio.create_task(dispatcher.launch(run["id"]))
        await settle()
        sleeper.advance(LIMIT_S)
        await task
        sleeper.advance(10)
        await settle()

    go(scenario())
    failed = row_of(conn, run["id"])
    assert state["accepted"] is False
    assert (failed["status"], failed["session_id"], failed["error"]) == (
        "dispatch_failed", None, texts.CHAT_DID_NOT_TAKE_RUN.format(seconds=120),
    )
    assert len(notices.not_launched_calls) == 1


def test_the_notice_is_not_sent_when_the_run_already_changed(conn, dispatcher, bot_runner, notices):
    run = pending(conn, make(conn))

    async def cancelled_meanwhile(run_row, gate):
        store.update_run(conn, run_row["id"], {"status": "dispatch_failed", "error": "elsewhere"}, now=T0)
        raise RuntimeError("late")

    bot_runner.behavior = cancelled_meanwhile
    launch(dispatcher, run["id"])
    assert row_of(conn, run["id"])["error"] == "elsewhere" and notices.not_launched_calls == []


# --- the lane ---------------------------------------------------------------------------------------------


def test_lane_serializes_same_automation(conn, dispatcher, bot_runner):
    automation = make(conn)
    first, second = pending(conn, automation, T0 + 60_000), pending(conn, automation, T0 + 120_000)
    order: list[str] = []
    state = {}

    async def hold(run_row, gate):
        order.append(f"start {run_row['id']}")
        if run_row["id"] == first["id"]:
            await state["gate"].wait()
        order.append(f"end {run_row['id']}")
        return Sent("s", "m")

    bot_runner.behavior = hold

    async def scenario():
        state["gate"] = asyncio.Event()
        a = asyncio.create_task(dispatcher.launch(first["id"]))
        await settle()
        b = asyncio.create_task(dispatcher.launch(second["id"]))
        await settle()
        assert order == [f"start {first['id']}"]
        assert row_of(conn, second["id"])["status"] == "pending"  # waits its turn: not even claimed
        state["gate"].set()
        await asyncio.gather(a, b)

    go(scenario())
    assert order == [f"start {first['id']}", f"end {first['id']}", f"start {second['id']}", f"end {second['id']}"]
    assert [row_of(conn, r["id"])["status"] for r in (first, second)] == ["dispatched", "dispatched"]


def test_the_lane_is_free_once_the_run_is_dispatched(conn, dispatcher, bot_runner):
    automation = make(conn)
    first, second = pending(conn, automation, T0 + 60_000), pending(conn, automation, T0 + 120_000)
    # `send` returns when the chat took the prompt; the agent's turn is nobody's wait inside the lane.

    async def both():
        await asyncio.gather(dispatcher.launch(first["id"]), dispatcher.launch(second["id"]))

    go(both())
    assert [row_of(conn, r["id"])["status"] for r in (first, second)] == ["dispatched", "dispatched"]
    assert dispatcher._lanes == {}


def test_lanes_independent(conn, dispatcher, bot_runner):
    one, two = make(conn), make(conn, id="a2", name="Other")
    run_one, run_two = pending(conn, one), pending(conn, two)
    state = {}
    started: list[str] = []

    async def hold(run_row, gate):
        started.append(run_row["automation_id"])
        if run_row["automation_id"] == "a1":
            await state["gate"].wait()
        return Sent("s", "m")

    bot_runner.behavior = hold

    async def scenario():
        state["gate"] = asyncio.Event()
        a = asyncio.create_task(dispatcher.launch(run_one["id"]))
        await settle()
        b = asyncio.create_task(dispatcher.launch(run_two["id"]))
        await b
        assert started == ["a1", "a2"]
        assert row_of(conn, run_two["id"])["status"] == "dispatched"
        assert row_of(conn, run_one["id"])["status"] == "dispatching"
        state["gate"].set()
        await a

    go(scenario())


# --- stopping ----------------------------------------------------------------------------------------------


def test_aclose_cancels_the_launches_that_have_not_happened_and_writes_nothing(conn, dispatcher, bot_runner, notices):
    automation = make(conn)
    first, second = pending(conn, automation, T0 + 60_000), pending(conn, automation, T0 + 120_000)
    state = {}

    async def hold(run_row, gate):
        await state["never"].wait()
        return Sent("s", "m")

    bot_runner.behavior = hold

    async def scenario():
        state["never"] = asyncio.Event()
        a = asyncio.create_task(dispatcher.launch(first["id"]))
        await settle()
        b = asyncio.create_task(dispatcher.launch(second["id"]))  # waiting in the lane
        await settle()
        await dispatcher.aclose()
        results = await asyncio.gather(a, b, return_exceptions=True)
        assert all(isinstance(r, asyncio.CancelledError) for r in results)
        with pytest.raises(LaunchWithdrawn):
            bot_runner.gates[0].check()

    go(scenario())
    # As the Orca leaves them: the recovery of the next start settles both.
    assert row_of(conn, first["id"])["status"] == "dispatching" and row_of(conn, first["id"])["error"] is None
    assert row_of(conn, second["id"])["status"] == "pending"
    assert notices.not_launched_calls == []


def test_aclose_during_the_precheck_kills_it_and_leaves_the_run(conn, dispatcher, bot_runner, monkeypatch):
    run = pending(conn, make(conn, precheck={"command": "sleep 999", "timeoutSeconds": 30}))
    seen = {}

    async def hung(command, *, cwd, clock):
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            seen["cancelled"] = True
            raise

    monkeypatch.setattr(precheck, "run", hung)

    async def scenario():
        task = asyncio.create_task(dispatcher.launch(run["id"]))
        await settle()
        await dispatcher.aclose()
        [outcome] = await asyncio.gather(task, return_exceptions=True)
        assert isinstance(outcome, asyncio.CancelledError)

    go(scenario())
    assert seen["cancelled"] is True
    assert row_of(conn, run["id"])["status"] == "dispatching" and bot_runner.sent == []


def test_aclose_after_the_chat_took_the_prompt_leaves_the_run_too(conn, dispatcher, bot_runner, notices):
    run = pending(conn, make(conn))

    async def took_it(run_row, gate):
        gate.accept(Sent("s-1", "m-1"))
        await asyncio.Event().wait()

    bot_runner.behavior = took_it

    async def scenario():
        task = asyncio.create_task(dispatcher.launch(run["id"]))
        await settle()
        await dispatcher.aclose()
        await asyncio.gather(task, return_exceptions=True)

    go(scenario())
    done = row_of(conn, run["id"])
    assert (done["status"], done["dispatched_at"]) == ("dispatching", None) and notices.not_launched_calls == []


# --- cancel ----------------------------------------------------------------------------------------------


def test_cancel_rules(conn, dispatcher):
    automation = make(conn)
    for at, status in ((T0 + 60_000, "pending"), (T0 + 120_000, "dispatching")):
        run = pending(conn, automation, at)
        store.update_run(conn, run["id"], {"status": status}, now=T0)
        with pytest.raises(dispatch.RunStillStarting) as refused:
            go(dispatcher.cancel("a1", run["id"]))
        assert str(refused.value) == texts.RUN_STILL_STARTING
        assert row_of(conn, run["id"])["status"] == status
    live = pending(conn, automation, T0 + 1_000_000)
    store.update_run(conn, live["id"], {"status": "dispatched"}, now=T0)
    cancelled = go(dispatcher.cancel("a1", live["id"]))
    assert (cancelled["status"], cancelled["error"], cancelled["error_code"]) == (
        "dispatch_failed", texts.RUN_CANCELLED, "runCancelled",
    )
    assert row_of(conn, live["id"]) == cancelled
    done = pending(conn, automation, T0 + 2_000_000)
    store.update_run(conn, done["id"], {"status": "completed"}, now=T0)
    assert go(dispatcher.cancel("a1", done["id"]))["status"] == "completed"
    # A run of another automation, or none, is not found.
    with pytest.raises(store.RunNotFound):
        go(dispatcher.cancel("a2", live["id"]))
    with pytest.raises(store.RunNotFound):
        go(dispatcher.cancel("a1", "no-such-run"))


def test_a_late_result_does_not_undo_a_cancel(conn, dispatcher):
    run = pending(conn, make(conn))
    store.update_run(conn, run["id"], {"status": "dispatched"}, now=T0)
    go(dispatcher.cancel("a1", run["id"]))
    late = store.update_run(conn, run["id"], {"status": "completed", "error": None}, now=T0 + 1)
    assert (late["status"], late["error"]) == ("dispatch_failed", texts.RUN_CANCELLED)


# --- the gate and the pieces -----------------------------------------------------------------------------


def test_gate_withdraw_closes_it_for_good():
    waiting = {"on": True}
    gate = Gate(lambda: waiting["on"])
    assert gate.open() is True
    gate.check()
    gate.withdraw()
    assert gate.open() is False
    waiting["on"] = True
    assert gate.open() is False
    with pytest.raises(LaunchWithdrawn, match=texts.LAUNCH_WITHDRAWN):
        gate.check()


def test_gate_closes_when_the_run_stops_waiting_and_a_throw_counts_as_closed():
    waiting = {"on": True}
    gate = Gate(lambda: waiting["on"])
    waiting["on"] = False
    assert gate.open() is False
    with pytest.raises(LaunchWithdrawn):
        gate.check()

    def broken() -> bool:
        raise RuntimeError

    assert Gate(broken).open() is False


def test_gate_accept_is_remembered_and_cannot_follow_a_withdrawal():
    sent = Sent("s", "m")
    taken = Gate(lambda: True)
    assert taken.accepted is False and taken.sent is None
    taken.accept(sent)
    assert taken.accepted is True and taken.sent == sent
    taken.accept()  # the first one stays
    assert taken.sent == sent
    withdrawn = Gate(lambda: True)
    withdrawn.withdraw()
    withdrawn.accept(sent)
    assert withdrawn.accepted is False


def test_refusal_and_target_carry_what_the_callers_read(tmp_path):
    refusal = Refusal("botPaused", "Fixer is paused")
    assert (refusal.code, refusal.message, str(refusal)) == ("botPaused", "Fixer is paused", "Fixer is paused")
    target = Target(cwd=tmp_path, kind="project", project_id=3)
    assert (target.bot_id, target.runs_in, target.project_id) == (None, None, 3)
    assert target == Target(cwd=tmp_path, kind="project", project_id=3)
    assert target != Target(cwd=tmp_path, kind="project", project_id=4)


def test_the_limits_are_the_ones_of_the_reference():
    assert dispatch.SEND_LIMIT_S == 120 and precheck.EXIT_MARGIN_S == 15
