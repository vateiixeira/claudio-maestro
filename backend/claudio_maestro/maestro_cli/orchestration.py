"""`maestro orchestration <command>`: one parser and one printer per command.

The flags, the exclusions and the usage messages follow Orca's `orca orchestration` (REF 2),
translated. Each command builds the parameters of one `orchestration.*` method of the runtime
socket, calls it, and prints the answer as short `name=value` text (the "agent view"), as one
JSON line (`--json`) or as long text (`--full`).
"""

import argparse
import json
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from claudio_maestro.bots import items_texts
from claudio_maestro.maestro_cli import client, output
from claudio_maestro.orchestration import formatting, texts
from claudio_maestro.orchestration.lifecycle import TASK_STATES
from claudio_maestro.orchestration.store.messages import MESSAGE_TYPES

# How often a long wait tells the caller it is still alive (JSON lines on stderr).
KEEPALIVE_SECONDS = 15.0
# The socket waits this much longer than the command, so the answer of the server arrives first.
WAIT_MARGIN_SECONDS = 5.0
CHECK_WAIT_DEFAULT_MS = 120_000
ASK_WAIT_DEFAULT_MS = 600_000
INBOX_PREVIEW_CHARS = 200


class UsageError(Exception):
    """The command line is wrong (exit 2)."""


@dataclass(frozen=True)
class Failure:
    """A result that is a failure: printed as the error line, exit 1."""

    code: str
    message: str


@dataclass(frozen=True)
class Spec:
    name: str
    method: str
    help: str
    flags: Callable[[argparse.ArgumentParser], None]
    build: Callable[[argparse.Namespace], dict[str, Any]]
    short: Callable[[dict[str, Any], argparse.Namespace], str]
    full: Callable[[dict[str, Any], argparse.Namespace], str] | None = None
    failure: Callable[[dict[str, Any]], Failure | None] | None = None
    # How long the socket may wait for the answer, from the parameters (None: the default).
    wait_ms: Callable[[dict[str, Any]], int | None] | None = None
    # A result that worked but deserves a line on stderr (exit 0).
    warning: Callable[[dict[str, Any]], Failure | None] | None = None
    # With `--full`, a result for which this is true prints but exits 1 (a worker not `ready`).
    full_exit_failure: Callable[[dict[str, Any]], bool] | None = None
    # Works, but is left out of the help (`approve`: only a person allows, by default).
    hidden: bool = False


# --- Reading flags ---------------------------------------------------------------------------------


def _int(value: str) -> int:
    try:
        return int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(texts.CLI_INTEGER_REQUIRED) from None


def _read_text(args: argparse.Namespace, name: str, *, required: bool = False) -> str | None:
    """`--<name>` or `--<name>-file` (`-` reads stdin); both is a usage error."""
    inline = getattr(args, name, None)
    path = getattr(args, f"{name}_file", None)
    flag = f"--{name.replace('_', '-')}"
    if inline is not None and path is not None:
        raise UsageError(texts.FLAGS_EXCLUSIVE.format(first=flag, second=f"{flag}-file"))
    if path is not None:
        try:
            return sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as error:
            raise UsageError(texts.CLI_FILE_UNREADABLE.format(path=path, error=error)) from error
    if inline is None and required:
        raise UsageError(texts.CLI_FLAG_OR_FILE_MISSING.format(flag=flag))
    return inline


def _compact(params: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in params.items() if value is not None and value is not False}


def _text_flag(parser: argparse.ArgumentParser, *names: str, **kwargs: Any) -> None:
    parser.add_argument(*(f"--{name}" for name in names), **kwargs)


# --- Printing helpers ------------------------------------------------------------------------------


def _view(result: dict[str, Any], fields: list[str], next_hint: str | None = None) -> str:
    return formatting.agent_view(result, fields=fields, next=next_hint if next_hint else result.get("next"))


def _indented_json(result: dict[str, Any], args: argparse.Namespace) -> str:
    return output.full_text(result)


def _with_preamble(text: str, result: dict[str, Any]) -> str:
    if not result.get("preamble"):
        return text
    return f"{text}\n{texts.CLI_PREAMBLE_DIVIDER}\n{result['preamble']}"


def _run_fields(run: dict | None) -> dict[str, Any]:
    return {"runId": run["id"] if run else None, "objective": run["objective"] if run else None}


# --- Runs ---------------------------------------------------------------------------------------


def _run_create_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "objective", required=True, help="o que este Run quer alcançar")


def _run_use_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "id", required=True, help="id do Run a coordenar")


def _run_list_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "limit", type=_int, help="quantos Runs listar (1 a 100; padrão 10, 100 com --full)")


def _run_show_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "id", help="id do Run (padrão: o Run atual)")


def _run_list_params(args: argparse.Namespace) -> dict[str, Any]:
    return _compact({"limit": args.limit or (100 if getattr(args, "full", False) else 10)})


def _run_list_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    rows = [
        {"id": run["id"], "objective": run["objective"], "coordinator": run["coordinator_session_id"]}
        for run in result["runs"]
    ]
    return _view({"runs": rows}, ["runs"])


def _run_list_full(result: dict[str, Any], args: argparse.Namespace) -> str:
    if not result["runs"]:
        return texts.CLI_RUN_NONE_FOUND
    return "\n".join(
        texts.CLI_RUN_LIST_LINE.format(run_id=run["id"], objective=run["objective"])
        for run in result["runs"]
    )


def _run_show_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    run = result["run"]
    counts = result.get("taskCounts") or {}
    shown = {
        **_run_fields(run),
        "coordinator": run["coordinator_session_id"],
        "tasks": ",".join(f"{status}:{count}" for status, count in counts.items()) or None,
    }
    return _view(shown, ["runId", "objective", "coordinator", "tasks"])


# --- Tasks ---------------------------------------------------------------------------------------


def _task_create_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "spec", help="o texto da tarefa")
    _text_flag(parser, "spec-file", help="arquivo com o texto da tarefa (`-` lê a entrada padrão)")
    _text_flag(parser, "task-title", help="título curto (padrão: a primeira linha do spec)")
    _text_flag(parser, "display-name", help="nome mostrado ao lado da Task")
    _text_flag(parser, "deps", help='ids das Tasks de que esta depende, num array JSON: ["task_a"]')
    _text_flag(parser, "parent", help="id da Task-mãe")
    _text_flag(parser, "run", help="id do Run (padrão: o seu Run atual)")


