"""The files of a comment on an item: how they get from the CLI to the Maestro and where they end up
(RB C.3.2, SPEC 4.9).

The backend never opens a path an agent names. The CLI reads the file and sends its bytes in pieces:
`begin` makes an empty upload (`up_<16 hex>`, mode 0600) under `<data>/bot-items/uploads/`, `chunk`
appends a base64 piece at the offset the upload has reached, `end` checks the size and closes it. The
comment then names only upload ids, validated by a pattern and tied to the session that began them;
`stage` moves each one to `<data>/bot-items/files/<item uid>/e<event>-<i>-<safe name>` (folders 0700,
files 0600), a name the backend picks from the declared one: only `[\\w.-]`, 80 characters at most,
never `.` or `..`.

An upload keeps its state in a sidecar `<id>.json` (who began it, the declared size, how much arrived),
so a restart of the Maestro does not strand it. Uploads untouched for an hour are swept at each `begin`
(under the lock the other operations take), and a session has at most 30 open at once.
"""

import base64
import binascii
import json
import os
import re
import threading
import time
from pathlib import Path

from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots.errors import BotError

UPLOADS_DIR = ("bot-items", "uploads")
FILES_DIR = ("bot-items", "files")
CHUNK_MAX = 512 * 1024
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_IMAGES = 20
MAX_OTHERS = 10
UPLOAD_TTL = 3600
NAME_MAX = 80
FALLBACK_NAME = "file"

_UPLOAD_ID = re.compile(r"up_[0-9a-f]{16}")
_ITEM_UID = re.compile(r"[0-9A-Za-z_-]{1,64}")
MAX_OPEN_UPLOADS = MAX_IMAGES + MAX_OTHERS
_UNSAFE = re.compile(r"[^\w.-]")
_LOCK = threading.Lock()


def uploads_root(data_dir: Path) -> Path:
    return data_dir.joinpath(*UPLOADS_DIR)


def files_root(data_dir: Path) -> Path:
    return data_dir.joinpath(*FILES_DIR)


def is_upload_id(value: object) -> bool:
    """Whether `value` is, in full, an upload id: `up_` and 16 lowercase hex digits, no trailing line break."""
    return isinstance(value, str) and _UPLOAD_ID.fullmatch(value) is not None


def _failed(code: str = "invalid_argument") -> BotError:
    return BotError(code, T.FILES_FAILED + T.NOTHING_POSTED)


def _private_dirs(base: Path, *parts: str) -> Path:
    """`base/<parts...>`, each folder this call makes 0700 (base itself is the caller's)."""
    path = base
    for part in parts:
        path = path / part
        if not path.is_dir():
            path.mkdir(mode=0o700, exist_ok=True)
            path.chmod(0o700)
    return path


def safe_name(name: str) -> str:
    """The part of the declared name after its last separator, cut to the safe alphabet and to 80
    characters (the extension stays), and never empty, `.` or `..`."""
    base = re.split(r"[\\/]", name)[-1]
    cleaned = _UNSAFE.sub("_", base).strip()
    if not cleaned.strip("."):
        return FALLBACK_NAME
    if len(cleaned) > NAME_MAX:
        stem, dot, extension = cleaned.rpartition(".")
        if not dot or len(extension) >= NAME_MAX // 2:
            return cleaned[:NAME_MAX]
        cleaned = stem[: NAME_MAX - len(extension) - 1] + "." + extension
    return cleaned


# --- The upload -----------------------------------------------------------------------------------


def _meta_path(root: Path, upload: str) -> Path:
    return root / f"{upload}.json"


