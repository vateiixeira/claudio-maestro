"""The GitHub reader runs independently of scheduled reminders.

Only advance the shared snapshot after every recipient has acknowledged the read.
On a crash the engine can safely replay a delivery by id. A paused subscriber keeps
its own baseline if someone else continues to watch the same pull request.
"""

import asyncio
import json
import logging
import time
from collections import deque
from contextlib import closing
from pathlib import Path

from claudio_maestro import db
from claudio_maestro.github import diff, gh, reader, signin, watch

logger = logging.getLogger(__name__)
RETENTION = 86_400_000
SPACING = 10_000
WINDOW = 300_000
LIMIT = 20


def _next(path: Path, now: int):
    with closing(db.connect(path)) as conn:
        targets = watch.targets(conn)
        saved = {row["key"]: row for row in conn.execute(
            "SELECT key, kind, next_read_at, gone_since FROM github_targets"
        )}
        if not targets and not saved:
            return None
        gone = saved.keys() - {t.key for t in targets}
        for key in gone:
            since = saved[key]["gone_since"]
            if since is None:
                conn.execute("UPDATE github_targets SET gone_since=? WHERE key=?", (now, key))
            elif since <= now - RETENTION:
                conn.execute("DELETE FROM github_targets WHERE key=?", (key,))
        due = []
        for target, audience in targets.items():
            row = saved.get(target.key)
            if row is None:
                conn.execute(
                    "INSERT INTO github_targets(key, kind, repo, number, run_id, next_read_at) VALUES (?,?,?,?,?,?)",
                    (target.key, "run" if target.run else "subject", target.repo,
                     None if target.run else target.number, str(target.number) if target.run else None, now),
                )
            elif row["gone_since"] is not None:
                conn.execute("UPDATE github_targets SET gone_since=NULL WHERE key=?", (target.key,))
            at = row["next_read_at"] if row else now
            if target.run:
                if audience and at is None:
                    # A new wait can name another attempt of an already retired run.
                    at = now
            if at is not None and at <= now and any(not r.paused for r in audience):
                due.append((at, target, audience))
        if not due:
            return None
        _, target, audience = min(due, key=lambda item: item[0])
        row = conn.execute("SELECT kind,snapshot FROM github_targets WHERE key=?", (target.key,)).fetchone()
        baselines = {(sub["automation_id"], sub["rule_id"]): sub["paused_snapshot"] or row["snapshot"]
                     for sub in conn.execute("SELECT * FROM github_subscriptions WHERE target=?", (target.key,))}
        return target, audience, row["kind"], row["snapshot"], baselines


def _defer(path, key, at):
    with closing(db.connect(path)) as conn:
        conn.execute("UPDATE github_targets SET next_read_at=? WHERE key=?", (at, key))


def _save(path, target, snapshot, now, old, processed, accepted):
    interval = watch.interval(snapshot)
    with closing(db.connect(path)) as conn, db.transaction(conn):
        current = watch.targets(conn).get(target, [])
        for r in current:
            args = (target.key, r.automation, r.rule)
            if target.run and r in accepted:
                conn.execute(
                    """INSERT INTO github_subscriptions(target,automation_id,rule_id,finished) VALUES(?,?,?,1)
                       ON CONFLICT(target,automation_id,rule_id) DO UPDATE SET finished=1""", args,
                )
            elif r in processed and not r.paused:
                conn.execute(
                    """INSERT INTO github_subscriptions(target,automation_id,rule_id) VALUES(?,?,?)
                       ON CONFLICT(target,automation_id,rule_id) DO UPDATE SET paused_snapshot=NULL""", args,
                )
            elif old:
                conn.execute(
                    """UPDATE github_subscriptions SET paused_snapshot=coalesce(paused_snapshot,?)
                       WHERE target=? AND automation_id=? AND rule_id=?""", (old, *args),
                )
        if interval is None and conn.execute(
            "SELECT 1 FROM github_subscriptions WHERE target=? AND NOT finished", (target.key,)
        ).fetchone():
            # A completed attempt may have missed a result filter. The wait is
            # still interested in the next attempt of this same workflow run.
            interval = 60_000
        conn.execute(
            """UPDATE github_targets SET kind=?,snapshot=?,first_read_at=coalesce(first_read_at,?),
               last_read_at=?,next_read_at=? WHERE key=?""",
            (snapshot["kind"], json.dumps(snapshot, separators=(",", ":")), now, now,
             None if interval is None else now + interval, target.key),
        )


class Watcher:
    def __init__(self, path: Path, engine, *, clock=lambda: int(time.time() * 1000)):
        self.path = path
        self.engine = engine
        self.clock = clock
        self.reads: deque[int] = deque()

    async def step(self):
        await self.engine.flush_events()
        now = self.clock()
        while self.reads and self.reads[0] <= now - WINDOW:
            self.reads.popleft()
        if len(self.reads) >= LIMIT or (self.reads and now - self.reads[-1] < SPACING):
            return
        work = await asyncio.to_thread(_next, self.path, now)
        if not work or await signin.status() != "signed-in" or not await gh.budget_available():
            return
        owner = await signin.login()
        if not owner:
            return
        target, audience, kind, old, baselines = work
        now = self.clock()
        self.reads.append(now)
        try:
            snapshot = await reader.read(target.repo, target.number, kind, now)
        except (ValueError, KeyError, TypeError, AttributeError):
            # A malformed response must not leave the same target at the head of
            # the queue indefinitely. Keep both the baseline and the other targets.
            logger.warning("Resposta do GitHub em formato inesperado")
            await asyncio.to_thread(_defer, self.path, target.key, self.clock() + 60_000)
            return
        except reader.ReadError as error:
            delay = 900_000 if error.inaccessible else 60_000
            await asyncio.to_thread(_defer, self.path, target.key, self.clock() + delay)
            return
        groups: dict[str | None, list[watch.Recipient]] = {}
        retired = target.run and snapshot["state"] == "completed"
        for recipient in audience:
            # The final read of a shared workflow is the only chance to enqueue it
            # for a paused bot. The engine holds the event until that bot resumes.
            if not recipient.paused or retired:
                baseline = baselines.get((recipient.automation, recipient.rule))
                groups.setdefault(baseline, []).append(recipient)
        # diff carries forward the CI timer. Never overwrite the shared timer with
        # the baseline of a newly added rule or a bot that has just resumed.
        accepted = set()
        for baseline in dict.fromkeys([*groups, old]):
            previous = json.loads(baseline) if baseline else None
            current = snapshot if baseline == old else snapshot.copy()
            for event in diff.events(previous, current, owner):
                for r in groups.get(baseline, []):
                    if event["event"] == r.event:
                        if await self.engine.deliver_event(r.automation, r.rule, event):
                            accepted.add(r)
        await asyncio.to_thread(_save, self.path, target, snapshot, self.clock(), old, audience, accepted)

    async def run(self):
        await self.engine.ready.wait()
        while True:
            try:
                await self.step()
            except Exception:
                logger.exception("Falha na leitura das automações do GitHub")
            await asyncio.sleep(5)
