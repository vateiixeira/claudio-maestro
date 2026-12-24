from dataclasses import asdict

import pytest
from test_git_api import add_project, api, factory, spawn  # noqa: F401

from claudio_maestro.codex_edits import CodexEdits, include_codex_edits
from claudio_maestro.conversation import ToolItem


def edit(tool_id, changes, **overrides):
    fields = {
        "id": tool_id,
        "tool_use_id": tool_id,
        "name": "Codex: alterações em arquivos",
        "input": {"changes": changes},
        "result": {"is_error": False},
        "streaming": False,
    }
    return ToolItem(**(fields | overrides))


def test_session_changes_keeps_edits_from_discarded_items(api, home, monkeypatch):
    root = home / "project"
    project = add_project(api, root)
    sid = api.post(f"/api/projects/{project['id']}/sessions").json()["session_id"]
    manager = api.app.state.sessions
    session = manager.get(sid)
    recent = edit("recent", {
        "both.py": {"type": "add", "content": "new\n"},
        "truncated.py": {"type": "add", "content": "one\n"},
    })
    session.builder.items.append(recent)
    (root / "outside.py").symlink_to(home / "outside.py")
    old_edits = session.builder.codex_edits
    old_edits.remember(edit("pruned", {
        "old.py": {"type": "add", "content": "a\nb\n"},
        "both.py": {"type": "update", "diff": "@@ -1,2 +1 @@\n-a\n-b\n+c\n"},
        "truncated.py": {"type": "add", "content": "…[cortado 1 caracteres]"},
        "outside.py": {"type": "add", "content": "x\ny\nz\n"},
    }))

    async def fake_open(session_id):
        return {"items": [asdict(recent)]}

    async def fake_transcript_edits(session_id):
        # The builder can prune again while the route is awaiting the transcript.
        session.builder.items.remove(recent)
        old_edits.remember(recent)
        return []

    monkeypatch.setattr(manager, "open", fake_open)
    monkeypatch.setattr(manager, "transcript_edits", fake_transcript_edits)
    response = api.get(f"/api/sessions/{sid}/changes")

    assert response.status_code == 200
    (group,) = response.json()["repos"]
    assert [(f["rel_path"], f["added"], f["removed"]) for f in group["files"]] == [
        ("both.py", 2, 2), ("old.py", 2, 0), ("truncated.py", None, None),
    ]


def test_remember_compacts_successful_edits_without_resolving_paths(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    changes = {
        "./target.py": {"type": "update", "diff": "@@ -1 +1 @@\n-old\n+new\n"},
        "gone.py": {"type": "delete", "content": "old\n"},
    }
    completion = [
        {"path": "target.py", "kind": "update",
         "diff": "@@ -1 +1,2 @@\n-old\n+new\n+extra\n"},
    ]
    completed = edit("success", changes, result={"is_error": False, "content": completion})
    before = asdict(completed)
    link = tmp_path / "alias.py"
    link.symlink_to(tmp_path / "target.py")

    def no_realpath(*args, **kwargs):
        raise AssertionError("remember must not resolve paths")

    old_edits = CodexEdits()
    with monkeypatch.context() as patch:
        patch.setattr("os.path.realpath", no_realpath)
        old_edits.remember(completed)
        old_edits.remember(edit("alias", {"alias.py": {"type": "add", "content": "extra\n"}}))
        old_edits.remember(edit("truncated", {
            "truncated.py": {"type": "add", "content": "…[cortado 1 caracteres]"},
        }))
        old_edits.remember(edit("unsafe", {"bad\x00path": {"type": "add", "content": "x\n"}}))
        old_edits.remember(edit("streaming", changes, streaming=True))
        old_edits.remember(edit("pending", changes, result=None))
        old_edits.remember(edit("failed", changes, result={"is_error": True}))
        old_edits.remember(edit("other", changes, name="Read"))
    assert asdict(completed) == before
    expected = {
        tmp_path / "target.py": [3, 1],
        tmp_path / "gone.py": [0, 1],
        tmp_path / "truncated.py": None,
    }
    returned = old_edits.counts(tmp_path)
    assert returned == expected
    returned[tmp_path / "target.py"][0] = 100
    assert old_edits.counts(tmp_path) == expected


@pytest.mark.parametrize("alias_kind", ["absolute", "symlink"])
def test_pruned_edit_uses_the_latest_known_patch_for_each_real_path(tmp_path, alias_kind):
    root = tmp_path.resolve()
    target = root / "target.py"
    if alias_kind == "absolute":
        alias = str(target)
    else:
        (root / "alias.py").symlink_to(target)
        alias = "alias.py"

    one_line = {"type": "add", "content": "one\n"}
    two_lines = {"type": "add", "content": "one\ntwo\n"}
    unknown = {"type": "add", "content": "…[cortado 1 caracteres]"}
    calls = [
        edit("first", {"target.py": one_line},
             result={"is_error": False, "content": {alias: two_lines}}),
        edit("same_paths", {"target.py": one_line},
             result={"is_error": False, "content": {alias: two_lines}}),
        edit("newer_same_path", {"target.py": two_lines, alias: two_lines},
             result={"is_error": False, "content": {"target.py": one_line}}),
        edit("unknown_alias", {"target.py": one_line},
             result={"is_error": False, "content": {alias: unknown}}),
    ]
    current = {}
    include_codex_edits(current, map(asdict, calls), root)
    assert current == {target: [6, 0]}

    pruned = CodexEdits()
    for call in calls:
        pruned.remember(call)
    assert pruned.counts(root) == current


def test_pruned_edit_with_unknown_alias_poison_totals_across_calls(tmp_path):
    root = tmp_path.resolve()
    target = root / "target.py"
    (root / "alias.py").symlink_to(target)
    old_edits = CodexEdits()
    old_edits.remember(edit("known", {"target.py": {"type": "add", "content": "line\n"}}))
    old_edits.remember(edit("unknown", {
        "alias.py": {"type": "add", "content": "…[cortado 1 caracteres]"},
        "other.py": {"type": "add", "content": "line\n"},
    }))
    assert old_edits.counts(root) == {target: None, root / "other.py": [1, 0]}
