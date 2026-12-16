"""The run of an automation of a project (SPEC 4.6, reference L 8 and G 10): where it goes (the target and its
refusals), the session it opens or reuses (the prompt waits behind a turn in progress), how the end of the turn closes
the run, what a start of the backend finds of a run in flight and the 6 h of watching. Real sessions on a fake agent."""

import itertools
import json
import os
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import anyio
import pytest
from git_helpers import git, git_home, make_repo  # noqa: F401

from claudio_maestro import db, projects
from claudio_maestro.agent.base import AgentError
from claudio_maestro.agent.fake import (
    FakeAgentClient,
    FakeAgentFactory,
    PauseStep,
    init_message,
    result_message,
    status_message,
    text_turn,
)
from claudio_maestro.automations import store, texts
from claudio_maestro.automations.dispatch import (
    Dispatcher,
    Gate,
    LaunchWithdrawn,
    Refusal,
    Sent,
    Target,
)
from claudio_maestro.automations.project_runs import ProjectRunner
from claudio_maestro.bots import turns
from claudio_maestro.projects import Project
from claudio_maestro.sessions import SessionManager, transcript_path

pytestmark = pytest.mark.anyio

T0 = 1_800_000_000_000
HOUR_MS = 3_600_000
WAIT = 5
_ids = itertools.count(1)


async def wait_until(predicate: Callable[[], bool]) -> None:
    with anyio.fail_after(WAIT):
        while not predicate():
            await anyio.sleep(0.005)


class Factory(FakeAgentFactory):
    """A fake agent whose script is told which session it answers (a run may open several)."""

    def __init__(self, answer: Callable[[str, str], list]) -> None:
        super().__init__()
        self.answer = answer

    def __call__(self, options):
        client = FakeAgentClient(
            options, lambda content, sid=options.session_id: self.answer(sid, content),
            self.connect_error, self.server_info,
        )
        self.clients.append(client)
        return client


class FakeTimer:
    def __init__(self) -> None:
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class Env:
    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.db_path = tmp_path / "data" / "maestro.db"
        db.init_db(self.db_path)
        self.folder = tmp_path / "home" / "app"
        self.folder.mkdir(parents=True)
        self.now = T0 + 10_000
        self.replies: list[str] = []  # what the next turns say, in order
        self.pauses: list[PauseStep] = []  # the next turns stop on these, in order
        self.broken: list[bool] = []  # the next turns end with an error
        self.factory = Factory(self._answer)
        self.runner: ProjectRunner | None = None
        self.sessions = self.new_sessions()
        self.project = self.add_project("app", self.folder)
        self.runner = self.new_runner()

    def new_sessions(self) -> SessionManager:
        return SessionManager(
            self.db_path, self._publish, agent_factory=self.factory,
            history_exists=lambda session_id, cwd: any(
                c.options.session_id == session_id and c.sent for c in self.factory.clients
            ),
            default_permission_mode=lambda: None,
        )

    def new_runner(self) -> ProjectRunner:
        self.timers = []  # (delay, call, handle): the timers of the runner, fired by the test
        self.runner = ProjectRunner(self.sessions, self.db_path, clock=lambda: self.now, call_later=self._call_later)
        return self.runner

    def _call_later(self, delay: float, call):
        handle = FakeTimer()
        self.timers.append((delay, call, handle))
        return handle

    def fire_timer(self) -> float:
        """The oldest timer still armed goes off; its delay."""
        delay, call, handle = next(t for t in self.timers if not t[2].cancelled)
        handle.cancelled = True
        call()
        return delay

    def _publish(self, event: dict) -> None:
        if self.runner is not None:
            self.runner.on_session_event(event)

    def _answer(self, session_id: str, content) -> list:
        if self.broken and self.broken.pop(0):
            return [init_message(session_id), status_message(session_id), result_message(
                session_id, subtype="error_during_execution", is_error=True, errors=["boom"],
            )]
        turn = text_turn(session_id, self.replies.pop(0) if self.replies else "Feito.")
        # The init of the process confirms the mode the session was made with, as the real one does.
        turn[0] = init_message(session_id, permission_mode=self.sessions.find_record(session_id).permission_mode)
        if self.pauses:
            return [*turn[:2], self.pauses.pop(0), *turn[2:]]
        return turn

    def add_project(self, name: str, folder: Path, kind: str = "regular", created_at: int = 0) -> Project:
        folder.mkdir(parents=True, exist_ok=True)
        with closing(db.connect(self.db_path)) as conn:
            project_id = conn.execute(
                "INSERT INTO projects (name, path, color, position, created_at, kind)"
                " VALUES (?, ?, '#ff8800', 0, ?, ?)", (name, str(folder), created_at, kind),
            ).lastrowid
            conn.commit()
            return projects.get_project(conn, project_id)

    def conn(self):
        return db.connect(self.db_path)

    def automation(self, **extra) -> dict:
        row = {
            "id": f"auto-{next(_ids)}", "name": "Faxina", "prompt": "limpe o projeto", "timezone": "UTC",
            "rrule": "* * * * *", "dtstart": T0, "created_at": T0, "next_run_at": T0 + 60_000, "bot_id": None,
            "project_id": self.project.id, **extra,
        }
        with closing(self.conn()) as conn, db.transaction(conn):
            return store.insert_automation(conn, row, now=T0)

    def run_of(self, automation: dict, *, status: str = "dispatching") -> dict:
        with closing(self.conn()) as conn, db.transaction(conn):
            run, _ = store.create_run(
                conn, automation, trigger="scheduled", scheduled_for=T0 + next(_ids), now=T0 + 1_000 + next(_ids),
            )
            return store.update_run(conn, run["id"], {"status": status, "started_at": T0 + 2_000}, now=T0 + 2_000)

    def get_run(self, run_id: str) -> dict:
        with closing(self.conn()) as conn:
            return store.get_run(conn, run_id)

    async def launch(self, automation: dict, run: dict | None = None) -> tuple[dict, Sent]:
        """What the dispatcher does: send the prompt, then write `dispatched`."""
        run = run or self.run_of(automation)
        target = self.runner.resolve(automation)
        sent = await self.runner.send(run, automation, target, Gate(lambda: True))
        self.mark_dispatched(run, sent)
        return run, sent

    def mark_dispatched(self, run: dict, sent: Sent) -> None:
        with closing(self.conn()) as conn, db.transaction(conn):
            store.update_run(
                conn, run["id"], {
                    "status": "dispatched", "session_id": sent.session_id, "message_id": sent.message_id,
                    "dispatched_at": T0 + 3_000,
                }, now=T0 + 3_000,
            )

    async def finished(self, run_id: str) -> dict:
        """The run once something closed it."""
        await wait_until(lambda: self.get_run(run_id)["status"] not in ("dispatching", "dispatched"))
        return self.get_run(run_id)

    def sent_to(self, session_id: str) -> list:
        return [m for c in self.factory.clients if c.options.session_id == session_id for m in c.sent]

    def record(self, session_id: str):
        return self.sessions.find_record(session_id)


