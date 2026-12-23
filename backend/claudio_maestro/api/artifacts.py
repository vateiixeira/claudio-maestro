"""Read local files linked from a conversation."""

import asyncio
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from tempfile import gettempdir

from fastapi import APIRouter, HTTPException, Request, Response, status
from pydantic import BaseModel

from claudio_maestro import filelocate
from claudio_maestro.api.markdown import (
    ManagerDep,
    find_file_session,
    resolve_session_file,
)
from claudio_maestro.cliwatch import history_folder_name
from claudio_maestro.sessions import SessionRecord

router = APIRouter(prefix="/api")
ARTIFACT_ROOT = Path("/mnt/data")
MAX_ARTIFACT_BYTES = 60 * 1024 * 1024
ARTIFACT_KEY = re.compile(r"[0-9a-f]{64}(?:\.[0-9a-f]{64}){0,7}")
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC | os.O_NOCTTY


@contextmanager
def open_directory(root: Path, parts: tuple[str, ...], owner: int | None = None) -> Iterator[int]:
    """Walk directory descriptors so swapping in a symlink cannot redirect the read."""
    directory = os.open(root, DIRECTORY_FLAGS)
    try:
        for part in parts:
            child = os.open(part, DIRECTORY_FLAGS, dir_fd=directory)
            os.close(directory)
            directory = child
            if owner is not None and not owned_by(os.fstat(directory), owner):
                raise PermissionError(part)
        yield directory
    finally:
        os.close(directory)


def owned_by(info: os.stat_result, uid: int) -> bool:
    return info.st_uid == uid and not info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)


def read_file(directory: int, name: str, owner: int | None = None) -> bytes | None:
    if not stat.S_ISREG(os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode):
        return None
    fd = os.open(name, FILE_FLAGS, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            return None
        if owner is not None and not owned_by(info, owner):
            return None
        if info.st_size > MAX_ARTIFACT_BYTES:
            raise HTTPException(413, "O arquivo passa do limite de 60 MB.")
        with open(fd, "rb", closefd=False) as file:
            content = file.read(MAX_ARTIFACT_BYTES + 1)
        if len(content) > MAX_ARTIFACT_BYTES:
            raise HTTPException(413, "O arquivo passa do limite de 60 MB.")
        return content
    finally:
        os.close(fd)


def find_entry_by_key(directory: int, key: str, prefixes: tuple[Path, ...]) -> str | None:
    # Only entries discovered in the server-selected directory become filesystem paths.
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.name.startswith("."):
                continue
            if any(sha256(os.fsencode(prefix / entry.name)).hexdigest() == key for prefix in prefixes):
                return entry.name
    return None


def read_artifact(
    directory: int, keys: list[str], owner: int | None, prefixes: tuple[Path, ...] = (Path(),),
) -> bytes | None:
    name = find_entry_by_key(directory, keys[0], prefixes)
    if name is None:
        return None
    if len(keys) == 1:
        return read_file(directory, name, owner)
    child = os.open(name, DIRECTORY_FLAGS, dir_fd=directory)
    try:
        if owner is not None and not owned_by(os.fstat(child), owner):
            return None
        return read_artifact(child, keys[1:], owner)
    finally:
        os.close(child)


def read_scratchpad(record: SessionRecord, keys: list[str]) -> bytes | None:
    if record.provider != "claude" or not re.fullmatch(r"[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}", record.session_id):
        return None
    uid = os.getuid()
    temp = Path(gettempdir())
    root = temp.resolve()
    slugs = {history_folder_name(path) for path in (record.cwd, record.history_directory)}
    for slug in slugs:
        parts = (f"claude-{uid}", slug, record.session_id, "scratchpad")
        prefixes = tuple(base.joinpath(*parts) for base in dict.fromkeys((temp, root)))
        try:
            with open_directory(root, parts, uid) as directory:
                content = read_artifact(directory, keys, uid, prefixes)
        except OSError:
            continue
        if content is not None:
            return content
    return None


def read_project_file(target: Path) -> bytes | None:
    if not target.name:
        return None
    try:
        with open_directory(Path(target.anchor), target.parent.parts[1:]) as directory:
            return read_file(directory, target.name)
    except OSError:
        return None


def attachment(content: bytes | None) -> Response:
    if content is None:
        raise HTTPException(404, "Arquivo indisponível nesta máquina.")
    return Response(
        content,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": "attachment",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/artifacts/{key}")
def get_artifact(key: str) -> Response:
    if not ARTIFACT_KEY.fullmatch(key):
        return attachment(None)
    keys = key.split(".")
    try:
        with open_directory(ARTIFACT_ROOT, ()) as directory:
            content = read_artifact(directory, keys, os.getuid() if len(keys) > 1 else None)
    except OSError:
        content = None
    return attachment(content)


@router.get("/sessions/{session_id}/scratchpad/{key}")
def get_scratchpad(session_id: str, key: str, manager: ManagerDep) -> Response:
    record = find_file_session(session_id, manager)
    if not ARTIFACT_KEY.fullmatch(key):
        return attachment(None)
    return attachment(read_scratchpad(record, key.split(".")))


@router.get("/sessions/{session_id}/arquivo")
async def get_project_file(session_id: str, manager: ManagerDep, path: str = "") -> Response:
    target = await resolve_session_file(session_id, manager, path)
    return attachment(await asyncio.to_thread(read_project_file, target))


class EntryOut(BaseModel):
    path: str
    relative: str
    type: filelocate.EntryType


class LocationOut(BaseModel):
    kind: str
    path: str | None
    entries: list[EntryOut]
    candidates: list[EntryOut]
    total: int


@router.get("/sessions/{session_id}/locate", response_model=LocationOut)
async def locate_file(
    session_id: str, request: Request, manager: ManagerDep, path: str = ""
) -> filelocate.Location:
    """What the reader shows when a file does not open: the folder's contents, where in the
    project the file may be, or that it is outside the projects."""
    record = find_file_session(session_id, manager)
    try:
        target = await resolve_session_file(session_id, manager, path)
    except HTTPException as exc:
        if exc.status_code != status.HTTP_403_FORBIDDEN:
            raise
        return filelocate.Location("outside")
    return await filelocate.locate(
        os.path.expanduser(path), target, Path(record.cwd), manager.project_roots(), request.app.state.files
    )