def _task_create_params(args: argparse.Namespace) -> dict[str, Any]:
    return _compact({
        "spec": _read_text(args, "spec", required=True),
        "task_title": args.task_title, "display_name": args.display_name,
        "deps": args.deps, "parent": args.parent, "run": args.run,
    })


def _task_list_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "status", help="só as Tasks neste estado")
    _text_flag(parser, "ready", action="store_true", help="só as Tasks prontas")
    _text_flag(parser, "brief", action="store_true", help="corta o spec em 160 caracteres")
    _text_flag(parser, "run", help="id do Run")


def _task_list_params(args: argparse.Namespace) -> dict[str, Any]:
    if args.status is not None and args.status not in TASK_STATES:
        raise UsageError(texts.INVALID_STATUS.format(value=args.status, allowed=", ".join(TASK_STATES)))
    return _compact({"status": args.status, "ready": args.ready, "brief": args.brief, "run": args.run})


def _task_list_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    rows = [
        {
            "id": task["id"], "status": task["status"], "title": task["task_title"],
            "deps": task["deps"], "parentId": task["parent_id"],
            "dispatchId": task["dispatch_id"], "assignee": task["assignee_session_id"],
        }
        for task in result["tasks"]
    ]
    return _view({"tasks": rows}, ["tasks"])


def _task_list_full(result: dict[str, Any], args: argparse.Namespace) -> str:
    if not result["tasks"]:
        return texts.CLI_TASK_NONE
    blocks = []
    for task in result["tasks"]:
        lines = [
            texts.CLI_TASK_HEAD.format(
                task_id=task["id"], status=task["status"], title=task["task_title"],
                assignee=task["assignee_session_id"] or "none", dispatch_id=task["dispatch_id"] or "none",
            ),
            texts.CLI_TASK_SPEC_LINE.format(spec=task["spec"]),
        ]
        if task["result"]:
            lines.append(texts.CLI_TASK_RESULT_LINE.format(result=task["result"]))
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def _task_update_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "id", help="id da Task")
    _text_flag(parser, "status", help="novo estado: " + ", ".join(TASK_STATES))
    _text_flag(parser, "result", help="resultado, junto com --status")
    _text_flag(parser, "note", help="nota de progresso passiva (só o worker dono do Dispatch)")
    _text_flag(parser, "note-file", help="arquivo com a nota (`-` lê a entrada padrão)")
    _text_flag(parser, "run", help="id do Run")


def _task_update_params(args: argparse.Namespace) -> dict[str, Any]:
    note = _read_text(args, "note")
    if args.status is not None and note is not None:
        raise UsageError(texts.NOTE_ONLY_STATUS_OR_NOTE)
    if args.result is not None and args.status is None:
        raise UsageError(texts.RESULT_NEEDS_STATUS)
    if args.status is None and note is None:
        raise UsageError(texts.MISSING_FLAG.format(flag=texts.FLAG_STATUS_OR_NOTE))
    if args.status is not None and args.status not in TASK_STATES:
        raise UsageError(
            texts.CLI_STATUS_INVALID.format(status=args.status, allowed=", ".join(TASK_STATES))
        )
    return _compact({"id": args.id, "status": args.status, "result": args.result, "note": note, "run": args.run})


def _task_update_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    task = result["task"]
    shown = {
        "taskId": task["id"], "status": task["status"], "dispatchId": result.get("dispatchId"),
        "note": result.get("note"), "updatedAt": result.get("updatedAt"),
        "result": task["result"] if getattr(args, "status", None) else None,
    }
    return " ".join(
        f"{key}={formatting.quote(value)}"
        for key, value in shown.items()
        if value is not None or key in ("taskId", "status")
    )


def _task_update_full(result: dict[str, Any], args: argparse.Namespace) -> str:
    if result.get("note") is not None:
        return texts.CLI_TASK_NOTE_RECORDED.format(task_id=result["task"]["id"], note=result["note"])
    return texts.CLI_TASK_UPDATED.format(task_id=result["task"]["id"], status=result["task"]["status"])


# --- Dispatch ------------------------------------------------------------------------------------------


def _dispatch_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "task", required=True, help="id da Task")
    _text_flag(parser, "to", help="a sessão que recebe: maestro_session_id:<id>")
    _text_flag(parser, "inject", action="store_true", help="digita a Task na conversa da sessão, como um cartão de correio")
    _text_flag(parser, "dry-run", action="store_true", help="só confere, sem entregar")
    _text_flag(parser, "return-preamble", action="store_true", help="imprime o preâmbulo do worker")
    _text_flag(parser, "run", help="id do Run")


def _dispatch_params(args: argparse.Namespace) -> dict[str, Any]:
    return _compact({
        "task": args.task, "to": args.to, "inject": args.inject, "dry_run": args.dry_run,
        "return_preamble": args.return_preamble, "run": args.run,
    })


def _dispatch_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    dispatch = result["dispatch"]
    shown = {
        "dispatchId": dispatch["id"], "taskId": dispatch["task_id"], "status": dispatch["status"],
        "injected": result.get("injected"),
    }
    text = _view(shown, ["dispatchId", "taskId", "status", "injected"])
    return _with_preamble(text, result)


def _dispatch_full(result: dict[str, Any], args: argparse.Namespace) -> str:
    dispatch = result["dispatch"]
    text = texts.CLI_DISPATCH_DELIVERED.format(
        task_id=dispatch["task_id"], dispatch_id=dispatch["id"], status=dispatch["status"]
    )
    return _with_preamble(text, result)


def _dispatch_show_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "task", required=True, help="id da Task")
    _text_flag(parser, "preamble", action="store_true", help="reconstrói o preâmbulo do worker")
    _text_flag(parser, "run", help="id do Run")


def _dispatch_show_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    dispatch = result["dispatch"]
    if dispatch is None:
        return texts.CLI_DISPATCH_NONE
    shown = {
        "dispatchId": dispatch["id"], "taskId": dispatch["task_id"], "status": dispatch["status"],
        "assignee": dispatch["assignee_session_id"],
    }
    text = _view(shown, ["dispatchId", "taskId", "status", "assignee"])
    return _with_preamble(text, result)