@pytest.fixture
async def env(tmp_path: Path):
    environment = Env(tmp_path)
    yield environment
    await environment.runner.aclose()
    await environment.sessions.shutdown()


def refusal_of(runner: ProjectRunner, automation: dict) -> tuple[str, str]:
    with pytest.raises(Refusal) as refused:
        runner.resolve(automation)
    return refused.value.code, refused.value.message


# --- The target -----------------------------------------------------------------------------------------


async def test_target_is_the_project_folder(env):
    target = env.runner.resolve(env.automation())
    assert target == Target(cwd=env.folder, kind="project", project_id=env.project.id)
    assert (target.bot_id, target.runs_in) == (None, None)


async def test_refuses_bot_and_scratch_projects(env):
    bot_project = env.add_project("bot", env.tmp_path / "bots" / "ada", kind="bot")
    with closing(env.conn()) as conn:
        scratch = projects.ensure_scratch_project(conn, env.tmp_path / "data")
    gone = ("projectMissing", texts.PROJECT_GONE)
    assert refusal_of(env.runner, env.automation(project_id=bot_project.id)) == gone
    assert refusal_of(env.runner, env.automation(project_id=scratch.id)) == gone
    # No project at all.
    assert refusal_of(env.runner, env.automation(project_id=None)) == gone
    # A project whose folder is gone cannot open a session either.
    env.folder.rmdir()
    assert refusal_of(env.runner, env.automation()) == gone


async def test_removing_the_project_removes_its_automations(env):
    automation = env.automation()
    run = env.run_of(automation)
    with closing(env.conn()) as conn, db.transaction(conn):
        projects.delete_project(conn, env.project.id)
    with closing(env.conn()) as conn:
        assert store.get_automation(conn, automation["id"]) is None
        assert store.get_run(conn, run["id"]) is None


