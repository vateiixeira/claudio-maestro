"""The worktree of a worker: where it goes, what it starts from, and what is refused before git."""

import re
from pathlib import Path

import pytest
from git_helpers import commit_file, git, git_home, make_repo, set_identity  # noqa: F401

from claudio_maestro.orchestration import worktrees
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.worktrees import base_drift, create_worktree

pytestmark = pytest.mark.anyio


@pytest.fixture
def project(tmp_path: Path, git_home) -> Path:
    repo = make_repo(tmp_path / "proj")
    set_identity(repo)
    return repo


@pytest.fixture
def git_calls(monkeypatch) -> list[tuple]:
    """Every `run_git` the worktree module makes, while still running it."""
    calls: list[tuple] = []
    real = worktrees.run_git

    async def spy(repo, *args, **kwargs):
        calls.append((repo, args))
        return await real(repo, *args, **kwargs)

    monkeypatch.setattr(worktrees, "run_git", spy)
    return calls


def head(path: Path) -> str:
    return git(path, "rev-parse", "HEAD").strip()


async def test_new_top_level_uses_repo_head(project: Path):
    first = head(project)
    second = commit_file(project, "b.txt")
    made = await create_worktree(
        project, mode="new-top-level", coordinator_cwd=project, repo=None, name="topo", base_branch=None
    )
    assert made.path == project / ".claude" / "worktrees" / "topo"
    assert made.branch == "topo" and made.path.is_dir()
    assert head(made.path) == second != first
    assert git(made.path, "rev-parse", "--abbrev-ref", "HEAD").strip() == "topo"


async def test_start_new_child_creates_worktree_from_coordinator_head(project: Path):
    # The coordinator works in its own worktree, one commit ahead of the repository's HEAD.
    coordinator = await create_worktree(
        project, mode="new-top-level", coordinator_cwd=project, repo=None, name="coord", base_branch=None
    )
    ahead = commit_file(coordinator.path, "coord.txt")
    assert ahead != head(project)
    child = await create_worktree(
        project, mode="new-child", coordinator_cwd=coordinator.path, repo=None, name="filho",
        base_branch=None,
    )
    assert child.path == project / ".claude" / "worktrees" / "filho"
    assert head(child.path) == ahead
    assert (child.path / "coord.txt").exists()


async def test_base_branch_overrides_the_base(project: Path):
    first = head(project)
    git(project, "branch", "velha")
    commit_file(project, "b.txt")
    made = await create_worktree(
        project, mode="new-top-level", coordinator_cwd=project, repo=None, name="da-velha",
        base_branch="velha",
    )
    assert made.base == "velha" and head(made.path) == first


async def test_generated_name_and_branch(project: Path):
    made = await create_worktree(
        project, mode="new-top-level", coordinator_cwd=project, repo=None, name=None,
        base_branch=None, title="Corrigir o Botão de Salvar!",
    )
    assert re.fullmatch(r"corrigir-o-botao-de-salvar-[0-9a-f]{4}", made.branch)
    assert made.path.name == made.branch
    assert git(made.path, "rev-parse", "--abbrev-ref", "HEAD").strip() == made.branch


async def test_a_title_with_nothing_to_slug_gets_a_plain_name(project: Path):
    made = await create_worktree(
        project, mode="new-top-level", coordinator_cwd=project, repo=None, name=None,
        base_branch=None, title="???",
    )
    assert re.fullmatch(r"worker-[0-9a-f]{4}", made.branch)


async def test_a_folder_of_several_repos_needs_repo_and_accepts_it_for_new_child(
    tmp_path: Path, git_home
):
    folder = tmp_path / "multi"
    folder.mkdir()
    one = make_repo(folder / "one")
    set_identity(one)
    other = make_repo(folder / "other")
    set_identity(other)
    with pytest.raises(OrchestrationError) as refused:
        await create_worktree(
            folder, mode="new-child", coordinator_cwd=folder, repo=None, name="x", base_branch=None
        )
    assert refused.value.code == "invalid_argument" and "--repo" in refused.value.message
    # new-child with --repo from a plain folder: there is no parent worktree, so it starts at the repo HEAD.
    made = await create_worktree(
        folder, mode="new-child", coordinator_cwd=folder, repo="other", name="x", base_branch=None
    )
    assert made.path == other / ".claude" / "worktrees" / "x"
    assert head(made.path) == head(other)


