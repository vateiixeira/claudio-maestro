"""The routes of the person for the automations (`/api/automations`): a thin layer over `AutomationService`."""

import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.app import create_app
from claudio_maestro.automations import store, texts
from claudio_maestro.config import Settings

APP_ORIGIN = "http://localhost:6600"
BACKEND_URL = "http://127.0.0.1:6660"
DAILY = "FREQ=DAILY;BYHOUR=9;BYMINUTE=0"
DTSTART = 1_800_000_000_000


@pytest.fixture
def api(home: Path, data_dir: Path) -> Iterator[TestClient]:
    factory = FakeAgentFactory(script=lambda content: text_turn("s", "ok"))
    app = create_app(
        settings=Settings(home_dir=home, data_dir=data_dir),
        agent_factory=factory,
        history_exists=lambda sid, cwd: any(c.options.session_id == sid and c.sent for c in factory.clients),
    )
    with TestClient(app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN, "x-maestro": "1"}) as client:
        client.app_state = app
        client.data = data_dir
        yield client


def conn_of(api: TestClient):
    return closing(db.connect(api.app_state.state.settings.db_path))


def add_project(api: TestClient, name: str = "alfa") -> Path:
    folder = api.data / f"p-{name}"
    folder.mkdir(exist_ok=True)
    with conn_of(api) as conn, conn:
        conn.execute(
            "INSERT INTO projects (name, path, color, position, created_at) VALUES (?, ?, '#fff', 0, 0)",
            (name, str(folder)),
        )
    return folder


def wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "tempo esgotado"
        time.sleep(0.02)


def make_bot(api: TestClient, name: str = "Ana") -> dict:
    response = api.post("/api/bots", json={"name": name})
    assert response.status_code == 201, response.text
    bot = response.json()

    def settled() -> bool:
        with conn_of(api) as conn:
            turns = conn.execute("SELECT 1 FROM bot_turns WHERE bot_id = ?", (bot["id"],)).fetchall()
        return not turns and api.app_state.state.sessions.get(bot["chat_session_id"]).state == "idle"

    wait_for(settled)
    return bot


def project_body(**extra) -> dict:
    return {"name": "Revisão", "prompt": "revise", "rrule": DAILY, "dtstart": DTSTART, "repo": "name:alfa", **extra}


def create(api: TestClient, **extra) -> dict:
    response = api.post("/api/automations", json=project_body(**extra))
    assert response.status_code == 201, response.text
    return response.json()["automation"]


def detail(response) -> dict:
    return response.json()["detail"]


# --- create, read, change, remove -------------------------------------------------------------------------


def test_create_and_show(api):
    add_project(api)
    made = create(api)
    assert made["name"] == "Revisão" and made["enabled"] is True and made["bot"] is None
    assert made["rrule"] == DAILY and made["nextRunAt"] is not None
    shown = api.get(f"/api/automations/{made['id']}")
    assert shown.status_code == 200
    assert shown.json()["automation"] == made


def test_list_has_last_run_and_next_and_filters_by_bot(api):
    add_project(api)
    bot = make_bot(api)
    first = create(api, name="Alfa")
    other = api.post(
        "/api/automations",
        json={"name": "Lembrete", "prompt": "diga oi", "rrule": DAILY, "dtstart": DTSTART, "bot": {"botId": bot["id"]}},
    )
    assert other.status_code == 201, other.text
    with conn_of(api) as conn, db.transaction(conn):
        automation = store.get_automation(conn, first["id"])
        run, _ = store.create_run(conn, automation, trigger="manual", scheduled_for=DTSTART, now=DTSTART)
        store.update_run(conn, run["id"], {"status": "completed"}, now=DTSTART + 1)

    listing = api.get("/api/automations")
    assert listing.status_code == 200
    body = listing.json()
    by_name = {row["name"]: row for row in body["automations"]}
    assert set(by_name) == {"Alfa", "Lembrete"}
    assert by_name["Alfa"]["lastRun"]["id"] == run["id"] and by_name["Alfa"]["lastRun"]["status"] == "completed"
    assert by_name["Alfa"]["nextRunAt"] is not None
    assert by_name["Lembrete"]["lastRun"] is None
    assert body["firedWaits"] == []

    filtered = api.get("/api/automations", params={"bot": bot["id"]}).json()
    assert [row["name"] for row in filtered["automations"]] == ["Lembrete"]


def test_update(api):
    add_project(api)
    made = create(api)
    response = api.patch(f"/api/automations/{made['id']}", json={"name": "Nova", "enabled": False})
    assert response.status_code == 200, response.text
    updated = response.json()["automation"]
    assert (updated["name"], updated["enabled"]) == ("Nova", False)
    assert api.get(f"/api/automations/{made['id']}").json()["automation"]["name"] == "Nova"
    refused = api.patch(f"/api/automations/{made['id']}", json={"model": "não vale!"})
    assert refused.status_code == 400 and detail(refused)["code"] == "invalid_argument"