def _read_meta(data_dir: Path, session_id: str, upload: str) -> dict:
    """The record of an upload this session began; anything else is `upload_not_found`, whether it
    never existed, is not this session's or is not an id at all."""
    if not is_upload_id(upload):
        raise _failed("upload_not_found")
    try:
        meta = json.loads(_meta_path(uploads_root(data_dir), upload).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise _failed("upload_not_found") from None
    if not isinstance(meta, dict) or meta.get("session") != session_id:
        raise _failed("upload_not_found")
    return meta


def _write_meta(data_dir: Path, upload: str, meta: dict, *, create: bool = False) -> None:
    """Write the record. Only `begin` creates it: an upload swept away meanwhile stays gone."""
    path = _meta_path(uploads_root(data_dir), upload)
    fd = os.open(path, os.O_WRONLY | os.O_TRUNC | (os.O_CREAT | os.O_EXCL if create else 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(meta))


def cleanup(data_dir: Path, *, now: float | None = None, ttl: float = UPLOAD_TTL) -> None:
    """Delete what the uploads folder holds that nothing touched for `ttl` seconds. It waits for the
    lock the other operations hold, so it never sweeps an upload from under a `chunk` or a `stage`."""
    with _LOCK:
        _sweep(data_dir, now=now, ttl=ttl)


def _sweep(data_dir: Path, *, now: float | None = None, ttl: float = UPLOAD_TTL) -> None:
    root = uploads_root(data_dir)
    cut = (time.time() if now is None else now) - ttl
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    for path in entries:
        try:
            if path.is_file() and path.stat().st_mtime < cut:
                path.unlink()
        except OSError:
            continue


def begin(data_dir: Path, session_id: str, *, name: str, size: int, image: bool) -> str:
    """An empty upload of `size` bytes for `session_id`: its id."""
    if not isinstance(name, str) or not name.strip():
        raise BotError("invalid_argument", T.FILES_FAILED + T.NOTHING_POSTED)
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        raise BotError("invalid_argument", T.FILES_FAILED + T.NOTHING_POSTED)
    if size > MAX_FILE_BYTES:
        raise BotError(
            "invalid_argument",
            T.FILES_TOO_BIG.format(path=name, mb=f"{size / (1024 * 1024):.1f}") + T.NOTHING_POSTED,
        )
    root = _private_dirs(data_dir, *UPLOADS_DIR)
    with _LOCK:
        _sweep(data_dir)
        if _open_uploads(root, session_id) >= MAX_OPEN_UPLOADS:
            raise BotError("invalid_argument", T.FILES_TOO_MANY_OPEN + T.NOTHING_POSTED)
        for _ in range(8):
            upload = "up_" + os.urandom(8).hex()
            try:
                fd = os.open(root / upload, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                continue
            os.close(fd)
            try:
                _write_meta(data_dir, upload, {
                    "session": session_id, "name": name, "bytes": size, "image": bool(image),
                    "received": 0, "complete": False,
                }, create=True)
            except OSError:
                (root / upload).unlink(missing_ok=True)
                raise _failed() from None
            return upload
    raise _failed()


def _open_uploads(root: Path, session_id: str) -> int:
    """How many uploads this session has begun and not yet used in a comment."""
    count = 0
    try:
        records = list(root.glob("up_*.json"))
    except OSError:
        return 0
    for record in records:
        try:
            if json.loads(record.read_text(encoding="utf-8")).get("session") == session_id:
                count += 1
        except (OSError, ValueError, AttributeError):
            continue
    return count


def chunk(data_dir: Path, session_id: str, upload: str, data: str, offset: int) -> int:
    """Append the piece `data` (base64, up to 512 KiB once decoded) at `offset`, which must be where
    the upload stands. How many bytes the upload has now."""
    if not isinstance(data, str) or isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise _failed()
    if len(data) > (CHUNK_MAX + 2) // 3 * 4:
        raise _failed()
    try:
        raw = base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError):
        raise _failed() from None
    if len(raw) > CHUNK_MAX:
        raise _failed()
    with _LOCK:
        meta = _read_meta(data_dir, session_id, upload)
        if meta["complete"] or offset != meta["received"] or offset + len(raw) > meta["bytes"]:
            raise _failed()
        path = uploads_root(data_dir) / upload
        try:
            with open(path, "r+b") as handle:
                if os.fstat(handle.fileno()).st_size != offset:
                    raise _failed()
                handle.seek(offset)
                handle.write(raw)
            meta["received"] = offset + len(raw)
            _write_meta(data_dir, upload, meta)
        except FileNotFoundError:
            raise _failed("upload_not_found") from None  # swept, or used, since the record was read
        except OSError:
            raise _failed() from None
        return meta["received"]


def end(data_dir: Path, session_id: str, upload: str) -> dict:
    """Close the upload: it must hold exactly the declared bytes."""
    with _LOCK:
        meta = _read_meta(data_dir, session_id, upload)
        if meta["received"] != meta["bytes"]:
            raise _failed()
        meta["complete"] = True
        try:
            _write_meta(data_dir, upload, meta)
        except FileNotFoundError:
            raise _failed("upload_not_found") from None
        except OSError:
            raise _failed() from None
        return {"upload": upload, "bytes": meta["bytes"]}


# --- Into the item's folder -------------------------------------------------------------------------


def stage(
    data_dir: Path, session_id: str, uploads: list[str], *, item_uid: str, first_event: int
) -> list[dict]:
    """Move the closed uploads of `session_id` to the item's folder as
    `e<first_event>-<i>-<safe name>`; each result is `{path, name, bytes, image}` (the shape
    `items.comment` takes). `first_event` is the id the write's first event will have. Nothing is
    left half moved: a failure puts back nothing (the uploads are used up) but leaves no final file."""
    if not _ITEM_UID.fullmatch(item_uid):
        raise _failed()
    if len(set(uploads)) != len(uploads):
        raise BotError("invalid_argument", T.FILES_FAILED + T.NOTHING_POSTED)
    with _LOCK:
        metas = [_read_meta(data_dir, session_id, upload) for upload in uploads]
        if any(not meta["complete"] for meta in metas):
            raise _failed("upload_not_found")
        images = sum(1 for meta in metas if meta["image"])
        if images > MAX_IMAGES:
            raise BotError("invalid_argument", T.FILES_IMAGES.format(max=MAX_IMAGES) + T.NOTHING_POSTED)
        if len(metas) - images > MAX_OTHERS:
            raise BotError("invalid_argument", T.FILES_OTHERS.format(max=MAX_OTHERS) + T.NOTHING_POSTED)
        folder = _private_dirs(data_dir, *FILES_DIR, item_uid)
        moved: list[dict] = []
        try:
            for index, (upload, meta) in enumerate(zip(uploads, metas, strict=True)):
                name = safe_name(meta["name"])
                final = folder / f"e{first_event}-{index}-{name}"
                os.replace(uploads_root(data_dir) / upload, final)
                final.chmod(0o600)
                moved.append({
                    "path": str(final), "name": name, "bytes": meta["bytes"], "image": meta["image"],
                })
                _meta_path(uploads_root(data_dir), upload).unlink(missing_ok=True)
        except FileNotFoundError:
            discard(moved)
            raise _failed("upload_not_found") from None  # swept since the record was read
        except OSError:
            discard(moved)
            raise _failed() from None
        except BaseException:
            discard(moved)
            raise
        return moved


def discard(files: list[dict]) -> None:
    """Delete files `stage` moved (a write that did not commit), and the item's folder if it is empty."""
    for file in files:
        path = Path(file["path"])
        path.unlink(missing_ok=True)
        try:
            path.parent.rmdir()
        except OSError:
            pass
