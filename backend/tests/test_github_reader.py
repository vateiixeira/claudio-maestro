import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from claudio_maestro.github import diff, gh, reader, signin


def test_gh_retries_idempotent_http_failures_and_retains_safe_process_options(monkeypatch):
    proc = AsyncMock()
    proc.communicate.side_effect = [(b"", b"gh: Server Error (HTTP 503)"), (b"ok", b"")]
    type(proc).returncode = property(lambda self: 1 if self.communicate.await_count == 1 else 0)
    launch = AsyncMock(return_value=proc)
    delays = AsyncMock()
    monkeypatch.setattr(gh.asyncio, "create_subprocess_exec", launch)
    monkeypatch.setattr(gh.asyncio, "sleep", delays)
    result = asyncio.run(gh.run_gh(["api", "user"], idempotent=True))
    assert result.ok and result.stdout == "ok"
    delays.assert_awaited_once_with(0.25)
    args, kwargs = launch.await_args
    assert args == ("gh", "api", "user", "--include")
    assert kwargs["stdin"] == asyncio.subprocess.DEVNULL
    assert "cwd" not in kwargs
    assert kwargs["env"]["GH_PROMPT_DISABLED"] == "1"
    assert kwargs["env"]["GH_TELEMETRY"] == "false"
    assert kwargs["env"]["NO_COLOR"] == "1"


