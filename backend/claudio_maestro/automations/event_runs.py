"""Durable admission and grouping of GitHub automation events."""

import asyncio
import json
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

from claudio_maestro import db
from claudio_maestro.automations import events, store, texts, waits
from claudio_maestro.automations.changes import Changes
from claudio_maestro.automations.dispatch import PAUSED_CODES
from claudio_maestro.automations.scheduler import CODE_MISSED, missed_beyond_grace


class EventRuns:
    def __init__(
        self, path: Path, *, clock: Callable[[], float], launch: Callable[[str], None],
        refusal: Callable[[dict], tuple[str, str] | None], changes: Changes,
    ) -> None:
        self._path = path
        self._clock = clock
        self._launch = launch
        self._refusal = refusal
        self._changes = changes

    async def deliver(self, automation_id: str, rule_id: str, event: dict) -> bool:
        result = await asyncio.to_thread(self._deliver, automation_id, rule_id, event)
        if result is None:
            return False
        self._published(*result)
        return True

    def _deliver(self, automation_id: str, rule_id: str, event: dict) -> tuple[list[str], bool] | None:
        with closing(db.connect(self._path)) as conn, db.transaction(conn):
            automation = store.get_automation(conn, automation_id)
            if not self._takes(automation, rule_id, event):
                return None
            # A single delivery may match more than one rule. Remember the
            # alternatives that already matched when it entered the queue.
            matching = [rule["id"] for rule in automation["on_rules"] if events.matches(rule, event)]
            if len(matching) > 1:
                event = {**event, "_matching": matching}
            key = (automation_id, rule_id, event["deliveryId"])
            conn.execute(
                "INSERT OR IGNORE INTO github_pending (automation_id, rule_id, delivery_id, event, occurred_at)"
                " SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM github_deliveries"
                " WHERE automation_id = ? AND delivery_id = ?)",
                (*key, json.dumps(event, ensure_ascii=False), event["occurredAt"], automation_id, event["deliveryId"]),
            )
        return self._drain(automation_id)

    async def flush(self) -> None:
        for automation_id in await asyncio.to_thread(self._pending_ids):
            started, changed = await asyncio.to_thread(self._drain, automation_id)
            self._published(started, changed)

    def _pending_ids(self) -> list[str]:
        with closing(db.connect(self._path)) as conn:
            return [row["automation_id"] for row in conn.execute("SELECT DISTINCT automation_id FROM github_pending")]

    def _published(self, started: list[str], changed: bool) -> None:
        for run_id in started:
            self._launch(run_id)
        if changed or started:
            self._changes.notify()

    @staticmethod
    def _takes(automation: dict | None, rule_id: str, event: dict) -> bool:
        if not automation or not automation["enabled"] or not automation["bot_id"] or automation["cancelled_wait_at"]:
            return False
        for rule in automation["on_rules"] or ():
            if rule["id"] == rule_id and events.matches(rule, event):
                if event["event"] == "workflow_finished":
                    return event["occurredAt"] >= rule.get("savedAt", automation["created_at"])
                return True
        return False

    def _drain(self, automation_id: str) -> tuple[list[str], bool]:
        with closing(db.connect(self._path)) as conn, db.transaction(conn):
            rows = conn.execute(
                "SELECT rule_id, delivery_id, event FROM github_pending WHERE automation_id = ?"
                " ORDER BY occurred_at, rowid", (automation_id,),
            ).fetchall()
            if not rows:
                return [], False
            automation = store.get_automation(conn, automation_id)
            now = int(self._clock())
            runs = store.event_active_runs(conn, automation_id)
            due = waits.due_at(automation) if automation else None
            claimed = due is not None and store.wait_claimed(conn, automation_id)
            refused = self._refusal(automation) if automation and automation["enabled"] and automation["bot_id"] else None
            groups = {}
            changed = False
            for row in rows:
                event = json.loads(row["event"])
                key = (automation_id, row["rule_id"], row["delivery_id"])
                chosen = next((rid for rid in event.get("_matching", [row["rule_id"]])
                               if self._takes(automation, rid, event)), None)
                if claimed or chosen is None:
                    self._remove(conn, key)
                    continue
                if refused and refused[0] in PAUSED_CODES:
                    continue  # A paused bot does not spend a wait or its pending events.
                if due is not None and now >= due:
                    self._consume(conn, key, now)
                    continue
                subject = events.grouping_key(event)
                active = runs.get(subject)
                conversation = event["event"] in events.CONVERSATION_EVENTS
                if not event.pop("_queued", False) and missed_beyond_grace(automation, event["occurredAt"], now, 0):
                    store.fold_or_create_skip(
                        conn, automation, trigger="event", status="skipped_missed", error=texts.MISSED_GRACE_WINDOW,
                        error_code=CODE_MISSED, scheduled_for=event["occurredAt"], now=now,
                    )
                    changed = True
                elif active and conversation:
                    conn.execute(
                        "UPDATE github_pending SET event = ? WHERE automation_id = ? AND rule_id = ? AND delivery_id = ?",
                        (json.dumps({**event, "_queued": True}, ensure_ascii=False), *key),
                    )
                    continue
                elif active:
                    runs[subject] = store.fold_event(conn, active, event, chosen, now=now)
                    changed = True
                else:
                    groups.setdefault(subject, []).append((event, chosen))
                    if due is not None:
                        claimed = True
                self._consume(conn, key, now)

            started = [self._start(conn, automation, group, now)["id"] for group in groups.values()]
        return started, changed

    @staticmethod
    def _start(conn, automation: dict, group: list, now: int) -> dict:
        latest, rule_id = group[-1]
        by_delivery = {event["deliveryId"]: {**event, "triggerId": rid} for event, rid in group}
        stored = {**latest, "key": latest["deliveryId"], "triggerId": rule_id}
        if len(by_delivery) > 1:
            stored["batch"] = list(by_delivery.values())
        place = latest.get("place")
        for event, _ in reversed(group):
            if (event.get("place") or {}).get("commentId") is not None:
                place = event["place"]
                break
        run, _ = store.create_run(
            conn, automation, trigger="event", scheduled_for=latest["occurredAt"], event=stored, place=place, now=now,
        )
        if len(group) > 1:
            run = store.update_run(conn, run["id"], {
                "occurrence_count": len(group), "last_occurrence_at": latest["occurredAt"],
            }, now=now)
        return run

    @staticmethod
    def _remove(conn, key: tuple[str, str, str]) -> None:
        conn.execute("DELETE FROM github_pending WHERE automation_id = ? AND rule_id = ? AND delivery_id = ?", key)

    @classmethod
    def _consume(cls, conn, key: tuple[str, str, str], now: int) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO github_deliveries (automation_id, rule_id, delivery_id, delivered_at)"
            " VALUES (?, ?, ?, ?)", (*key, now),
        )
        cls._remove(conn, key)