# --- Mail -----------------------------------------------------------------------------------------------


def _send_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "subject", required=True, help="assunto")
    _text_flag(
        parser, "to",
        help="destino: run:<id>, dispatch:<id>, maestro_session_id:<id>, bot:<nome> ou @grupo",
    )
    _text_flag(parser, "chat", help="com --to bot:<nome>: o chat do bot (chat:<id>) ou new para um chat novo")
    _text_flag(
        parser, "item",
        help="com --to bot:<nome>: o item do bot a que a mensagem se refere; com --to dispatch:<id> "
        "de um worker que terminou: o item para o qual o follow-up é iniciado",
    )
    _text_flag(parser, "interrupt", action="store_true", help="interrompe o turno do destino (próxima versão)")
    _text_flag(parser, "run", help="id do Run")
    _text_flag(parser, "body", help="texto da mensagem")
    _text_flag(parser, "body-file", help="arquivo com a mensagem (`-` lê a entrada padrão)")
    _text_flag(parser, "type", help="tipo: " + ", ".join(MESSAGE_TYPES) + " (padrão status)")
    _text_flag(parser, "priority", help="normal, high ou urgent")
    _text_flag(parser, "thread-id", help="responde a uma conversa já aberta")
    _text_flag(parser, "payload", help="JSON de apoio")
    _text_flag(parser, "task-id", help="id da Task (worker_done)")
    _text_flag(parser, "dispatch-id", help="id do Dispatch (worker_done, heartbeat)")
    _text_flag(parser, "outcome", help="succeeded ou failed (worker_done)")
    _text_flag(parser, "files-modified", help="arquivos mudados, separados por vírgula")
    _text_flag(parser, "report-path", help="caminho de um relatório")
    _text_flag(parser, "phase", help="fase do trabalho")


def _payload(args: argparse.Namespace) -> str | None:
    """`--payload`, or the structured flags as one JSON object (never both)."""
    structured = {
        "taskId": args.task_id, "dispatchId": args.dispatch_id, "outcome": args.outcome,
        "reportPath": args.report_path, "phase": args.phase,
    }
    files = args.files_modified
    if args.outcome is not None and args.outcome not in ("succeeded", "failed"):
        raise UsageError(texts.INVALID_OUTCOME)
    if not any(value is not None for value in structured.values()) and files is None:
        return args.payload
    if args.payload is not None:
        raise UsageError(texts.CLI_PAYLOAD_EXCLUSIVE)
    payload: dict[str, Any] = {key: value for key, value in structured.items() if value}
    if files:
        payload["filesModified"] = [part.strip() for part in files.split(",") if part.strip()]
    return json.dumps(payload, ensure_ascii=False)


def _send_params(args: argparse.Namespace) -> dict[str, Any]:
    if args.outcome is not None and (args.type or "status") != "worker_done":
        raise UsageError(texts.OUTCOME_ONLY_WORKER_DONE)
    return _compact({
        "to": args.to, "subject": args.subject, "body": _read_text(args, "body"), "type": args.type,
        "priority": args.priority, "thread_id": args.thread_id, "payload": _payload(args),
        "interrupt": args.interrupt, "run": args.run, "chat": args.chat, "item": args.item,
    })


def _send_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    if result.get("recorded") and "item" in result["recorded"]:
        # A status of a bot, written on one of its items (`bots/status_note.py`).
        return _view({"recordedOnItem": result["recorded"]["item"]}, ["recordedOnItem"], result.get("next"))
    if result.get("recorded"):
        recorded = result["recorded"]
        shown = {"recordedOnTask": recorded["taskId"], "dispatchId": recorded["dispatchId"]}
        return _view(shown, ["recordedOnTask", "dispatchId"], result.get("next"))
    if result.get("group"):
        return _view(
            {"messageIds": result["messageIds"], "recipients": result["recipients"]},
            ["messageIds", "recipients"], result.get("next"),
        )
    if result.get("delivery"):
        # A worker that had finished took the message as its next Task: no message was written.
        return _follow_up_short(result)
    shown = {"messageId": result["messageId"]}
    if result.get("lifecycle"):
        shown["lifecycle"] = result["lifecycle"]["action"]
    if result.get("chat"):
        shown["chat"] = result["chat"]  # the chat `--chat new` started
    return _view(shown, ["messageId", "lifecycle", "chat"], result.get("next"))


def _send_full(result: dict[str, Any], args: argparse.Namespace) -> str:
    if result.get("recorded") and "item" in result["recorded"]:
        return result["next"]
    if result.get("recorded"):
        recorded = result["recorded"]
        return texts.CLI_SEND_NOTE_RECORDED.format(
            task_id=recorded["taskId"], note=recorded["progressNote"]
        )
    if result.get("group"):
        return texts.CLI_SEND_GROUP.format(
            messages=len(result["messageIds"]), recipients=len(result["recipients"])
        )
    if result.get("delivery"):
        head = texts.CLI_SEND_FOLLOW_UP.format(
            follow_up_of=result["followUpOf"], delivery=result["delivery"]
        )
        return f"{head}: {_worker_start_full(result, args)}"
    sent = texts.CLI_SEND_ONE.format(message_id=result["messageId"])
    return f"{sent} (chat {result['chat']})" if result.get("chat") else sent


def _send_wait_ms(params: dict[str, Any]) -> int | None:
    # A worker that finished takes the message as a new Task, and the app waits for it as it waits
    # for a start: giving up first would report as failed a Task that exists.
    if (params.get("to") or "").startswith("dispatch:"):
        return _worker_start_wait_ms({})
    return None


def _send_failure(result: dict[str, Any]) -> Failure | None:
    return _worker_start_failure(result) if result.get("delivery") else None


def _send_warning(result: dict[str, Any]) -> Failure | None:
    return _worker_start_warning(result) if result.get("delivery") else None


def _send_not_ready(result: dict[str, Any]) -> bool:
    return bool(result.get("delivery")) and _worker_start_not_ready(result)


def _check_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "run", help="id do Run cuja caixa ler")
    _text_flag(parser, "unread", action="store_true", help="só as não lidas (o padrão, consome)")
    _text_flag(parser, "peek", action="store_true", help="olha sem consumir")
    _text_flag(parser, "all", action="store_true", help="todas, lidas ou não, sem consumir")
    _text_flag(parser, "types", help="tipos de mensagem, separados por vírgula")
    _text_flag(parser, "wait", action="store_true", help="espera chegar correio")
    _text_flag(parser, "timeout-ms", type=_int, help="quanto esperar com --wait (padrão 120000)")