async def test_an_automation_moved_to_a_project_made_after_it_keeps_running(env):
    """The automation may be pointed at another project (`PATCH` with repo or workspace): that project can be newer
    than the automation. Only the foreign key guards against a reused id, so age says nothing."""
    automation = env.automation(created_at=T0)
    newer = env.add_project("newer", env.tmp_path / "home" / "newer", created_at=T0 // 1000 + 1_000)
    target = env.runner.resolve({**automation, "project_id": newer.id})
    assert target == Target(cwd=Path(newer.path), kind="project", project_id=newer.id)


async def test_workspace_outside_project_refused(env):
    other = env.add_project("other", env.tmp_path / "home" / "other")
    outside = env.tmp_path / "outside"
    outside.mkdir()
    (env.folder / "inside").mkdir()
    os.symlink(outside, env.folder / "link")
    refused = ("workspaceMissing", texts.WORKSPACE_OTHER_REPO)
    for path in (
        str(env.folder / ".." / "other"),  # with `..`
        str(env.folder / "inside" / ".." / ".." / "other"),
        str(env.folder / "link"),  # a link out of the project
        str(outside),
        str(Path(other.path)),  # the folder of another project
        str(env.folder / "inside"),  # a folder of the project that is not a worktree
        "inside",  # relative
        str(env.folder / "nao-existe"),
    ):
        assert refusal_of(env.runner, env.automation(workspace_path=path)) == refused, path


async def test_workspace_is_the_project_or_a_linked_worktree(env, git_home):
    repo = make_repo(env.folder / "repo")
    git(repo, "worktree", "add", "-q", "-b", "feat", str(env.folder / "wt"))
    wt = (env.folder / "wt").resolve()
    # The project folder itself, written another way.
    target = env.runner.resolve(env.automation(workspace_path=str(env.folder) + "/"))
    assert target.cwd == env.folder
    target = env.runner.resolve(env.automation(workspace_path=str(wt)))
    assert (target.cwd, target.project_id) == (wt, env.project.id)


async def test_worktree_inside_the_project_of_a_repository_outside_is_refused(env, git_home):
    repo = make_repo(env.tmp_path / "elsewhere" / "repo")
    git(repo, "worktree", "add", "-q", "-b", "feat", str(env.folder / "wt-out"))
    assert refusal_of(env.runner, env.automation(workspace_path=str(env.folder / "wt-out"))) == (
        "workspaceMissing", texts.WORKSPACE_OTHER_REPO,
    )


# --- A fresh session -----------------------------------------------------------------------------------


async def test_fresh_session_each_run(env):
    env.replies = ["um", "dois"]
    automation = env.automation(model="haiku", effort="low")
    first, sent_1 = await env.launch(automation)
    second, sent_2 = await env.launch(automation)
    assert sent_1.session_id != sent_2.session_id
    # The prompt goes as it was saved, with no preamble and no header, under the id the run fixes.
    assert env.sent_to(sent_1.session_id) == ["limpe o projeto"]
    assert (sent_1.message_id, sent_2.message_id) == tuple(turns.run_message_id(r["id"]) for r in (first, second))
    for run, sent, number in ((first, sent_1, 1), (second, sent_2, 2)):
        record = env.record(sent.session_id)
        assert (record.title, record.title_custom) == (f"Faxina run {number}", True)
        assert (record.project_id, record.cwd, record.model, record.effort) == (
            env.project.id, str(env.folder), "haiku", "low",
        )
        assert env.get_run(run["id"])["title"] == f"Faxina run {number}"


async def test_session_options_default_to_the_preferences(env):
    with closing(env.conn()) as conn:
        conn.execute(
            "INSERT INTO app_state (key, value) VALUES ('preferences', ?)",
            (json.dumps({"new_session_model": "sonnet", "new_session_effort": "high", "new_session_mode": "plan"}),),
        )
    _, sent = await env.launch(env.automation())
    record = env.record(sent.session_id)
    assert (record.model, record.effort, record.permission_mode) == ("sonnet", "high", "plan")


async def test_a_run_in_a_worktree_opens_the_session_there(env, git_home):
    repo = make_repo(env.folder / "repo")
    git(repo, "worktree", "add", "-q", "-b", "feat", str(env.folder / "wt"))
    wt = (env.folder / "wt").resolve()
    _, sent = await env.launch(env.automation(workspace_path=str(wt)))
    record = env.record(sent.session_id)
    assert (record.cwd, record.worktree_path) == (str(wt), str(wt))


# --- The end of the turn ----------------------------------------------------------------------------------


async def test_completes_with_last_output(env):
    env.replies = ["Dois arquivos removidos."]
    run, sent = await env.launch(env.automation())
    final = await env.finished(run["id"])
    assert (final["status"], final["output_snapshot"], final["error"]) == ("completed", "Dois arquivos removidos.", None)
    assert (final["session_id"], final["message_id"]) == (sent.session_id, sent.message_id)


async def test_interrupted_fails(env):
    env.broken = [True]
    run, _ = await env.launch(env.automation())
    final = await env.finished(run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", texts.AGENT_INTERRUPTED, "agentInterrupted",
    )
    assert final["output_snapshot"] is None


async def test_interrupting_the_turn_fails_the_run(env):
    pause = PauseStep()
    env.pauses = [pause]
    run, sent = await env.launch(env.automation())
    await pause.reached.wait()
    assert await env.sessions.interrupt_turn(sent.session_id)
    final = await env.finished(run["id"])
    assert (final["status"], final["error"]) == ("dispatch_failed", texts.AGENT_INTERRUPTED)


@pytest.mark.parametrize(("state", "text", "code"), [
    ("closed", texts.AGENT_NO_COMPLETION, "agentNoCompletion"),
    ("error", texts.AGENT_INTERRUPTED, "agentInterrupted"),
])
async def test_a_session_that_ends_without_a_result_fails_the_run(env, state, text, code):
    pause = PauseStep()
    env.pauses = [pause]
    run, sent = await env.launch(env.automation())
    await pause.reached.wait()
    env.runner.on_session_event({"type": "session.state", "session_id": sent.session_id, "data": {"state": state}})
    final = await env.finished(run["id"])
    assert (final["status"], final["error"], final["error_code"]) == ("dispatch_failed", text, code)
    pause.release.set()


async def test_a_turn_of_the_person_does_not_end_the_run(env):
    pause = PauseStep()
    env.pauses = [pause]
    run, sent = await env.launch(env.automation())
    await pause.reached.wait()
    # The result of a turn that answered another message (not the prompt of the run) closes nothing.
    env.runner.on_session_event({
        "type": "turn.result", "session_id": sent.session_id, "data": {"is_error": False, "message_ids": ["other"]},
    })
    await env.runner.settled()
    assert env.get_run(run["id"])["status"] == "dispatched"
    pause.release.set()
    assert (await env.finished(run["id"]))["status"] == "completed"


async def test_events_of_other_sessions_are_ignored(env):
    env.runner.on_session_event({"type": "turn.result", "session_id": "nobody", "data": {"message_ids": []}})
    env.runner.on_session_event({"type": "turn.result", "data": {}})
    env.runner.on_session_event({"type": "item.upsert", "session_id": "nobody", "data": {}})
    await env.runner.settled()


async def test_the_turn_can_end_before_the_dispatcher_writes_dispatched(env):
    """The dispatcher writes `dispatched` when the send returns; a quick turn may be over by then. The run is
    closed all the same and the dispatcher's write leaves it be (a settled run stays settled)."""
    env.replies = ["Pronto."]

    class Slow:
        def resolve(self, automation):
            return env.runner.resolve(automation)

        async def send(self, run, automation, target, gate):
            sent = await env.runner.send(run, automation, target, gate)
            await wait_until(lambda: env.get_run(run["id"])["status"] == "completed")
            return sent

    class Bots:
        def resolve(self, automation):
            raise AssertionError

    class Notices:
        def refused(self, *args): ...
        def not_launched(self, *args, **kwargs): ...
        def could_not_finish(self, *args): ...

    dispatcher = Dispatcher(
        env.db_path, bot_runner=Bots(), project_runner=Slow(), notices=Notices(), clock=lambda: T0 + 5_000,
    )
    automation = env.automation()
    with closing(env.conn()) as conn, db.transaction(conn):
        run, _ = store.create_run(conn, automation, trigger="manual", scheduled_for=T0 + 1, now=T0 + 1_000)
    await dispatcher.launch(run["id"])
    final = env.get_run(run["id"])
    assert (final["status"], final["output_snapshot"], final["error"]) == ("completed", "Pronto.", None)
    assert final["session_id"] is not None and final["message_id"] == turns.run_message_id(run["id"])
    assert final["dispatched_at"] is not None
    await dispatcher.aclose()


# --- Reusing the session -----------------------------------------------------------------------------------


async def test_reuse_session_continues_the_conversation_of_the_last_run(env):
    env.replies = ["um", "dois"]
    automation = env.automation(reuse_session=True)
    first, sent_1 = await env.launch(automation)
    await env.finished(first["id"])
    second, sent_2 = await env.launch(automation)
    assert sent_2.session_id == sent_1.session_id
    final = await env.finished(second["id"])
    assert (final["status"], final["output_snapshot"]) == ("completed", "dois")
    assert env.sent_to(sent_1.session_id) == ["limpe o projeto", "limpe o projeto"]
    # The conversation keeps the title of the run that opened it.
    assert env.record(sent_1.session_id).title == "Faxina run 1"


async def test_reuse_session_off_never_reuses(env):
    automation = env.automation()
    first, sent_1 = await env.launch(automation)
    await env.finished(first["id"])
    _, sent_2 = await env.launch(automation)
    assert sent_2.session_id != sent_1.session_id


async def test_reuse_queues_on_busy_session(env):
    env.replies = ["um", "da pessoa", "dois"]
    automation = env.automation(reuse_session=True)
    first, sent_1 = await env.launch(automation)
    await env.finished(first["id"])
    session_id = sent_1.session_id
    await wait_until(lambda: env.sessions.get(session_id).state == "idle")
    # The person is in the middle of a turn of their own.
    person = PauseStep()
    env.pauses = [person]
    await env.sessions.send(session_id, "uma pergunta")
    await person.reached.wait()

    second, sent_2 = await env.launch(automation)
    assert sent_2.session_id == session_id
    # The prompt waits: it never joins the turn in progress. The chat took it (the gate was accepted).
    assert env.sent_to(session_id) == ["limpe o projeto", "uma pergunta"]
    assert env.get_run(second["id"])["status"] == "dispatched"

    person.release.set()
    final = await env.finished(second["id"])
    assert env.sent_to(session_id) == ["limpe o projeto", "uma pergunta", "limpe o projeto"]
    # The turn of the person did not close the run; its own turn did, with its own words.
    assert (final["status"], final["output_snapshot"]) == ("completed", "dois")


async def test_a_queued_prompt_is_accepted_before_it_goes(env):
    automation = env.automation(reuse_session=True)
    first, sent_1 = await env.launch(automation)
    await env.finished(first["id"])
    await wait_until(lambda: env.sessions.get(sent_1.session_id).state == "idle")
    person = PauseStep()
    env.pauses = [person]
    await env.sessions.send(sent_1.session_id, "uma pergunta")
    await person.reached.wait()
    gate = Gate(lambda: True)
    run = env.run_of(automation)
    sent = await env.runner.send(run, automation, env.runner.resolve(automation), gate)
    assert gate.accepted and gate.sent == sent
    person.release.set()


async def test_queued_prompts_go_one_turn_at_a_time_in_order(env):
    env.replies = ["um", "da pessoa", "dois", "três"]
    automation = env.automation(reuse_session=True)
    first, sent_1 = await env.launch(automation)
    await env.finished(first["id"])
    session_id = sent_1.session_id
    await wait_until(lambda: env.sessions.get(session_id).state == "idle")
    person = PauseStep()
    env.pauses = [person]
    await env.sessions.send(session_id, "uma pergunta")
    await person.reached.wait()
    # Two runs that found the same session before either was written `dispatched`.
    runs = [env.run_of(automation), env.run_of(automation)]
    for run in runs:
        sent = await env.runner.send(run, automation, env.runner.resolve(automation), Gate(lambda: True))
        assert sent.session_id == session_id
    assert env.sent_to(session_id) == ["limpe o projeto", "uma pergunta"]
    person.release.set()
    assert (await env.finished(runs[0]["id"]))["output_snapshot"] == "dois"
    assert (await env.finished(runs[1]["id"]))["output_snapshot"] == "três"


async def test_reuse_skips_a_session_with_a_run_in_flight(env):
    pause = PauseStep()
    env.pauses = [pause]
    automation = env.automation(reuse_session=True)
    first, sent_1 = await env.launch(automation)
    await pause.reached.wait()
    # The newest run of that session has not completed: the session counts through it, and it is not free.
    _, sent_2 = await env.launch(automation)
    assert sent_2.session_id != sent_1.session_id
    pause.release.set()


async def test_a_queued_prompt_of_a_cancelled_run_never_goes(env):
    automation = env.automation(reuse_session=True)
    first, sent_1 = await env.launch(automation)
    await env.finished(first["id"])
    await wait_until(lambda: env.sessions.get(sent_1.session_id).state == "idle")
    person = PauseStep()
    env.pauses = [person]
    await env.sessions.send(sent_1.session_id, "uma pergunta")
    await person.reached.wait()
    second, _ = await env.launch(automation)
    with closing(env.conn()) as conn, db.transaction(conn):
        store.update_run(
            conn, second["id"], {"status": "dispatch_failed", "error": texts.RUN_CANCELLED}, now=T0 + 9_000,
        )
    person.release.set()
    await wait_until(lambda: env.sessions.get(sent_1.session_id).state == "idle")
    await env.runner.settled()
    assert env.sent_to(sent_1.session_id) == ["limpe o projeto", "uma pergunta"]
    assert env.get_run(second["id"])["status"] == "dispatch_failed"


async def test_reuse_skips_other_workspace(env, git_home):
    repo = make_repo(env.folder / "repo")
    git(repo, "worktree", "add", "-q", "-b", "feat", str(env.folder / "wt"))
    wt = (env.folder / "wt").resolve()
    automation = env.automation(reuse_session=True, workspace_path=str(wt))
    first, sent_1 = await env.launch(automation)
    await env.finished(first["id"])
    # Same workspace: reused. Another one (the automation now runs in the project folder): a new session.
    again, sent_again = await env.launch(automation)
    assert sent_again.session_id == sent_1.session_id
    await env.finished(again["id"])
    with closing(env.conn()) as conn, db.transaction(conn):
        moved = store.update_automation(conn, automation["id"], {"workspace_path": None}, now=T0 + 8_000)
    _, sent_2 = await env.launch(moved)
    assert sent_2.session_id != sent_1.session_id
    assert env.record(sent_2.session_id).cwd == str(env.folder)


async def test_reuse_skips_a_session_that_is_not_there_to_continue(env):
    automation = env.automation(reuse_session=True)
    first, sent_1 = await env.launch(automation)
    await env.finished(first["id"])
    await wait_until(lambda: env.sessions.get(sent_1.session_id).state == "idle")
    await env.sessions.update(sent_1.session_id, mark="discarded")
    second, sent_2 = await env.launch(automation)
    assert sent_2.session_id != sent_1.session_id
    await env.finished(second["id"])
    # One the person finished is no more reusable either.
    await wait_until(lambda: env.sessions.get(sent_2.session_id).state == "idle")
    await env.sessions.update(sent_2.session_id, finished=True)
    _, sent_3 = await env.launch(automation)
    assert sent_3.session_id not in (sent_1.session_id, sent_2.session_id)


async def test_reuse_only_after_a_run_that_completed(env):
    env.broken = [True]
    automation = env.automation(reuse_session=True)
    first, sent_1 = await env.launch(automation)
    assert (await env.finished(first["id"]))["status"] == "dispatch_failed"
    _, sent_2 = await env.launch(automation)
    assert sent_2.session_id != sent_1.session_id


# --- The gate ---------------------------------------------------------------------------------------------


async def test_a_withdrawn_gate_sends_nothing(env):
    automation = env.automation()
    gate = Gate(lambda: False)
    with pytest.raises(LaunchWithdrawn):
        await env.runner.send(env.run_of(automation), automation, env.runner.resolve(automation), gate)
    assert env.factory.clients == []
    with closing(env.conn()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0


async def test_a_gate_that_closes_after_the_session_was_made_discards_it(env):
    automation = env.automation()
    looks = itertools.count()
    gate = Gate(lambda: next(looks) < 1)  # open for the first look only
    with pytest.raises(LaunchWithdrawn):
        await env.runner.send(env.run_of(automation), automation, env.runner.resolve(automation), gate)
    assert all(not client.sent for client in env.factory.clients)
    with closing(env.conn()) as conn:
        rows = conn.execute("SELECT mark FROM sessions").fetchall()
    assert [row["mark"] for row in rows] == ["discarded"]


async def test_a_session_that_refuses_the_prompt_fails_the_send_and_is_discarded(env):
    env.factory.connect_error = AgentError("sem rede")
    automation = env.automation()
    run = env.run_of(automation)
    gate = Gate(lambda: True)
    with pytest.raises(Exception, match="."):
        await env.runner.send(run, automation, env.runner.resolve(automation), gate)
    assert not gate.accepted
    with closing(env.conn()) as conn:
        assert [row["mark"] for row in conn.execute("SELECT mark FROM sessions")] == ["discarded"]


# --- A start of the backend --------------------------------------------------------------------------------


def write_transcript(env, session_id: str, *entries: dict) -> None:
    path = transcript_path(env.record(session_id))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(entry) + "\n" for entry in entries))


