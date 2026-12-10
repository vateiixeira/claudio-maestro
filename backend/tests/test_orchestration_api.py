"""The orchestration as the person sees it: the HTTP routes under `/api/orchestration` and the global
`orchestration.changed` event. Real app, scripted fake agent, rows written straight to the database."""

import time
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from orchestration.helpers import (
    insert_dispatch,
    insert_run,
    insert_task,
    insert_worker,
)
from test_groups_api import next_of_type, without_header
from test_sessions_api import (
    APP_ORIGIN,
    BACKEND_URL,
    connect_ws,
    make_project,
    wait_state,
)

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory, tool_turn
from claudio_maestro.app import create_app
from claudio_maestro.maestro_cli.skills import load_stub
from claudio_maestro.orchestration import OrchestrationService, OrchestrationSettings

BASE = "/api/orchestration"


@pytest.fixture
def factory() -> FakeAgentFactory:
    return FakeAgentFactory()


@pytest.fixture
def api(factory: FakeAgentFactory):
    app = create_app(agent_factory=factory)
    with TestClient(app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN, "x-maestro": "1"}) as client:
        yield client


class Scene:
    """A coordinator with a Run, and workers that are real conversations of the app."""

    def __init__(self, api: TestClient, home: Path) -> None:
        self.api = api
        self.db_path = api.app.state.settings.db_path
        project = make_project(api, home)
        self.coordinator = self.new_session(project)
        self.worker = self.new_session(project)
        with self.conn() as conn:
            insert_run(conn, "run_a", coordinator_session_id=self.coordinator)

    def new_session(self, project: dict) -> str:
        return self.api.post(f"/api/projects/{project['id']}/sessions").json()["session_id"]

    def conn(self):
        return _Writer(self.db_path)

    def worker_dispatch(self, n: int = 1, *, status="dispatched", worker="ready", session=None, **columns) -> str:
        with self.conn() as conn:
            insert_task(conn, f"task_{n}", "run_a", "dispatched", task_title=f"Tarefa {n}")
            insert_dispatch(
                conn, f"ctx_{n}", "run_a", f"task_{n}", status,
                assignee_session_id=session or self.worker, **columns,
            )
            if worker:
                insert_worker(conn, f"ctx_{n}", worker)
                if status in ("dispatched", "completed"):
                    conn.execute("UPDATE orch_workers SET ready_at = 1 WHERE dispatch_id = ?", (f"ctx_{n}",))
        return f"ctx_{n}"

    def failed(self, n: int, ago: int = 60) -> str:
        dispatch_id = self.worker_dispatch(
            n, status="failed", worker="failed", session=None,
            completed_at=int(time.time()) - ago, last_failure="falhou",
        )
        with self.conn() as conn:  # it never got to start
            conn.execute("UPDATE orch_workers SET stage = 'start_failed' WHERE dispatch_id = ?", (dispatch_id,))
        return dispatch_id

    def rows(self, sql: str, *params) -> list[dict]:
        with closing(db.connect(self.db_path)) as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]


class _Writer:
    def __init__(self, path: Path) -> None:
        self._conn = db.connect(path)

    def __enter__(self):
        return self._conn

    def __exit__(self, *exc):
        try:
            if exc[0] is None:
                self._conn.commit()
        finally:
            self._conn.close()


@pytest.fixture
def scene(api: TestClient, home: Path) -> Scene:
    return Scene(api, home)


# --- Rules of every route ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("method", "url", "body"),
    [
        ("GET", "/sessions/s/coordinator", None),
        ("GET", "/sessions/s/worker", None),
        ("POST", "/dispatches/ctx_1/stop", None),
        ("POST", "/dispatches/ctx_1/clear", None),
        ("POST", "/sessions/s/clear-failed", None),
        ("POST", "/approvals/req_1", {"decision": "allow"}),
        ("PUT", "/dispatches/ctx_1/keep-open", {"keep": True}),
        ("GET", "/settings", None),
        ("PUT", "/settings", {"nested_worker_max_depth": 2}),
        ("GET", "/skill", None),
        ("POST", "/skill", None),
    ],
)
def test_requests_need_x_maestro(api, scene, method, url, body):
    with without_header(api, "x-maestro"):
        response = api.request(method, BASE + url, json=body)
    assert response.status_code == 403
    assert response.json()["detail"] == "Cabeçalho do app ausente."