def _check_params(args: argparse.Namespace) -> dict[str, Any]:
    if sum(bool(flag) for flag in (args.unread, args.peek, args.all)) > 1:
        raise UsageError(texts.READ_MODES)
    return _compact({
        "run": args.run, "unread": args.unread, "peek": args.peek, "all": args.all,
        "types": args.types, "wait": args.wait, "timeout_ms": args.timeout_ms,
    })


def _payload_pairs(payload: str | None) -> str | None:
    if not payload:
        return None
    try:
        data = json.loads(payload)
    except ValueError:
        return payload
    if not isinstance(data, dict):
        return payload
    return " ".join(
        f"{key}={formatting.quote(value)}" for key, value in data.items()
    )


def _message_text(message: dict[str, Any], *, flag_unread: bool) -> str:
    tags = {"urgent": texts.CLI_MAIL_TAG_URGENT, "high": texts.CLI_MAIL_TAG_HIGH}.get(
        message.get("priority") or "normal", ""
    )
    head = texts.CLI_MAIL_HEAD.format(
        message_id=message["id"], kind=message["type"], sender=message["from_handle"], tags=tags
    )
    if flag_unread and message.get("read") == 0:
        head += texts.CLI_MAIL_TAG_UNREAD
    # A subject with a line break is indented as the body is: no line of it looks like a head.
    lines = [head, *(f"  {line}" for line in (message["subject"].splitlines() or [""]))]
    if message.get("body"):
        lines.extend(f"  {line}" for line in message["body"].splitlines())
    pairs = _payload_pairs(message.get("payload"))
    if pairs:
        lines.append(texts.CLI_MAIL_PAYLOAD_LINE.format(pairs=pairs))
    if message["type"] == "question":
        lines.append(f"  {formatting.reply_line(message['id'])}")
    return "\n".join(lines)


def _check_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    unread_flag = bool(args.peek or args.all)
    if result["count"] == 0:
        text = texts.CLI_MAIL_NONE
        if result.get("timedOut"):
            text += "\n" + texts.CLI_CHECK_TIMED_OUT
    else:
        text = "\n\n".join(_message_text(item, flag_unread=unread_flag) for item in result["messages"])
    return f"{text}\nNext: {result['next']}" if result.get("next") else text


def _check_full(result: dict[str, Any], args: argparse.Namespace) -> str:
    if result["count"] == 0:
        return _check_short(result, args)
    text = result.get("formatted") or _check_short(result, args)
    return f"{text}\nNext: {result['next']}" if result.get("next") else text


def _check_failure(result: dict[str, Any]) -> Failure | None:
    if result.get("cancelled"):
        return Failure("check_cancelled", texts.CLI_CHECK_CANCELLED)
    return None


def _check_wait_ms(params: dict[str, Any]) -> int | None:
    return (params.get("timeout_ms") or CHECK_WAIT_DEFAULT_MS) if params.get("wait") else None


def _inbox_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "limit", type=_int, help="quantas mensagens (padrão 20, no máximo 100)")
    _text_flag(parser, "run", help="id do Run")


def _inbox_params(args: argparse.Namespace) -> dict[str, Any]:
    return _compact({"limit": args.limit, "run": args.run})


def _preview(body: str) -> str:
    characters = list(body)
    if len(characters) <= INBOX_PREVIEW_CHARS:
        return body
    return "".join(characters[:INBOX_PREVIEW_CHARS]) + texts.CLI_MAIL_CUT


def _inbox_text(result: dict[str, Any], *, full: bool) -> str:
    if not result["messages"]:
        return texts.CLI_MAIL_NONE
    blocks = []
    for message in result["messages"]:
        shown = dict(message)
        if not full and shown.get("body"):
            shown["body"] = _preview(shown["body"])
        head = _message_text(shown, flag_unread=False)
        blocks.append(head.replace(
            texts.CLI_MAIL_ROUTE.split(" -> ")[0].format(sender=message["from_handle"]),
            texts.CLI_MAIL_ROUTE.format(sender=message["from_handle"], to=message["to_handle"]),
            1,
        ))
    return "\n\n".join(blocks)


def _reply_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "id", required=True, help="id da mensagem a responder")
    _text_flag(parser, "body", help="texto da resposta")
    _text_flag(parser, "body-file", help="arquivo com a resposta (`-` lê a entrada padrão)")
    _text_flag(parser, "run", help="id do Run")


def _reply_params(args: argparse.Namespace) -> dict[str, Any]:
    return _compact({"id": args.id, "body": _read_text(args, "body", required=True), "run": args.run})


def _reply_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    return _view({"messageId": result["message"]["id"]}, ["messageId"], result.get("next"))


def _ask_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "question", help="a pergunta")
    _text_flag(parser, "resume", help="id de uma pergunta já feita, para voltar a esperar")
    _text_flag(parser, "options", help="opções de resposta, separadas por vírgula")
    _text_flag(parser, "to", help="run:<id> do destino (padrão: o seu coordenador)")
    _text_flag(parser, "run", help="id do Run")
    _text_flag(parser, "wait", action="store_true", help="bloqueia até a resposta")
    _text_flag(parser, "timeout-ms", type=_int, help="quanto esperar (padrão 600000, no máximo 1800000)")


def _ask_params(args: argparse.Namespace) -> dict[str, Any]:
    if (args.question is None) == (args.resume is None):
        raise UsageError(texts.ASK_ONE_OF)
    if args.resume is not None and args.options is not None:
        raise UsageError(texts.ASK_OPTIONS_NEW_ONLY)
    return _compact({
        "question": args.question, "resume": args.resume, "options": args.options, "to": args.to,
        "run": args.run, "wait": args.wait, "timeout_ms": args.timeout_ms,
    })


def _ask_wait_ms(params: dict[str, Any]) -> int | None:
    # Even without --wait the server may block: a question from a finished Dispatch waits
    # for its answer. The socket deadline always covers the longest wait.
    return params.get("timeout_ms") or ASK_WAIT_DEFAULT_MS


