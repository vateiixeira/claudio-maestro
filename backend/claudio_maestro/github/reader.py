"""Read a GitHub target into a bounded, JSON-serializable snapshot."""

import json
import re
from datetime import datetime

from .gh import run_gh, validate_number, validate_repo

_PR_FIELDS = "number,state,isDraft,mergeable,mergedAt,closedAt,headRefOid,labels,author,updatedAt,url,title"
_RUN_FIELDS = "status,conclusion,updatedAt,url,name,headSha"
_INACCESSIBLE = re.compile(r"could not resolve to (?:a|an) |not found|resource not accessible", re.I)
_SHA = re.compile(r"[0-9a-f]{40}", re.I)
_PAGE_SIZE = 100
_MAX_ITEMS = 500
_PASS = {"success", "neutral", "skipped"}
_EVENTS = {"closed", "merged", "labeled", "ready_for_review", "head_ref_force_pushed", "committed"}


class ReadError(Exception):
    def __init__(self, *, inaccessible: bool = False):
        super().__init__("GitHub target inaccessible" if inaccessible else "GitHub read failed")
        self.inaccessible = inaccessible


def _time(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return int(parsed.timestamp() * 1000) if parsed.tzinfo else None
    except (ValueError, OverflowError):
        return None


def _actor(user: dict | None) -> dict:
    user = user or {}
    result = {"actor": user.get("login") or ""}
    if user.get("id"):
        result["actorId"] = str(user["id"])
    return result


async def _json(args: list[str], expected: type, *, optional: bool = False):
    result = await run_gh(args, idempotent=True)
    if not result.ok:
        inaccessible = result.status_code in {403, 404} or bool(_INACCESSIBLE.search(result.stderr))
        if optional and inaccessible:
            return expected()
        raise ReadError(inaccessible=inaccessible)
    try:
        value = json.loads(result.stdout)
    except ValueError as exc:
        raise ReadError() from exc
    if not isinstance(value, expected):
        raise ReadError()
    return value


async def _pages(
    endpoint: str, *, field: str | None = None, suffix: str = "", limit: int | None = None,
    optional: bool = False,
) -> list[dict]:
    rows = []
    page = 1
    total = None
    while True:
        path = f"{endpoint}?per_page={_PAGE_SIZE}{suffix}&page={page}"
        response = await _json(["api", path], dict if field else list, optional=optional)
        batch = response.get(field) if field else response
        if not isinstance(batch, list) or any(not isinstance(row, dict) for row in batch):
            raise ReadError()
        if field:
            current_count = response.get("total_count")
            if type(current_count) is not int or current_count < 0:
                raise ReadError()
            if total is not None and current_count != total:
                raise ReadError()
            total = current_count
        rows.extend(batch)
        if limit is not None and len(rows) >= limit:
            return rows[:limit]
        if total is not None and len(rows) >= total:
            if len(rows) != total:
                raise ReadError()
            return rows
        if len(batch) < _PAGE_SIZE:
            if total is not None:
                raise ReadError()
            return rows
        page += 1


def _notes(rows: list[dict], *, review: bool = False) -> list[dict]:
    notes = [
        {
            "id": row["id"],
            **_actor(row.get("user")),
            "at": _time(row.get("submitted_at" if review else "created_at")),
            "text": (row.get("body") or "")[:4000],
            "signed": bool(re.search(r"(?:^|\n)— [^\n]+, via Cláudio Maestro\s*\Z", row.get("body") or "")),
            "url": row.get("html_url"),
            **({"reviewState": row.get("state")} if review else {}),
        }
        for row in rows if type(row.get("id")) is int and row["id"] > 0
        and (not review or str(row.get("state")).upper() != "PENDING")
    ]
    return sorted(notes, key=lambda note: (note["at"] or 0, note["id"]))[-_MAX_ITEMS:]


async def _timeline(endpoint: str) -> list[dict]:
    rows = await _pages(f"{endpoint}/timeline", optional=True)
    return [
        {
            "event": row["event"],
            "id": row.get("id"),
            "at": _time(row.get("created_at")) or _time((row.get("committer") or {}).get("date")),
            **_actor(row.get("actor")),
            "label": (row.get("label") or {}).get("name"),
            "sha": row.get("sha") or (row.get("after_commit") or {}).get("sha"),
        }
        for row in rows if row.get("event") in _EVENTS
    ][-_MAX_ITEMS:]


def _latest(rows: list[dict], key) -> list[dict]:
    newest = {}
    for row in rows:
        identifier = key(row)
        prior = newest.get(identifier)
        if prior is None or (row.get("id") or 0) > (prior.get("id") or 0):
            newest[identifier] = row
    return list(newest.values())


async def _checks(endpoint: str, sha: str) -> dict:
    if not _SHA.fullmatch(sha):
        raise ReadError()
    base = f"{endpoint}/commits/{sha}"
    checks = _latest(await _pages(f"{base}/check-runs", field="check_runs"),
                     lambda check: ((check.get("app") or {}).get("id"),
                                    (check.get("check_suite") or {}).get("id"), check.get("name")))
    statuses = _latest(await _pages(f"{base}/statuses"), lambda status: status.get("context"))

    pending = any(check.get("status") != "completed" for check in checks) or any(
        status.get("state") == "pending" for status in statuses
    )
    failed = [str(check.get("name") or check.get("id")) for check in checks
              if check.get("status") == "completed" and check.get("conclusion") not in _PASS]
    failed.extend(str(status.get("context") or status.get("id")) for status in statuses
                  if status.get("state") not in {"success", "pending"})
    completed = [_time(check.get("completed_at")) for check in checks]
    completed.extend(_time(status.get("created_at")) for status in statuses)
    occurrence = [f"check:{check.get('id')}:{check.get('completed_at') or ''}" for check in checks]
    occurrence.extend(f"status:{status.get('id')}" for status in statuses)
    return {
        "hasChecks": bool(checks or statuses),
        "verdict": "pending" if pending or not occurrence else "failed" if failed else "passed",
        "occurrence": ",".join(sorted(occurrence)),
        "ciCompletedAt": max((value for value in completed if value is not None), default=None),
        "failedChecks": failed,
    }


def _labels(data: dict) -> list[str]:
    return [row["name"] for row in data.get("labels", []) if isinstance(row.get("name"), str)]


async def read(repo: str, number: int, kind: str, now: int) -> dict:
    validate_repo(repo)
    validate_number(number)
    if kind not in {"subject", "pr", "issue", "run"}:
        raise ValueError("Unknown GitHub target kind")
    base = f"repos/{repo}"
    endpoint = f"{base}/issues/{number}"
    snapshot = {"repo": repo.lower(), "number": number, "readAt": now, "verdict": None}
    if kind == "run":
        data = await _json(["run", "view", str(number), "--repo", repo, "--json", _RUN_FIELDS], dict)
        return {
            **snapshot, "kind": "run", "state": str(data["status"]).lower(),
            "conclusion": data.get("conclusion"), "updatedAt": _time(data.get("updatedAt")),
            "url": data.get("url"), "title": data.get("name"), "headRefOid": data.get("headSha"),
        }
    issue = await _json(["api", endpoint], dict) if kind in {"issue", "subject"} else None
    if kind == "subject":
        kind = "pr" if issue.get("pull_request") is not None else "issue"
    if kind == "pr":
        data = await _json(["pr", "view", str(number), "--repo", repo, "--json", _PR_FIELDS], dict)
        sha = data.get("headRefOid") or ""
        ci = await _checks(base, sha)
        pulls = f"{base}/pulls/{number}"
        reviews = await _pages(f"{pulls}/reviews")
        review_comments = await _pages(
            f"{pulls}/comments", suffix="&sort=created&direction=desc", limit=_MAX_ITEMS,
        )
        snapshot.update(
            **ci, isDraft=data.get("isDraft"), mergeable=data.get("mergeable"), headRefOid=sha,
            labels=_labels(data), url=data.get("url"), title=data.get("title"),
            state=str(data["state"]).lower(), mergedAt=_time(data.get("mergedAt")),
            closedAt=_time(data.get("closedAt")), updatedAt=_time(data.get("updatedAt")),
            reviews=_notes(reviews, review=True), reviewComments=_notes(review_comments),
            **_actor(data.get("author")),
        )
    else:
        snapshot.update(
            state=str(issue["state"]).lower(), url=issue.get("html_url"), title=issue.get("title"),
            labels=_labels(issue), closedAt=_time(issue.get("closed_at")),
            updatedAt=_time(issue.get("updated_at")), **_actor(issue.get("user")),
        )
    timeline = await _timeline(endpoint)
    comments = await _pages(f"{endpoint}/comments", suffix="&sort=created&direction=desc", limit=_MAX_ITEMS)
    return {**snapshot, "kind": kind, "comments": _notes(comments), "timeline": timeline}
