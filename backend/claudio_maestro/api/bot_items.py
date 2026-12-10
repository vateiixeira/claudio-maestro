"""The bots' items for the person: the views and lists of the Items tab and of the inbox, the
comments (which answer a bot's question), the status moves, the stale cancel, the snooze and the
seen cursor.

The person has no session token: everything here acts as the person at the screen, behind the same
Host, Origin and `X-Maestro` rules as the rest of `/api/`. Every write runs in one `BEGIN IMMEDIATE`
transaction off the event loop and, once committed, goes through `BotService.items_written`, which
delivers the mail the items owe the chats and tells the screens (`bots.items_changed`). A refusal is
`detail: {code, message}`, the message in Portuguese for the screen. The bodies are read as JSON objects
and checked here, so a wrong value is always that 400 and never a validation error of another shape.

Ported from the Orca's items routes for the owner (reference C.2.4 and C.4).
"""

import asyncio
import base64
import json
import os
import re
import stat
import uuid
from contextlib import suppress
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status

from claudio_maestro import db, security, sessions
from claudio_maestro.api.deps import DbDep, SettingsDep
from claudio_maestro.bots import items_mail
from claudio_maestro.bots import items_owner as owner
from claudio_maestro.bots import items_store as store
from claudio_maestro.bots import items_texts as T
from claudio_maestro.bots import items_views as views
from claudio_maestro.bots import store as bots_store
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.service import BotService
from claudio_maestro.config import Settings

router = APIRouter(prefix="/api")

MAX_BODY_BYTES = 64 * 1024
# The person's comment takes more images than a message does (RB C.1.5, as Orca's chat attachments):
# 20 of up to 50 MB each, 64 MB together. Its body, base64 and JSON included, goes up with them; the
# middleware of the app knows the route (`security.MAX_COMMENT_BODY_BYTES`).
MAX_COMMENT_IMAGES = 20
MAX_COMMENT_IMAGE_BYTES = 50 * 1024 * 1024
MAX_COMMENT_IMAGES_TOTAL_BYTES = 64 * 1024 * 1024
MAX_COMMENT_BODY_BYTES = security.MAX_COMMENT_BODY_BYTES
COMMENT_FIELDS = ("text", "images", "plain", "answers", "skipped", "request_id")
STATUS_FIELDS = ("numbers", "status", "note", "reason", "comment")
SNOOZE_FIELDS = ("until", "seen_event")
IMAGE_EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}
IMAGE_MEDIA_TYPES = {extension: media_type for media_type, extension in IMAGE_EXTENSIONS.items()}
# The file names never change, so a browser may keep an image for good.
COMMENT_IMAGE_HEADERS = {
    "Cache-Control": "private, max-age=31536000, immutable",
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'",
}

# The refusals of the routes themselves, in front of the ones the items give (decisão do Claude).
BODY_INVALID = "O corpo precisa ser um objeto JSON."
BODY_TOO_LARGE = "Conteúdo grande demais."
FIELD_UNKNOWN = "Campo que não existe: {names}."
FIELD_NOT_TEXT = "{name} precisa ser um texto."
FIELD_NOT_BOOL = "{name} precisa ser true ou false."
FIELD_NOT_LIST = "{name} precisa ser uma lista."
FIELD_NOT_INT = "{name} precisa ser um número inteiro."
FIELD_MISSING = "{name} é obrigatório."
IMAGE_NOT_FOUND = "Essa imagem não existe mais."  # one text for every case: it never says which (decisão do Claude)
IMAGES_INVALID = "Cada imagem precisa de media_type e data."
NUMBERS_INVALID = "numbers precisa ser uma lista de números de itens."
SEEN_EVENT_INVALID = "seen_event precisa ser o evento que a tela mostrou (`e41` ou 41)."
AFTER_INVALID = "after precisa ser um evento (`e41` ou 41)."
LIMIT_INVALID = "limit precisa ser um número inteiro maior que zero."
ALL_INVALID = "all precisa ser true ou false."

_CLOSED_CODES = ("item_closed", "item_changed", "bots_disabled", "bot_paused")


def get_service(request: Request) -> BotService:
    return request.app.state.bots


def refusal(error: BotError) -> HTTPException:
    """The refusal of the items as an HTTP error: 404 for a bot or an item that does not exist, 409 for
    an item that closed or changed since the screen looked (or bots that are off), 400 for the rest."""
    if error.code in ("bot_not_found", "not_found"):
        code = status.HTTP_404_NOT_FOUND
    elif error.code in _CLOSED_CODES:
        code = status.HTTP_409_CONFLICT
    else:
        code = status.HTTP_400_BAD_REQUEST
    return HTTPException(status_code=code, detail={"code": error.code, "message": error.message})


