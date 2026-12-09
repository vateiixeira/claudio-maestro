"""A conversation in a bot's folder looks for no git there."""

import subprocess
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claudio_maestro import db, gitinfo
from claudio_maestro.agent.fake import FakeAgentFactory
from claudio_maestro.app import create_app
from claudio_maestro.config import Settings

APP_ORIGIN = "http://localhost:6600"
BACKEND_URL = "http://127.0.0.1:6660"


@pytest.fixture
def api(home: Path, data_dir: Path):
    app = create_app(
        settings=Settings(home_dir=home, data_dir=data_dir),
        agent_factory=FakeAgentFactory(),
        history_exists=lambda sid, cwd: False,
    )
    with TestClient(
        app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN, "x-maestro": "1"}
    ) as client:
        client.app_state = app
        yield client


def test_session_changes_of_a_bot_session_runs_no_git(api, home, monkeypatch):
    folder = home / "bot-home"
    folder.mkdir()
    subprocess.run(["git", "init", "-q", str(folder)], check=True)  # a repo, to prove it is not read
    with closing(db.connect(api.app_state.state.settings.db_path)) as conn:
        cursor = conn.execute(
            "INSERT INTO projects (name, path, color, position, created_at, kind)"
            " VALUES ('Bot', ?, '#b3dbf4', 0, 0, 'bot')",
            (str(folder.resolve()),),
        )
        project_id = cursor.lastrowid
    session = api.post(f"/api/projects/{project_id}/sessions").json()

    async def fail(*args, **kwargs):
        raise AssertionError("git must not run for a bot's folder")

    monkeypatch.setattr(gitinfo, "run_git", fail)
    response = api.get(f"/api/sessions/{session['session_id']}/changes")
    assert response.status_code == 200
    assert response.json()["repos"] == []