def user(text: str, uuid: str | None = None) -> dict:
    entry = {"type": "user", "message": {"role": "user", "content": text}}
    return {**entry, "uuid": uuid} if uuid else entry


def reply(text: str = "feito") -> dict:
    return {"type": "assistant", "message": {
        "role": "assistant", "model": "x", "stop_reason": "end_turn", "content": [{"type": "text", "text": text}],
    }}


TOOL = {"type": "assistant", "message": {
    "role": "assistant", "model": "x", "stop_reason": "tool_use",
    "content": [{"type": "tool_use", "id": "t", "name": "Bash", "input": {}}],
}}


async def left_dispatched(env, *, automation: dict | None = None) -> tuple[dict, dict, str]:
    """A run of this process that the backend then stopped under: a session not in memory any more."""
    automation = automation or env.automation()
    run, sent = await env.launch(automation)
    await env.finished(run["id"])
    await wait_until(lambda: env.sessions.get(sent.session_id).state == "idle")
    with closing(env.conn()) as conn, db.transaction(conn):
        # A final run never reopens through the store: put it back as the last process left it.
        conn.execute(
            "UPDATE automation_runs SET status = 'dispatched', output_snapshot = NULL, error = NULL, error_code = NULL"
            " WHERE id = ?", (run["id"],),
        )
        run = store.get_run(conn, run["id"])
    return run, automation, sent.session_id