def test_delete(api):
    add_project(api)
    made = create(api)
    response = api.delete(f"/api/automations/{made['id']}")
    assert response.status_code == 200 and response.json() == {"removed": True, "id": made["id"]}
    assert api.get(f"/api/automations/{made['id']}").status_code == 404
    assert api.delete(f"/api/automations/{made['id']}").status_code == 404


def test_not_found_is_404_with_code_and_message(api):
    for method, tail in (("get", ""), ("patch", ""), ("delete", ""), ("post", "/run")):
        kwargs = {"json": {}} if method == "patch" else {}
        response = getattr(api, method)(f"/api/automations/nao-existe{tail}", **kwargs)
        assert response.status_code == 404, (method, tail)
        assert detail(response) == {"code": "automation_not_found", "message": texts.AUTOMATION_NOT_FOUND}
    assert api.get("/api/automations/runs/nao-existe").status_code == 404
    assert detail(api.get("/api/automations/runs/nao-existe"))["code"] == "run_not_found"


def test_rule_refusals_are_400_with_code_and_message(api):
    add_project(api)
    refused = api.post("/api/automations", json=project_body(prompt=""))
    assert refused.status_code == 400
    assert detail(refused) == {"code": "invalid_argument", "message": texts.RPC_PROMPT_MISSING}
    not_object = api.post("/api/automations", content=b"[1]", headers={"content-type": "application/json"})
    assert not_object.status_code == 400 and detail(not_object)["code"] == "invalid_argument"
    bad_json = api.post("/api/automations", content=b"{", headers={"content-type": "application/json"})
    assert bad_json.status_code == 400 and detail(bad_json)["code"] == "invalid_argument"


def test_create_project_workspace_outside_refused(api, tmp_path):
    add_project(api)
    outside = tmp_path / "fora"
    outside.mkdir()
    refused = api.post("/api/automations", json=project_body(repo=None, workspace=str(outside)))
    assert refused.status_code == 400, refused.text
    assert detail(refused)["code"] == "invalid_argument"
    for bad in ("relativo", str(api.data / "p-alfa" / ".." / ".."), "/"):
        again = api.post("/api/automations", json=project_body(repo=None, workspace=bad))
        assert again.status_code == 400, bad
    with conn_of(api) as conn:
        assert conn.execute("SELECT COUNT(*) FROM automations").fetchone()[0] == 0


def test_create_project_workspace_inside_accepted(api):
    folder = add_project(api)
    made = api.post("/api/automations", json=project_body(repo=None, workspace=str(folder)))
    assert made.status_code == 201, made.text


# --- runs ---------------------------------------------------------------------------------------------------


def test_run_now_and_runs(api):
    add_project(api)
    made = create(api)
    launched: list[str] = []
    api.app_state.state.automations._launch = launched.append
    response = api.post(f"/api/automations/{made['id']}/run")
    assert response.status_code == 200, response.text
    run = response.json()["run"]
    assert run["trigger"] == "manual" and run["automationId"] == made["id"] and launched == [run["id"]]

    page = api.get(f"/api/automations/{made['id']}/runs", params={"limit": 10})
    assert page.status_code == 200
    assert [row["id"] for row in page.json()["runs"]] == [run["id"]] and page.json()["nextCursor"] is None

    one = api.get(f"/api/automations/runs/{run['id']}")
    assert one.status_code == 200 and one.json()["run"] == run


def test_runs_paging(api):
    add_project(api)
    made = create(api)
    with conn_of(api) as conn:
        automation = store.get_automation(conn, made["id"])
    for index in range(3):
        with conn_of(api) as conn, db.transaction(conn):
            store.create_run(conn, automation, trigger="manual", scheduled_for=DTSTART + index, now=DTSTART + index)
    first = api.get(f"/api/automations/{made['id']}/runs", params={"limit": 2}).json()
    assert len(first["runs"]) == 2 and first["nextCursor"]
    second = api.get(f"/api/automations/{made['id']}/runs", params={"limit": 2, "cursor": first["nextCursor"]}).json()
    assert len(second["runs"]) == 1 and second["nextCursor"] is None
    bad = api.get(f"/api/automations/{made['id']}/runs", params={"limit": 0})
    assert bad.status_code == 400 and detail(bad)["code"] == "invalid_argument"
    junk = api.get(f"/api/automations/{made['id']}/runs", params={"limit": "x"})
    assert junk.status_code == 400 and detail(junk)["code"] == "invalid_argument"