def test_state_changing_requests_need_the_origin_of_the_app(api, scene):
    scene.failed(1)
    with without_header(api, "origin"):
        assert api.post(f"{BASE}/dispatches/ctx_1/clear").status_code == 403
    assert scene.rows("SELECT dock_cleared_at FROM orch_dispatches WHERE id = 'ctx_1'")[0]["dock_cleared_at"] is None


# --- The dock ------------------------------------------------------------------------------------------------


def test_coordinator_dock(api, scene):
    scene.worker_dispatch(1)
    scene.failed(2)

    body = api.get(f"{BASE}/sessions/{scene.coordinator}/coordinator").json()

    assert [row["dispatchId"] for row in body["rows"]] == ["ctx_1", "ctx_2"]
    assert body["rows"][0]["sessionId"] == scene.worker and body["rows"][0]["title"] == "Tarefa 1"
    # Every row says when its Dispatch was made (a number, never null): the screen dates the start by it.
    assert all(isinstance(row["dispatchedAt"], int) for row in body["rows"])
    assert body["approvals"] == []
    assert [entry["kind"] for entry in body["timeline"]] == ["start"]


def test_coordinator_dock_of_a_conversation_that_coordinates_nothing_is_empty(api, scene):
    assert api.get(f"{BASE}/sessions/{scene.worker}/coordinator").json() == {
        "rows": [], "approvals": [], "timeline": [],
    }


def test_coordinator_dock_of_an_unknown_conversation(api):
    response = api.get(f"{BASE}/sessions/{'0' * 8}-0000-4000-8000-{'0' * 12}/coordinator")
    assert response.status_code == 404
    assert response.json()["detail"] == "Sessão não encontrada."


def test_worker_strip(api, scene):
    scene.worker_dispatch(1)
    with scene.conn() as conn:
        conn.execute("UPDATE orch_workers SET release_state = 'retained', retained_reason = 'user_kept'")

    body = api.get(f"{BASE}/sessions/{scene.worker}/worker").json()

    assert set(body) == {
        "dispatchId", "status", "coordinatorSessionId", "coordinatorTitle", "releaseState",
        "autoReleaseAt", "keptOpenBy", "autoReleaseEnabled",
    }
    assert body["dispatchId"] == "ctx_1" and body["status"] == "dispatched"
    assert body["coordinatorSessionId"] == scene.coordinator
    assert body["releaseState"] == "retained" and body["keptOpenBy"] == "user_kept"
    assert body["autoReleaseEnabled"] is True


def test_worker_strip_of_a_conversation_that_is_no_worker(api, scene):
    scene.worker_dispatch(1)
    response = api.get(f"{BASE}/sessions/{scene.coordinator}/worker")
    assert response.status_code == 200 and response.json() is None
    assert api.get(f"{BASE}/sessions/{'0' * 8}-0000-4000-8000-{'0' * 12}/worker").status_code == 404


# --- Stopping and clearing ---------------------------------------------------------------------------------


def test_stop_a_worker(api, scene):
    scene.worker_dispatch(1)

    response = api.post(f"{BASE}/dispatches/ctx_1/stop")

    assert response.status_code == 200
    body = response.json()
    assert body["dispatchId"] == "ctx_1" and body["state"] == "stopped" and body["processAction"] == "closed"
    assert scene.rows("SELECT state FROM orch_workers")[0]["state"] == "stopped"
    assert scene.rows("SELECT status, last_failure FROM orch_dispatches")[0] == {
        "status": "failed", "last_failure": "stopped",
    }
    # A worker the person stopped leaves the dock, as in Orca.
    assert api.get(f"{BASE}/sessions/{scene.coordinator}/coordinator").json()["rows"] == []


def test_person_stop_ignores_user_kept(api, scene):
    scene.worker_dispatch(1)
    assert api.put(f"{BASE}/dispatches/ctx_1/keep-open", json={"keep": True}).json()["keptOpenBy"] == "user_kept"

    response = api.post(f"{BASE}/dispatches/ctx_1/stop")

    assert response.status_code == 200 and response.json()["state"] == "stopped"


def test_stop_refusals(api, scene):
    response = api.post(f"{BASE}/dispatches/ctx_nada/stop")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "dispatch_not_found"
    assert "ctx_nada" in response.json()["detail"]["message"]


