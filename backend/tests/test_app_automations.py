"""The automations in the app: the engine is built with the bots, fed with the events of the sessions, run as a task
only when the scheduler is on, and closed before the bot service. The runtime methods answer either way."""

import asyncio
import time
from contextlib import closing

import pytest
from fastapi.testclient import TestClient

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory
from claudio_maestro.app import create_app
from claudio_maestro.automations import texts
from claudio_maestro.automations.engine import AutomationEngine
from claudio_maestro.config import Settings
from claudio_maestro.runtime_rpc import methods
from claudio_maestro.runtime_rpc.protocol import PersonCaller, RpcError

BACKEND_URL = "http://127.0.0.1:6660"
HEADERS = {"origin": "http://localhost:6600", "x-maestro": "1"}


def make_app(home, data_dir, *, automations: bool):
    return create_app(
        settings=Settings(home_dir=home, data_dir=data_dir, automations=automations),
        agent_factory=FakeAgentFactory(),
    )


def wait_for(predicate, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def test_the_app_builds_the_engine_with_the_bots(home, data_dir):
    app = make_app(home, data_dir, automations=False)
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS):
        engine = app.state.automation_engine
        assert isinstance(engine, AutomationEngine)
        assert app.state.automations is engine.service
        assert app.state.bots.before_delete == engine.service.delete_for_bot
        # The runner took the bot service's hook before `start`: the bots' own turns reach it.
        assert app.state.bots.on_run_turn_end == engine.bot_runner.on_run_turn_end


def spy_on_run(monkeypatch) -> list[int]:
    """The app makes the task of the scheduler by calling `engine.run()` at startup: a call is the whole proof that it
    was asked for, with no waiting to see whether something happens."""
    calls: list[int] = []

    def run(self):
        calls.append(1)
        return asyncio.sleep(0)

    monkeypatch.setattr(AutomationEngine, "run", run)
    return calls


def test_the_scheduler_runs_only_when_the_app_is_told_to(home, data_dir, tmp_path, monkeypatch):
    calls = spy_on_run(monkeypatch)
    off = make_app(home, data_dir, automations=False)
    with TestClient(off, base_url=BACKEND_URL, headers=HEADERS):
        assert calls == []
    assert off.state.automation_engine.scheduler._started is False
    on = make_app(home, tmp_path / "data-on", automations=True)
    with TestClient(on, base_url=BACKEND_URL, headers=HEADERS):
        assert calls == [1]


def test_run_now_is_refused_with_the_scheduler_off_and_the_rest_works(home, data_dir):
    app = make_app(home, data_dir, automations=False)
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS) as api:
        folder = data_dir / "alfa"
        folder.mkdir(parents=True)
        with closing(db.connect(app.state.settings.db_path)) as conn, conn:
            conn.execute(
                "INSERT INTO projects (name, path, color, position, created_at) VALUES ('alfa', ?, '#fff', 0, 0)",
                (str(folder),),
            )
        context = methods.MethodContext(PersonCaller(), app.state, "rt", app.state.settings.db_path)
        params = {"name": "R", "prompt": "p", "rrule": "FREQ=DAILY;BYHOUR=9;BYMINUTE=0",
                  "dtstart": 1_800_000_000_000, "repo": "name:alfa"}
        made = api.portal.call(methods.METHODS["automation.create"], context, params)["automation"]
        with pytest.raises(RpcError) as error:
            api.portal.call(methods.METHODS["automation.runNow"], context, {"id": made["id"]})
        assert (error.value.code, error.value.message) == ("automationsOff", texts.AUTOMATIONS_OFF)
        assert api.portal.call(methods.METHODS["automation.runs"], context, {})["runs"] == []
        assert api.portal.call(methods.METHODS["automation.list"], context, {})["automations"]


def test_the_scheduler_starts_and_stops_with_the_app(home, tmp_path):
    app = make_app(home, tmp_path / "other-data", automations=True)
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS):
        assert wait_for(lambda: app.state.automation_engine.scheduler._started)
        assert app.state.automation_engine.scheduler._stopped is False
    engine = app.state.automation_engine
    assert engine.scheduler._stopped is True and engine.dispatcher._closed is True


def test_the_methods_answer_with_the_scheduler_off(home, data_dir):
    app = make_app(home, data_dir, automations=False)
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS) as api:
        context = methods.MethodContext(PersonCaller(), app.state, "rt", app.state.settings.db_path)
        listing = api.portal.call(methods.METHODS["automation.list"], context, {})
        assert listing == {"automations": [], "firedWaits": []}


def test_the_events_of_the_sessions_reach_the_engine(home, data_dir):
    app = make_app(home, data_dir, automations=False)
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS):
        seen: list[dict] = []
        app.state.automation_engine.on_session_event = seen.append
        event = {"session_id": "s1", "seq": 1, "type": "turn.result", "data": {}}
        app.state.sessions._publish(event)
        assert seen == [event]


def test_a_change_is_told_to_the_screens(home, data_dir):
    app = make_app(home, data_dir, automations=False)
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS) as api:
        db_path = app.state.settings.db_path
        folder = data_dir / "alfa"
        folder.mkdir(parents=True)
        with closing(db.connect(db_path)) as conn, conn:
            conn.execute(
                "INSERT INTO projects (name, path, color, position, created_at) VALUES ('alfa', ?, '#fff', 0, 0)",
                (str(folder),),
            )
        told: list[dict] = []
        app.state.hub.publish = told.append
        context = methods.MethodContext(PersonCaller(), app.state, "rt", db_path)
        params = {"name": "Revisão", "prompt": "revise", "rrule": "FREQ=DAILY;BYHOUR=9;BYMINUTE=0",
                  "dtstart": 1_800_000_000_000, "repo": "name:alfa"}
        made = api.portal.call(methods.METHODS["automation.create"], context, params)
        assert made["automation"]["name"] == "Revisão"
        assert {"session_id": None, "seq": 0, "type": "automations.changed", "data": {}} in told