async def restarted(env) -> ProjectRunner:
    """The backend again: a runner that remembers nothing, and sessions that are not in memory."""
    await env.runner.aclose()
    await env.sessions.shutdown()
    env.sessions = env.new_sessions()
    return env.new_runner()


async def test_restart_closes_a_run_whose_turn_ended_in_the_transcript(env, monkeypatch):
    run, automation, session_id = await left_dispatched(env)
    write_transcript(env, session_id, user("limpe o projeto", turns.run_message_id(run["id"])), reply("Tudo limpo."))
    runner = await restarted(env)

    async def words(sid):
        return {"text": "Tudo limpo.", "asked": False, "interrupted": False}

    monkeypatch.setattr(env.sessions, "read_final_words", words)
    await runner.recover(env.get_run(run["id"]), automation)
    final = env.get_run(run["id"])
    assert (final["status"], final["output_snapshot"], final["error"]) == ("completed", "Tudo limpo.", None)


async def test_restart_fails_a_run_with_no_readable_end(env):
    run, automation, session_id = await left_dispatched(env)
    write_transcript(env, session_id, user("limpe o projeto", turns.run_message_id(run["id"])), TOOL)
    runner = await restarted(env)
    await runner.recover(env.get_run(run["id"]), automation)
    final = env.get_run(run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", texts.STRANDED_BEFORE_RESULT, "strandedBeforeResult",
    )
    # No transcript at all: nothing to read either.
    run, automation, session_id = await left_dispatched(env)
    transcript_path(env.record(session_id)).unlink(missing_ok=True)
    runner = await restarted(env)
    await runner.recover(env.get_run(run["id"]), automation)
    assert env.get_run(run["id"])["error"] == texts.STRANDED_BEFORE_RESULT


