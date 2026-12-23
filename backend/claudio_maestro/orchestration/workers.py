"""Workers: the conversations that do a Task for a coordinator (REF 2.3 to 2.5, 7).

`WorkerService.start` opens a conversation of the Maestro in the project (or in a worktree made
for it), gives it the preamble and the Task, and answers with a receipt once the worker's turn
began or the wait ran out. The rest lets the coordinator watch (`show`, `read`, `list`) and close
(`stop`, `abandon`, `release`, `keep_open`) what it started, and give more work to a worker that
finished (`follow_up`, reached through `send --to dispatch:<id>`).

A command changes the records in one transaction (`OrchestrationService.run`), and everything that
touches a conversation or git happens between transactions, on the event loop. A start therefore
leaves its Dispatch `pending` with a `starting` worker until the turn is seen; a crash in the
middle leaves exactly that, which the observation of the worker sessions settles later.
"""

import asyncio
import json
import logging
import os
import time
from collections import OrderedDict
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from claudio_maestro import db, projects
from claudio_maestro.orchestration import params as arguments
from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.access import Sender, coordinated_run, identify
from claudio_maestro.orchestration.addressing import (
    dispatch_address,
    parse,
    report_mailbox,
)
from claudio_maestro.orchestration.delivery import split_images, take_back_worker_mail
from claudio_maestro.orchestration.errors import OrchestrationError
from claudio_maestro.orchestration.preamble import build_preamble
from claudio_maestro.orchestration.store.dispatches import (
    ACTIVE_WORKER_STATES,
    BOT_ITEM_ORIGIN,
    SETTLED_WORKER_STATES,
    active_dispatch_for_session,
    create_dispatch,
    creator_line,
    get_dispatch,
    get_worker,
    latest_dispatch,
    latest_worker_dispatch,
    max_depth_check,
    require_dispatch,
    takes_follow_up,
)
from claudio_maestro.orchestration.store.messages import (
    get_message,
    insert_message,
    retract_for_messages,
)
from claudio_maestro.orchestration.store.runs import create_run, get_run
from claudio_maestro.orchestration.store.savepoint import savepoint
from claudio_maestro.orchestration.store.tasks import create_task, get_task, task_title
from claudio_maestro.orchestration.store.workers import (
    CARRIED_MAIL,
    KEPT_BY_PERSON,
    KEPT_BY_REQUEST,
    abandon,
    begin_stop,
    create_worker,
    fail_worker_start,
    mark_start_unknown,
    mark_worker_ready,
    retain,
    stop_outcome,
)
from claudio_maestro.orchestration.worktrees import (
    _is_repo_root,
    create_worktree,
    repo_roots,
    resolve_target,
    valid_base,
    valid_name,
)
from claudio_maestro.security import PathNotAllowedError, resolve_within
from claudio_maestro.sessions import SessionError, SessionNotFoundError
from claudio_maestro.textsafety import one_line

if TYPE_CHECKING:
    import sqlite3

    from claudio_maestro.bots.store import Bot
    from claudio_maestro.orchestration import OrchestrationService, Unit

logger = logging.getLogger(__name__)

AGENTS = ("claude", "codex", "kimi")
WORKTREE_MODES = ("current", "new-child", "new-top-level")
# Bytes of a Task spec a worker-start accepts (Orca's prompt budget for a terminal).
SPEC_MAX_BYTES = 1_214_464
# How long the agent of a worker has to start before `worker-start` answers (REF 2.3).
READINESS_MS = 60_000
# The tools a worker's process starts without (SPEC 4.5): it asks its coordinator, and the plan
# is not its to open.
WORKER_DISALLOWED_TOOLS = ("AskUserQuestion", "EnterPlanMode")
# `--timeout-ms` may not pass the timer limit minus the client's grace (REF 2.3).
TIMEOUT_MAX_MS = 2**31 - 1 - 50_000
# How long a start that missed its wait keeps trying before it counts as failed.
START_CEILING_SECONDS = 600.0
POLL_SECONDS = 0.1
POLL_CEILING_SECONDS = 2.0
VALUE_MAX = 512
READ_DEFAULT_LIMIT = 40
READ_MAX_LIMIT = 50
READ_BLOCKS = 6
READ_BLOCK_CHARS = 1_200
READ_MAX_BYTES = 512 * 1024
LIST_MAX_LIMIT = 100
HELPER_PARALLEL = 8
INTERRUPT_MEMORY = 256
CONTEXT_REPORT_CHARS = 4_000

# Message types that give a finished worker more work (REF 7.6).
FOLLOW_UP_TYPES = ("status", "dispatch", "handoff")

RECEIPT_STATES = {
    "ready": "ready",
    "starting": "starting",
    "start_unknown": "outcome_unknown",
    "failed": "failed",
}


# --- What a start asks for -----------------------------------------------------------------------


@dataclass(frozen=True)
class StartRequest:
    task_id: str | None
    spec: str | None
    task_title: str | None
    display_name: str | None
    deps: list[str]
    parent: str | None
    run_id: str | None
    agent: str | None
    model: str | None
    effort: str | None
    worktree: str
    name: str | None
    repo: str | None
    base_branch: str | None
    keep_open: bool
    retry_of: str | None
    timeout_ms: int | None
    # `--item`: the item of the bot the worker is started for (a number or a uid).
    item: str | None = None

    @property
    def creates_worktree(self) -> bool:
        return self.worktree in ("new-child", "new-top-level")


def _refuse(message: str, **data: Any) -> OrchestrationError:
    return OrchestrationError("invalid_argument", message, {"effects_applied": False, **data})


def _bounded(params: dict[str, Any], key: str) -> str | None:
    value = arguments.text(params, key)
    if value is None:
        return None
    if value != value.strip() or not 1 <= len(value) <= VALUE_MAX:
        raise _refuse(texts.START_VALUE_LENGTH.format(flag="--" + key.replace("_", "-")))
    return value


def parse_start(params: dict[str, Any]) -> StartRequest:
    """Validate what `worker-start` was given, with no effects (REF 2.3 and 7.1)."""
    task_id = arguments.text(params, "task")
    spec = arguments.text(params, "spec")
    retry_of = arguments.text(params, "retry_of", flag="--retry-of")
    if task_id and spec:
        raise _refuse(texts.START_TASK_SPEC_EXCLUSIVE)
    if not task_id and not spec:
        raise _refuse(texts.START_NEEDS_TASK_OR_SPEC)
    if retry_of and not task_id:
        raise _refuse(texts.START_RETRY_NEEDS_TASK)
    if spec is not None and not spec.strip():
        raise _refuse(texts.START_SPEC_EMPTY)
    if spec is not None and len(spec.encode("utf-8")) > SPEC_MAX_BYTES:
        raise OrchestrationError(
            "worker_prompt_too_large",
            texts.SPEC_TOO_LARGE.format(max_bytes=SPEC_MAX_BYTES),
            {"effects_applied": False, "next": texts.SPEC_TOO_LARGE_NEXT},
        )
    if params.get("terminal"):
        raise _refuse(texts.START_NO_TERMINAL)
    model, effort = _bounded(params, "model"), _bounded(params, "effort")
    if effort is not None and model is None and not retry_of:
        raise _refuse(texts.START_EFFORT_NEEDS_MODEL)
    agent = arguments.text(params, "agent")
    if agent is None and not retry_of:
        raise OrchestrationError(
            "agent_unconfigured", texts.START_AGENT_UNCONFIGURED, {"effects_applied": False}
        )
    if agent is not None and agent not in AGENTS:
        raise _refuse(texts.START_AGENT_INVALID)
    worktree = arguments.text(params, "worktree") or "current"
    name = arguments.text(params, "name")
    repo = arguments.text(params, "repo")
    base_branch = arguments.text(params, "base_branch", flag="--base-branch")
    creates = worktree in ("new-child", "new-top-level")
    if (name or repo or base_branch) and not creates:
        raise _refuse(texts.START_CREATION_OPTIONS)
    if name is not None and not valid_name(name):
        raise _refuse(texts.WORKTREE_NAME_INVALID.format(name=name))
    if base_branch is not None and not valid_base(base_branch):
        raise _refuse(texts.WORKTREE_BASE_INVALID.format(base=base_branch))
    timeout_ms = params.get("timeout_ms")
    if timeout_ms is not None:
        if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, int) or timeout_ms < 1:
            raise _refuse(texts.INVALID_LIMIT.format(flag="--timeout-ms", low=1, high=TIMEOUT_MAX_MS))
        if timeout_ms > TIMEOUT_MAX_MS:
            raise _refuse(texts.START_TIMEOUT_TOO_LARGE.format(max=TIMEOUT_MAX_MS))
    return StartRequest(
        task_id=task_id, spec=spec, task_title=arguments.text(params, "task_title", flag="--task-title"),
        display_name=arguments.text(params, "display_name", flag="--display-name"),
        deps=arguments.task_ids(params), parent=arguments.text(params, "parent"),
        run_id=arguments.text(params, "run"), agent=agent, model=model, effort=effort,
        worktree=worktree, name=name, repo=repo, base_branch=base_branch,
        keep_open=arguments.boolean(params, "keep_open"), retry_of=retry_of, timeout_ms=timeout_ms,
        item=_bounded(params, "item"),
    )


@dataclass(frozen=True)
class Prepared:
    """What the first transaction of a start leaves: the records, and where to go on."""

    run: dict
    run_created: bool
    task: dict
    dispatch: dict
    session_id: str
    project: projects.Project
    caller_cwd: str
    request: StartRequest
    agent: str
    model: str | None
    effort: str | None
    mode: dict[str, str]
    depth: int
    max_depth: int
    kept_open: bool
    # A follow-up carries the lines of context of a conversation that had to start over.
    context: str = ""
    follow_up_of: str | None = None
    delivery: str | None = None
    # The chat of a bot (or a worker of one) started this worker: it closes by default.
    for_bot: bool = False
    # The item the worker was started for (`--item`): the write that linked it (for the bot service
    # to hear of, once the transaction commits), the chat that wrote it, and what the receipt names.
    item_write: Any = None
    item_actor: str | None = None
    linked_item: dict[str, Any] | None = None

    @property
    def dispatch_id(self) -> str:
        return self.dispatch["id"]


