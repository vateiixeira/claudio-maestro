"""The git worktree of a worker: `<repo>/.claude/worktrees/<name>`, on a branch of the same name.

Every path here is checked against the project folder before git is asked anything: the
coordinator's folder, the repository named with `--repo`, the target folder and the name. The
checks look at the disk (`realpath`, `.git` markers, the pointers of a linked worktree) and start
no process, so a refusal never reaches git. Git itself only runs through `run_git`, with its
arguments as a list.

`new-child` starts from the HEAD of the coordinator's own worktree, `new-top-level` from the HEAD
of the repository; `--base-branch` replaces either.
"""

import os
import re
import secrets
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from claudio_maestro.gitinfo import GitError, run_git
from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.preamble import BaseDrift
from claudio_maestro.security import PathNotAllowedError, is_within, resolve_within
from claudio_maestro.textsafety import is_control
from claudio_maestro.worktree import linked_worktree

NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")
# A branch or tag name, and nothing that could read as an option or a revision expression.
BASE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,254}$")
SLUG_LENGTH = 40
GENERATE_TRIES = 8
# The most repositories `repo_roots` names for a folder that is not one.
MAX_SUBFOLDER_REPOS = 20

Mode = Literal["new-child", "new-top-level"]


@dataclass(frozen=True)
class CreatedWorktree:
    path: Path
    branch: str
    # The base branch named with `--base-branch`, or the commit the worktree started from.
    base: str


@dataclass(frozen=True)
class Target:
    """Where a worktree is made: the repository, and the coordinator's worktree it branches from."""

    repo: Path
    parent: Path | None


def _invalid(message: str) -> OrchestrationError:
    return OrchestrationError("invalid_argument", message, {"effects_applied": False})


def valid_name(name: str) -> bool:
    """A name that is both a safe folder name and a branch name git accepts."""
    return (
        NAME_PATTERN.fullmatch(name) is not None
        and ".." not in name
        and not name.endswith((".", ".lock"))
    )


def valid_base(base: str) -> bool:
    return (
        BASE_PATTERN.fullmatch(base) is not None
        and ".." not in base
        and "//" not in base
        and not base.endswith(("/", ".", ".lock"))
    )


def slug(title: str) -> str:
    folded = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-z0-9]+", "-", folded.lower()).strip("-")[:SLUG_LENGTH].strip("-")
    return text or "worker"


def generated_name(title: str) -> str:
    return f"{slug(title)}-{secrets.token_hex(2)}"


def _real(path: str | os.PathLike[str]) -> Path:
    return Path(os.path.realpath(path))


def _is_repo_root(path: Path) -> bool:
    """A real checkout: `.git` is a folder of its own, not a link and not a worktree's pointer."""
    marker = path / ".git"
    try:
        return marker.is_dir() and not marker.is_symlink()
    except OSError:
        return False


def repo_roots(project_path: str | os.PathLike[str]) -> list[Path]:
    """The repositories of a project folder, with no git process: the folder itself when it is one,
    else its direct subfolders that are, by name. Links are not followed, a name with a control
    character or a line break is left out, and the list stops at `MAX_SUBFOLDER_REPOS`. A folder
    that is missing or cannot be read has none."""
    root = Path(project_path)
    if _is_repo_root(root):
        return [root]
    try:
        with os.scandir(root) as entries:
            names = sorted(entry.name for entry in entries if entry.is_dir(follow_symlinks=False))
    except OSError:
        return []
    found: list[Path] = []
    for name in names:
        if any(is_control(char) for char in name):
            continue
        if _is_repo_root(root / name):
            found.append(root / name)
            if len(found) == MAX_SUBFOLDER_REPOS:
                break
    return found


def _inside(path: Path, root: Path) -> bool:
    return is_within(path, root)


def resolve_target(
    project_path: str | os.PathLike[str],
    *,
    mode: Mode,
    coordinator_cwd: str | os.PathLike[str],
    repo: str | os.PathLike[str] | None,
) -> Target:
    """The repository and the parent worktree for a new worktree, with no git process.

    The coordinator must be in the project folder or in a linked worktree of a repository inside
    it. `repo` (a folder; relative ones start at the project) must be the root of a repository
    inside the project. Without it, the repository is the coordinator's own (it has to be one),
    and a project folder holding several repositories asks for `--repo`.
    """
    root = _real(project_path)
    cwd = _real(coordinator_cwd)
    proof = linked_worktree(cwd)
    own_repo: Path | None = None
    parent: Path | None = None
    if proof is not None:
        if not _inside(proof.main_repo, root):
            raise _invalid(
                texts.WORKTREE_OUTSIDE_PROJECT.format(
                    what="O repositório da worktree do coordenador", path=proof.main_repo
                )
            )
        own_repo, parent = proof.main_repo, proof.path
    elif _inside(cwd, root):
        if _is_repo_root(cwd):
            own_repo, parent = cwd, cwd
    else:
        raise _invalid(texts.WORKTREE_PARENT_UNPROVEN)
    if repo is not None:
        try:
            chosen = resolve_within(repo, [root], base=root)
        except PathNotAllowedError:
            raise _invalid(
                texts.WORKTREE_OUTSIDE_PROJECT.format(what="O --repo", path=os.fspath(repo))
            ) from None
        if not _is_repo_root(chosen):
            raise _invalid(texts.WORKTREE_REPO_INVALID.format(path=chosen))
    elif own_repo is not None:
        chosen = own_repo
    else:
        raise _invalid(texts.WORKTREE_NEEDS_REPO)
    # The parent counts only when it belongs to the repository the worktree is made in.
    keep_parent = mode == "new-child" and parent is not None and own_repo == chosen
    return Target(chosen, parent if keep_parent else None)