async def test_restart_does_not_take_the_end_of_another_turn_for_the_run(env):
    """The prompt was queued behind a turn when the backend stopped: it never reached the transcript, whose last turn
    ended (a turn of the person) and says nothing about the run."""
    run, automation, session_id = await left_dispatched(env)
    write_transcript(env, session_id, user("uma pergunta"), reply("outra coisa"))
    runner = await restarted(env)
    await runner.recover(env.get_run(run["id"]), automation)
    final = env.get_run(run["id"])
    assert (final["status"], final["error"], final["output_snapshot"]) == (
        "dispatch_failed", texts.STRANDED_BEFORE_RESULT, None,
    )


async def test_restart_finds_the_prompt_by_its_words_when_the_transcript_has_no_id(env, monkeypatch):
    run, automation, session_id = await left_dispatched(env)
    write_transcript(env, session_id, user("limpe o projeto"), reply("Tudo limpo."))
    runner = await restarted(env)

    async def words(sid):
        return {"text": "Tudo limpo.", "asked": False, "interrupted": False}

    monkeypatch.setattr(env.sessions, "read_final_words", words)
    await runner.recover(env.get_run(run["id"]), automation)
    assert env.get_run(run["id"])["status"] == "completed"


async def test_restart_does_not_take_the_prompt_of_another_run_for_this_one(env):
    """Two runs with the same words: the prompt of the second was lost (it waited in the queue), and the last prompt of
    the transcript, with the same words, is the first run's. It has an id, and it is not this run's."""
    automation = env.automation()
    first, sent_1 = await env.launch(automation)
    await env.finished(first["id"])
    second, sent_2 = await env.launch(automation)
    await env.finished(second["id"])
    await wait_until(lambda: env.sessions.get(sent_2.session_id).state == "idle")
    with closing(env.conn()) as conn:
        conn.execute(
            "UPDATE automation_runs SET status = 'dispatched', output_snapshot = NULL, error = NULL, error_code = NULL"
            " WHERE id = ?", (second["id"],),
        )
    # Both runs used one conversation here: only the first one's prompt is in it.
    with closing(env.conn()) as conn:
        conn.execute("UPDATE automation_runs SET session_id = ? WHERE id = ?", (sent_1.session_id, second["id"]))
    write_transcript(env, sent_1.session_id, user("limpe o projeto", sent_1.message_id), reply("feito"))
    runner = await restarted(env)
    await runner.recover(env.get_run(second["id"]), automation)
    final = env.get_run(second["id"])
    assert (final["status"], final["error"]) == ("dispatch_failed", texts.STRANDED_BEFORE_RESULT)