def test_stopping_what_already_ended_says_so(api, scene):
    scene.worker_dispatch(1, status="completed", worker="succeeded")
    body = api.post(f"{BASE}/dispatches/ctx_1/stop").json()
    assert body["alreadySettled"] is True and body["state"] == "succeeded"


def test_clear_a_failure(api, scene):
    scene.failed(1)

    assert api.post(f"{BASE}/dispatches/ctx_1/clear").json() == {"cleared": True}

    assert api.get(f"{BASE}/sessions/{scene.coordinator}/coordinator").json()["rows"] == []


def test_clear_refusals(api, scene):
    scene.worker_dispatch(1)
    refused = api.post(f"{BASE}/dispatches/ctx_1/clear")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "dispatch_not_failed"
    missing = api.post(f"{BASE}/dispatches/ctx_nada/clear")
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "dispatch_not_found"


def test_clear_all_failures(api, scene):
    scene.failed(1)
    scene.failed(2)
    scene.worker_dispatch(3)

    assert api.post(f"{BASE}/sessions/{scene.coordinator}/clear-failed").json() == {"cleared": 2}

    rows = api.get(f"{BASE}/sessions/{scene.coordinator}/coordinator").json()["rows"]
    assert [row["dispatchId"] for row in rows] == ["ctx_3"]
    assert api.post(f"{BASE}/sessions/{'0' * 8}-0000-4000-8000-{'0' * 12}/clear-failed").status_code == 404


# --- Approvals --------------------------------------------------------------------------------------------------


def test_answer_an_approval_as_the_person(api, scene, monkeypatch):
    scene.worker_dispatch(1)
    with scene.conn() as conn:
        conn.execute(
            "INSERT INTO orch_approvals (approval_id, dispatch_id, state, summary, created_at)"
            " VALUES ('req_1', 'ctx_1', 'open', '{}', 1)"
        )
    calls = []

    async def answer(**kwargs):
        calls.append(kwargs)
        return {"approvalId": "req_1", "dispatchId": "ctx_1", "decision": "allow", "option": "allow_once",
                "reasonMessageId": None}

    monkeypatch.setattr(api.app.state.orchestration.approvals, "answer", answer)

    response = api.post(f"{BASE}/approvals/req_1", json={"decision": "allow"})

    assert response.status_code == 200 and response.json()["decision"] == "allow"
    assert calls == [{
        "approval_id": "req_1", "dispatch_id": "ctx_1", "decision": "allow", "reason": None,
        "by": "person", "caller_session_id": None,
    }]


