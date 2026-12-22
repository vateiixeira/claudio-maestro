"""The project a bot works on (`bots.linked_project_id`), as its instructions tell it: the name, the
folder and the git repositories in it (`orchestration.worktrees.repo_roots`, which runs no git).

Not to be confused with `bots.project_id`, the hidden project the bot lives in.
"""

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from claudio_maestro import projects
from claudio_maestro.bots.store import Bot
from claudio_maestro.orchestration.worktrees import repo_roots
from claudio_maestro.textsafety import one_line


@dataclass(frozen=True)
class LinkedProject:
    name: str
    path: str
    available: bool
    # The folder itself when it is a repository, else the repositories in its direct subfolders.
    repos: tuple[str, ...]


def load(conn: sqlite3.Connection, bot: Bot) -> LinkedProject | None:
    """The project of `bot` as it is now, or None for a bot with no project. Reads the disk."""
    if bot.linked_project_id is None:
        return None
    row = conn.execute(
        "SELECT name, path FROM projects WHERE id = ? AND kind = ?",
        (bot.linked_project_id, projects.REGULAR_KIND),
    ).fetchone()
    if row is None:
        return None
    path = str(Path(row["path"]))
    return LinkedProject(
        name=one_line(row["name"]),
        path=one_line(path),
        available=os.path.isdir(path),
        repos=tuple(one_line(str(repo)) for repo in repo_roots(path)),
    )
