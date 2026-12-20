"""Translate changes between successive GitHub snapshots into automation events."""

import hashlib
import re

_SIX_HOURS = 6 * 60 * 60 * 1000
_OWNER_EVENTS = {
    "ci_finished", "ci_passed", "ci_failed", "pr_conflicted", "pr_merged", "pr_closed",
    "issue_closed", "workflow_finished",
}
_SIGNATURE = re.compile(r"(?:^|\n)— [^\n]+, via Cláudio Maestro\s*\Z")


def _find(current: dict, kind: str, **fields) -> dict:
    return next(
        (row for row in reversed(current.get("timeline", []))
         if row["event"] == kind and all(row.get(key) == val for key, val in fields.items())),
        {},
    )


def _head_event(current: dict, sha: str) -> dict:
    return _find(current, "head_ref_force_pushed", sha=sha) or _find(current, "committed", sha=sha)


def _ci(current: dict, previous: dict | None, emit) -> None:
    sha = current["headRefOid"]
    same_head = previous is not None and sha == previous.get("headRefOid")
    # The author/committer date can precede the actual push by days.
    head_event = _find(current, "head_ref_force_pushed", sha=sha)
    since = head_event.get("at") or current.get("headSince")
    if since is None and same_head:
        since = previous.get("headSince") or previous.get("readAt")
    current["headSince"] = since if since is not None else current["readAt"]
    sent = same_head and previous.get("pendingCiEmitted", False)
    current["pendingCiEmitted"] = sent

    if not current.get("hasChecks"):
        return
    result = current["verdict"]
    if result == "pending":
        threshold = current["headSince"] + _SIX_HOURS
        if previous is not None and not sent and current["readAt"] >= threshold:
            current["pendingCiEmitted"] = True
            emit("ci_finished", f"{sha}:pending", threshold, result=result)
        return
    occurrence = current.get("occurrence")
    if same_head and (previous.get("verdict"), previous.get("occurrence")) == (result, occurrence):
        return
    # Keep delivery IDs compact even for a head with hundreds of checks.
    token = hashlib.sha256(str(occurrence).encode()).hexdigest()
    identity = f"{sha}:{token}:{result}"
    failures = current.get("failedChecks") or []
    text = "\n".join(failures) if failures else None
    for kind in ("ci_finished", f"ci_{result}"):
        emit(kind, identity, current.get("ciCompletedAt"), result=result, text=text)


def events(previous: dict | None, current: dict, owner: str) -> list[dict]:
    """Derive events and carry the PR head timer forward in the new snapshot."""
    repo, number, kind = current["repo"], current["number"], current["kind"]
    subject = repo if kind == "run" else f"{repo}#{number}"
    target = f"{repo}/actions/runs/{number}" if kind == "run" else subject
    found = []

    def emit(
        name, occurrence, at=None, details=None, *, result=None, text=None, label=None,
        comment=False,
    ):
        details = details or {}
        actor = details.get("actor") or ""
        from_owner = bool(owner and actor.casefold() == owner.casefold())
        if details.get("signed") or (text and _SIGNATURE.search(text)):
            return
        if from_owner and name not in _OWNER_EVENTS:
            return
        url = details.get("url") or current.get("url") or ""
        place = {"repo": repo, "number": number, "kind": kind, "url": url}
        if comment:
            place.update(commentId=details["id"], commentKind=name)
        event = {
            "source": "github", "event": name, "subject": subject, "url": url,
            "occurredAt": current["readAt"] if at is None else at, "actor": actor,
            "deliveryId": f"{target}:{name}:{occurrence}", "place": place,
        }
        if details.get("actorId"):
            event["actorId"] = details["actorId"]
        if actor and owner:
            event["fromOwner"] = from_owner
        if result is not None:
            event["result"] = result
        if text is not None:
            event["text"] = text
        if label is not None:
            event["label"] = label
        if kind == "run":
            event["runId"] = str(number)
        found.append(event)

    state = current["state"]
    old_state = previous.get("state") if previous else None
    if kind == "run":
        if state == "completed" and (
            old_state != state or current.get("updatedAt") != previous.get("updatedAt")
        ):
            conclusion = current.get("conclusion") or ""
            at = current.get("updatedAt")
            emit("workflow_finished", at or number, at, result=conclusion,
                 text=f"[conclusion={conclusion}]")
        return found

    if kind == "pr":
        _ci(current, previous, emit)
        if current.get("mergeable") == "CONFLICTING" and (
            not previous or previous.get("mergeable") != "CONFLICTING"
        ):
            identity = previous.get("readAt") if previous else current.get("headRefOid")
            emit("pr_conflicted", identity)
    if state != old_state and state in {"closed", "merged"}:
        transition = _find(current, state)
        at = current.get("mergedAt" if state == "merged" else "closedAt") or transition.get("at")
        emit(f"{kind}_{state}", transition.get("id") or at or number, at, transition)

    if previous is None:
        return found
    if kind == "pr":
        sha = current.get("headRefOid")
        if sha and sha != previous.get("headRefOid"):
            pushed = _head_event(current, sha)
            emit("pr_pushed", pushed.get("id") or f"{previous.get('headRefOid')}:{sha}",
                 pushed.get("at"), pushed)
        if previous.get("isDraft") is True and current.get("isDraft") is False:
            ready = _find(current, "ready_for_review")
            emit("pr_ready", ready.get("id") or previous["readAt"], ready.get("at"), ready)

    for label in sorted(set(current.get("labels", [])) - set(previous.get("labels", []))):
        change = _find(current, "labeled", label=label)
        emit("labeled", change.get("id") or f"{label}:{previous['readAt']}",
             change.get("at"), change, label=label)
    for key, name in (("comments", "comment"), ("reviewComments", "review_comment"), ("reviews", "review")):
        seen = {note["id"] for note in previous.get(key, [])}
        for note in current.get(key, []):
            if note["id"] not in seen and str(note.get("reviewState")).upper() != "PENDING":
                emit(name, note["id"], note.get("at"), note, text=note.get("text"), comment=name != "review")
    return sorted(found, key=lambda event: event["occurredAt"])