async def test_restart_fails_a_run_that_has_no_session(env):
    automation = env.automation()
    run = env.run_of(automation, status="dispatched")
    await env.runner.recover(run, automation)
    final = env.get_run(run["id"])
    assert (final["status"], final["error"]) == ("dispatch_failed", texts.STRANDED_BEFORE_RESULT)


async def test_restart_leaves_a_turn_still_running_to_end_by_itself(env):
    """The agentd kept the process: the turn goes on and its end comes as usual, to a runner that remembers nothing."""
    pause = PauseStep()
    env.pauses = [pause]
    automation = env.automation()
    run, sent = await env.launch(automation)
    await pause.reached.wait()
    write_transcript(env, sent.session_id, user("limpe o projeto", sent.message_id), TOOL)
    runner = env.new_runner()  # the old one is gone with the old process; the session stays (the agentd holds it)
    await runner.recover(env.get_run(run["id"]), automation)
    assert env.get_run(run["id"])["status"] == "dispatched"
    # The ids of the turn were lost with the process: the end of the turn is the end of the oldest run in flight.
    runner.on_session_event({"type": "turn.result", "session_id": sent.session_id, "data": {"message_ids": []}})
    await runner.settled()
    assert env.get_run(run["id"])["status"] == "completed"
    pause.release.set()


async def test_restart_after_the_limit_of_a_turn_still_running_fails_it(env):
    pause = PauseStep()
    env.pauses = [pause]
    automation = env.automation()
    run, sent = await env.launch(automation)
    await pause.reached.wait()
    write_transcript(env, sent.session_id, user("limpe o projeto", sent.message_id), TOOL)
    runner = env.new_runner()
    env.now = T0 + 3_000 + 6 * HOUR_MS
    await runner.recover(env.get_run(run["id"]), automation)
    final = env.get_run(run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", texts.OBSERVE_TIMED_OUT.format(agent="Claude"), "observeTimedOut",
    )
    pause.release.set()


async def test_recover_ignores_what_is_not_a_run_in_flight(env):
    automation = env.automation()
    run = env.run_of(automation, status="completed")
    await env.runner.recover(run, automation)
    assert env.get_run(run["id"])["status"] == "completed"


# --- Six hours of watching ------------------------------------------------------------------------------


async def test_sweep_fails_the_run_nobody_finished_after_six_hours(env):
    pause = PauseStep()
    env.pauses = [pause]
    run, sent = await env.launch(env.automation())
    await pause.reached.wait()
    await env.runner.sweep(T0 + 3_000 + 6 * HOUR_MS - 1)
    assert env.get_run(run["id"])["status"] == "dispatched"
    await env.runner.sweep(T0 + 3_000 + 6 * HOUR_MS)
    final = env.get_run(run["id"])
    assert (final["status"], final["error"], final["error_code"]) == (
        "dispatch_failed", texts.OBSERVE_TIMED_OUT.format(agent="Claude"), "observeTimedOut",
    )
    # What the turn says later changes nothing.
    pause.release.set()
    await wait_until(lambda: env.sessions.get(sent.session_id).state == "idle")
    await env.runner.settled()
    assert env.get_run(run["id"])["status"] == "dispatch_failed"


async def test_sweep_drops_a_queued_prompt_that_waited_too_long(env):
    automation = env.automation(reuse_session=True)
    first, sent_1 = await env.launch(automation)
    await env.finished(first["id"])
    await wait_until(lambda: env.sessions.get(sent_1.session_id).state == "idle")
    person = PauseStep()
    env.pauses = [person]
    await env.sessions.send(sent_1.session_id, "uma pergunta")
    await person.reached.wait()
    second, _ = await env.launch(automation)
    await env.runner.sweep(T0 + 3_000 + 6 * HOUR_MS)
    assert env.get_run(second["id"])["error"] == texts.OBSERVE_TIMED_OUT.format(agent="Claude")
    person.release.set()
    await wait_until(lambda: env.sessions.get(sent_1.session_id).state == "idle")
    await env.runner.settled()
    assert env.sent_to(sent_1.session_id) == ["limpe o projeto", "uma pergunta"]


async def test_sweep_leaves_the_runs_of_bots_alone(env):
    automation = env.automation(project_id=None, bot_id="ada")
    run = env.run_of(automation, status="dispatched")
    await env.runner.sweep(T0 + 100 * HOUR_MS)
    assert env.get_run(run["id"])["status"] == "dispatched"


# --- A hold that ends with no event of the session ---------------------------------------------------------