def _ask_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    if result.get("answer") is not None:
        return result["answer"]
    if result.get("notice"):
        return result["notice"]
    if result.get("pending"):
        status = texts.CLI_ASK_SENT.format(message_id=result["messageId"])
    elif result.get("timedOut"):
        status = texts.CLI_ASK_PENDING.format(
            message_id=result["messageId"], timeout_ms=result.get("timeoutMs")
        )
    else:
        status = texts.CLI_ASK_PLAIN.format(message_id=result["messageId"])
    return f"{status}\nNext: {result['next']}" if result.get("next") else status


def _ask_failure(result: dict[str, Any]) -> Failure | None:
    if result.get("timedOut"):
        return Failure(
            "ask_timeout",
            texts.CLI_ASK_TIMEOUT.format(
                message_id=result["messageId"], timeout_ms=result.get("timeoutMs"), next=result.get("next")
            ),
        )
    if result.get("cancelled"):
        return Failure("ask_cancelled", texts.CLI_ASK_CANCELLED.format(message_id=result["messageId"]))
    return None


# --- Gates ---------------------------------------------------------------------------------------------


def _gate_create_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "task", required=True, help="id da Task que fica bloqueada")
    _text_flag(parser, "question", required=True, help="a decisão que a pessoa precisa tomar")
    _text_flag(parser, "options", help='opções num array JSON: ["a","b"]')


def _gate_resolve_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "id", required=True, help="id do gate")
    _text_flag(parser, "resolution", required=True, help="a decisão")


def _gate_list_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "task", help="só os gates desta Task")
    _text_flag(parser, "status", help="pending, resolved ou timeout")
    _text_flag(parser, "run", help="id do Run")


def _gate_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    gate = result["gate"]
    shown = {"gateId": gate["id"], "taskId": gate["task_id"], "status": gate["status"]}
    if gate.get("resolution") is not None:
        shown["resolution"] = gate["resolution"]
    return _view(shown, list(shown))


def _gate_full(result: dict[str, Any], args: argparse.Namespace) -> str:
    gate = result["gate"]
    if gate["status"] == "resolved":
        return texts.CLI_GATE_RESOLVED.format(gate_id=gate["id"], resolution=gate["resolution"])
    return texts.CLI_GATE_CREATED.format(
        gate_id=gate["id"], task_id=gate["task_id"], status=gate["status"]
    )


def _gate_list_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    rows = [
        {"id": gate["id"], "taskId": gate["task_id"], "status": gate["status"], "question": gate["question"]}
        for gate in result["gates"]
    ]
    return _view({"gates": rows}, ["gates"])


def _gate_list_full(result: dict[str, Any], args: argparse.Namespace) -> str:
    if not result["gates"]:
        return texts.CLI_GATE_NONE
    return "\n".join(
        texts.CLI_GATE_LINE.format(
            gate_id=gate["id"], task_id=gate["task_id"], status=gate["status"], question=gate["question"]
        )
        for gate in result["gates"]
    )


# --- Workers -------------------------------------------------------------------------------------------


def _worker_start_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "task", help="id de uma Task que já existe")
    _text_flag(parser, "spec", help="o texto de uma Task nova")
    _text_flag(parser, "spec-file", help="arquivo com o texto da Task nova (`-` lê a entrada padrão)")
    _text_flag(parser, "worktree", help="current (padrão), new-child, new-top-level ou a pasta de uma worktree do projeto")
    _text_flag(parser, "agent", help="claude, codex ou kimi (obrigatório, salvo com --retry-of)")
    _text_flag(parser, "keep-open", action="store_true", help="mantém a conversa aberta depois que o worker terminar")
    _text_flag(parser, "task-title", help="título curto da Task nova")
    _text_flag(parser, "display-name", help="nome mostrado ao lado da Task nova")
    _text_flag(parser, "deps", help='ids das Tasks de que a nova depende, num array JSON: ["task_a"]')
    _text_flag(parser, "parent", help="id da Task-mãe da nova")
    _text_flag(parser, "model", help="modelo da conversa do worker")
    _text_flag(parser, "effort", help="nível de raciocínio (exige --model)")
    _text_flag(parser, "name", help="nome da worktree e da branch (só com new-child ou new-top-level)")
    _text_flag(parser, "repo", help="pasta do repositório dentro do projeto (para a worktree)")
    _text_flag(parser, "base-branch", help="branch de onde a worktree nasce")
    _text_flag(parser, "retry-of", help="id do Dispatch que falhou, para tentar a mesma Task de novo")
    _text_flag(
        parser, "item",
        help="o item do bot para o qual o worker é iniciado (só do chat de um bot): o worker fica ligado a ele "
        "e o relato dele cita o item",
    )
    _text_flag(parser, "timeout-ms", type=_int, help="quanto esperar o worker começar (padrão 60000)")
    _text_flag(parser, "run", help="id do Run")


def _worker_start_params(args: argparse.Namespace) -> dict[str, Any]:
    return _compact({
        "task": args.task, "spec": _read_text(args, "spec"), "worktree": args.worktree,
        "agent": args.agent, "keep_open": args.keep_open, "task_title": args.task_title,
        "display_name": args.display_name, "deps": args.deps, "parent": args.parent,
        "model": args.model, "effort": args.effort, "name": args.name, "repo": args.repo,
        "base_branch": args.base_branch, "retry_of": args.retry_of, "timeout_ms": args.timeout_ms,
        "run": args.run, "item": args.item,
    })


def _worker_start_wait_ms(params: dict[str, Any]) -> int | None:
    return (params.get("timeout_ms") or 60_000) + 50_000


def _worker_start_view(result: dict[str, Any]) -> dict[str, Any]:
    mode = result.get("mode") or {}
    warning = result.get("warning") or {}
    return {
        "dispatchId": result["dispatchId"], "taskId": result["taskId"], "runId": result.get("runId"),
        "runCreated": True if (result.get("run") or {}).get("created") else None,
        "state": result["state"], "agent": result.get("agent"), "model": result.get("model"),
        "effort": result.get("effort"), "mode": mode.get("mode"),
        "modeDetail": mode.get("detail") if mode.get("preferred") else None,
        "sessionId": result.get("sessionId"), "workspace": result.get("workspace"),
        "branch": result.get("branch"), "failedStage": result.get("failedStage"),
        "lastError": result.get("lastError"),
        "warning": warning.get("message") if not result.get("lastError") else None,
        "keptOpen": result.get("keptOpen"), "keepOpenByDefault": result.get("keepOpenByDefault"),
        "delivery": result.get("delivery"),
        "followUpOf": result.get("followUpOf"), "next": result.get("next"),
    }