def bad_request(message: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "invalid_argument", "message": message}
    )


def now_ms(service: BotService) -> int:
    return int(service.clock() * 1000)


# --- Reading the bodies ---------------------------------------------------------------------------


async def read_body(request: Request, allowed: tuple[str, ...], limit: int = MAX_BODY_BYTES) -> dict[str, Any]:
    """The body as a JSON object with no key outside `allowed`; no body at all is an empty object."""
    body = await request.body()
    if len(body) > limit:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail={"code": "body_too_large", "message": BODY_TOO_LARGE},
        )
    if not body.strip():
        return {}
    try:
        parsed = json.loads(body)
    except ValueError:
        raise bad_request("JSON inválido.") from None
    if not isinstance(parsed, dict):
        raise bad_request(BODY_INVALID)
    unknown = sorted(set(parsed) - set(allowed))
    if unknown:
        raise bad_request(FIELD_UNKNOWN.format(names=", ".join(unknown)))
    return parsed


def optional_text(body: dict, name: str) -> str | None:
    value = body.get(name)
    if value is not None and not isinstance(value, str):
        raise bad_request(FIELD_NOT_TEXT.format(name=name))
    return value


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def event_number(value: Any, message: str) -> int:
    """An event the screen names: `e41`, `"41"` or 41, within what SQLite can hold."""
    if is_int(value) and value >= 0:
        number = value
    else:
        parsed = store.parse_event_id(value)
        if parsed is None:
            raise bad_request(message)
        number = parsed
    if number > store.SQLITE_MAX_INT:
        raise bad_request(message)
    return number


def flag(value: str | None, name: str, message: str) -> bool:
    if value is None:
        return False
    if value.lower() in ("true", "1"):
        return True
    if value.lower() in ("false", "0"):
        return False
    raise bad_request(message.format(name=name))


# --- The shape of what the writes give back ---------------------------------------------------------


def written(conn, result: store.WriteResult, now: int) -> dict:
    """The item as it is now (the full view), the events the write made and whether it changed nothing."""
    item = store.get_item(conn, result.item["uid"]) or result.item
    return {
        "item": views.item_view(conn, item, now=now),
        "events": [views._event_view(event) for event in result.events],
        "unchanged": result.unchanged,
    }


async def announce_changes(service: BotService, results: list[store.WriteResult]) -> None:
    """What follows a committed write: the mail and the announcement, for the results that changed
    something. A write that changed nothing owes nobody and tells nobody."""
    changed = [result for result in results if not result.unchanged]
    if changed:
        await service.items_written(changed, actor_session=None)


async def run_write(request: Request, conn, work) -> list[dict]:
    """Runs `work(conn)` (which gives `WriteResult`s) in one transaction off the loop, then tells
    the service. A refusal rolls everything back and announces nothing."""
    service = get_service(request)
    now = now_ms(service)

    def write() -> tuple[list[store.WriteResult], list[dict]]:
        with db.transaction(conn):
            results = work(conn, now)
        return results, [written(conn, result, now) for result in results]

    try:
        results, shown = await asyncio.to_thread(write)
    except BotError as error:
        raise refusal(error) from None
    await announce_changes(service, results)
    return shown


# --- Views -----------------------------------------------------------------------------------------


@router.get("/bots/{bot_id}/items")
async def get_groups(bot_id: str, request: Request, conn: DbDep) -> dict:
    """The bot's items in the groups of the Items tab (`needs_you, working, waiting, planned, snoozed,
    stale, closed`), each `{items, count}`."""
    now = now_ms(get_service(request))
    try:
        return await asyncio.to_thread(lambda: views.groups(conn, bot_id, now=now))
    except BotError as error:
        raise refusal(error) from None


@router.get("/bots/{bot_id}/items/list")
async def list_items(bot_id: str, request: Request, conn: DbDep) -> dict:
    """A page of the bot's items, the latest change first: `{items, next_cursor}`. Query: `status`
    (repeated, or separated by commas), `all`, `chat`, `link`, `limit` and `cursor`."""
    query = request.query_params
    statuses = [word for value in query.getlist("status") for word in value.split(",") if word.strip()]
    show_all = flag(query.get("all"), "all", ALL_INVALID)
    limit = None
    if query.get("limit") is not None:
        text = query["limit"].strip()
        if not (text.isascii() and text.isdigit()) or int(text) < 1:
            raise bad_request(LIMIT_INVALID)
        limit = int(text)
    now = now_ms(get_service(request))

    def read() -> dict:
        return views.list_items(
            conn, bot=bot_id, chat_id=query.get("chat") or None, statuses=statuses or None, all=show_all,
            link=query.get("link") or None, limit=limit, cursor=query.get("cursor") or None, now=now,
        )

    try:
        return await asyncio.to_thread(read)
    except BotError as error:
        raise refusal(error) from None