async def _commit(directory: Path, ref: str) -> str | None:
    """The commit `ref` names in `directory`, or None."""
    try:
        code, out, _ = await run_git(directory, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}")
    except GitError:
        return None
    return out.strip() if code == 0 and out.strip() else None


async def create_worktree(
    project_path: str | os.PathLike[str],
    *,
    mode: Mode,
    coordinator_cwd: str | os.PathLike[str],
    repo: str | os.PathLike[str] | None,
    name: str | None,
    base_branch: str | None,
    title: str = "",
) -> CreatedWorktree:
    """Make the worktree of a worker and return where it is. Refusals are `invalid_argument` and
    leave nothing behind; every check but the last two (the commit to start from and git itself)
    is made before a git process starts."""
    if name is not None and not valid_name(name):
        raise _invalid(texts.WORKTREE_NAME_INVALID.format(name=name))
    if base_branch is not None and not valid_base(base_branch):
        raise _invalid(texts.WORKTREE_BASE_INVALID.format(base=base_branch))
    root = _real(project_path)
    target = resolve_target(root, mode=mode, coordinator_cwd=coordinator_cwd, repo=repo)
    chosen = name
    path = None
    for _ in range(GENERATE_TRIES if name is None else 1):
        chosen = name or generated_name(title)
        path = target.repo / ".claude" / "worktrees" / chosen
        if not os.path.lexists(path):
            break
    else:
        path = None
    if chosen is None or path is None or os.path.lexists(path):
        raise _invalid(texts.WORKTREE_EXISTS.format(path=path or target.repo))
    # The folder must stay inside the repository (a link at `.claude` or `.claude/worktrees` could
    # lead out) and inside the project.
    if not (_inside(path, target.repo) and _inside(path, root)):
        raise _invalid(texts.WORKTREE_OUTSIDE_PROJECT.format(what="A worktree", path=path))
    if base_branch is not None:
        sha = await _commit(target.repo, base_branch)
        if sha is None:
            raise _invalid(texts.WORKTREE_BASE_MISSING.format(base=base_branch, repo=target.repo))
    else:
        sha = await _commit(target.parent or target.repo, "HEAD")
        if sha is None:
            raise _invalid(texts.WORKTREE_BASE_MISSING.format(base="HEAD", repo=target.repo))
    try:
        code, _, err = await run_git(target.repo, "worktree", "add", "-b", chosen, str(path), sha)
    except GitError as error:
        raise _invalid(texts.WORKTREE_GIT_FAILED.format(error=error)) from error
    if code != 0:
        raise _invalid(texts.WORKTREE_GIT_FAILED.format(error=(err.strip() or f"código {code}")))
    return CreatedWorktree(path=_real(path), branch=chosen, base=base_branch or sha)


async def base_drift(path: str | os.PathLike[str], base: str) -> BaseDrift | None:
    """How far HEAD in `path` is behind `base`: the commits of `base` it does not have, with the
    subjects of the five newest. None when it is not behind, or `base` cannot be read."""
    if not valid_base(base) and not re.fullmatch(r"[0-9a-f]{7,64}", base):
        return None
    directory = _real(path)
    try:
        code, out, _ = await run_git(directory, "rev-list", "--count", f"HEAD..{base}")
        if code != 0 or not out.strip().isdigit() or int(out) == 0:
            return None
        behind = int(out)
        code, log, _ = await run_git(directory, "log", "-5", "--format=%s", f"HEAD..{base}")
    except GitError:
        return None
    if code != 0:
        return None
    return BaseDrift(behind=behind, base=base, subjects=[line for line in log.splitlines() if line])


__all__ = [
    "CreatedWorktree",
    "Target",
    "base_drift",
    "create_worktree",
    "generated_name",
    "repo_roots",
    "resolve_target",
    "slug",
    "valid_base",
    "valid_name",
]