_START_FIELDS = [
    "dispatchId", "taskId", "runId", "runCreated", "state", "agent", "model", "effort", "mode",
    "modeDetail", "sessionId", "workspace", "branch", "failedStage", "lastError", "warning",
    "keptOpen", "keepOpenByDefault",
]


def _linked_item_line(result: dict[str, Any]) -> str | None:
    """What the item the worker was started for reads like, so a wrong `--item` number is seen at once."""
    linked = result.get("linkedItem")
    if not linked:
        return None
    return items_texts.ITEM_LINKED.format(n=linked["number"], title=linked["title"], chat=linked["chat"])


def _follow_up_short(result: dict[str, Any]) -> str:
    """The receipt of a `send` a finished worker took as its next Task: the one of `worker-start`,
    after how it was delivered and the Dispatch it continues."""
    return _start_receipt(result, ["delivery", "followUpOf", *_START_FIELDS])


def _worker_start_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    return _start_receipt(result, _START_FIELDS)


def _start_receipt(result: dict[str, Any], names: list[str]) -> str:
    view = _worker_start_view(result)
    linked = _linked_item_line(result)
    if linked is None:
        return _view(view, names)
    text = formatting.agent_view(view, fields=names, next=None)
    return f"{text}\n{linked}" + (f"\nNext: {view['next']}" if view.get("next") else "")


def _worker_start_full(result: dict[str, Any], args: argparse.Namespace) -> str:
    lines = [texts.CLI_WORKER_STARTED.format(
        dispatch_id=result["dispatchId"], state=result["state"], task_id=result["taskId"]
    )]
    if linked := _linked_item_line(result):
        lines.append(linked)
    return "\n".join(lines) + (f"\nNext: {result['next']}" if result.get("next") else "")


def _worker_start_failure(result: dict[str, Any]) -> Failure | None:
    state = result.get("state")
    if state == "failed":
        return Failure(
            "start_failed", f"{result.get('failedStage') or 'start'}: {result.get('lastError') or state}"
        )
    return None


def _worker_start_not_ready(result: dict[str, Any]) -> bool:
    return result.get("state") != "ready"


def _worker_start_warning(result: dict[str, Any]) -> Failure | None:
    warning = result.get("warning")
    if warning:
        return Failure(warning["code"], warning["message"])
    return None


def _dispatch_flag(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "dispatch", required=True, help="id do Dispatch do worker")


def _dispatch_param(args: argparse.Namespace) -> dict[str, Any]:
    return {"dispatch": args.dispatch}


_SHOW_FIELDS = [
    "dispatchId", "taskId", "runId", "followUpOf", "state", "stage", "sessionId", "agent",
    "liveness", "activity", "lastActivity", "progress", "progressAge", "workspace",
    "waitingOnHuman", "lastError", "autoReleaseAt", "keptOpen", "keptOpenBy",
]


def _worker_show_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    return _view(result, _SHOW_FIELDS)


def _worker_read_flags(parser: argparse.ArgumentParser) -> None:
    _dispatch_flag(parser)
    _text_flag(parser, "source", help="auto, transcript ou terminal")
    _text_flag(parser, "cursor", help="quantas mensagens recentes pular (paginação)")
    _text_flag(parser, "limit", type=_int, help="quantas mensagens (padrão 40, no máximo 50)")


def _worker_read_params(args: argparse.Namespace) -> dict[str, Any]:
    return _compact({
        "dispatch": args.dispatch, "source": args.source, "cursor": args.cursor, "limit": args.limit,
    })


def _worker_read_text(result: dict[str, Any], args: argparse.Namespace) -> str:
    if not result["messages"]:
        return texts.CLI_WORKER_READ_NONE
    lines = []
    for message in result["messages"]:
        lines.append(f"[{message['role']}]")
        lines.extend(f"  {block}" for block in message["blocks"])
    if result.get("nextCursor") is not None:
        lines.append(texts.CLI_WORKER_READ_MORE.format(cursor=result["nextCursor"]))
    return "\n".join(lines)


def _worker_list_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "run", help="id do Run (padrão: o seu)")
    _text_flag(parser, "terminal-state", help="só os workers live ou closed")
    _text_flag(parser, "cursor", help="a partir de qual worker listar")
    _text_flag(parser, "limit", type=_int, help="quantos workers (1 a 100)")


def _worker_list_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    return _view(result, ["workers"], result.get("next"))


def _worker_list_full(result: dict[str, Any], args: argparse.Namespace) -> str:
    if not result["workers"]:
        return texts.CLI_WORKER_NONE
    return "\n".join(
        texts.CLI_WORKER_LINE.format(
            dispatch_id=worker["dispatchId"], task_id=worker["taskId"], state=worker["state"],
            title=worker.get("title") or "",
        )
        for worker in result["workers"]
    )


def _worker_stop_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    fields = ["dispatchId", "state", "alreadySettled", "processAction", "lastError", "helpers"]
    return _view(result, fields)


def _worker_stop_failure(result: dict[str, Any]) -> Failure | None:
    if result.get("state") in ("stop_unknown", "helper_stop_unknown"):
        return Failure(result["state"], result.get("next") or result["state"])
    return None


def _worker_release_failure(result: dict[str, Any]) -> Failure | None:
    if result.get("result") == "release_unknown":
        return Failure("release_unknown", result.get("lastError") or result["next"])
    return None


def _approval_flags(parser: argparse.ArgumentParser) -> None:
    _dispatch_flag(parser)
    _text_flag(parser, "prompt", required=True, help="id do pedido de permissão (approvalId)")
    _text_flag(parser, "reason", help="o motivo, dito ao worker (obrigatório)")


def _approval_params(decision: str) -> Callable[[argparse.Namespace], dict[str, Any]]:
    def build(args: argparse.Namespace) -> dict[str, Any]:
        return _compact({
            "dispatch": args.dispatch, "prompt": args.prompt, "decision": decision,
            "reason": args.reason,
        })

    return build