@router.get("/bot-items/needs-you")
async def needs_you(request: Request, conn: DbDep) -> list[dict]:
    """The Needs you items of every bot that are neither stale nor snoozed, the oldest first."""
    now = now_ms(get_service(request))
    return await asyncio.to_thread(lambda: views.needs_you_inbox(conn, now=now))


@router.get("/bot-items/{ref}")
async def show_item(ref: str, request: Request, conn: DbDep, after: str | None = None) -> dict:
    """One item (the full view) and its events after `after` (`e41` or 41), at most 50 of them."""
    after_id = None if after is None else event_number(after, AFTER_INVALID)
    now = now_ms(get_service(request))
    try:
        return await asyncio.to_thread(lambda: views.show(conn, ref, after=after_id, now=now))
    except BotError as error:
        raise refusal(error) from None


# --- Comments and answers ----------------------------------------------------------------------------


def read_images(raw: Any) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise bad_request(FIELD_NOT_LIST.format(name="images"))
    images = []
    for image in raw:
        if not isinstance(image, dict) or not isinstance(image.get("media_type"), str) or not isinstance(
            image.get("data"), str
        ):
            raise bad_request(IMAGES_INVALID)
        images.append({"media_type": image["media_type"], "data": image["data"]})
    return images


def make_private_dir(path: Path) -> None:
    path.mkdir(mode=0o700, exist_ok=True)
    path.chmod(0o700)


def store_images(settings: Settings, uid: str, images: list[dict]) -> list[dict]:
    """Writes the images under `<data_dir>/bot-items/files/<item uid>/`, folders 0o700 and files 0o600,
    each with a name of the backend's own choosing (nothing of the request names a path). Gives the
    `{path, name, bytes}` the comment carries. A failure takes back what it wrote."""
    root = items_mail.files_root(settings.data_dir)
    root.parent.parent.mkdir(parents=True, exist_ok=True)
    for folder in (root.parent, root, root / uid):
        make_private_dir(folder)
    made: list[Path] = []
    stored = []
    try:
        for image in images:
            raw = base64.b64decode(image["data"], validate=True)
            path = root / uid / f"{uuid.uuid4().hex}{IMAGE_EXTENSIONS[image['media_type']]}"
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            made.append(path)
            with os.fdopen(descriptor, "wb") as file:
                file.write(raw)
            stored.append({"path": str(path), "name": path.name, "bytes": len(raw)})
    except BaseException:
        discard(made)
        raise
    return stored


_INDEX = re.compile(r"[0-9]{1,6}", re.ASCII)


def comment_image_path(
    conn, root: Path, ref: str, event_id: str, index: str
) -> tuple[Path, str, str] | None:
    """The item's folder, the file name and the media type of the `index`-th image of a comment; None
    for anything that is not one of this item's own stored images. The path comes from the stored event,
    never from the request, and has to be directly inside `<root>/<item uid>/`."""
    number = store.parse_event_id(event_id)
    if number is None or number > store.SQLITE_MAX_INT or not _INDEX.fullmatch(index):
        return None
    try:
        item = store.resolve(conn, ref)
    except BotError:
        return None
    row = conn.execute(
        "SELECT data FROM bot_item_events WHERE id = ? AND item_uid = ? AND kind = 'commented'",
        (number, item["uid"]),
    ).fetchone()
    if row is None:
        return None
    try:
        images = json.loads(row["data"]).get("images")
        entry = images[int(index)]
        raw = entry["path"]
    except (ValueError, AttributeError, IndexError, KeyError, TypeError):
        return None
    if not isinstance(raw, str) or not raw or "\x00" in raw or not Path(raw).is_absolute():
        return None
    media_type = IMAGE_MEDIA_TYPES.get(Path(raw).suffix.lower())
    if media_type is None:
        return None
    folder = root / item["uid"]
    path = Path(raw)
    try:
        if path.parent.resolve() != folder.resolve():
            return None
    except (OSError, RuntimeError, ValueError):
        return None
    return folder, path.name, media_type