def wait_for(check, timeout: float = 3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("a condição não veio a tempo")


def test_a_workers_permission_request_is_answered_from_the_dock(api, scene, factory):
    """End to end: the worker's tool request becomes an approval on the dock, the person allows it
    through the route, and the worker's conversation is told `allow_once`."""
    scene.worker_dispatch(1)
    factory.script = lambda content: tool_turn(
        scene.worker, tool_name="Bash", tool_input={"command": "ls"}, ask_permission=True
    )
    api.post(f"/api/sessions/{scene.worker}/messages", json={"text": "liste"})
    wait_state(api, scene.worker, "awaiting_decision")
    dock_url = f"{BASE}/sessions/{scene.coordinator}/coordinator"
    [approval] = wait_for(lambda: api.get(dock_url).json()["approvals"])
    assert approval["tool"] == "Bash" and approval["dispatchId"] == "ctx_1" and "ls" in approval["detail"]
    assert api.get(dock_url).json()["rows"][0]["approvalsOpen"] == 1

    response = api.post(f"{BASE}/approvals/{approval['approvalId']}", json={"decision": "allow"})

    assert response.status_code == 200
    assert response.json() == {
        "approvalId": approval["approvalId"], "dispatchId": "ctx_1", "decision": "allow",
        "option": "allow_once", "reasonMessageId": None,
    }
    wait_state(api, scene.worker, "idle")
    [client] = [c for c in factory.clients if c.options.session_id == scene.worker]
    [record] = client.permission_results
    assert type(record.result).__name__ == "PermissionResultAllow"
    body = api.get(dock_url).json()
    assert body["approvals"] == [] and body["rows"][0]["approvalsOpen"] == 0
    [entry] = [e for e in body["timeline"] if e["kind"] == "approval"]
    assert (entry["decision"], entry["by"]) == ("allow", "person")
    # The first answer won: the same request again is a conflict.
    again = api.post(f"{BASE}/approvals/{approval['approvalId']}", json={"decision": "deny"})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "approval_not_open"


def test_answer_with_a_bad_decision_is_refused(api, scene):
    assert api.post(f"{BASE}/approvals/req_1", json={"decision": "talvez"}).status_code == 422
    assert api.post(f"{BASE}/approvals/req_1", json={}).status_code == 422


def test_answering_an_approval_that_is_not_open_is_a_conflict(api, scene):
    scene.worker_dispatch(1)
    with scene.conn() as conn:
        conn.execute(
            "INSERT INTO orch_approvals (approval_id, dispatch_id, state, summary, outcome, created_at, closed_at)"
            " VALUES ('req_1', 'ctx_1', 'answered', '{}', '{\"decision\": \"deny\", \"by\": \"coordinator\"}', 1, 2)"
        )

    answered = api.post(f"{BASE}/approvals/req_1", json={"decision": "allow"})
    unknown = api.post(f"{BASE}/approvals/req_nada", json={"decision": "allow"})

    for response in (answered, unknown):
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "approval_not_open"
        assert "não está mais aberto" in response.json()["detail"]["message"]


def test_the_open_approvals_show_on_the_dock(api, scene):
    scene.worker_dispatch(1)
    with scene.conn() as conn:
        conn.execute(
            "INSERT INTO orch_approvals (approval_id, dispatch_id, state, summary, created_at)"
            " VALUES ('req_1', 'ctx_1', 'open', '{\"title\": \"Permitir Bash\"}', 5)"
        )

    approvals = api.get(f"{BASE}/sessions/{scene.coordinator}/coordinator").json()["approvals"]

    assert [(item["approvalId"], item["title"], item["taskTitle"]) for item in approvals] == [
        ("req_1", "Permitir Bash", "Tarefa 1")
    ]


# --- Keeping a worker open ------------------------------------------------------------------------------------------


def test_keep_a_worker_open_and_allow_it_to_close(api, scene):
    scene.worker_dispatch(1)

    kept = api.put(f"{BASE}/dispatches/ctx_1/keep-open", json={"keep": True})
    assert kept.status_code == 200
    assert kept.json()["keptOpen"] is True and kept.json()["keptOpenBy"] == "user_kept"

    allowed = api.put(f"{BASE}/dispatches/ctx_1/keep-open", json={"keep": False})
    assert allowed.json()["keptOpen"] is False


def test_keep_open_refusals(api, scene):
    missing = api.put(f"{BASE}/dispatches/ctx_nada/keep-open", json={"keep": True})
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "dispatch_not_found"
    scene.worker_dispatch(1, worker=None)
    no_worker = api.put(f"{BASE}/dispatches/ctx_1/keep-open", json={"keep": True})
    assert no_worker.status_code == 400 and no_worker.json()["detail"]["code"] == "invalid_argument"
    assert api.put(f"{BASE}/dispatches/ctx_1/keep-open", json={"keep": "sim"}).status_code == 422


# --- Settings -------------------------------------------------------------------------------------------------------


def test_settings_default_and_save(api):
    assert api.get(f"{BASE}/settings").json() == {
        "nested_worker_max_depth": 4, "worker_auto_release": True, "coordinator_approvals": False,
    }

    saved = api.put(f"{BASE}/settings", json={"nested_worker_max_depth": 2, "coordinator_approvals": True})

    assert saved.status_code == 200
    expected = {"nested_worker_max_depth": 2, "worker_auto_release": True, "coordinator_approvals": True}
    assert saved.json() == expected
    assert api.get(f"{BASE}/settings").json() == expected
    # The service reads what was saved at once.
    assert api.app.state.orchestration.settings == OrchestrationSettings(2, True, True)


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ({"nested_worker_max_depth": 0}, "A profundidade precisa ser um número inteiro de 1 a 99."),
        ({"nested_worker_max_depth": 100}, "A profundidade precisa ser um número inteiro de 1 a 99."),
        ({"nested_worker_max_depth": "3"}, "A profundidade precisa ser um número inteiro de 1 a 99."),
        ({"nested_worker_max_depth": 2.5}, "A profundidade precisa ser um número inteiro de 1 a 99."),
        ({"nested_worker_max_depth": True}, "A profundidade precisa ser um número inteiro de 1 a 99."),
        ({"worker_auto_release": 1}, "A opção precisa ser verdadeiro ou falso."),
        ({"coordinator_approvals": "sim"}, "A opção precisa ser verdadeiro ou falso."),
        ({"outra_coisa": True}, "Configuração desconhecida: outra_coisa."),
    ],
)
def test_settings_validation(api, body, message):
    response = api.put(f"{BASE}/settings", json=body)

    assert response.status_code == 400
    assert response.json()["detail"] == message
    assert api.get(f"{BASE}/settings").json()["nested_worker_max_depth"] == 4