async def test_duplicate_name_is_refused_without_a_second_worktree(project: Path):
    await create_worktree(
        project, mode="new-top-level", coordinator_cwd=project, repo=None, name="igual", base_branch=None
    )
    with pytest.raises(OrchestrationError) as refused:
        await create_worktree(
            project, mode="new-top-level", coordinator_cwd=project, repo=None, name="igual",
            base_branch=None,
        )
    assert refused.value.code == "invalid_argument"


@pytest.mark.parametrize("name", ["..", "a..b", "-x", ".oculto", "x/y", "a b", "x.lock", "x" * 64, ""])
async def test_bad_names_are_refused_before_git(project: Path, git_calls, name):
    with pytest.raises(OrchestrationError) as refused:
        await create_worktree(
            project, mode="new-top-level", coordinator_cwd=project, repo=None, name=name,
            base_branch=None,
        )
    assert refused.value.code == "invalid_argument"
    assert git_calls == []


@pytest.mark.parametrize("base", ["--force", "-b", "a..b", "x y", "HEAD^{commit}", "refs/heads/"])
async def test_bad_bases_are_refused_before_git(project: Path, git_calls, base):
    with pytest.raises(OrchestrationError):
        await create_worktree(
            project, mode="new-top-level", coordinator_cwd=project, repo=None, name="ok",
            base_branch=base,
        )
    assert git_calls == []


async def test_repo_or_worktree_outside_project_refused_before_git(
    tmp_path: Path, project: Path, git_calls
):
    outside = make_repo(tmp_path / "fora")
    link = project / "elo"
    link.symlink_to(outside)
    escape_cwd = tmp_path / "solto"
    escape_cwd.mkdir()
    cases = [
        # A repository outside the project, by absolute path and by relative path.
        dict(coordinator_cwd=project, repo=str(outside), name="a"),
        dict(coordinator_cwd=project, repo="../fora", name="b"),
        # A link inside the project that leads out of it.
        dict(coordinator_cwd=project, repo=str(link), name="c"),
        # A coordinator folder outside the project.
        dict(coordinator_cwd=escape_cwd, repo=None, name="d"),
        dict(coordinator_cwd=outside, repo=None, name="e"),
        # A name that climbs out.
        dict(coordinator_cwd=project, repo=None, name="../../x"),
        dict(coordinator_cwd=project, repo=None, name=".."),
    ]
    for case in cases:
        with pytest.raises(OrchestrationError) as refused:
            await create_worktree(project, mode="new-top-level", base_branch=None, **case)
        assert refused.value.code == "invalid_argument", case
    assert git_calls == []
    assert not (outside / ".claude").exists() and not (tmp_path / "x").exists()


async def test_a_link_at_claude_worktrees_cannot_lead_the_worktree_out(
    tmp_path: Path, project: Path, git_calls
):
    outside = tmp_path / "destino"
    outside.mkdir()
    (project / ".claude").mkdir()
    (project / ".claude" / "worktrees").symlink_to(outside)
    with pytest.raises(OrchestrationError):
        await create_worktree(
            project, mode="new-top-level", coordinator_cwd=project, repo=None, name="escapou",
            base_branch=None,
        )
    assert git_calls == [] and list(outside.iterdir()) == []


async def test_a_coordinator_worktree_of_a_repo_outside_the_project_is_refused(
    tmp_path: Path, project: Path, git_calls
):
    other = make_repo(tmp_path / "outro")
    set_identity(other)
    foreign = tmp_path / "outro-wt"
    git(other, "worktree", "add", "-q", "-b", "wt", str(foreign))
    with pytest.raises(OrchestrationError):
        await create_worktree(
            project, mode="new-child", coordinator_cwd=foreign, repo=None, name="f", base_branch=None
        )
    assert git_calls == []


async def test_base_drift_counts_what_the_base_has_and_the_worktree_lacks(project: Path):
    made = await create_worktree(
        project, mode="new-top-level", coordinator_cwd=project, repo=None, name="atras", base_branch=None
    )
    assert await base_drift(made.path, "main") is None
    for number in range(7):
        commit_file(project, f"novo{number}.txt", message=f"novo assunto {number}")
    drift = await base_drift(made.path, "main")
    assert drift is not None and drift.behind == 7 and drift.base == "main"
    assert drift.subjects[0] == "novo assunto 6" and len(drift.subjects) == 5
    assert await base_drift(made.path, "nao-existe") is None
    assert await base_drift(made.path, "--version") is None


def test_valid_name_rules():
    assert worktrees.valid_name("a1._-b")
    assert not worktrees.valid_name("a..b") and not worktrees.valid_name("a.lock")
