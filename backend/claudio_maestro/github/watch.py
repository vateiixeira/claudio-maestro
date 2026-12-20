"""Derive the set of watched subjects from the bot automations, including unclaimed waits."""

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from claudio_maestro import db
from claudio_maestro.bots.store import bots_enabled
from claudio_maestro.github.gh import validate_repo


@dataclass(frozen=True)
class Target:
    repo: str
    number: int
    run: bool

    @property
    def key(self) -> str:
        return f"{self.repo}/actions/runs/{self.number}" if self.run else f"{self.repo}#{self.number}"


@dataclass(frozen=True)
class Recipient:
    automation: str
    rule: str
    event: str
    paused: bool


def targets(conn: sqlite3.Connection, bot_id: str | None = None) -> dict[Target, list[Recipient]]:
    rows = conn.execute(
        """SELECT a.id, a.on_rules, b.paused FROM automations a JOIN bots b ON a.bot_id=b.id
           WHERE a.enabled AND a.on_rules IS NOT NULL AND a.cancelled_wait_at IS NULL
           AND (? IS NULL OR b.id=?)
           AND (a.once IS NULL OR NOT EXISTS (
               SELECT 1 FROM automation_runs r WHERE r.automation_id=a.id
               AND r.trigger != 'manual' AND substr(r.status,1,8) != 'skipped_'
           )) ORDER BY a.created_at, a.id""", (bot_id, bot_id),
    ).fetchall()
    found: dict[Target, list[Recipient]] = {}
    if not rows:
        return found
    enabled = bots_enabled(conn)
    finished = {(row["target"], row["automation_id"], row["rule_id"]) for row in conn.execute(
        "SELECT target,automation_id,rule_id FROM github_subscriptions WHERE finished"
    )}
    for row in rows:
        for rule in json.loads(row["on_rules"]):
            if rule.get("source") != "github":
                continue
            run = rule["event"] == "workflow_finished"
            if run:
                repo, number = rule["in"][0], rule["run"]
            else:
                repo, _, number = rule["subject"].partition("#")
            validate_repo(repo)
            target = Target(repo.lower(), int(number), run)
            if (target.key, row["id"], rule["id"]) in finished:
                # Keep the reference (and its retirement marker) while the rule
                # remains enabled, even after the last subscriber was served.
                found.setdefault(target, [])
                continue
            found.setdefault(target, []).append(
                Recipient(row["id"], rule["id"], rule["event"], not enabled or bool(row["paused"]))
            )
    return found


def repositories(db_path: Path, bot_id: str) -> list[str]:
    with closing(db.connect(db_path)) as conn:
        return sorted({target.repo for target, audience in targets(conn, bot_id).items() if audience})


def counts(db_path: Path, bot_id: str) -> dict[str, int]:
    counts = dict(prs=0, issues=0, runs=0, unknown=0)
    with closing(db.connect(db_path)) as conn:
        kinds = {row["key"]: row["kind"] for row in conn.execute(
            "SELECT key, kind FROM github_targets WHERE next_read_at IS NOT NULL"
        )}
        for target, audience in targets(conn, bot_id).items():
            if all(r.paused for r in audience):
                continue
            if target.run:
                counts["runs"] += 1
            else:
                counts[{"issue": "issues", "pr": "prs"}.get(kinds.get(target.key), "unknown")] += 1
    return counts


def interval(snapshot: dict) -> int | None:
    """Milliseconds until the next read. A completed workflow leaves the queue."""
    state = snapshot["state"]
    if snapshot["kind"] == "run":
        return None if state == "completed" else 60_000
    if state == "merged" and snapshot.get("verdict") == "pending":
        return 60_000
    return 900_000 if state in {"merged", "closed"} else 120_000