def test_gh_missing_and_budget_cache(monkeypatch):
    launch = AsyncMock(side_effect=FileNotFoundError)
    monkeypatch.setattr(gh.asyncio, "create_subprocess_exec", launch)
    assert asyncio.run(gh.run_gh(["api", "user"], idempotent=True)).missing
    monkeypatch.setattr(gh, "_budget", None)
    clock = [10, 100]
    monkeypatch.setattr(gh, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(gh, "_wall_time", lambda: clock[1])
    result = gh.GhResult(0, json.dumps({"resources": {
        "core": {"remaining": 49, "reset": 160},
        "graphql": {"remaining": 500, "reset": 160},
    }}))
    command = AsyncMock(return_value=result)
    monkeypatch.setattr(gh, "run_gh", command)

    async def check():
        assert not await gh.budget_available()
        clock[:] = [41, 131]
        assert not await gh.budget_available()
        command.assert_awaited_once()
        clock[:] = [71, 161]
        command.return_value = gh.GhResult()
        assert await gh.budget_available()
        assert command.await_count == 2

    asyncio.run(check())


def test_signin_status_and_login_cache(monkeypatch):
    monkeypatch.setattr(signin, "_status_cache", None)
    monkeypatch.setattr(signin, "_login_cache", None)
    command = AsyncMock(side_effect=[
        gh.GhResult(0, "fake-token"), gh.GhResult(0, "octocat"),
        gh.GhResult(1, stderr="keyring is locked"),
        gh.GhResult(1, stderr="not logged in"),
    ])
    monkeypatch.setattr(signin, "run_gh", command)

    async def check():
        assert await signin.status() == "signed-in"
        assert await signin.login() == "octocat"
        assert await signin.login() == "octocat"
        assert await signin.status(refresh=True) == "unread"
        assert await signin.login() is None
        assert await signin.status(refresh=True) == "signed-out"

    asyncio.run(check())


def test_issue_read_and_comment_diff(monkeypatch):
    issue = {"state": "open", "title": "Issue", "html_url": "https://example.test/issue/2"}
    comments = [{"id": 1, "body": "old", "user": {"login": "else"}}]

    async def command(args, *, idempotent):
        assert idempotent and args[0] == "api"
        if args[1] == "repos/o/r/issues/2":
            return gh.GhResult(0, json.dumps(issue))
        if "/timeline?" in args[1]:
            return gh.GhResult(0, "[]")
        assert "/comments?" in args[1]
        return gh.GhResult(0, json.dumps(comments))

    monkeypatch.setattr(reader, "run_gh", command)
    previous = asyncio.run(reader.read("o/r", 2, "subject", 10))
    assert previous["kind"] == "issue"
    assert diff.events(None, previous, "owner") == []
    comments.extend([
        {"id": 2, "body": "hello", "user": {"login": "guest"},
         "created_at": "2026-01-01T00:00:00Z"},
        {"id": 3, "body": "own", "user": {"login": "Owner"}},
        {"id": 4, "body": "hello\n\n— Bot, via Cláudio Maestro", "user": {"login": "guest"}},
    ])
    issue.update(state="closed", closed_at="2026-01-02T00:00:00Z")
    current = asyncio.run(reader.read("o/r", 2, "issue", 20))
    events = {event["event"]: event for event in diff.events(previous, current, "owner")}
    assert set(events) == {"comment", "issue_closed"}
    assert events["comment"]["occurredAt"] == 1767225600000
    assert events["comment"]["place"]["commentId"] == 2
    assert events["issue_closed"]["occurredAt"] == 1767312000000
    assert events["comment"]["subject"] == "o/r#2"


def test_target_validation_never_passes_untrusted_arguments(monkeypatch):
    command = AsyncMock()
    monkeypatch.setattr(reader, "run_gh", command)
    with pytest.raises((ValueError, reader.ReadError)):
        asyncio.run(reader.read("--hostname/r", -1, "subject", 10))
    command.assert_not_awaited()


def test_ci_rerun_and_six_hour_pending():
    since = 1000
    pending = {
        "kind": "pr", "repo": "o/r", "number": 2, "state": "open", "headRefOid": "abc",
        "verdict": "pending", "hasChecks": True, "occurrence": "a",
        "headSince": since, "readAt": since,
    }
    ttl = 6 * 60 * 60 * 1000
    late = dict(pending, readAt=since + ttl)
    events = diff.events(pending, late, "owner")
    assert [(event["event"], event["result"]) for event in events] == [("ci_finished", "pending")]
    assert diff.events(late, dict(late, readAt=since + ttl + 1), "owner") == []
    finished = dict(late, verdict="passed", occurrence="b", ciCompletedAt=since + ttl + 2)
    assert {event["event"] for event in diff.events(late, finished, "owner")} == {
        "ci_finished", "ci_passed",
    }
    rerun = dict(finished, occurrence="c", ciCompletedAt=since + ttl + 3)
    assert diff.events(finished, rerun, "owner")[0]["deliveryId"] != diff.events(
        late, finished, "owner",
    )[0]["deliveryId"]


def test_completed_run_surfaces_finish_time_and_filter_token():
    run = {"kind": "run", "repo": "o/r", "number": 3, "state": "completed",
           "conclusion": "failure", "updatedAt": 123, "readAt": 456}
    event, = diff.events(None, run, "owner")
    assert event["event"] == "workflow_finished"
    assert event["occurredAt"] == 123
    assert event["runId"] == "3"
    assert event["text"] == "[conclusion=failure]"
    assert diff.events(run, dict(run, readAt=457), "owner") == []


def test_pr_paginated_checks_and_no_duplicate_status(monkeypatch):
    sha = "a" * 40

    async def command(args, *, idempotent):
        assert idempotent
        if args[:2] == ["pr", "view"]:
            return gh.GhResult(0, json.dumps({
                "state": "OPEN", "isDraft": False, "mergeable": "MERGEABLE", "headRefOid": sha,
            }))
        path = args[1]
        if "/check-runs?" in path:
            first = path.endswith("&page=1")
            rows = [
                {"id": i, "name": str(i), "status": "completed", "conclusion": "success"}
                for i in (range(1, 101) if first else [101])
            ]
            if not first:
                rows[0].update(conclusion="failure", completed_at="2026-01-01T00:00:00Z")
            return gh.GhResult(0, json.dumps({"total_count": 101, "check_runs": rows}))
        if "/statuses?" in path:
            return gh.GhResult(0, json.dumps([
                {"id": 3, "context": "build", "state": "success"},
                {"id": 2, "context": "build", "state": "pending"},
            ]))
        return gh.GhResult(0, "[]")

    monkeypatch.setattr(reader, "run_gh", command)
    current = asyncio.run(reader.read("o/r", 2, "pr", 1767225601000))
    assert current["verdict"] == "failed"
    assert "status:2" not in current["occurrence"]
    assert "check:101:" in current["occurrence"]
    events = diff.events(None, current, "owner")
    assert {(event["event"], event["occurredAt"]) for event in events} == {
        ("ci_finished", 1767225600000), ("ci_failed", 1767225600000),
    }


def test_gh_cancellation_kills_and_drains_subprocess(monkeypatch):
    async def check():
        entered = asyncio.Event()
        proc = AsyncMock()
        proc.kill = lambda: None

        async def communicate(*args):
            if args:
                entered.set()
                await asyncio.Future()
            return b"", b""

        proc.communicate.side_effect = communicate
        monkeypatch.setattr(gh.asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
        task = asyncio.create_task(gh.run_gh(["api", "user"], idempotent=True))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert proc.communicate.await_count == 2

    asyncio.run(check())


def test_gh_api_header_handling_and_retry_after(monkeypatch):
    proc = AsyncMock()
    proc.communicate.side_effect = [
        (b"HTTP/2.0 429 Too Many Requests\r\nRetry-After: 2\r\n\r\n{}", b""),
        (b"HTTP/2.0 200 OK\nContent-Type: application/json\n\n{}", b""),
    ]
    type(proc).returncode = property(lambda self: 1 if self.communicate.await_count == 1 else 0)
    sleep = AsyncMock()
    monkeypatch.setattr(gh.asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
    monkeypatch.setattr(gh.asyncio, "sleep", sleep)
    result = asyncio.run(gh.run_gh(["api", "user"], idempotent=True))
    assert result.ok and result.stdout == "{}" and result.status_code == 200
    sleep.assert_awaited_once_with(2)


def test_public_github_host_and_token_redaction(monkeypatch):
    monkeypatch.setenv("GH_HOST", "example.invalid")
    monkeypatch.setenv("GH_REPO", "example.invalid/unrelated/project")
    proc = AsyncMock()
    proc.returncode = 0
    proc.communicate.return_value = (b"synthetic-secret", b"")
    launch = AsyncMock(return_value=proc)
    monkeypatch.setattr(gh.asyncio, "create_subprocess_exec", launch)
    result = asyncio.run(gh.run_gh(["auth", "token"], idempotent=True))
    env = launch.await_args.kwargs["env"]
    assert env["GH_HOST"] == "github.com"
    assert "GH_REPO" not in env
    assert "synthetic-secret" not in result.stdout + result.stderr + repr(result)


def test_timeline_head_and_owner_push():
    first = dict(repo="o/r", number=1, kind="pr", state="open", readAt=100, headRefOid="abc")
    current = dict(first, readAt=200, headRefOid="def", timeline=[
        {"event": "committed", "sha": "def", "actor": "ana", "at": 150},
    ])
    assert not diff.events(first, current, "ana")
    current["timeline"][0]["actor"] = "dan"
    [event] = diff.events(first, current, "ana")
    assert event["actor"] == "dan" and event["occurredAt"] == 150
    assert current["headSince"] == 200


def test_distinct_suites_with_same_job_name_do_not_hide_pending_checks(monkeypatch):
    checks = [
        {"id": 1, "name": "test", "app": {"id": 1}, "check_suite": {"id": 11}, "status": "in_progress"},
        {"id": 2, "name": "test", "app": {"id": 1}, "check_suite": {"id": 22},
         "status": "completed", "conclusion": "success"},
    ]
    monkeypatch.setattr(reader, "_pages", AsyncMock(side_effect=[checks, []]))
    verdict = asyncio.run(reader._checks("repos/o/r", "a"*40))
    assert verdict["verdict"] == "pending"
    assert "check:1:" in verdict["occurrence"]


def test_pending_ci_does_not_spend_wait_on_first_read():
    snapshot = {
        "kind": "pr", "repo": "o/r", "number": 2, "state": "open", "headRefOid": "abc",
        "verdict": "pending", "hasChecks": True, "readAt": 30_000_000,
        "timeline": [{"event": "committed", "sha": "abc", "at": 1}],
    }
    assert diff.events(None, snapshot, "ana") == []
    following = dict(snapshot, readAt=60_120_000)
    assert [event["event"] for event in diff.events(snapshot, following, "ana")] == ["ci_finished"]
    assert diff.events(following, dict(following, readAt=60_240_000), "ana") == []


def test_commit_date_does_not_start_ci_timer_before_push():
    head = {"kind": "pr", "repo": "o/r", "number": 2, "state": "open", "headRefOid": "def",
            "verdict": "pending", "hasChecks": True, "readAt": 30_000_000,
            "timeline": [{"event": "committed", "sha": "def", "at": 5}]}
    events = diff.events(dict(head, headRefOid="abc"), head, "ana")
    assert [event["event"] for event in events] == ["pr_pushed"]
    assert head["headSince"] == 30_000_000
