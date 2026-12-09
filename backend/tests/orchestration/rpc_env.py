"""A test double of the runtime around the orchestration RPC methods."""

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory
from claudio_maestro.orchestration import (
    OrchestrationService,
    OrchestrationSettings,
    rpc,
)
from claudio_maestro.orchestration.store.dispatches import create_dispatch
from claudio_maestro.runtime_rpc.protocol import PersonCaller, SessionCaller
from claudio_maestro.sessions import SessionManager
from orchestration.helpers import insert_session

COORD = "11111111-1111-4111-8111-111111111111"
WORKER = "22222222-2222-4222-8222-222222222222"
OTHER = "33333333-3333-4333-8333-333333333333"
PERSON = PersonCaller()


class Clock:
    def __init__(self, now: float = 1000) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class RpcEnv:
    def __init__(self, tmp_path: Path) -> None:
        self.db_path = tmp_path / "maestro.db"
        db.init_db(self.db_path)
        with closing(db.connect(self.db_path)) as conn:
            for session_id in (COORD, WORKER, OTHER):
                insert_session(conn, session_id)
        self.clock = Clock()
        self.sessions = SessionManager(
            self.db_path, lambda event: None, agent_factory=FakeAgentFactory()
        )
        self.service = OrchestrationService(
            self.db_path, self.sessions, lambda: OrchestrationSettings(), clock=self.clock
        )
        self.state = SimpleNamespace(orchestration=self.service, sessions=self.sessions)

    def conn(self) -> sqlite3.Connection:
        return db.connect(self.db_path)

    async def call(self, method: str, caller, closed: asyncio.Event | None = None, **params):
        context = SimpleNamespace(
            caller=caller, app_state=self.state, runtime_id="rt", db_path=self.db_path, closed=closed
        )
        return await rpc.METHODS[f"orchestration.{method}"](context, params)

    def as_session(self, session_id: str) -> SessionCaller:
        return SessionCaller(session_id)

    def add_session(self, session_id: str) -> None:
        with closing(self.conn()) as conn:
            insert_session(conn, session_id)

    async def start_run(self, session_id: str = COORD, objective: str = "Ship it") -> dict:
        answer = await self.call("runCreate", SessionCaller(session_id), objective=objective)
        return answer["run"]

    async def add_task(self, run_id: str, spec: str = "Do the thing", **params) -> dict:
        answer = await self.call("taskCreate", SessionCaller(COORD), spec=spec, run=run_id, **params)
        return answer["task"]

    def dispatch(self, task_id: str, session_id: str = WORKER, **kwargs) -> dict:
        """Give the Task to a session, as `dispatch`/`worker-start` do."""
        with closing(self.conn()) as conn, db.transaction(conn):
            return create_dispatch(
                conn, task_id, session_id, creator_session_id=COORD, depth=1,
                status="dispatched", **kwargs,
            )

    def rows(self, sql: str, *params) -> list[dict]:
        with closing(self.conn()) as conn:
            return [dict(row) for row in conn.execute(sql, params).fetchall()]


def run_both(*coroutines):
    async def gather():
        return await asyncio.gather(*coroutines)

    return gather()