def _approval_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    verb = "allowed" if result["decision"] == "allow" else "denied"
    sent = result.get("reasonMessageId")
    reason = (
        texts.CLI_APPROVAL_REASON_SENT.format(message_id=sent) if sent
        else texts.CLI_APPROVAL_REASON_NOT_SENT
    )
    return f"approvalId={formatting.quote(result['approvalId'])} {verb}={formatting.quote(result['option'])} reason={reason}"


WORKER_SPECS: tuple[Spec, ...] = (
    Spec("worker-start", "orchestration.workerStart", "inicia um worker numa conversa nova",
         _worker_start_flags, _worker_start_params, _worker_start_short, _worker_start_full,
         _worker_start_failure, _worker_start_wait_ms, _worker_start_warning, _worker_start_not_ready),
    Spec("worker-show", "orchestration.workerShow", "mostra um worker", _dispatch_flag,
         _dispatch_param, _worker_show_short),
    Spec("worker-read", "orchestration.workerRead", "lê a conversa de um worker",
         _worker_read_flags, _worker_read_params, _worker_read_text, _worker_read_text),
    Spec("worker-list", "orchestration.workerList", "lista os workers", _worker_list_flags,
         lambda args: _compact({
             "run": args.run, "terminal_state": args.terminal_state, "cursor": args.cursor,
             "limit": args.limit,
         }), _worker_list_short, _worker_list_full),
    Spec("worker-stop", "orchestration.workerStop", "para um worker e fecha a conversa dele",
         _dispatch_flag, _dispatch_param, _worker_stop_short,
         lambda result, args: texts.CLI_WORKER_STOPPED.format(
             dispatch_id=result["dispatchId"], state=result["state"]),
         _worker_stop_failure),
    Spec("worker-abandon", "orchestration.workerAbandon",
         "deixa de acompanhar um worker, sem mexer na conversa", _dispatch_flag, _dispatch_param,
         lambda result, args: _view(result, ["dispatchId", "state", "disposition", "superseded"]),
         lambda result, args: texts.CLI_WORKER_ABANDONED.format(dispatch_id=result["dispatchId"])),
    Spec("worker-release", "orchestration.workerRelease",
         "fecha a conversa de um worker que terminou", _dispatch_flag, _dispatch_param,
         lambda result, args: _view(result, ["dispatchId", "result", "lastError"]),
         lambda result, args: texts.CLI_WORKER_RELEASED.format(
             dispatch_id=result["dispatchId"], result=result["result"]),
         _worker_release_failure),
    Spec("deny", "orchestration.approvalAnswer", "nega um pedido de permissão de um worker",
         _approval_flags, _approval_params("deny"), _approval_short),
    Spec("approve", "orchestration.approvalAnswer", "permite um pedido de permissão de um worker",
         _approval_flags, _approval_params("allow"), _approval_short, hidden=True),
    Spec("worker-keep-open", "orchestration.workerKeepOpen",
         "mantém a conversa do worker aberta depois que ele terminar", _dispatch_flag,
         _dispatch_param,
         lambda result, args: _view(result, ["dispatchId", "retained", "reason"]),
         lambda result, args: texts.CLI_WORKER_KEPT.format(dispatch_id=result["dispatchId"])),
)


# --- Reset ---------------------------------------------------------------------------------------------


def _reset_flags(parser: argparse.ArgumentParser) -> None:
    _text_flag(parser, "all", action="store_true", help="apaga toda a orquestração")
    _text_flag(parser, "tasks", action="store_true", help="apaga gates, Dispatches, workers e Tasks")
    _text_flag(parser, "messages", action="store_true", help="apaga mensagens e entregas")


def _reset_params(args: argparse.Namespace) -> dict[str, Any]:
    if sum(bool(flag) for flag in (args.all, args.tasks, args.messages)) != 1:
        raise UsageError(texts.RESET_ONE_SCOPE)
    return _compact({"all": args.all, "tasks": args.tasks, "messages": args.messages})


def _no_flags(parser: argparse.ArgumentParser) -> None:
    return None


def _empty(args: argparse.Namespace) -> dict[str, Any]:
    return {}


def _id_param(args: argparse.Namespace) -> dict[str, Any]:
    return _compact({"id": args.id})


def _run_create_short(result: dict[str, Any], args: argparse.Namespace) -> str:
    return _view(_run_fields(result["run"]), ["runId", "objective"])


