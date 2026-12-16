"""The routines of the bots in the app: the runner is built with the engine, fed with the events of the sessions,
told to close what the last process left open before anything else runs, and "Olhar agora" answers with the
scheduler off (`MAESTRO_AUTOMATIONS=0`: an explicit request, as "Enviar de novo" is). Real app on a fake agent."""

import time
from contextlib import closing

from fastapi.testclient import TestClient

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.app import create_app
from claudio_maestro.bots import background, look_texts
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots.look_runner import LookRunner
from claudio_maestro.bots.routines import RoutinesRunner
from claudio_maestro.bots.tidy_runner import TidyRunner
from claudio_maestro.config import Settings

BACKEND_URL = "http://127.0.0.1:6660"
HEADERS = {"origin": "http://localhost:6600", "x-maestro": "1"}


def make_app(home, data_dir, *, automations: bool, script=None):
    return create_app(
        settings=Settings(home_dir=home, data_dir=data_dir, automations=automations),
        agent_factory=FakeAgentFactory(script=script),
    )


def wait_for(predicate, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def runs_of(app, bot_id: str) -> list[dict]:
    with closing(db.connect(app.state.settings.db_path)) as conn:
        return routines.background_runs(conn, bot_id, "look")


def test_the_app_builds_the_routines_with_the_engine(home, data_dir):
    app = make_app(home, data_dir, automations=False)
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS):
        runner = app.state.routines
        assert isinstance(runner, RoutinesRunner) and runner is app.state.automation_engine.routines
        assert isinstance(runner.look, LookRunner) and isinstance(runner.tidy, TidyRunner)


def test_the_events_of_the_sessions_reach_the_routines(home, data_dir):
    app = make_app(home, data_dir, automations=False)
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS):
        seen: list[dict] = []
        app.state.routines.on_session_event = seen.append
        event = {"session_id": "s1", "seq": 1, "type": "turn.result", "data": {}}
        app.state.sessions._publish(event)
        assert seen == [event]


def test_the_start_closes_what_the_last_process_left_open_with_the_scheduler_off(home, data_dir, monkeypatch):
    calls: list[tuple] = []

    async def close_abandoned(service, now):
        calls.append((service, now))

    monkeypatch.setattr(background, "close_abandoned", close_abandoned)
    before = int(time.time() * 1000)
    app = make_app(home, data_dir, automations=False)
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS):
        assert [call[0] for call in calls] == [app.state.bots]
        assert before <= calls[0][1] <= int(time.time() * 1000)


def test_a_start_that_cannot_close_them_still_starts(home, data_dir, monkeypatch):
    async def close_abandoned(service, now):
        raise RuntimeError("quebrou")

    monkeypatch.setattr(background, "close_abandoned", close_abandoned)
    app = make_app(home, data_dir, automations=False)
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS) as api:
        assert api.get("/api/bots").status_code == 200


def test_automations_off_no_tick_but_look_now_works(home, data_dir):
    """No scheduler: nothing ticks the routines, so no look is ever scheduled. The person's "Olhar agora" is not a
    scheduled run: it works, and refuses as it does with the scheduler on."""
    # A turn that never ends, so the look stays running for the second ask.
    app = make_app(home, data_dir, automations=False, script=lambda content: [])
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS) as api:
        assert app.state.automation_engine.scheduler._started is False
        created = api.post("/api/bots", json={"name": "Ana"})
        assert created.status_code == 201, created.text
        bot_id = created.json()["id"]
        time.sleep(0.2)
        assert runs_of(app, bot_id) == []  # nobody ticked

        answer = api.post(f"/api/bots/{bot_id}/look-around/now")
        assert (answer.status_code, answer.json()) == (200, {"started": True})
        assert wait_for(lambda: len(runs_of(app, bot_id)) == 1)
        [run] = runs_of(app, bot_id)
        assert run["scheduled"] is False and run["ended_at"] is None
        with closing(db.connect(app.state.settings.db_path)) as conn:
            row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (run["session_id"],)).fetchone()
        assert (row["background"], row["title"]) == ("look", look_texts.LOOK_SESSION_TITLE)

        again = api.post(f"/api/bots/{bot_id}/look-around/now")
        assert (again.status_code, again.json()["detail"]) == (409, {
            "code": "look_now_running", "message": look_texts.LOOK_NOW_REFUSALS["look_now_running"],
        })


def test_look_now_refusals_as_the_screen_gets_them(home, data_dir):
    app = make_app(home, data_dir, automations=False, script=lambda content: text_turn("s", "ok"))
    with TestClient(app, base_url=BACKEND_URL, headers=HEADERS) as api:
        missing = api.post("/api/bots/bot_nao_existe/look-around/now")
        assert (missing.status_code, missing.json()["detail"]["code"]) == (404, "look_now_not_found")

        bot_id = api.post("/api/bots", json={"name": "Ana"}).json()["id"]
        paused = api.post(f"/api/bots/{bot_id}/pause")
        assert paused.status_code == 200
        refused = api.post(f"/api/bots/{bot_id}/look-around/now")
        assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "look_now_paused")
        api.post(f"/api/bots/{bot_id}/resume")

        off = api.patch(f"/api/bots/{bot_id}", json={"look_around": {"on": False}})
        assert off.status_code == 200, off.text
        refused = api.post(f"/api/bots/{bot_id}/look-around/now")
        assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "look_now_off")
        assert runs_of(app, bot_id) == []


def test_look_now_needs_the_header_of_the_app(home, data_dir):
    app = make_app(home, data_dir, automations=False)
    with TestClient(app, base_url=BACKEND_URL, headers={"origin": HEADERS["origin"]}) as api:
        assert api.post("/api/bots/bot_x/look-around/now").status_code == 403