def read_comment_image(folder: Path, name: str) -> bytes | None:
    """The bytes of the file `name` of the item's `folder`; None for anything that is not a regular
    file with a single link, or that weighs more than a comment's image may. The folder is opened
    without following a link and the file by its name from that descriptor, also without following
    one, so nothing swapped after the checks leads out. Every refusal is None, the descriptors closed."""
    if not name or "/" in name or name in (".", ".."):
        return None
    try:
        folder_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        try:
            file_fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder_fd)
        except OSError:
            return None
        try:
            info = os.fstat(file_fd)
            # A hard link may be a name for a file somewhere else.
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_COMMENT_IMAGE_BYTES:
                return None
            with os.fdopen(file_fd, "rb", closefd=False) as file:
                data = file.read(MAX_COMMENT_IMAGE_BYTES + 1)
        except OSError:
            return None
        finally:
            os.close(file_fd)
    finally:
        os.close(folder_fd)
    return None if len(data) > MAX_COMMENT_IMAGE_BYTES else data


@router.get("/bot-items/{ref}/events/{event_id}/images/{index}")
async def comment_image(
    ref: str, event_id: str, index: str, conn: DbDep, settings: SettingsDep
) -> Response:
    """The `index`-th image of a comment, from the files the backend stored for it. Nothing of the
    request becomes a path: a comment that is not this item's, an index that is not there, a missing
    file or a path that leaves the item's folder are all the same 404."""
    root = items_mail.files_root(settings.data_dir)

    def read() -> tuple[bytes, str] | None:
        found = comment_image_path(conn, root, ref, event_id, index)
        if found is None:
            return None
        data = read_comment_image(found[0], found[1])
        return None if data is None else (data, found[2])

    found = await asyncio.to_thread(read)
    if found is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail={"code": "not_found", "message": IMAGE_NOT_FOUND}
        )
    return Response(content=found[0], media_type=found[1], headers=COMMENT_IMAGE_HEADERS)


def discard(paths: list[Path] | list[str]) -> None:
    for path in paths:
        with suppress(OSError):
            Path(path).unlink()


@router.post("/bot-items/{ref}/comments")
async def comment_item(ref: str, request: Request, conn: DbDep, settings: SettingsDep) -> dict:
    """The person's comment on an item, in any status. While the bot asks, a comment is the answer
    (unless `plain`); `answers` names the question event the screen showed. Images (`{media_type,
    data}` as in the messages) are stored by the backend. Gives `{item, events, unchanged}`."""
    body = await read_body(request, COMMENT_FIELDS, MAX_COMMENT_BODY_BYTES)
    text = body.get("text", "")
    if not isinstance(text, str):
        raise bad_request(FIELD_NOT_TEXT.format(name="text"))
    plain = body.get("plain", False)
    if not isinstance(plain, bool):
        raise bad_request(FIELD_NOT_BOOL.format(name="plain"))
    answers = body.get("answers")
    if answers is not None and not isinstance(answers, str):
        raise bad_request(FIELD_NOT_TEXT.format(name="answers"))
    skipped = body.get("skipped", [])
    if not isinstance(skipped, list) or not all(isinstance(line, str) for line in skipped):
        raise bad_request(FIELD_NOT_LIST.format(name="skipped"))
    request_id = optional_text(body, "request_id")
    images = read_images(body.get("images"))

    service = get_service(request)
    now = now_ms(service)

    def write() -> tuple[store.WriteResult, dict]:
        if images:
            try:
                sessions.validate_images(
                    images, max_count=MAX_COMMENT_IMAGES, max_bytes=MAX_COMMENT_IMAGE_BYTES,
                    max_total_bytes=MAX_COMMENT_IMAGES_TOTAL_BYTES, what="comentário",
                )
            except sessions.SessionError as error:
                raise BotError("invalid_argument", str(error)) from None
        item = store.resolve(conn, ref)
        stored = store_images(settings, item["uid"], images) if images else []
        try:
            with db.transaction(conn):
                result = owner.owner_comment(
                    conn, item["number"], text=text, images=stored, plain=plain, answers=answers,
                    skipped=skipped, request_id=request_id, now=now,
                )
        except BaseException:
            discard([image["path"] for image in stored])
            raise
        if result.unchanged:
            discard([image["path"] for image in stored])  # the comment was made already, with its own files
        return result, written(conn, result, now)

    try:
        result, shown = await asyncio.to_thread(write)
    except BotError as error:
        raise refusal(error) from None
    await announce_changes(service, [result])
    return shown


