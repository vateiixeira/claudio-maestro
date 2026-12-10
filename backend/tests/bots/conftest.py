import asyncio
import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from claudio_maestro import db, projects
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.bots import BotService
from claudio_maestro.orchestration import OrchestrationService
from claudio_maestro.sessions import SessionManager


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "bots.db"
    db.init_db(path)
    return path


@pytest.fixture
def conn(db_path: Path) -> Iterator[db.sqlite3.Connection]:
    with closing(db.connect(db_path)) as connection:
        yield connection


# --- The bot service on a scripted fake agent ----------------------------------------------------

WAIT = 5.0


class BotEnv:
    """The bot service with real conversations on a fake agent, over a migrated database."""

    def __init__(self, tmp_path: Path) -> None:
        self.db_path = tmp_path / "maestro.db"
        db.init_db(self.db_path)
        self.data_dir = tmp_path / "botdata"
        self.data_dir.mkdir()
        self.events: list[dict] = []
        self.changes = 0
        self.factory = FakeAgentFactory(script=lambda content: text_turn("s", "ok"))
        self.sessions = SessionManager(
            self.db_path,
            self._publish,
            agent_factory=self.factory,
            history_exists=lambda session_id, cwd: any(
                client.options.session_id == session_id and client.sent
                for client in self.factory.clients
            ),
            scratch_root=projects.scratch_root(self.data_dir),
            default_permission_mode=lambda: None,
        )
        self.orchestration = OrchestrationService(self.db_path, self.sessions)
        self.service = BotService(
            self.db_path, self.data_dir, self.sessions, self.orchestration,
            on_changed=self._changed,
        )

    def _publish(self, event: dict) -> None:
        # As `app.py` does: the events of the sessions reach the bot service.
        self.events.append(event)
        service = getattr(self, "service", None)
        if service is not None:
            service.on_session_event(event)

    def _changed(self) -> None:
        self.changes += 1

    def conn(self) -> sqlite3.Connection:
        return db.connect(self.db_path)

    def rows(self, sql: str, *params) -> list[dict]:
        with closing(self.conn()) as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]

    def set_preferences(self, **values) -> None:
        with closing(self.conn()) as conn:
            conn.execute(
                "INSERT INTO app_state (key, value) VALUES ('preferences', ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps(values),),
            )

    def clients(self, session_id: str) -> list:
        return [c for c in self.factory.clients if c.options.session_id == session_id]

    async def sent(self, session_id: str, count: int = 1) -> list:
        """What the conversation was sent, once at least `count` messages arrived."""
        async with asyncio.timeout(WAIT):
            while True:
                messages = [m for c in self.clients(session_id) for m in c.sent]
                if len(messages) >= count:
                    return messages
                await asyncio.sleep(0.02)

    def regular_session(self) -> str:
        """A conversation in an ordinary project."""
        folder = self.data_dir / "plain"
        folder.mkdir(exist_ok=True)
        with closing(self.conn()) as conn:
            row = conn.execute("SELECT id FROM projects WHERE path = ?", (str(folder),)).fetchone()
            if row is None:
                project_id = conn.execute(
                    "INSERT INTO projects (name, path, color, position, created_at)"
                    " VALUES ('plain', ?, '#fff', 0, 0)",
                    (str(folder),),
                ).lastrowid
                conn.commit()
            else:
                project_id = row[0]
            project = projects.get_project(conn, project_id)
        return self.sessions.create_session(project).session_id

    async def create(self, **fields):
        values = {
            "name": None, "identity": None, "mascot": None, "color": None, "model": None,
            "effort": None, **fields,
        }
        return await self.service.create(**values)


@pytest.fixture
async def bot_env(tmp_path: Path):
    env = BotEnv(tmp_path)
    yield env
    await env.service.aclose()
    await env.orchestration.aclose()
    await env.sessions.shutdown()