def test_run_now_refused_when_automations_are_off(home, data_dir):
    app = create_app(
        settings=Settings(home_dir=home, data_dir=data_dir, automations=False), agent_factory=FakeAgentFactory(),
    )
    with TestClient(app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN, "x-maestro": "1"}) as client:
        client.app_state = app
        client.data = data_dir
        add_project(client)
        made = create(client)
        response = client.post(f"/api/automations/{made['id']}/run")
        assert response.status_code == 400
        assert detail(response) == {"code": "automationsOff", "message": texts.AUTOMATIONS_OFF}


def test_cancel_run(api):
    add_project(api)
    made = create(api)
    with conn_of(api) as conn, db.transaction(conn):
        automation = store.get_automation(conn, made["id"])
        run, _ = store.create_run(conn, automation, trigger="manual", scheduled_for=DTSTART, now=DTSTART)
    seen: list[tuple[str, str]] = []

    async def cancel(automation_id: str, run_id: str) -> dict:
        seen.append((automation_id, run_id))
        return {**run, "status": "cancelled"}

    api.app_state.state.automations._canceller.cancel = cancel
    response = api.post(f"/api/automations/{made['id']}/runs/{run['id']}/cancel")
    assert response.status_code == 200, response.text
    assert response.json()["run"]["status"] == "cancelled" and seen == [(made["id"], run["id"])]


def test_cancel_unknown_run_is_404(api):
    add_project(api)
    made = create(api)
    response = api.post(f"/api/automations/{made['id']}/runs/nao-existe/cancel")
    assert response.status_code == 404
    assert detail(response) == {"code": "run_not_found", "message": texts.RUN_NOT_FOUND}


# --- send again ---------------------------------------------------------------------------------------------


def make_card(api: TestClient, bot: dict) -> str:
    """The card "Não começou" of a run that never started, as the dispatcher leaves it."""
    run_id = "run-sem-comeco"
    with conn_of(api) as conn, db.transaction(conn):
        store.save_not_started(
            conn, run_id=run_id, automation_id="gone", automation_name="Revisão", bot_id=bot["id"],
            session_id=bot["chat_session_id"], text="diga oi", error="o chat não aceitou", at=DTSTART,
        )
    return run_id


def test_send_again_once(api):
    bot = make_bot(api)
    run_id = make_card(api, bot)
    first = api.post(f"/api/automations/runs/{run_id}/send-again")
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["run_id"] == run_id and body["session_id"] == bot["chat_session_id"] and body["message_id"]
    second = api.post(f"/api/automations/runs/{run_id}/send-again")
    assert second.status_code == 400
    assert detail(second) == {"code": "already_sent", "message": texts.RUN_ALREADY_SENT}


def test_send_again_without_card_is_404(api):
    response = api.post("/api/automations/runs/nao-existe/send-again")
    assert response.status_code == 404
    assert detail(response) == {"code": "run_not_found", "message": texts.SEND_AGAIN_NOT_FOUND}


# --- the guards ---------------------------------------------------------------------------------------------


def test_requires_header(api):
    add_project(api)
    made = create(api)
    bot = make_bot(api)
    run_id = make_card(api, bot)
    app = api.app_state
    bare = TestClient(app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN})
    no_origin = TestClient(app, base_url=BACKEND_URL, headers={"x-maestro": "1"})
    foreign = TestClient(app, base_url=BACKEND_URL, headers={"x-maestro": "1", "origin": "http://evil.example"})
    bad_host = TestClient(app, base_url="http://evil.example", headers={"x-maestro": "1", "origin": APP_ORIGIN})
    calls = (
        ("get", "/api/automations", None),
        ("get", f"/api/automations/{made['id']}", None),
        ("get", f"/api/automations/{made['id']}/runs", None),
        ("get", "/api/automations/runs/x", None),
        ("post", "/api/automations", project_body()),
        ("patch", f"/api/automations/{made['id']}", {"name": "x"}),
        ("delete", f"/api/automations/{made['id']}", None),
        ("post", f"/api/automations/{made['id']}/run", None),
        ("post", f"/api/automations/{made['id']}/runs/x/cancel", None),
        ("post", f"/api/automations/runs/{run_id}/send-again", None),
    )
    for method, path, body in calls:
        kwargs = {"json": body} if body is not None else {}
        assert getattr(bare, method)(path, **kwargs).status_code == 403, (method, path)
        if method != "get":
            assert getattr(no_origin, method)(path, **kwargs).status_code == 403, (method, path)
            assert getattr(foreign, method)(path, **kwargs).status_code == 403, (method, path)
        assert getattr(bad_host, method)(path, **kwargs).status_code in (400, 403), (method, path)
    with conn_of(api) as conn:
        assert conn.execute("SELECT COUNT(*) FROM automations").fetchone()[0] == 1
        assert conn.execute("SELECT sent_again FROM automation_not_started").fetchone()[0] == 0
        assert store.get_automation(conn, made["id"])["name"] == "Revisão"