def started_for_bot(conn: "sqlite3.Connection", origin: dict[str, Any] | str | None) -> "Bot | None":
    """The bot whose chat started the work of `origin`, a Dispatch row or a conversation: following
    the creators up (a worker that starts a worker is still the bot's), at most `CREATOR_HOPS`
    levels, through the Dispatches `worker-start` made only (the line of `acting_sender`). A conversation that is no worker's and lives in the folder of a bot is that bot's own
    chat. `None` for any other line (a coordinator of the person's, an unknown session)."""
    from claudio_maestro.bots import store  # local: `bots` imports this package

    if origin is None:
        return None
    if isinstance(origin, str):
        dispatch = latest_worker_dispatch(conn, origin)
        if dispatch is None:
            return store.bot_of_session(conn, origin)
    elif conn.execute(
        "SELECT 1 FROM orch_workers WHERE dispatch_id = ?", (origin["id"],)
    ).fetchone():
        dispatch = origin
    else:
        # A Dispatch sent to a chat: the chat acts by itself, and it is the bot's own when it lives there.
        return store.bot_of_session(conn, origin["assignee_session_id"])
    line = creator_line(conn, dispatch, workers_only=True)
    if line.end != "root":
        return None
    session_id = line.dispatches[-1].get("creator_session_id")
    return store.bot_of_session(conn, session_id) if session_id else None


def _inside_hidden(conn: "sqlite3.Connection", folder: Path) -> bool:
    """Whether `folder` (resolved) lies in the folder of a bot or of the conversations without a
    project, even when an ordinary project contains that folder too (the person may have
    registered the folder that holds them)."""
    return any(
        folder.is_relative_to(Path(os.path.realpath(p.path)))
        for p in projects.list_projects(conn, include_bots=True)
        if p.kind != projects.REGULAR_KIND
    )


def _deepest(ordinary: list[projects.Project], folder: Path) -> projects.Project | None:
    inside = [p for p in ordinary if folder.is_relative_to(Path(os.path.realpath(p.path)))]
    return max(inside, key=lambda p: len(os.path.realpath(p.path)), default=None)


def _bot_repo(conn: "sqlite3.Connection", repo: str) -> tuple[projects.Project, str | None]:
    """`(project, repository)` that `--repo` names, from the chat of a bot. The project is an
    ordinary registered one, chosen by the exact name `maestro repo list` shows (the repository is
    then the root of the project: `None`) or by an absolute path: the folder of the project itself
    (`None` again) or, resolved, the root of a git repository inside it (that folder is the
    repository). The folders of the bots, the conversations without a project and anything not
    registered are refused, with no effects."""
    # Local import: `bots` imports this package.
    from claudio_maestro.bots.items_texts import BOT_REPO_UNKNOWN

    unknown = _refuse(BOT_REPO_UNKNOWN.format(repo=repo))
    if "\x00" in repo:
        raise unknown
    ordinary = [p for p in projects.list_projects(conn) if p.kind == projects.REGULAR_KIND]
    for project in ordinary:
        if project.name == repo:
            return project, None
    if not os.path.isabs(repo):
        raise unknown
    real = os.path.realpath(repo)
    for project in ordinary:
        if os.path.realpath(project.path) == real:
            return project, None
    try:
        folder = resolve_within(repo, [Path(p.path) for p in ordinary])
    except PathNotAllowedError:
        raise unknown from None
    project = _deepest(ordinary, folder)
    if project is None or _inside_hidden(conn, folder) or not _is_repo_root(folder):
        raise unknown
    return project, str(folder)


def _require_repository(project: projects.Project) -> None:
    """`--repo` naming a project works in its folder, which has to be there and be a repository;
    the refusal names the ones that serve. What it quotes adds no line to what the bot reads."""
    from claudio_maestro.bots.items_texts import (  # as above
        BOT_REPO_NONE_INSIDE,
        BOT_REPO_NOT_ROOT,
        BOT_REPO_UNAVAILABLE,
    )

    name, path = one_line(project.name), one_line(project.path)
    if not project.available:
        raise _refuse(BOT_REPO_UNAVAILABLE.format(name=name, path=path))
    root = Path(project.path)
    found = repo_roots(root)
    if found == [root]:
        return
    if found:
        paths = ", ".join(one_line(str(repo)) for repo in found)
        raise _refuse(BOT_REPO_NOT_ROOT.format(name=name, paths=paths))
    raise _refuse(BOT_REPO_NONE_INSIDE.format(name=name, path=path))


def _bot_selector(
    conn: "sqlite3.Connection", home: projects.Project, selector: str
) -> tuple[projects.Project, str]:
    """`(project, folder)` of `--worktree <selector>` from the chat of a bot: `id:<session>` (a
    conversation of an ordinary project or of the bot's own folder) or an absolute path that lies,
    once resolved, inside an ordinary registered project. Whether the folder is the project or a
    proven worktree of it is for the session to decide."""
    from claudio_maestro.bots.items_texts import BOT_SELECTOR_UNKNOWN  # local, as above

    unknown = _refuse(BOT_SELECTOR_UNKNOWN.format(selector=selector))
    if "\x00" in selector:
        raise unknown
    if selector.startswith("id:"):
        row = conn.execute(
            "SELECT cwd, project_id FROM sessions WHERE session_id = ?", (selector[3:],)
        ).fetchone()
        if row is None:
            raise unknown
        try:
            project = projects.get_project(conn, row["project_id"])
        except projects.ProjectError:
            raise unknown from None
        if project.kind != projects.REGULAR_KIND and project.id != home.id:
            raise unknown
        return project, row["cwd"]
    if not os.path.isabs(selector):
        raise unknown
    ordinary = [p for p in projects.list_projects(conn) if p.kind == projects.REGULAR_KIND]
    try:
        folder = resolve_within(selector, [Path(p.path) for p in ordinary])
    except PathNotAllowedError:
        raise unknown from None
    project = _deepest(ordinary, folder)
    if project is None or _inside_hidden(conn, folder):
        raise unknown
    return project, str(folder)


@dataclass(frozen=True)
class PendingFollowUp:
    """A follow-up whose records are written: what is left is handing the Task to the worker."""

    prepared: Prepared
    previous_id: str
    delivery: str  # follow_up, reopened or started_fresh
    reopen_session: bool


def _unread_mail_send(conn: "sqlite3.Connection", messages: list[dict], task_id: str) -> dict:
    """The unread messages as the one send `prepare_follow_up` makes a Task of: a single one as it
    was written (an answer under what it answers, which a Task does not show by itself), several
    numbered in order, and a line that says when they arrived."""

    def answered(message: dict) -> str:
        original = get_message(conn, message["reply_to"]) if message["reply_to"] else None
        if original is None:
            return ""
        return texts.UNREAD_MAIL_ANSWERS.format(
            message=(original["body"].strip() or original["subject"].strip()).replace("\n", "\n> ")
        )

    def content(message: dict) -> list[str]:
        payload = message["payload"]
        return [part for part in (
            answered(message), message["body"].strip(), texts.UNREAD_MAIL_PAYLOAD.format(payload=payload) if payload else "",
        ) if part]

    first = messages[0]
    subject = first["subject"]
    if len(messages) == 1:
        parts = content(first)
    else:
        subject = texts.UNREAD_MAIL_TITLE.format(subject=subject.strip(), more=len(messages) - 1)
        parts = []
        for position, message in enumerate(messages, 1):
            parts.append(texts.UNREAD_MAIL_ITEM.format(position=position, subject=message["subject"].strip()))
            parts.extend(content(message))
    parts.append(texts.UNREAD_MAIL_NOTE.format(task_id=task_id))
    return {
        "type": first["type"], "subject": subject, "body": "\n\n".join(parts),
        CARRIED_MAIL: [message["id"] for message in messages],
    }


# --- The service ---------------------------------------------------------------------------------