# --- Status ------------------------------------------------------------------------------------------


@router.post("/bot-items/status")
async def move_items(request: Request, conn: DbDep) -> list[dict]:
    """Moves 1 to 200 items to a status from any status (a closed one is reopened). `note` is what a
    Waiting item waits on; `reason` is the close note; `comment` is the person's comment, written first
    (to Needs you it is the question). Gives one `{item, events, unchanged}` per item."""
    body = await read_body(request, STATUS_FIELDS)
    numbers = body.get("numbers")
    if not isinstance(numbers, list) or not all(is_int(number) for number in numbers):
        raise bad_request(NUMBERS_INVALID)
    to = body.get("status")
    if not isinstance(to, str):
        raise bad_request(FIELD_NOT_TEXT.format(name="status"))
    note, reason, comment = (optional_text(body, name) for name in ("note", "reason", "comment"))
    return await run_write(
        request, conn,
        lambda c, now: owner.owner_status(c, numbers, to, note=note, reason=reason, comment=comment, now=now),
    )


@router.post("/bot-items/stale-cancel")
async def cancel_stale(request: Request, conn: DbDep) -> list[dict]:
    """Cancels the bot's stale items, with the reason the bot is told (`STALE_CANCEL_REASON`). Nothing
    is deleted. Gives one `{item, events, unchanged}` per item canceled."""
    body = await read_body(request, ("bot_id",))
    bot_id = body.get("bot_id")
    if not isinstance(bot_id, str) or not bot_id:
        raise bad_request(FIELD_MISSING.format(name="bot_id"))

    def work(c, now: int) -> list[store.WriteResult]:
        bot = bots_store.get_bot(c, bot_id)
        if bot is None:
            raise BotError("bot_not_found", bots_store.BOT_NOT_FOUND)
        numbers = [item["number"] for item in views.groups(c, bot, now=now, closed_limit=0)["stale"]["items"]]
        reason = T.STALE_CANCEL_REASON.format(count=views.stale_days(bot.items_stale))
        results: list[store.WriteResult] = []
        for start in range(0, len(numbers), owner.STATUS_COUNT_MAX):
            chunk = numbers[start:start + owner.STATUS_COUNT_MAX]
            results += owner.owner_status(c, chunk, "canceled", note=None, reason=reason, comment=None, now=now)
        return results

    return await run_write(request, conn, work)


# --- Snooze and the seen cursor ------------------------------------------------------------------------


@router.post("/bot-items/{ref}/snooze")
async def snooze_item(ref: str, request: Request, conn: DbDep) -> dict:
    """Snoozes an open item until `until` (ms epoch, within a year), or brings it back (`until: null`).
    `seen_event` is the newest event the screen showed: a new question after it refuses the snooze."""
    body = await read_body(request, SNOOZE_FIELDS)
    if "until" not in body:
        raise bad_request(FIELD_MISSING.format(name="until"))
    until = body["until"]
    if until is not None and not is_int(until):
        raise bad_request(FIELD_NOT_INT.format(name="until"))
    if "seen_event" in body:
        seen = event_number(body["seen_event"], SEEN_EVENT_INVALID)
    elif until is None:
        seen = 0  # bringing it back has no view to compare with
    else:
        raise bad_request(FIELD_MISSING.format(name="seen_event"))
    shown = await run_write(
        request, conn, lambda c, now: [owner.owner_snooze(c, ref_number(c, ref), until=until, seen_event=seen, now=now)]
    )
    return shown[0]


def ref_number(conn, ref: str) -> int:
    return store.resolve(conn, ref)["number"]


@router.post("/bots/{bot_id}/items/opened")
async def items_opened(bot_id: str, request: Request, conn: DbDep) -> dict:
    """The Items tab opened: what the person has seen advances to the newest event of the bot's items,
    never back. The cursor is the server's: nothing the client sends is read."""

    def mark() -> int:
        with db.transaction(conn):
            if bots_store.get_bot(conn, bot_id) is None:
                raise BotError("bot_not_found", bots_store.BOT_NOT_FOUND)
            cursor = conn.execute(
                "SELECT COALESCE(MAX(last_event_id), 0) FROM bot_items WHERE owner_bot_id = ?", (bot_id,)
            ).fetchone()[0]
            owner.owner_opened(conn, bot_id, cursor)
        return cursor

    try:
        return {"cursor": await asyncio.to_thread(mark)}
    except BotError as error:
        raise refusal(error) from None
