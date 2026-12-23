"""Where a path cited in a reply is, when it does not open as written."""

from pathlib import Path

from git_helpers import git, make_repo
from test_git_api import add_project, api, factory, spawn  # noqa: F401 (fixtures)

from claudio_maestro import filelocate


def session(api, folder: Path) -> str:  # noqa: F811
    project = add_project(api, folder)
    return api.post(f"/api/projects/{project['id']}/sessions").json()["session_id"]


def locate(api, sid: str, path: str, **kwargs):  # noqa: F811
    return api.get(f"/api/sessions/{sid}/locate", params={"path": path}, **kwargs)


def write(path: Path, text: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def paths(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [c["path"] for c in response.json()["candidates"]]


def test_finds_a_path_written_from_a_nested_repository(api, home):  # noqa: F811
    root = home / "proj"
    web = make_repo(root / "web")
    target = write(web / "backend" / "music" / "api.py")
    write(web / "other_backend" / "music" / "api.py")
    write(web / "x" / "notbackend" / "music" / "api.py")
    sid = session(api, root)

    response = locate(api, sid, "backend/music/api.py")
    assert paths(response) == [str(target)]
    body = response.json()
    assert body["kind"] == "missing"
    assert body["total"] == 1
    assert body["candidates"][0] == {
        "path": str(target), "relative": "web/backend/music/api.py", "type": "file",
    }
    assert paths(locate(api, sid, "./backend/music/api.py")) == [str(target)]


def test_finds_ignored_files_and_folders_from_the_top_of_each_repository(api, home):  # noqa: F811
    root = home / "proj"
    web = make_repo(root / "web")
    write(web / ".gitignore", "docs/\n")
    plan = write(web / "docs" / "plano.md")
    sid = session(api, root)
    assert paths(locate(api, sid, "docs/plano.md")) == [str(plan)]
    found = locate(api, sid, "docs/").json()["candidates"]
    assert found == [{"path": str(web / "docs"), "relative": "web/docs", "type": "directory"}]


def test_lists_every_candidate_the_shallowest_first_and_limits_the_answer(api, home, monkeypatch):  # noqa: F811
    root = make_repo(home / "proj")
    deep = write(root / "a" / "b" / "models.py")
    shallow = write(root / "z" / "models.py")
    sid = session(api, root)
    assert paths(locate(api, sid, "models.py")) == [str(shallow), str(deep)]

    monkeypatch.setattr(filelocate, "MAX_CANDIDATES", 1)
    body = locate(api, sid, "models.py").json()
    assert [c["path"] for c in body["candidates"]] == [str(shallow)]
    assert body["total"] == 2


def test_a_file_of_a_removed_worktree_is_found_in_the_repository(api, home):  # noqa: F811
    root = make_repo(home / "proj")
    target = write(root / "docs" / "guia.md")
    sid = session(api, root)
    gone = root / ".claude" / "worktrees" / "tarefa" / "docs" / "guia.md"
    assert paths(locate(api, sid, str(gone))) == [str(target)]
    assert paths(locate(api, sid, ".claude/worktrees/tarefa/docs/guia.md")) == [str(target)]
    assert paths(locate(api, sid, str(root / ".worktrees" / "tarefa" / "docs" / "guia.md"))) == [str(target)]


def test_opens_from_the_worktree_the_session_recorded(api, home):  # noqa: F811
    root = make_repo(home / "proj")
    wt = root / ".claude" / "worktrees" / "x"
    git(root, "worktree", "add", "-q", "-b", "feat", str(wt))
    write(wt / "so-na-worktree.md", "wt")
    sid = session(api, root)
    # The transcript stayed in the main folder, so `work_dir` is not the worktree.
    api.app.state.sessions.get(sid).record.worktree_path = str(wt)
    response = api.get(f"/api/sessions/{sid}/markdown", params={"path": "so-na-worktree.md"})
    assert response.json()["content"] == "wt"


def test_lists_a_folder_with_the_folders_first(api, home):  # noqa: F811
    root = home / "proj"
    write(root / "docs" / "b.md")
    write(root / "docs" / "A.md")
    write(root / "docs" / "sub" / "c.md")
    sid = session(api, root)
    body = locate(api, sid, "docs").json()
    assert body["kind"] == "directory"
    assert body["path"] == str(root / "docs")
    assert [(e["relative"], e["type"]) for e in body["entries"]] == [
        ("sub", "directory"), ("A.md", "file"), ("b.md", "file"),
    ]
    assert body["entries"][0]["path"] == str(root / "docs" / "sub")
    assert locate(api, sid, str(root / "docs")).json()["kind"] == "directory"


def test_limits_the_folder_listing(api, home, monkeypatch):  # noqa: F811
    root = home / "proj"
    for name in ("a", "b", "c"):
        write(root / "docs" / name)
    sid = session(api, root)
    monkeypatch.setattr(filelocate, "MAX_ENTRIES", 2)
    body = locate(api, sid, "docs").json()
    assert [e["relative"] for e in body["entries"]] == ["a", "b"]
    assert body["total"] == 3


def test_never_looks_outside_the_projects(api, home, tmp_path):  # noqa: F811
    root = home / "proj"
    root.mkdir()
    write(home / "fora" / "segredo.txt")
    (root / "atalho").symlink_to(home / "fora")
    (root / "sub").mkdir()
    (root / "sub" / "segredo.txt").symlink_to(home / "fora" / "segredo.txt")
    sid = session(api, root)
    for path in (str(home / "fora"), str(home / "fora" / "segredo.txt"), "../fora/segredo.txt", "../fora", "atalho", "~", "/etc"):
        body = locate(api, sid, path).json()
        assert body == {"kind": "outside", "path": None, "entries": [], "candidates": [], "total": 0}, path
    assert paths(locate(api, sid, "segredo.txt")) == []
    assert paths(locate(api, sid, "x/../../fora/segredo.txt")) == []


def test_says_when_the_file_exists_and_when_nothing_matches(api, home):  # noqa: F811
    root = home / "proj"
    target = write(root / "a.bin")
    sid = session(api, root)
    assert locate(api, sid, "a.bin").json()["kind"] == "file"
    assert locate(api, sid, "a.bin").json()["path"] == str(target)
    body = locate(api, sid, "sumiu.py").json()
    assert (body["kind"], body["total"]) == ("missing", 0)


def test_refuses_bad_requests(api, home):  # noqa: F811
    root = home / "proj"
    root.mkdir()
    sid = session(api, root)
    assert locate(api, sid, " ").status_code == 400
    assert locate(api, sid, "a\x00b").status_code == 400
    assert locate(api, "nao-existe", "a.md").status_code == 404
    assert locate(api, sid, "a.md", headers={"X-Maestro": ""}).status_code == 403


def test_finds_a_file_created_after_the_listing_was_cached(api, home):  # noqa: F811
    root = make_repo(home / "proj")
    write(root / "a" / "velho.py")
    sid = session(api, root)
    assert paths(locate(api, sid, "novo.py")) == []
    created = write(root / "a" / "novo.py")
    assert paths(locate(api, sid, "novo.py")) == [str(created)]
