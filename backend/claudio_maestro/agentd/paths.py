"""Where the agentd socket and lock live."""

import hashlib
import os
import stat
from pathlib import Path

from claudio_maestro.agentd import LOCK_NAME, SOCKET_NAME

# sun_path holds 104 bytes on macOS and 108 on Linux; keep a margin.
MAX_SOCKET_PATH = 100


def socket_path(data_dir: Path) -> Path:
    """`<data_dir>/agentd-v1.sock`, or a short path when that is too long."""
    candidate = data_dir / SOCKET_NAME
    if len(str(candidate).encode()) <= MAX_SOCKET_PATH:
        return candidate
    digest = hashlib.sha1(str(data_dir).encode()).hexdigest()[:10]
    name = f"{digest}-{SOCKET_NAME}"
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        fallback = Path(runtime) / "claudio-maestro" / name
        if len(str(fallback).encode()) <= MAX_SOCKET_PATH:
            return fallback
    return _tmp_base() / "claudio-maestro" / name


def socket_dirs(data_dir: Path) -> list[Path]:
    """Folders to make private before listening, outermost first: the socket's folder and,
    in the /tmp fallback, the app's folder above it (another user may have created it
    first). The user's XDG_RUNTIME_DIR is left as it is."""
    folder = socket_path(data_dir).parent
    if folder.parent == _tmp_base():
        return [folder.parent, folder]
    return [folder]


def _tmp_base() -> Path:
    return Path(f"/tmp/claudio-maestro-{os.getuid()}")


def lock_path(data_dir: Path) -> Path:
    return data_dir / LOCK_NAME


def private_dir(path: Path) -> None:
    """Create `path` (and the parents it lacks) as 0700 and make sure it is a folder of this
    user, then make it 0700. A symlink is accepted only when the link and its target are
    this user's. Raises PermissionError otherwise, before anything is written in it."""
    missing: list[Path] = []
    current = path
    while not os.path.lexists(current):
        missing.append(current)
        current = current.parent
    for folder in reversed(missing):
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            pass
    uid = os.getuid()
    link = os.lstat(path)
    if stat.S_ISLNK(link.st_mode) and link.st_uid != uid:
        raise PermissionError(f"{path} é um link de outro usuário; o app não usa essa pasta")
    try:
        target = os.stat(path)
    except FileNotFoundError as error:
        raise PermissionError(f"{path} aponta para um caminho que não existe") from error
    if not stat.S_ISDIR(target.st_mode):
        raise PermissionError(f"{path} não é uma pasta")
    if target.st_uid != uid:
        raise PermissionError(f"{path} pertence a outro usuário; o app não usa essa pasta")
    os.chmod(path, 0o700)