SPECS: tuple[Spec, ...] = (
    Spec("run-create", "orchestration.runCreate", "cria um Run e liga esta sessão a ele",
         _run_create_flags, lambda args: {"objective": args.objective}, _run_create_short,
         lambda result, args: texts.CLI_RUN_CREATED.format(
             run_id=result["run"]["id"], objective=result["run"]["objective"])),
    Spec("run-use", "orchestration.runUse", "passa a coordenar só este Run",
         _run_use_flags, _id_param, _run_create_short,
         lambda result, args: texts.CLI_RUN_USING.format(
             run_id=result["run"]["id"], objective=result["run"]["objective"])),
    Spec("run-current", "orchestration.runCurrent", "mostra o Run ligado a esta sessão",
         _no_flags, _empty, lambda result, args: _view(_run_fields(result["run"]), ["runId", "objective"], result.get("next")),
         lambda result, args: (
             texts.CLI_RUN_LINE.format(run_id=result["run"]["id"], objective=result["run"]["objective"])
             if result["run"] else texts.CLI_RUN_NONE_BOUND
         )),
    Spec("run-list", "orchestration.runList", "lista os Runs", _run_list_flags, _run_list_params,
         _run_list_short, _run_list_full),
    Spec("run-show", "orchestration.runShow", "mostra um Run", _run_show_flags, lambda args: _compact({"id": args.id}),
         _run_show_short),
    Spec("task-create", "orchestration.taskCreate", "cria uma Task no Run", _task_create_flags,
         _task_create_params,
         lambda result, args: _view({"taskId": result["task"]["id"], "status": result["task"]["status"]}, ["taskId", "status"]),
         lambda result, args: texts.CLI_TASK_CREATED.format(
             task_id=result["task"]["id"], status=result["task"]["status"])),
    Spec("task-list", "orchestration.taskList", "lista as Tasks do Run", _task_list_flags,
         _task_list_params, _task_list_short, _task_list_full),
    Spec("task-update", "orchestration.taskUpdate", "muda o estado de uma Task ou grava uma nota de progresso",
         _task_update_flags, _task_update_params, _task_update_short, _task_update_full),
    Spec("dispatch", "orchestration.dispatch", "entrega uma Task a uma sessão que já existe",
         _dispatch_flags, _dispatch_params, _dispatch_short, _dispatch_full),
    Spec("dispatch-show", "orchestration.dispatchShow", "mostra o Dispatch de uma Task",
         _dispatch_show_flags,
         lambda args: _compact({"task": args.task, "preamble": args.preamble, "run": args.run}),
         _dispatch_show_short),
    Spec("send", "orchestration.send", "manda uma mensagem", _send_flags, _send_params, _send_short,
         _send_full, _send_failure, _send_wait_ms, _send_warning, _send_not_ready),
    Spec("check", "orchestration.check", "lê (e consome) o seu correio", _check_flags, _check_params,
         _check_short, _check_full, _check_failure, _check_wait_ms),
    Spec("inbox", "orchestration.inbox", "reve o correio já tratado, sem consumir", _inbox_flags,
         _inbox_params, lambda result, args: _inbox_text(result, full=False),
         lambda result, args: _inbox_text(result, full=True)),
    Spec("reply", "orchestration.reply", "responde a uma mensagem", _reply_flags, _reply_params,
         _reply_short, lambda result, args: texts.CLI_REPLY_DONE.format(
             message_id=result["message"]["reply_to"] or result["message"]["id"])),
    Spec("ask", "orchestration.ask", "pergunta ao coordenador e espera a resposta", _ask_flags,
         _ask_params, _ask_short, None, _ask_failure, _ask_wait_ms),
    Spec("gate-create", "orchestration.gateCreate", "abre um gate de decisão numa Task",
         _gate_create_flags,
         lambda args: _compact({"task": args.task, "question": args.question, "options": args.options}),
         _gate_short, _gate_full),
    Spec("gate-resolve", "orchestration.gateResolve", "responde a um gate", _gate_resolve_flags,
         lambda args: {"id": args.id, "resolution": args.resolution}, _gate_short, _gate_full),
    Spec("gate-list", "orchestration.gateList", "lista os gates do Run", _gate_list_flags,
         lambda args: _compact({"task": args.task, "status": args.status, "run": args.run}),
         _gate_list_short, _gate_list_full),
    Spec("reset", "orchestration.reset", "apaga dados da orquestração (não para processos)",
         _reset_flags, _reset_params, lambda result, args: result["next"]),
)
SPECS = SPECS + WORKER_SPECS
BY_NAME = {spec.name: spec for spec in SPECS}


def register(commands: Any, flags: argparse.ArgumentParser) -> None:
    """Add `orchestration <command>` to the parser of `maestro`."""
    group = commands.add_parser("orchestration", parents=[flags], help="orquestra agentes: Runs, Tasks e correio")
    sub = group.add_subparsers(dest="orchestration_command", required=True, metavar="comando")
    for spec in SPECS:
        # With no `help`, argparse leaves the command out of the list and still runs it.
        extra = {} if spec.hidden else {"help": spec.help}
        parser = sub.add_parser(spec.name, parents=[flags], **extra)
        spec.flags(parser)
        parser.set_defaults(command_spec=spec)


class _Keepalive:
    """While a command waits: one JSON line on stderr every `KEEPALIVE_SECONDS`."""

    def __init__(self, deadline_ms: int | None) -> None:
        self._deadline_ms = deadline_ms
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._beat, daemon=True)
        self._started = time.monotonic()

    def _beat(self) -> None:
        while not self._stop.wait(KEEPALIVE_SECONDS):
            elapsed = int((time.monotonic() - self._started) * 1000)
            line = {"_keepalive": True, "_heartbeat": True, "elapsedMs": elapsed, "deadlineMs": self._deadline_ms}
            print(json.dumps(line), file=sys.stderr, flush=True)

    def __enter__(self) -> "_Keepalive":
        if self._deadline_ms is not None:
            self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()


def run(args: argparse.Namespace, *, socket_path: Path, token: str | None) -> int:
    """Run the command the parser chose and print its answer; the exit code of the process."""
    spec: Spec = args.command_spec
    as_json = getattr(args, "json", False)
    full = getattr(args, "full", False)
    try:
        params = spec.build(args)
    except UsageError as error:
        print(texts.CLI_USAGE_ERROR.format(command=spec.name, error=error), file=sys.stderr)
        return output.EXIT_USAGE
    wait_ms = spec.wait_ms(params) if spec.wait_ms else None
    timeout = 30.0 if wait_ms is None else wait_ms / 1000 + WAIT_MARGIN_SECONDS
    try:
        with _Keepalive(wait_ms):
            envelope = client.call(spec.method, params, socket_path=socket_path, token=token, timeout=timeout)
    except client.RuntimeNotRunning as exc:
        failure = output.error_envelope("runtime_not_running", str(exc))
        return output.print_failure(str(exc), output.EXIT_NOT_RUNNING, as_json, failure)
    except client.RuntimeCallError as exc:
        failure = output.error_envelope(exc.code, str(exc))
        return output.print_failure(output.error_text(failure), output.EXIT_RUNTIME_ERROR, as_json, failure)
    if not envelope["ok"]:
        return output.print_failure(output.error_text(envelope), output.EXIT_RUNTIME_ERROR, as_json, envelope)
    result = envelope.get("result") or {}
    problem = spec.failure(result) if spec.failure else None
    if problem is not None:
        failed = {**envelope, "ok": False, "error": {"code": problem.code, "message": problem.message}}
        return output.print_failure(output.error_text(failed), output.EXIT_RUNTIME_ERROR, as_json, failed)
    notice = spec.warning(result) if spec.warning else None
    if notice is not None:
        print(texts.CLI_WORKER_WARNING.format(code=notice.code, message=notice.message), file=sys.stderr)
    if as_json and full:
        print(output.full_text(envelope))
    elif as_json:
        print(output.envelope_line(envelope))
    elif full:
        print((spec.full or _indented_json)(result, args))
    else:
        print(spec.short(result, args))
    if full and spec.full_exit_failure is not None and spec.full_exit_failure(result):
        return output.EXIT_RUNTIME_ERROR
    return output.EXIT_OK