def test_settings_body_must_be_an_object(api):
    assert api.put(f"{BASE}/settings", json=[1]).status_code == 400
    assert api.put(f"{BASE}/settings", content=b"{", headers={"content-type": "application/json"}).status_code == 400


# --- The skill ----------------------------------------------------------------------------------------------------------


def skill_path() -> Path:
    import os

    return Path(os.environ["CLAUDE_CONFIG_DIR"]) / "skills" / "maestro-orchestration" / "SKILL.md"


def test_skill_install(api):
    path = skill_path()
    assert api.get(f"{BASE}/skill").json() == {"installed": False, "path": str(path), "current": False}

    installed = api.post(f"{BASE}/skill")

    assert installed.status_code == 200
    assert installed.json() == {"installed": True, "path": str(path), "current": True}
    assert path.read_text(encoding="utf-8") == load_stub("orchestration")
    assert api.get(f"{BASE}/skill").json() == {"installed": True, "path": str(path), "current": True}


def test_an_older_skill_is_not_current_and_install_overwrites_it(api):
    path = skill_path()
    path.parent.mkdir(parents=True)
    path.write_text("antiga", encoding="utf-8")

    assert api.get(f"{BASE}/skill").json() == {"installed": True, "path": str(path), "current": False}

    assert api.post(f"{BASE}/skill").json()["current"] is True
    assert path.read_text(encoding="utf-8") == load_stub("orchestration")


def test_skill_install_replaces_a_link_instead_of_writing_through_it(api, tmp_path):
    path = skill_path()
    path.parent.mkdir(parents=True)
    target = tmp_path / "alvo.md"
    target.write_text("do outro", encoding="utf-8")
    path.symlink_to(target)

    api.post(f"{BASE}/skill")

    assert target.read_text(encoding="utf-8") == "do outro"
    assert not path.is_symlink() and path.read_text(encoding="utf-8") == load_stub("orchestration")


# --- The event ----------------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_changed_event_debounced(tmp_path):
    import asyncio

    path = tmp_path / "maestro.db"
    db.init_db(path)
    events = []
    service = OrchestrationService(path, object(), on_changed=lambda: events.append(time.monotonic()))
    service.CHANGED_DELAY = 0.15

    await asyncio.gather(*(service.run(lambda unit: None) for _ in range(10)))
    assert events == []  # it waits, so a burst is one event
    await asyncio.sleep(0.4)
    assert len(events) == 1

    await service.run(lambda unit: None)
    await asyncio.sleep(0.4)
    assert len(events) == 2  # a later change is a new event

    await service.run(lambda unit: None)
    await service.aclose()  # closing drops the one that was waiting
    await asyncio.sleep(0.3)
    assert len(events) == 2


@pytest.mark.anyio
async def test_a_run_that_rolls_back_announces_nothing(tmp_path):
    import asyncio

    path = tmp_path / "maestro.db"
    db.init_db(path)
    events = []
    service = OrchestrationService(path, object(), on_changed=lambda: events.append(1))
    service.CHANGED_DELAY = 0.05

    def fail(unit):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await service.run(fail)
    await asyncio.sleep(0.2)

    assert events == []


def test_the_app_publishes_orchestration_changed(api):
    api.app.state.orchestration.CHANGED_DELAY = 0.05
    with connect_ws(api) as ws:
        api.portal.call(api.app.state.orchestration.run, lambda unit: None)
        event = next_of_type(ws, "orchestration.changed")

    assert event["session_id"] is None and event["data"] == {}


def test_the_app_wires_the_item_news_of_the_workers_to_the_bots(api):
    # A worker linked to a bot's item tells the bot service after the commit (the bound method).
    assert api.app.state.orchestration.on_item_written == api.app.state.bots.items_written
