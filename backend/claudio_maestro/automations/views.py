"""What leaves the Maestro of an automation and of a run: the rows of `store.py` in camelCase, with the bot's target
joined under `bot` (reference G 2, 13). The runtime RPC answers with these and the CLI and the API read them.

An automation: `{id, name, prompt, precheck, bot: {botId, runsIn, resultsTo, chat?, letBotReact?, agentSetup?} | None,
projectId, workspacePath, reuseSession, model, effort, on, once, schedule, rrule, dtstart, timezone, timezoneExplicit,
enabled, nextRunAt, lastRunAt, missedRunGraceMinutes, cancelledWaitAt, createdAt, updatedAt}`. `schedule` is the
sentence of the schedule (`schedule.describe`) and None for an automation that only events or a wait start.

A run: `{id, automationId, runNumber, title, scheduledFor, status, trigger, sessionId, messageId, outputSnapshot,
outputTruncated, precheckResult, error, errorCode, errorParams, event, place, occurrenceCount, lastOccurrenceAt, sentAgain,
startedAt, dispatchedAt, createdAt}`. The output of the agent is cut at `OUTPUT_LIMIT` characters (`outputTruncated`).
"""

from typing import Any

from claudio_maestro.automations import schedule

OUTPUT_LIMIT = 8000


def _describe(row: dict) -> str | None:
    if not row["rrule"] or not schedule.has_schedule(row["dtstart"]):
        return None
    try:
        return schedule.describe(row["rrule"], row["timezone"], explicit=row["timezone_explicit"])
    except Exception:
        return None


def automation_view(row: dict) -> dict[str, Any]:
    bot = None if row["bot_id"] is None else {"botId": row["bot_id"], **(row["bot_target"] or {})}
    return {
        "id": row["id"], "name": row["name"], "prompt": row["prompt"], "precheck": row["precheck"], "bot": bot,
        "projectId": row["project_id"], "workspacePath": row["workspace_path"], "reuseSession": row["reuse_session"],
        "model": row["model"], "effort": row["effort"], "on": row["on_rules"], "once": row["once"],
        "schedule": _describe(row), "rrule": row["rrule"], "dtstart": row["dtstart"], "timezone": row["timezone"],
        "timezoneExplicit": row["timezone_explicit"], "enabled": row["enabled"], "nextRunAt": row["next_run_at"],
        "lastRunAt": row["last_run_at"], "missedRunGraceMinutes": row["missed_run_grace_minutes"],
        "cancelledWaitAt": row["cancelled_wait_at"], "createdAt": row["created_at"], "updatedAt": row["updated_at"],
    }


def run_view(row: dict) -> dict[str, Any]:
    output = row["output_snapshot"]
    truncated = output is not None and len(output) > OUTPUT_LIMIT
    return {
        "id": row["id"], "automationId": row["automation_id"], "runNumber": row["run_number"], "title": row["title"],
        "scheduledFor": row["scheduled_for"], "status": row["status"], "trigger": row["trigger"],
        "sessionId": row["session_id"], "messageId": row["message_id"],
        "outputSnapshot": output[:OUTPUT_LIMIT] if truncated else output, "outputTruncated": truncated,
        "precheckResult": row["precheck_result"], "error": row["error"], "errorCode": row["error_code"],
        "errorParams": row["error_params"], "event": row["event"], "place": row.get("place"),
        "occurrenceCount": row["occurrence_count"],
        "lastOccurrenceAt": row["last_occurrence_at"], "sentAgain": row["sent_again"],
        "startedAt": row["started_at"], "dispatchedAt": row["dispatched_at"], "createdAt": row["created_at"],
    }