async def idle_reusable(env):
    """A completed run whose session is idle and reusable, and its automation."""
    automation = env.automation(reuse_session=True)
    first, sent = await env.launch(automation)
    await env.finished(first["id"])
    await wait_until(lambda: env.sessions.get(sent.session_id).state == "idle")
    return automation, sent.session_id


async def test_a_prompt_held_by_the_usage_limit_goes_when_the_limit_ends(env):
    env.replies = ["um", "dois"]
    automation, session_id = await idle_reusable(env)
    session = env.sessions.get(session_id)
    session.usage_limited = True
    session.usage_resets_at = session._wall_clock() + 100
    second, sent = await env.launch(automation)
    assert sent.session_id == session_id
    assert env.sent_to(session_id) == ["limpe o projeto"]
    # A timer was armed for the end of the limit (and a slack), no sleeping: the test fires it.
    [(delay, _, _)] = [t for t in env.timers if not t[2].cancelled]
    assert 100 <= delay <= 102
    session.usage_resets_at = session._wall_clock() - 1  # the limit is over
    env.fire_timer()
    final = await env.finished(second["id"])
    assert (final["status"], final["output_snapshot"]) == ("completed", "dois")
    assert env.sent_to(session_id) == ["limpe o projeto", "limpe o projeto"]
    assert [t for t in env.timers if not t[2].cancelled] == []


async def test_a_short_hold_is_looked_at_again_with_a_growing_delay(env):
    env.replies = ["um", "dois"]
    automation, session_id = await idle_reusable(env)
    session = env.sessions.get(session_id)
    session._followup_owed = 1  # a hold that ends with no change of state
    second, _ = await env.launch(automation)
    assert env.sent_to(session_id) == ["limpe o projeto"]
    assert [t[0] for t in env.timers if not t[2].cancelled] == [1.0]
    # Still held when the first look comes: another, twice as far.
    env.fire_timer()
    await wait_until(lambda: len([t for t in env.timers if not t[2].cancelled]) == 1)
    assert [t[0] for t in env.timers if not t[2].cancelled] == [2.0]
    session._followup_owed = 0
    env.fire_timer()
    assert (await env.finished(second["id"]))["output_snapshot"] == "dois"
    assert [t for t in env.timers if not t[2].cancelled] == []


async def test_a_turn_that_ends_cancels_nothing_it_did_not_arm(env):
    """A hold by a turn in progress arms no timer: its end is an event."""
    automation, session_id = await idle_reusable(env)
    person = PauseStep()
    env.pauses = [person]
    await env.sessions.send(session_id, "uma pergunta")
    await person.reached.wait()
    await env.launch(automation)
    assert [t for t in env.timers if not t[2].cancelled] == []
    person.release.set()


async def test_the_timers_stop_with_the_runner(env):
    automation, session_id = await idle_reusable(env)
    session = env.sessions.get(session_id)
    session._followup_owed = 1
    await env.launch(automation)
    handles = [t[2] for t in env.timers if not t[2].cancelled]
    assert len(handles) == 1
    await env.runner.aclose()
    assert handles[0].cancelled
    session._followup_owed = 0


async def test_a_quick_turn_is_not_lost_before_send_returns(env):
    """The turn ends while `send` still holds the lock of the session: the run is watched from the moment the agent
    has the prompt, so the end is not dropped."""
    env.replies = ["rápido"]
    automation = env.automation()
    run = env.run_of(automation)
    sent = await env.runner.send(run, automation, env.runner.resolve(automation), Gate(lambda: True))
    assert (await env.finished(run["id"]))["output_snapshot"] == "rápido"
    assert (sent.session_id, sent.message_id) == (
        env.get_run(run["id"])["session_id"], env.get_run(run["id"])["message_id"],
    )


async def test_the_end_of_the_turn_is_read_at_the_event(env):
    """What the run takes as its result is what the session said when the turn ended, even if the next prompt of the
    queue has already gone by the time the handler runs."""
    env.replies = ["um", "da pessoa", "dois", "três"]
    automation, session_id = await idle_reusable(env)
    person = PauseStep()
    env.pauses = [person]
    await env.sessions.send(session_id, "uma pergunta")
    await person.reached.wait()
    runs = [env.run_of(automation), env.run_of(automation)]
    for run in runs:
        await env.runner.send(run, automation, env.runner.resolve(automation), Gate(lambda: True))
    person.release.set()
    assert (await env.finished(runs[0]["id"]))["output_snapshot"] == "dois"
    assert (await env.finished(runs[1]["id"]))["output_snapshot"] == "três"


async def test_other_updates_of_the_session_do_not_try_the_queue(env):
    automation, session_id = await idle_reusable(env)
    person = PauseStep()
    env.pauses = [person]
    await env.sessions.send(session_id, "uma pergunta")
    await person.reached.wait()
    await env.launch(automation)
    calls = []
    original = env.sessions.mail_state

    async def counting(sid, **kwargs):
        calls.append(sid)
        return await original(sid, **kwargs)

    env.sessions.mail_state = counting
    env.runner.on_session_event({"type": "session.updated", "session_id": session_id, "data": {"title": "x"}})
    env.runner.on_session_event({"type": "session.state", "session_id": session_id, "data": {"state": "running"}})
    await env.runner.settled()
    assert calls == []
    person.release.set()