class WorkerService:
    def __init__(self, service: "OrchestrationService") -> None:
        self.service = service
        self._background: set[asyncio.Task] = set()
        self._interrupted: OrderedDict[str, float | None] = OrderedDict()

    @property
    def sessions(self) -> Any:
        return self.service.sessions

    async def aclose(self) -> None:
        tasks = list(self._background)
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    # --- The session of a worker may not ask the person --------------------------------------------

    def question_denial(self, session_id: str, tool_name: str = "AskUserQuestion") -> str | None:
        """The refusal a tool of this conversation gets when it asks the person: it is working a
        Dispatch, so it asks its coordinator (SPEC 4.5) and never opens the plan. It is the
        fallback for a conversation whose process was not started as a worker's."""
        with closing(db.connect(self.service.db_path)) as conn:
            busy = active_dispatch_for_session(conn, session_id)
        if not busy:
            return None
        return texts.WORKER_PLAN_DENIED if tool_name == "EnterPlanMode" else texts.WORKER_QUESTION_DENIED

    def disallowed_tools(self, session_id: str) -> list[str]:
        """The tools the process of this conversation starts without: a worker's do not ask the
        person or open the plan. Taken away at the process, because in `bypassPermissions` the
        CLI never calls `can_use_tool`. Read when a process starts, so the conversation of a
        worker that is reopened or resumed gets them back."""
        with closing(db.connect(self.service.db_path)) as conn:
            busy = active_dispatch_for_session(conn, session_id)
        return list(WORKER_DISALLOWED_TOOLS) if busy else []

    # --- Start -----------------------------------------------------------------------------------------

    async def start(self, caller_session_id: str | None, params: dict[str, Any]) -> dict:
        request = parse_start(params)
        prepared = await self.service.run(
            lambda unit: self._prepare(unit, caller_session_id, request)
        )
        await self._item_written(prepared)
        return await self._launch(prepared)

    def _prepare(self, unit: "Unit", caller_session_id: str | None, request: StartRequest) -> Prepared:
        """The first transaction: who is asking, which Run and Task, the conversation of the
        worker, its Dispatch and its worker row. A refusal here leaves nothing behind."""
        sender = identify(unit.conn, caller_session_id)
        coordinator = bool(sender.runs)
        run_created = False
        if coordinator:
            run = coordinated_run(unit.conn, sender, request.run_id)
        elif sender.dispatch is not None:
            run = self._helper_run(unit, sender, request)
        elif caller_session_id is not None and request.spec and not request.run_id:
            run = None
        else:
            run = coordinated_run(unit.conn, sender, request.run_id)  # run_required
        caller = unit.conn.execute(
            "SELECT s.cwd, s.project_id, p.kind FROM sessions s JOIN projects p ON p.id = s.project_id"
            " WHERE s.session_id = ?",
            (caller_session_id,),
        ).fetchone()
        if caller is None or caller["kind"] == "scratch":
            raise _refuse(texts.NO_PROJECT)
        project = projects.get_project(unit.conn, caller["project_id"])
        origin = (
            self._item_origin(unit, caller_session_id, request.item, continues=request.retry_of)
            if request.item is not None else None
        )
        if run is None:
            title = task_title(request.spec or "", request.task_title)
            run = create_run(unit.conn, title, caller_session_id or "", clock=unit.clock)
            run_created = True
        task = self._task(unit, sender, run, request, caller_session_id)
        depth = max_depth_check(
            (sender.dispatch["depth"] + 1) if sender.dispatch else 1,
            unit.settings.nested_worker_max_depth,
        )
        agent, model, effort = self._launch_options(unit, request)
        caller_cwd = caller["cwd"]
        from_bot = caller["kind"] == projects.BOT_KIND
        folder = None
        if from_bot:
            # The chat of a bot lives in a hidden folder that is no repository: the work happens in
            # an ordinary registered project, which `--repo` or the selector names.
            project, caller_cwd, folder, request_made = self._bot_target(
                unit, project, caller["cwd"], request
            )
        else:
            request_made = request
        if request_made.creates_worktree:
            # Everything that can be refused without git is refused now, with no effects.
            resolve_target(
                project.path, mode=request_made.worktree, coordinator_cwd=caller_cwd,
                repo=request_made.repo,
            )
        elif not from_bot:
            folder = caller["cwd"] if request.worktree == "current" else self._selector_folder(
                project, request.worktree
            )
        try:
            record = self.sessions.create_session_in_transaction(
                unit.conn, project, None, model=model, effort=effort, cwd=folder, provider=agent
            )
        except SessionError as error:
            raise _refuse(texts.START_SESSION_FAILED.format(error=error)) from error
        record, mode = self._settle_mode(unit, record)
        unit.conn.execute(
            "UPDATE sessions SET title = ?, title_custom = 1, rename_pending = ? WHERE session_id = ?",
            (task["task_title"], int(agent == "claude"), record.session_id),
        )
        dispatch = create_dispatch(
            unit.conn, task["id"], record.session_id, creator_session_id=caller_session_id,
            creator_dispatch_id=sender.dispatch["id"] if sender.dispatch else None,
            retry_of=request.retry_of, depth=depth, status="pending", clock=unit.clock,
            origin_ref=(
                f"{BOT_ITEM_ORIGIN}{origin[2]['uid']}" if origin is not None
                else _earlier_origin(unit.conn, request.retry_of)
            ),
        )
        item_write, linked_item = self._link_item(unit, origin, dispatch["id"])
        if from_bot:
            self._record_bot_work(unit, caller_session_id, task["id"], dispatch["id"])
        # A worker of a bot closes by default (RB D.4.4): the person did not ask for its workspace.
        for_bot = from_bot or started_for_bot(
            unit.conn, sender.dispatch or caller_session_id
        ) is not None
        kept = request.keep_open or (request.creates_worktree and not for_bot)
        create_worker(
            unit.conn, dispatch["id"], stage="accepted",
            start_options={
                "agent": agent, "model": model, "effort": effort, "worktree": request.worktree,
                "name": request.name, "repo": request.repo, "base_branch": request.base_branch,
                "keep_open": kept,
            },
        )
        if kept:
            retain(unit.conn, dispatch["id"], KEPT_BY_REQUEST)
        return Prepared(
            run=run, run_created=run_created, task=task, dispatch=dispatch,
            session_id=record.session_id, project=project, caller_cwd=caller_cwd,
            request=request_made, agent=agent, model=record.model, effort=record.effort, mode=mode,
            depth=depth, max_depth=unit.settings.nested_worker_max_depth, kept_open=kept,
            for_bot=for_bot, item_write=item_write, item_actor=caller_session_id,
            linked_item=linked_item,
        )

    def _record_bot_work(
        self, unit: "Unit", session_id: str | None, task_id: str, dispatch_id: str
    ) -> None:
        """The work a bot's own chat started is recorded in the transaction of its Dispatch (RB 4.6). A
        worker of the bot, or any other conversation in its folder, is not a chat that asked for work."""
        from claudio_maestro.bots import work

        bot = work.own_chat_bot(unit.conn, session_id)
        if bot is not None and session_id is not None:
            work.started(
                unit.conn, bot_id=bot.id, chat_session=session_id, task_id=task_id,
                dispatch_id=dispatch_id, now=int(unit.clock() * 1000),
            )

    def _item_origin(
        self, unit: "Unit", session_id: str | None, ref: str, *, continues: str | None
    ) -> tuple[Any, str, dict]:
        """`--item`: `(bot, chat id, item)` of the item a worker is started for, checked (RB C.5.1).
        A refusal leaves nothing: it is raised before anything is made."""
        from claudio_maestro.bots import items
        from claudio_maestro.bots.errors import BotError

        try:
            return items.worker_origin(unit.conn, session_id, ref, continues=continues)
        except BotError as error:
            raise OrchestrationError(
                error.code, error.message, {"effects_applied": False, **error.data}
            ) from error

    def _link_item(
        self, unit: "Unit", origin: tuple[Any, str, dict] | None, dispatch_id: str
    ) -> tuple[Any, dict[str, Any] | None]:
        """Links the Dispatch just made to its item, in the transaction that made it (RB C.2.5.1):
        the write, and what the receipt says of the item."""
        if origin is None:
            return None, None
        from claudio_maestro.bots import items

        bot, chat_id, item = origin
        write = items.link_started_worker(
            unit.conn, bot, chat_id, item, dispatch_id, now=int(unit.clock() * 1000)
        )
        shown = {
            "number": item["number"], "title": item["title"],
            "chat": items.chat_title(unit.conn, item),
        }
        return write, shown

    async def _item_written(self, prepared: Prepared) -> None:
        """The link of the worker to its item is committed: the bot service tells the screens, the
        chats and the journal. Never raises: the worker starts whatever happens to the news."""
        write = prepared.item_write
        hear = self.service.on_item_written
        if write is None or hear is None or write.unchanged or not write.events:
            return
        try:
            await hear([write], actor_session=prepared.item_actor)
        except Exception:
            logger.exception("Falha ao avisar do vínculo do worker %s ao item", prepared.dispatch_id)

    def _helper_run(self, unit: "Unit", sender: Sender, request: StartRequest) -> dict:
        """A worker starts helpers inside its own Run (REF 2.3)."""
        own = sender.dispatch or {}
        if request.run_id and request.run_id != own["run_id"]:
            raise OrchestrationError(
                "consumer_fenced",
                texts.START_RUN_REQUIRED_FOR_TASK.format(task_id=request.task_id or request.run_id),
            )
        run = get_run(unit.conn, own["run_id"])
        if run is None:
            raise OrchestrationError(
                "run_not_found", texts.RUN_NOT_FOUND.format(run_id=own["run_id"]),
                {"run_id": own["run_id"]},
            )
        return run

    def _task(
        self, unit: "Unit", sender: Sender, run: dict, request: StartRequest, caller: str | None
    ) -> dict:
        helper = not sender.runs and sender.dispatch is not None
        if request.task_id:
            task = get_task(unit.conn, request.task_id)
            if task is None or task["run_id"] != run["id"]:
                raise OrchestrationError(
                    "task_not_found",
                    texts.TASK_NOT_FOUND.format(task_id=request.task_id),
                    {"task_id": request.task_id, "effects_applied": False},
                )
            if helper:
                last = latest_dispatch(unit.conn, task["id"])
                own = sender.dispatch or {}
                if last is None or last["creator_dispatch_id"] != own["id"]:
                    raise OrchestrationError(
                        "task_not_found",
                        texts.START_HELPER_TASK.format(task_id=task["id"], dispatch_id=own["id"]),
                        {"task_id": task["id"], "effects_applied": False},
                    )
            return task
        return create_task(
            unit.conn, run["id"], request.spec or "", title=request.task_title,
            display_name=request.display_name, deps=request.deps, parent_id=request.parent,
            created_by=caller, clock=unit.clock,
        )

    def _launch_options(self, unit: "Unit", request: StartRequest) -> tuple[str, str | None, str | None]:
        """`(agent, model, effort)`; a retry takes what the attempt it repeats used."""
        agent, model, effort = request.agent, request.model, request.effort
        if request.retry_of:
            prior = get_worker(unit.conn, request.retry_of) or {}
            options = prior.get("start_options") or {}
            agent = agent or options.get("agent")
            if request.model is None and request.effort is None:
                model, effort = options.get("model"), options.get("effort")
        if agent is None:
            raise OrchestrationError(
                "agent_unconfigured", texts.START_AGENT_UNCONFIGURED, {"effects_applied": False}
            )
        return agent, model, effort

    def _bot_target(
        self, unit: "Unit", home: projects.Project, caller_cwd: str, request: StartRequest
    ) -> tuple[projects.Project, str, str | None, StartRequest]:
        """`(project, caller_cwd, folder, request)` of a start from the chat of a bot (`home` is its
        hidden project). A new worktree needs `--repo`: the repository is the root of the project it
        names, or the repository folder it points to inside it, and the request goes on from the
        project's own folder."""
        if request.creates_worktree:
            if request.repo is None:
                from claudio_maestro.bots.items_texts import BOT_NEEDS_REPO

                raise _refuse(BOT_NEEDS_REPO)
            project, repository = _bot_repo(unit.conn, request.repo)
            if repository is None:
                _require_repository(project)
            return project, project.path, None, replace(request, repo=repository)
        if request.worktree == "current":
            return home, caller_cwd, caller_cwd, request
        project, folder = _bot_selector(unit.conn, home, request.worktree)
        return project, caller_cwd, folder, request

    def _selector_folder(self, project: projects.Project, selector: str) -> str:
        """The folder of `--worktree <selector>`: absolute, or relative to the project. Whether it is
        the project or a proven worktree of it is for the session to decide."""
        if "\x00" in selector:
            raise _refuse(texts.WORKTREE_SELECTOR_INVALID.format(selector=selector))
        path = Path(selector)
        return str(path if path.is_absolute() else Path(project.path) / path)

    def _settle_mode(self, unit: "Unit", record: Any) -> tuple[Any, dict[str, str]]:
        """A worker never starts in plan mode: only the person answers its exit (SPEC 8.6)."""
        preferred = record.permission_mode
        mode = {"mode": preferred or "default"}
        if preferred == "plan":
            unit.conn.execute(
                "UPDATE sessions SET permission_mode = 'default' WHERE session_id = ?",
                (record.session_id,),
            )
            record = replace(record, permission_mode="default")
            mode = {
                "mode": "default", "preferred": "plan",
                "detail": texts.START_MODE_FELL_BACK.format(preferred="plan", mode="default"),
            }
        return record, mode

    # --- After the first transaction ---------------------------------------------------------------------

    async def _launch(self, prepared: Prepared) -> dict:
        request = prepared.request
        workspace: str | None = None
        branch: str | None = None
        if request.creates_worktree:
            try:
                made = await create_worktree(
                    prepared.project.path, mode=request.worktree,  # type: ignore[arg-type]
                    coordinator_cwd=prepared.caller_cwd, repo=request.repo, name=request.name,
                    base_branch=request.base_branch, title=prepared.task["task_title"],
                )
                await asyncio.to_thread(
                    self.sessions.relocate_new_session, prepared.session_id, prepared.project,
                    str(made.path),
                )
                await self.service.run(
                    lambda unit: unit.conn.execute(
                        "UPDATE orch_workers SET worktree_path = ? WHERE dispatch_id = ?",
                        (str(made.path), prepared.dispatch_id),
                    )
                )
            except (OrchestrationError, SessionError) as error:
                message = getattr(error, "message", None) or str(error)
                return await self._failed(
                    prepared, "worktree_create", texts.START_WORKTREE_FAILED.format(error=message)
                )
            workspace, branch = str(made.path), made.branch
        else:
            record = await asyncio.to_thread(self.sessions.read_record, prepared.session_id)
            workspace = record.worktree_path or record.cwd
        text = self._briefing(prepared)
        budget = (prepared.request.timeout_ms or READINESS_MS) / 1000
        outcome = await self._deliver(
            prepared.session_id, text, _operation(prepared.dispatch_id, "start"), budget
        )
        return await self._after_delivery(prepared, outcome, workspace=workspace, branch=branch)

    def _briefing(self, prepared: Prepared) -> str:
        text = build_preamble(
            coordinator_session_id=prepared.run["coordinator_session_id"] or "",
            worker_session_id=prepared.session_id,
            task_id=prepared.task["id"],
            dispatch_id=prepared.dispatch_id,
            spec=prepared.task["spec"],
            can_dispatch_sub_workers=prepared.depth < prepared.max_depth,
            unread_mail=False,
            base_drift=None,
        )
        return prepared.context + text

    async def _deliver(
        self, session_id: str, text: str, operation_id: str, budget: float
    ) -> str:
        """Hand `text` to the conversation: `started` once it opened a turn, `queued` when the wait
        ran out first, `unknown` when it could not be told (the send broke half way), `parked` when
        the conversation is finished or gone, `halted` when the worker was stopped or abandoned before it went in."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + budget
        pause = POLL_SECONDS
        dispatch_id = operation_id.partition(":")[2]
        while True:
            # A stop or abandon that lands while the start waits hands the conversation back:
            # nothing of the task goes in after it (Orca's `assertStarting`).
            if await self._halted(dispatch_id):
                return "halted"
            try:
                status = await self.sessions.send_mail(session_id, text, operation_id=operation_id)
            except Exception:
                logger.exception("Falha ao entregar a tarefa à sessão %s", session_id)
                return "unknown"
            if status in ("started", "parked"):
                return status
            if loop.time() >= deadline:
                return "queued"
            await asyncio.sleep(min(pause, max(0.0, deadline - loop.time())))
            pause = min(pause * 2, POLL_CEILING_SECONDS)

    async def _halted(self, dispatch_id: str) -> bool:
        """The worker is no longer starting: a stop or abandon got there first."""
        worker = await self.service.read(lambda unit: get_worker(unit.conn, dispatch_id))
        return worker is None or worker["state"] not in ("starting", "start_unknown")

    async def _after_delivery(
        self, prepared: Prepared, outcome: str, *, workspace: str | None, branch: str | None
    ) -> dict:
        dispatch_id = prepared.dispatch_id
        warning = None
        if outcome == "started":
            worker = await self._move_start(
                dispatch_id, lambda unit: mark_worker_ready(unit.conn, dispatch_id, clock=unit.clock),
                ("starting", "start_unknown"),
            )
        elif outcome in ("unknown", "parked"):
            worker = await self._start_unseen(prepared, outcome)
        else:
            worker = await self.service.read(lambda unit: get_worker(unit.conn, dispatch_id))
            if outcome == "queued" and worker is not None and worker["state"] == "starting":
                self._keep_trying(prepared)
        state = RECEIPT_STATES.get(worker["state"], worker["state"])
        if state not in RECEIPT_STATES.values():
            # Stopped or abandoned while the start waited: the receipt tells what happened.
            warning = None
        elif outcome == "queued":
            warning = {"code": "agent_not_ready", "message": texts.START_AGENT_NOT_READY.format(
                dispatch_id=dispatch_id)}
        elif state == "outcome_unknown":
            warning = {"code": "turn_start_unobserved", "message": texts.START_TURN_UNOBSERVED}
        return self._receipt(
            prepared, state, worker=worker, workspace=workspace, branch=branch, warning=warning
        )

    async def _move_start(
        self, dispatch_id: str, change: Callable[["Unit"], dict], allowed: tuple[str, ...]
    ) -> dict:
        """Take the worker one step on in its start, unless a stop or abandon got there first: then
        nothing moves and the worker is returned as it is."""

        def work(unit: "Unit") -> dict:
            worker = get_worker(unit.conn, dispatch_id)
            if worker is None or worker["state"] not in allowed:
                return worker or {"state": "abandoned", "last_error": None, "stage": None}
            moved = change(unit)
            # The mail written to it meanwhile waited for this (`Delivery._load`).
            dispatch = get_dispatch(unit.conn, dispatch_id)
            if dispatch is not None and dispatch["assignee_session_id"]:
                unit.deliver.append(dispatch["assignee_session_id"])
            return moved

        return await self.service.run(work)

    async def _start_unseen(self, prepared: Prepared, outcome: str) -> dict:
        """The briefing did not go in for certain. A conversation the person finished (`parked`) ends
        the Dispatch, and its coordinator hears of it; anything else leaves the start in doubt."""
        dispatch_id = prepared.dispatch_id
        if outcome == "parked":
            await self.service.turnstops.close_finished(prepared.session_id)
        return await self._move_start(
            dispatch_id,
            lambda unit: mark_start_unknown(
                unit.conn, dispatch_id, stage="turn_start_unobserved", clock=unit.clock
            ),
            ("starting",),
        )

    def _keep_trying(self, prepared: Prepared) -> None:
        """The agent was not ready within the wait: go on handing it the task in the background
        until it takes it, or the start counts as failed."""
        task = asyncio.ensure_future(self._finish_late_start(prepared))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _finish_late_start(self, prepared: Prepared) -> None:
        dispatch_id = prepared.dispatch_id
        text = self._briefing(prepared)
        operation = _operation(dispatch_id, "start")
        deadline = time.monotonic() + START_CEILING_SECONDS
        try:
            while time.monotonic() < deadline:
                worker = await self.service.read(lambda unit: get_worker(unit.conn, dispatch_id))
                if worker is None or worker["state"] not in ("starting", "start_unknown"):
                    return
                outcome = await self._deliver(prepared.session_id, text, operation, POLL_CEILING_SECONDS)
                if outcome == "started":
                    await self._move_start(
                        dispatch_id,
                        lambda unit: mark_worker_ready(unit.conn, dispatch_id, clock=unit.clock),
                        ("starting", "start_unknown"),
                    )
                    return
                if outcome in ("unknown", "parked"):
                    # The receipt said it was starting, and nobody waits for another one.
                    await self._start_unseen(prepared, outcome)
                    await self.service.turnstops.tell_start_unconfirmed(dispatch_id)
                    return
                if outcome == "halted":
                    return
            await self._give_up(prepared)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Falha ao terminar o início do worker %s", dispatch_id)

    async def _give_up(self, prepared: Prepared) -> None:
        """The agent never got up: the start fails and the coordinator is told."""
        dispatch_id = prepared.dispatch_id
        reason = texts.START_AGENT_NEVER_READY.format(ceiling=texts.AGENT_START_CEILING)

        def work(unit: "Unit") -> None:
            worker = get_worker(unit.conn, dispatch_id)
            if worker is None or worker["state"] != "starting":
                return
            dispatch = require_dispatch(unit.conn, dispatch_id)
            fail_worker_start(unit.conn, dispatch_id, reason, stage="agent_readiness", clock=unit.clock)
            take_back_worker_mail(unit, dispatch_id)
            _close_bot_work(unit, dispatch_id)
            body = texts.START_FAILED.format(
                worker=f"maestro_session_id:{prepared.session_id}",
                task=f'"{prepared.task["task_title"]}" ({prepared.task["id"]})', cause=reason,
            )
            mail = insert_message(
                unit.conn, run_id=dispatch["run_id"], from_address=f"maestro:{dispatch_id}",
                to_address=report_mailbox(unit.conn, dispatch),
                subject=texts.SUBJECT_START_FAILED, body=body, type="status", priority="high",
                clock=unit.clock,
            )
            unit.wake.append(mail)

        await self.service.run(work)

    async def _failed(self, prepared: Prepared, stage: str, error: str) -> dict:
        dispatch_id = prepared.dispatch_id

        def fail(unit: "Unit") -> dict:
            worker = fail_worker_start(unit.conn, dispatch_id, error, stage=stage, clock=unit.clock)
            take_back_worker_mail(unit, dispatch_id)
            _close_bot_work(unit, dispatch_id)
            return worker

        worker = await self._move_start(dispatch_id, fail, ("starting",))
        try:
            await self.sessions.close_silently(prepared.session_id)
        except Exception:
            logger.exception("Falha ao fechar a sessão do início que falhou (%s)", dispatch_id)
        state = RECEIPT_STATES.get(worker["state"], worker["state"])
        return self._receipt(prepared, state, worker=worker, workspace=None, branch=None)

    def _receipt(
        self, prepared: Prepared, state: str, *, worker: dict | None, workspace: str | None,
        branch: str | None, warning: dict | None = None,
    ) -> dict:
        task_id, dispatch_id = prepared.task["id"], prepared.dispatch_id
        failed_stage = worker["stage"] if worker and state == "failed" else None
        # What the records say now: the person may have kept it open (or allowed it to close)
        # while it started, whatever the start asked for.
        kept = worker.get("release_state") == "retained" if worker else prepared.kept_open
        receipt: dict[str, Any] = {
            "dispatchId": dispatch_id, "taskId": task_id, "runId": prepared.run["id"],
            "run": {"id": prepared.run["id"], "created": prepared.run_created},
            "sessionId": prepared.session_id, "state": state, "agent": prepared.agent,
            "model": prepared.model, "effort": prepared.effort, "mode": prepared.mode,
            "workspace": workspace, "branch": branch, "keptOpen": kept or None,
            # A worker in its own new workspace stays open unless someone says otherwise (REF 7.5).
            "keepOpenByDefault": (prepared.request.creates_worktree and not prepared.for_bot) or None,
            "failedStage": failed_stage,
            "lastError": worker["last_error"] if worker and state in ("failed", "outcome_unknown") else None,
            "warning": warning,
        }
        if state == "ready":
            receipt["next"] = texts.NEXT_AWAIT_WAKE
        elif state == "starting":
            receipt["next"] = texts.START_AGENT_STARTING
        elif state == "outcome_unknown":
            receipt["next"] = _start_unobserved(dispatch_id)
        elif state == "failed":
            receipt["next"] = texts.NEXT_START_FAILED.format(
                stage=failed_stage or "start", task_id=task_id, dispatch_id=dispatch_id
            )
        else:
            receipt["next"] = texts.NEXT_START_RACED.format(state=state, dispatch_id=dispatch_id)
        if prepared.linked_item is not None:
            receipt["linkedItem"] = prepared.linked_item
        if prepared.follow_up_of:
            receipt["followUpOf"] = prepared.follow_up_of
            receipt["delivery"] = prepared.delivery
        return {key: value for key, value in receipt.items() if value is not None}

    # --- Follow-up ---------------------------------------------------------------------------------------

    def prepare_follow_up(
        self, unit: "Unit", sender: Sender, previous: dict, send: dict,
        *, resumable: dict[str, bool], states: dict[str, str],
    ) -> PendingFollowUp:
        """Inside the transaction of `send`: give the message to a worker that finished as a new Task
        and Dispatch (`follow_up_of`), on the same conversation when it can be resumed and on a new
        one with the earlier context when not."""
        if send["type"] not in FOLLOW_UP_TYPES:
            raise _refuse(texts.FOLLOW_UP_ONLY_PLAIN)
        self._follow_up_authority(unit, sender, previous)
        worker = get_worker(unit.conn, previous["id"])
        if not takes_follow_up(previous["status"], worker["state"] if worker else None):
            raise OrchestrationError(
                "dispatch_inactive",
                texts.FOLLOW_UP_NOT_ELIGIBLE.format(
                    dispatch_id=previous["id"], state=(worker or {}).get("state") or previous["status"]
                ),
                {"dispatch_id": previous["id"]},
            )
        run = get_run(unit.conn, previous["run_id"]) or {}
        old_options = {
            key: value for key, value in ((worker or {}).get("start_options") or {}).items()
            if key != CARRIED_MAIL  # what an earlier follow-up was made of
        }
        old_path = (worker or {}).get("worktree_path")
        session_id = previous["assignee_session_id"]
        row = (
            unit.conn.execute(
                "SELECT finished, project_id FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if session_id else None
        )
        fresh = row is None or not resumable.get(session_id or "", False)
        if fresh:
            delivery = "started_fresh"
            reopen = False
        else:
            live = states.get(session_id or "") not in (None, "closed") and not row["finished"]
            delivery = "follow_up" if live else "reopened"
            reopen = bool(row["finished"])
        title = send["subject"].strip() or "Follow-up"
        spec = send["subject"].strip() if not send["body"].strip() else f"{send['subject'].strip()}\n\n{send['body']}"
        task = create_task(
            unit.conn, run["id"], spec, title=title, created_by=sender.session_id, clock=unit.clock
        )
        project_row = unit.conn.execute(
            "SELECT s.cwd, s.project_id FROM sessions s WHERE s.session_id = ?",
            (run["coordinator_session_id"] or sender.session_id,),
        ).fetchone()
        project_id = (row or project_row or {"project_id": None})["project_id"]
        if project_id is None:
            raise _refuse(texts.NO_PROJECT)
        project = projects.get_project(unit.conn, project_id)
        context = ""
        if fresh:
            agent = old_options.get("agent") or "claude"
            folder = old_path if old_path and Path(old_path).is_dir() else None
            session_id = self._fresh_session(unit, project, agent, old_options, folder, title)
            context = self._earlier_context(unit, previous)
        else:
            agent = old_options.get("agent") or _provider_of(unit, session_id)
        origin = (
            self._item_origin(unit, sender.session_id, send["item"], continues=previous["id"])
            if send.get("item") is not None else None
        )
        dispatch = create_dispatch(
            unit.conn, task["id"], session_id or "", creator_session_id=previous["creator_session_id"],
            creator_dispatch_id=previous["creator_dispatch_id"], depth=previous["depth"],
            follow_up_of=previous["id"], status="pending", clock=unit.clock,
            origin_ref=(
                f"{BOT_ITEM_ORIGIN}{origin[2]['uid']}" if origin is not None
                else _earlier_origin(unit.conn, previous["id"])
            ),
        )
        item_write, linked_item = self._link_item(unit, origin, dispatch["id"])
        create_worker(
            unit.conn, dispatch["id"], stage="accepted", worktree_path=old_path,
            start_options={
                **old_options, "agent": agent,
                **({CARRIED_MAIL: send[CARRIED_MAIL]} if CARRIED_MAIL in send else {}),
            },
        )
        if old_options.get("keep_open"):
            retain(unit.conn, dispatch["id"], KEPT_BY_REQUEST)
        if not fresh and session_id:
            # The conversation passes to the new Dispatch: what the old ones counted to close it
            # no longer applies (the new one arms itself when it reports).
            unit.conn.execute(
                "UPDATE orch_workers SET release_state = NULL, auto_release_at = NULL"
                " WHERE release_state = 'armed' AND dispatch_id IN"
                " (SELECT id FROM orch_dispatches WHERE assignee_session_id = ? AND id <> ?)",
                (session_id, dispatch["id"]),
            )
        record = unit.conn.execute(
            "SELECT model, effort, permission_mode, cwd FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        prepared = Prepared(
            run=run, run_created=False, task=task, dispatch=dispatch, session_id=session_id or "",
            project=project, caller_cwd=record["cwd"] if record else project.path,
            request=_blank_request(), agent=agent, model=record["model"] if record else None,
            effort=record["effort"] if record else None,
            mode={"mode": (record["permission_mode"] if record else None) or "default"},
            depth=previous["depth"], max_depth=unit.settings.nested_worker_max_depth,
            kept_open=bool(old_options.get("keep_open")), context=context,
            follow_up_of=previous["id"], delivery=delivery, item_write=item_write,
            item_actor=sender.session_id, linked_item=linked_item,
        )
        return PendingFollowUp(prepared, previous["id"], delivery, reopen)

    def continue_unread_mail(
        self, unit: "Unit", dispatch_id: str, *, resumable: dict[str, bool], states: dict[str, str]
    ) -> PendingFollowUp | None:
        """Inside the transaction that settles a report: the mail the worker had not read becomes its
        next Task, as the same send a moment later would (Orca's `continueUnreadWorkerMail`). The
        Task carries the messages, which are read from then on and lose their cards, so nothing
        reaches the worker twice. None when there is nothing to continue; what stays unread is told
        to the coordinator when its card is taken back (`delivery.take_back`), and a follow-up that
        cannot be made undoes only itself, never the report."""
        dispatch = require_dispatch(unit.conn, dispatch_id)
        messages = self._unread_requests(unit, dispatch)
        if not messages:
            return None
        ids = [message["id"] for message in messages]
        try:
            with savepoint(unit.conn):
                sender = identify(unit.conn, self._mail_session(unit, messages[0]["from_address"]))
                pending = self.prepare_follow_up(
                    unit, sender, dispatch, _unread_mail_send(unit.conn, messages, dispatch["task_id"]),
                    resumable=resumable, states=states,
                )
                marks = ", ".join("?" for _ in ids)
                unit.conn.execute(f"UPDATE orch_messages SET read = 1 WHERE id IN ({marks})", ids)
                retract_for_messages(unit.conn, ids)
                return pending
        except Exception:
            logger.exception("Falha ao continuar o worker %s com o correio não lido", dispatch_id)
            return None

    def _unread_requests(self, unit: "Unit", dispatch: dict) -> list[dict]:
        """The unread mail of the Dispatch that gives its worker more work, oldest first: of the types
        a follow-up takes, and from someone who may give it one. A card whose hand-over is in doubt
        (`offered`) may have arrived, and an image does not fit a Task: neither is repeated here."""
        marks = ", ".join("?" for _ in FOLLOW_UP_TYPES)
        rows = unit.conn.execute(
            f"SELECT * FROM orch_messages m WHERE to_address = ? AND read = 0 AND type IN ({marks})"
            " AND NOT EXISTS (SELECT 1 FROM orch_chat_sends s WHERE s.message_id = m.id"
            " AND s.state = 'offered') ORDER BY sequence",
            (dispatch_address(dispatch["id"]), *FOLLOW_UP_TYPES),
        ).fetchall()
        found = []
        for row in rows:
            session_id = self._mail_session(unit, row["from_address"])
            if session_id is None or split_images(row["payload"])[0]:
                continue
            try:
                self._follow_up_authority(unit, identify(unit.conn, session_id), dispatch)
            except OrchestrationError:
                continue
            found.append(dict(row))
        return found

    @staticmethod
    def _mail_session(unit: "Unit", address: str) -> str | None:
        """The conversation behind the sender of a message (None for the Maestro's own notices)."""
        kind, key = parse(address) or (None, "")
        if kind == "session":
            return key
        if kind == "run":
            return (get_run(unit.conn, key) or {}).get("coordinator_session_id")
        if kind == "dispatch":
            return (get_dispatch(unit.conn, key) or {}).get("assignee_session_id")
        return None

    def deliver_in_background(self, pending: PendingFollowUp) -> None:
        """Hand a follow-up over without holding who caused it: the worker that reported is still in
        the turn that has to end first."""

        async def deliver() -> None:
            prepared = pending.prepared
            try:
                await self.deliver_follow_up(pending)
            except Exception:
                logger.exception("Falha ao entregar o follow-up %s ao worker", prepared.dispatch_id)
            await self.service.turnstops.tell_start_unconfirmed(prepared.dispatch_id)

        task = asyncio.ensure_future(deliver())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    def _follow_up_authority(self, unit: "Unit", sender: Sender, previous: dict) -> None:
        mine = {run["id"] for run in sender.runs}
        helper = sender.dispatch is not None and previous["creator_dispatch_id"] == sender.dispatch["id"]
        if previous["run_id"] in mine or helper:
            return
        own = sender.dispatch["id"] if sender.dispatch else "-"
        raise OrchestrationError(
            "task_not_found",
            texts.FOLLOW_UP_NOT_YOURS.format(dispatch_id=previous["id"], own_id=own),
            {"effects_applied": False, "dispatch_id": previous["id"]},
        )

    def _fresh_session(
        self, unit: "Unit", project: projects.Project, agent: str, options: dict,
        folder: str | None, title: str,
    ) -> str:
        try:
            try:
                record = self.sessions.create_session_in_transaction(
                    unit.conn, project, None, model=options.get("model"),
                    effort=options.get("effort"), cwd=folder, provider=agent,
                )
            except SessionError:
                if folder is None:
                    raise
                # The worktree is gone or no longer proven: the project folder it is.
                record = self.sessions.create_session_in_transaction(
                    unit.conn, project, None, model=options.get("model"),
                    effort=options.get("effort"), cwd=None, provider=agent,
                )
        except SessionError as error:
            raise _refuse(texts.START_SESSION_FAILED.format(error=error)) from error
        record, _ = self._settle_mode(unit, record)
        unit.conn.execute(
            "UPDATE sessions SET title = ?, title_custom = 1, rename_pending = ? WHERE session_id = ?",
            (title, int(agent == "claude"), record.session_id),
        )
        return record.session_id

    def _earlier_context(self, unit: "Unit", previous: dict) -> str:
        task = get_task(unit.conn, previous["task_id"]) or {}
        report = unit.conn.execute(
            "SELECT body FROM orch_messages WHERE type = 'worker_done' AND from_address = ?"
            " ORDER BY sequence DESC LIMIT 1",
            (f"dispatch:{previous['id']}",),
        ).fetchone()
        lines = [texts.FOLLOW_UP_CONTEXT.format(
            previous_id=previous["id"], previous_task=previous["task_id"]
        ).rstrip("\n")]
        if task.get("spec"):
            lines.append(f"Tarefa anterior: {task['spec'][:CONTEXT_REPORT_CHARS]}")
        if report and report["body"]:
            lines.append(f"Relato anterior: {report['body'][:CONTEXT_REPORT_CHARS]}")
        return "\n\n".join(lines) + "\n\n"

    async def deliver_follow_up(self, pending: PendingFollowUp) -> dict:
        prepared = pending.prepared
        try:
            await self._item_written(prepared)
            if pending.reopen_session:
                await self.sessions.update(prepared.session_id, finished=False)
        except Exception:
            # Nobody goes on with this start: it must not stay `starting`, which holds its mail.
            await self._start_unseen(prepared, "unknown")
            raise
        text = self._briefing(prepared)
        outcome = await self._deliver(
            prepared.session_id, text, _operation(prepared.dispatch_id, "start"), READINESS_MS / 1000
        )
        receipt = await self._after_delivery(prepared, outcome, workspace=None, branch=None)
        record = await asyncio.to_thread(self.sessions.read_record, prepared.session_id)
        receipt["workspace"] = record.worktree_path or record.cwd
        receipt["next"] = texts.FOLLOW_UP_NEXT.format(
            task_id=prepared.task["id"], dispatch_id=prepared.dispatch_id
        ) if receipt["state"] == "ready" else receipt["next"]
        return receipt

    # --- Interrupting the turn of a worker ---------------------------------------------------------------

    async def interrupt_turn(self, session_id: str) -> bool:
        """Cancel the turn the worker is running, once per turn; False when there was none (the
        mail then goes as normal mail)."""
        session = self.sessions._sessions.get(session_id)  # noqa: SLF001
        marker = getattr(session, "turn_started_at", None) if session is not None else None
        if session_id in self._interrupted and self._interrupted[session_id] == marker:
            return False
        interrupted = await self.sessions.interrupt_turn(session_id)
        if interrupted:
            self._interrupted[session_id] = marker
            self._interrupted.move_to_end(session_id)
            while len(self._interrupted) > INTERRUPT_MEMORY:
                self._interrupted.popitem(last=False)
        return interrupted

    # --- Watching ----------------------------------------------------------------------------------------

    async def show(self, caller_session_id: str | None, params: dict[str, Any]) -> dict:
        dispatch_id = arguments.required_text(params, "dispatch", "--dispatch")
        states = self.sessions.session_states()
        now = self.service.clock()

        def work(unit: "Unit") -> dict:
            dispatch = require_dispatch(unit.conn, dispatch_id)
            worker = get_worker(unit.conn, dispatch_id)
            return self._show_view(unit, dispatch, worker, states, now)

        return await self.service.read(work)

    def _show_view(
        self, unit: "Unit", dispatch: dict, worker: dict | None, states: dict[str, str], now: float
    ) -> dict:
        session_id = dispatch["assignee_session_id"]
        session = (
            unit.conn.execute(
                "SELECT cwd, worktree_path, last_activity_at, provider, title FROM sessions"
                " WHERE session_id = ?", (session_id,),
            ).fetchone()
            if session_id else None
        )
        activity = states.get(session_id or "")
        view: dict[str, Any] = {
            "dispatchId": dispatch["id"], "taskId": dispatch["task_id"], "runId": dispatch["run_id"],
            "followUpOf": dispatch["follow_up_of_dispatch_id"],
            "state": worker["state"] if worker else "context_only",
            "dispatchStatus": dispatch["status"],
            "stage": worker["stage"] if worker else None,
            "sessionId": session_id,
            "agent": (worker or {}).get("start_options", {}).get("agent") if worker else None,
            "liveness": "live" if activity and activity != "closed" else "closed",
            "activity": activity or "closed",
            "lastActivity": session["last_activity_at"] if session else None,
            "progress": dispatch["progress_note"],
            "progressAge": (
                max(0, int(now - dispatch["progress_updated_at"]))
                if dispatch["progress_updated_at"] else None
            ),
            "workspace": (worker or {}).get("worktree_path") or (
                (session["worktree_path"] or session["cwd"]) if session else None
            ),
            "waitingOnHuman": activity == "awaiting_decision",
            "lastError": _last_error(worker),
            "autoReleaseAt": worker["auto_release_at"] if worker else None,
            "release": worker["release_state"] if worker else None,
            "keptOpen": bool(worker and worker["release_state"] == "retained") or None,
            "keptOpenBy": worker["retained_reason"] if worker else None,
        }
        view["next"] = _show_next(view)
        return {key: value for key, value in view.items() if value is not None}

    async def read(self, caller_session_id: str | None, params: dict[str, Any]) -> dict:
        dispatch_id = arguments.required_text(params, "dispatch", "--dispatch")
        source = arguments.text(params, "source") or "auto"
        if source not in ("auto", "transcript", "terminal"):
            raise arguments.invalid(texts.READ_SOURCE_INVALID)
        if source == "terminal":
            raise arguments.invalid(texts.READ_NO_TERMINAL)
        limit = arguments.integer(params, "limit", low=1, high=READ_MAX_LIMIT) or READ_DEFAULT_LIMIT
        cursor = _cursor(params.get("cursor"))

        def find(unit: "Unit") -> dict:
            dispatch = require_dispatch(unit.conn, dispatch_id)
            if not dispatch["assignee_session_id"]:
                raise OrchestrationError(
                    "worker_never_started", texts.READ_NEVER_STARTED.format(dispatch_id=dispatch_id),
                    {"dispatch_id": dispatch_id},
                )
            return dispatch

        dispatch = await self.service.read(find)
        session = self.sessions.get(dispatch["assignee_session_id"])
        session.users += 1
        try:
            await session.ensure_history()
            items = session.builder.snapshot()
        finally:
            session.users -= 1
        messages = _transcript(items)
        end = len(messages) - cursor
        start = max(0, end - limit)
        window = messages[start:max(end, 0)]
        window = _fit_bytes(window)
        return {
            "dispatchId": dispatch_id, "sessionId": dispatch["assignee_session_id"],
            "source": "transcript", "messages": window, "count": len(window),
            "total": len(messages), "nextCursor": cursor + len(window) if start > 0 else None,
        }

    async def list_workers(self, caller_session_id: str | None, params: dict[str, Any]) -> dict:
        run_id = arguments.text(params, "run")
        limit = arguments.integer(params, "limit", low=1, high=LIST_MAX_LIMIT) or 20
        cursor = _cursor(params.get("cursor"))
        liveness = arguments.choice(
            params, "terminal_state", ("live", "closed"),
            "--terminal-state precisa ser live ou closed.",
        )
        states = self.sessions.session_states()
        now = self.service.clock()

        def work(unit: "Unit") -> dict:
            sender = identify(unit.conn, caller_session_id)
            scope = run_id or (sender.run["id"] if sender.run else None)
            if scope is None and sender.dispatch is not None:
                scope = sender.dispatch["run_id"]
            sql = (
                "SELECT d.* FROM orch_dispatches d JOIN orch_workers w ON w.dispatch_id = d.id"
                + (" WHERE d.run_id = ?" if scope else "")
                + " ORDER BY d.rowid"
            )
            rows = [dict(row) for row in unit.conn.execute(sql, (scope,) if scope else ()).fetchall()]
            views_ = []
            for dispatch in rows:
                worker = get_worker(unit.conn, dispatch["id"])
                view = self._show_view(unit, dispatch, worker, states, now)
                if liveness and view["liveness"] != liveness:
                    continue
                task = get_task(unit.conn, dispatch["task_id"]) or {}
                views_.append({
                    "dispatchId": view["dispatchId"], "taskId": view["taskId"], "state": view["state"],
                    "title": task.get("task_title"), "outcome": dispatch["status"],
                    "liveness": view["liveness"], "agent": view.get("agent"),
                    "sessionId": view.get("sessionId"), "workspace": view.get("workspace"),
                    "attention": "waiting" if view["waitingOnHuman"] else None,
                    "autoReleaseAt": view.get("autoReleaseAt"), "next": view.get("next"),
                })
            page = views_[cursor:cursor + limit]
            more = cursor + limit if cursor + limit < len(views_) else None
            return {"workers": page, "count": len(page), "total": len(views_), "nextCursor": more}

        return await self.service.read(work)

    # --- Controlling -----------------------------------------------------------------------------------------

    def _authority(self, unit: "Unit", sender: Sender, dispatch: dict, *, person: bool) -> None:
        """Only the coordinator of the Run, or the worker that started this one, controls it."""
        if person:
            return
        if sender.session_id is None:
            raise OrchestrationError("forbidden", texts.WORKER_NOT_YOURS)
        mine = {run["id"] for run in sender.runs}
        creator = sender.dispatch["id"] if sender.dispatch else None
        if dispatch["run_id"] in mine or (creator and dispatch["creator_dispatch_id"] == creator):
            return
        raise OrchestrationError("forbidden", texts.WORKER_NOT_YOURS)

    async def stop(
        self, caller_session_id: str | None, params: dict[str, Any], *, person: bool = False,
        override_kept: bool = False,
    ) -> dict:
        """`worker-stop`. `override_kept` is the person's own Stop in the Maestro: what the person
        chose to keep open is stopped when the person says so (the coordinator gets
        `terminal_kept_open`)."""
        dispatch_id = arguments.required_text(params, "dispatch", "--dispatch")
        receipt = await self._stop_one(
            caller_session_id, dispatch_id, person=person, override_kept=override_kept
        )
        helpers = await self._stop_helpers(
            caller_session_id, dispatch_id, person=person, override_kept=override_kept
        )
        if helpers:
            receipt["helpers"] = helpers
            bad = [item for item in helpers if item["state"] == "stop_unknown"]
            if bad and receipt["state"] != "stop_unknown":
                receipt["state"] = "helper_stop_unknown"
        return receipt

    async def _helper_ids(self, dispatch_id: str) -> list[str]:
        def work(unit: "Unit") -> list[str]:
            marks = ", ".join("?" for _ in ACTIVE_WORKER_STATES)
            rows = unit.conn.execute(
                "SELECT d.id FROM orch_dispatches d JOIN orch_workers w ON w.dispatch_id = d.id"
                f" WHERE d.creator_dispatch_id = ? AND w.state IN ({marks}) ORDER BY d.rowid",
                (dispatch_id, *ACTIVE_WORKER_STATES),
            ).fetchall()
            return [row["id"] for row in rows]

        return await self.service.read(work)

    async def _stop_helpers(
        self, caller: str | None, dispatch_id: str, *, person: bool, override_kept: bool = False,
        seen: set[str] | None = None,
    ) -> list[dict]:
        seen = seen if seen is not None else {dispatch_id}
        ids = [item for item in await self._helper_ids(dispatch_id) if item not in seen]
        seen.update(ids)
        gate = asyncio.Semaphore(HELPER_PARALLEL)

        async def one(helper_id: str) -> list[dict]:
            async with gate:
                try:
                    receipt = await self._stop_one(
                        caller, helper_id, person=True, override_kept=override_kept
                    )
                except OrchestrationError as error:
                    receipt = {"dispatchId": helper_id, "state": "stop_refused", "reason": error.message}
            nested = await self._stop_helpers(
                caller, helper_id, person=True, override_kept=override_kept, seen=seen
            )
            return [receipt, *nested]

        results = await asyncio.gather(*(one(helper) for helper in ids))
        return [item for group in results for item in group]

    async def _stop_one(
        self, caller: str | None, dispatch_id: str, *, person: bool, override_kept: bool = False
    ) -> dict:
        def begin(unit: "Unit") -> dict:
            sender = identify(unit.conn, caller)
            dispatch = require_dispatch(unit.conn, dispatch_id)
            self._authority(unit, sender, dispatch, person=person)
            worker = get_worker(unit.conn, dispatch_id)
            if worker is not None and worker["retained_reason"] == KEPT_BY_PERSON and not override_kept:
                raise OrchestrationError(
                    "terminal_kept_open", texts.STOP_KEPT_OPEN.format(dispatch_id=dispatch_id),
                    {"dispatch_id": dispatch_id},
                )
            return begin_stop(unit.conn, dispatch_id, clock=unit.clock) | {
                "session_id": dispatch["assignee_session_id"]
            }

        started = await self.service.run(begin)
        disposition = started["disposition"]
        task_id = started["dispatch"]["task_id"]
        if disposition == "already_settled":
            state = started["worker"]["state"]
            return {
                "dispatchId": dispatch_id, "state": state, "alreadySettled": True,
                "next": texts.NEXT_STOP_ALREADY.format(dispatch_id=dispatch_id, state=state),
            }
        if disposition == "context_only":
            return {
                "dispatchId": dispatch_id, "state": "stopped", "alreadySettled": False,
                "processAction": "none", "next": texts.NEXT_STOP_STOPPED.format(task_id=task_id),
            }
        session_id = started["session_id"]
        closed, error = True, None
        if session_id:
            try:
                await self.sessions.close_silently(session_id, interrupt=True)
            except Exception as exc:  # the process could not be proven gone
                logger.exception("Falha ao parar a sessão %s", session_id)
                closed, error = False, str(exc) or exc.__class__.__name__

        def outcome(unit: "Unit") -> dict:
            stopped = stop_outcome(
                unit.conn, dispatch_id, closed,
                reason=texts.STOP_CLOSE_UNPROVEN.format(error=error) if error else None,
                clock=unit.clock,
            )
            if closed:
                take_back_worker_mail(unit, dispatch_id)
            return stopped

        worker = await self.service.run(outcome)
        receipt: dict[str, Any] = {
            "dispatchId": dispatch_id, "state": worker["state"], "alreadySettled": False,
            "processAction": "closed" if closed else "unknown",
        }
        if closed:
            receipt["next"] = texts.NEXT_STOP_STOPPED.format(task_id=task_id)
        else:
            receipt["lastError"] = worker["last_error"]
            receipt["next"] = texts.NEXT_STOP_UNKNOWN.format(dispatch_id=dispatch_id)
        return receipt

    async def abandon(
        self, caller_session_id: str | None, params: dict[str, Any], *, person: bool = False
    ) -> dict:
        dispatch_id = arguments.required_text(params, "dispatch", "--dispatch")

        def work(unit: "Unit") -> dict:
            sender = identify(unit.conn, caller_session_id)
            dispatch = require_dispatch(unit.conn, dispatch_id)
            if sender.dispatch is not None and sender.dispatch["id"] == dispatch_id:
                raise OrchestrationError(
                    "invalid_argument", texts.ABANDON_SELF.format(dispatch_id=dispatch_id),
                    {"effects_applied": False, "dispatch_id": dispatch_id},
                )
            self._authority(unit, sender, dispatch, person=person)
            result = abandon(unit.conn, dispatch_id, caller_session_id, clock=unit.clock)
            take_back_worker_mail(unit, dispatch_id)
            return result

        result = await self.service.run(work)
        worker = result["worker"]
        return {
            "dispatchId": dispatch_id,
            "state": worker["state"] if worker else "abandoned",
            "disposition": result["disposition"], "superseded": result["superseded"] or None,
            "next": texts.NEXT_ABANDONED.format(dispatch_id=dispatch_id),
        }

    async def release(
        self, caller_session_id: str | None, params: dict[str, Any], *, person: bool = False,
        auto: bool = False,
    ) -> dict:
        """Close the conversation of a worker that is over, silently: no Entrega, no summary, no
        mail to anyone. The records, the history and the worktree stay.

        `auto` is the automatic closing (REF 7.6): it only closes a worker that is armed and due,
        and looks once more at the conversation right before closing it, since a turn that began
        meanwhile postpones it (`deferred`). Whatever else it finds is left as it is."""
        dispatch_id = arguments.required_text(params, "dispatch", "--dispatch")

        def begin(unit: "Unit") -> dict:
            sender = identify(unit.conn, caller_session_id)
            dispatch = require_dispatch(unit.conn, dispatch_id)
            self._authority(unit, sender, dispatch, person=person)
            worker = get_worker(unit.conn, dispatch_id)
            if worker is None:
                raise OrchestrationError(
                    "invalid_argument", texts.WORKER_NO_WORKER.format(dispatch_id=dispatch_id)
                )
            if worker["state"] not in SETTLED_WORKER_STATES:
                raise OrchestrationError(
                    "invalid_argument", texts.NEXT_RELEASE_NOT_SETTLED.format(dispatch_id=dispatch_id)
                )
            if auto:
                due = worker["release_state"] == "armed" and worker["auto_release_at"] is not None
                if due and not unit.settings.worker_auto_release:
                    # Turned off since it was armed: the count stops, and starts again if turned on.
                    unit.conn.execute(
                        "UPDATE orch_workers SET auto_release_at = NULL WHERE dispatch_id = ?",
                        (dispatch_id,),
                    )
                    due = False
                if not due or worker["auto_release_at"] > int(unit.clock()):
                    return {"result": "not_due"}
            if worker["release_state"] == "released":
                return {"result": "already_released"}
            session_id = dispatch["assignee_session_id"]
            busy = active_dispatch_for_session(unit.conn, session_id) if session_id else None
            kept_elsewhere = auto and session_id and unit.conn.execute(
                "SELECT 1 FROM orch_workers w JOIN orch_dispatches d ON d.id = w.dispatch_id"
                " WHERE d.assignee_session_id = ? AND w.dispatch_id <> ?"
                " AND w.release_state = 'retained' LIMIT 1", (session_id, dispatch_id),
            ).fetchone()
            if (
                worker["retained_reason"] == KEPT_BY_PERSON or kept_elsewhere
                or (busy and busy["id"] != dispatch_id)
            ):
                if auto:
                    # Another attempt works in the conversation: the next rest counts again.
                    unit.conn.execute(
                        "UPDATE orch_workers SET auto_release_at = NULL WHERE dispatch_id = ?",
                        (dispatch_id,),
                    )
                return {"result": "retained"}
            unit.conn.execute(
                "UPDATE orch_workers SET release_state = 'requested', auto_release_at = NULL,"
                " retained_reason = NULL WHERE dispatch_id = ?", (dispatch_id,),
            )
            return {"result": "released", "session_id": session_id}

        step = await self.service.run(begin)
        result = step["result"]
        if result == "released":
            session_id = step.get("session_id")
            if auto and self._turn_going(session_id):
                # The last look: a turn began since the deadline was read.
                await self.service.run(
                    lambda unit: unit.conn.execute(
                        "UPDATE orch_workers SET release_state = 'armed' WHERE dispatch_id = ?"
                        " AND release_state = 'requested'", (dispatch_id,),
                    )
                )
                # The turn may have started while the state was `requested`, and the observation then
                # dropped the conversation: watch it again, or no one hears the rest that restarts the count.
                self.service.turnstops.watch_for_release(session_id)
                return {"dispatchId": dispatch_id, "result": "deferred"}
            try:
                if session_id:
                    await self.sessions.close_silently(session_id)
            except SessionNotFoundError:
                pass  # the conversation is gone: nothing is left to close
            except Exception as exc:
                logger.exception("Falha ao fechar a sessão %s", session_id)
                await self.service.run(
                    lambda unit: unit.conn.execute(
                        "UPDATE orch_workers SET release_state = 'release_unknown' WHERE dispatch_id = ?",
                        (dispatch_id,),
                    )
                )
                return {
                    "dispatchId": dispatch_id, "result": "release_unknown",
                    "lastError": str(exc) or exc.__class__.__name__,
                    "next": texts.NEXT_STOP_UNKNOWN.format(dispatch_id=dispatch_id),
                }
            await self.service.run(
                lambda unit: unit.conn.execute(
                    "UPDATE orch_workers SET release_state = 'released' WHERE dispatch_id = ?",
                    (dispatch_id,),
                )
            )
        receipt: dict[str, Any] = {"dispatchId": dispatch_id, "result": result}
        if result == "released":
            receipt["next"] = texts.NEXT_RELEASED
        elif result == "retained":
            receipt["next"] = texts.NEXT_RELEASE_RETAINED.format(dispatch_id=dispatch_id)
        return receipt

    def _turn_going(self, session_id: str | None) -> bool:
        facts = self.sessions.worker_facts(session_id) if session_id else None
        return facts is not None and facts["state"] in ("connecting", "running", "awaiting_decision")

    async def keep_open(
        self, caller_session_id: str | None, params: dict[str, Any], *, person: bool = False
    ) -> dict:
        dispatch_id = arguments.required_text(params, "dispatch", "--dispatch")

        def work(unit: "Unit") -> dict:
            sender = identify(unit.conn, caller_session_id)
            dispatch = require_dispatch(unit.conn, dispatch_id)
            self._authority(unit, sender, dispatch, person=person)
            if get_worker(unit.conn, dispatch_id) is None:
                raise OrchestrationError(
                    "invalid_argument", texts.WORKER_NO_WORKER.format(dispatch_id=dispatch_id)
                )
            retain(unit.conn, dispatch_id, KEPT_BY_REQUEST)
            worker = get_worker(unit.conn, dispatch_id) or {}
            return {
                "dispatchId": dispatch_id, "retained": True, "reason": worker["retained_reason"],
                "next": texts.NEXT_KEPT_OPEN.format(dispatch_id=dispatch_id),
            }

        receipt = await self.service.run(work)
        await self.service.autorelease.changed()  # its count, if one was running, is cancelled
        return receipt


# --- Helpers ---------------------------------------------------------------------------------------------


def _operation(dispatch_id: str, step: str) -> str:
    return f"worker-{step}:{dispatch_id}"


def _provider_of(unit: "Unit", session_id: str | None) -> str:
    row = (
        unit.conn.execute("SELECT provider FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if session_id else None
    )
    return row["provider"] if row else "claude"


def _blank_request() -> StartRequest:
    return StartRequest(
        task_id=None, spec=None, task_title=None, display_name=None, deps=[], parent=None,
        run_id=None, agent=None, model=None, effort=None, worktree="current", name=None, repo=None,
        base_branch=None, keep_open=False, retry_of=None, timeout_ms=None, item=None,
    )


def _close_bot_work(unit: "Unit", dispatch_id: str) -> None:
    """The start failed: the work a bot's chat recorded for this Dispatch closes with it."""
    from claudio_maestro.bots import work

    work.start_failed(unit.conn, dispatch_id, int(unit.clock() * 1000))


def _earlier_origin(conn: "sqlite3.Connection", dispatch_id: str | None) -> str | None:
    """The origin an earlier attempt of the same worker kept (a retry or a follow-up goes on for the
    item the first start named): the first one found going back along the chain."""
    seen: list[str] = []
    while dispatch_id and dispatch_id not in seen and len(seen) < 100:
        seen.append(dispatch_id)
        row = conn.execute(
            "SELECT origin_ref, follow_up_of_dispatch_id AS follow, retry_of_dispatch_id AS retry"
            " FROM orch_dispatches WHERE id = ?",
            (dispatch_id,),
        ).fetchone()
        if row is None:
            return None
        if row["origin_ref"]:
            return row["origin_ref"]
        dispatch_id = row["follow"] or row["retry"]
    return None


def _last_error(worker: dict | None) -> str | None:
    if worker is None or not worker["last_error"]:
        return None
    if worker["stage"] in ("accepted", "worktree_create") and worker["state"] == "failed":
        return "never started: " + worker["last_error"]
    return worker["last_error"]


def _start_unobserved(dispatch_id: str) -> str:
    return texts.NEXT_START_UNOBSERVED.format(
        command=texts.WORKER_SHOW_COMMAND.format(dispatch_id=dispatch_id)
    )


def _show_next(view: dict[str, Any]) -> str | None:
    state = view["state"]
    dispatch_id = view["dispatchId"]
    if state == "starting":
        return texts.START_AGENT_STARTING
    if state == "start_unknown":
        return _start_unobserved(dispatch_id)
    if state == "ready":
        return texts.NEXT_AWAIT_WAKE
    if state in ("stopping", "stop_unknown"):
        return texts.NEXT_STOP_UNKNOWN.format(dispatch_id=dispatch_id)
    if state in ("failed", "stopped", "abandoned"):
        return texts.NEXT_START_FAILED.format(
            stage=view.get("stage") or "start", task_id=view["taskId"], dispatch_id=dispatch_id
        )
    return None


def _cursor(value: Any) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, bool):
        raise arguments.invalid(texts.READ_CURSOR_INVALID)
    if isinstance(value, int):
        if value < 0:
            raise arguments.invalid(texts.READ_CURSOR_INVALID)
        return value
    if isinstance(value, str) and 1 <= len(value) <= 2048:
        if value.isdigit():
            return int(value)
        raise arguments.invalid(texts.READ_CURSOR_INVALID)
    raise arguments.invalid(texts.READ_CURSOR_INVALID)


def _transcript(items: list[dict]) -> list[dict]:
    """The conversation as messages: what the person (or the coordinator) said, and what the agent
    answered, with its tool calls as short lines, at most `READ_BLOCKS` blocks of
    `READ_BLOCK_CHARS` characters per message."""
    messages: list[dict] = []
    for item in items:
        kind = item.get("type")
        if kind == "user":
            messages.append({"role": "user", "blocks": [_clip(item.get("text") or "")]})
            continue
        if kind == "text":
            block = _clip(item.get("text") or "")
        elif kind == "tool":
            block = _clip(f"[{item.get('name')}] {json.dumps(item.get('input'), ensure_ascii=False)}")
        else:
            continue
        if messages and messages[-1]["role"] == "assistant" and len(messages[-1]["blocks"]) < READ_BLOCKS:
            messages[-1]["blocks"].append(block)
        else:
            messages.append({"role": "assistant", "blocks": [block]})
    return messages


def _clip(text: str) -> str:
    return text if len(text) <= READ_BLOCK_CHARS else text[: READ_BLOCK_CHARS - 1] + "…"


def _fit_bytes(messages: list[dict]) -> list[dict]:
    """The newest messages that fit the answer (512 KiB of JSON)."""
    kept: list[dict] = []
    size = 0
    for message in reversed(messages):
        size += len(json.dumps(message, ensure_ascii=False).encode("utf-8"))
        if size > READ_MAX_BYTES:
            break
        kept.append(message)
    return list(reversed(kept))


__all__ = [
    "AGENTS",
    "FOLLOW_UP_TYPES",
    "PendingFollowUp",
    "SPEC_MAX_BYTES",
    "StartRequest",
    "WorkerService",
    "parse_start",
    "retain",
]

