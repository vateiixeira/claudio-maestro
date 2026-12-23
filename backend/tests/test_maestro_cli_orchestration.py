"""`maestro orchestration ...` and `maestro skills get` against a real runtime socket."""

import asyncio
import io
import json
import shutil
import tempfile
from collections.abc import AsyncIterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from git_helpers import git, git_home, make_repo, set_identity  # noqa: F401
from test_sessions import make_project

from claudio_maestro import db
from claudio_maestro.agent.base import AgentError
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.maestro_cli import orchestration as cli_orchestration
from claudio_maestro.maestro_cli.__main__ import main
from claudio_maestro.orchestration import OrchestrationService, OrchestrationSettings
from claudio_maestro.orchestration.store.dispatches import create_dispatch
from claudio_maestro.runtime_rpc import ENV_RUNTIME_SOCKET, ENV_SESSION_TOKEN, identity
from claudio_maestro.runtime_rpc.server import RuntimeServer
from claudio_maestro.sessions import SessionManager

COORD = "11111111-1111-4111-8111-111111111111"
WORKER = "22222222-2222-4222-8222-222222222222"

pytestmark = pytest.mark.anyio


@pytest.fixture
def tmp_dir() -> Path:
    path = Path(tempfile.mkdtemp(dir="/tmp", prefix="mco"))
    yield path
    shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def db_path(tmp_dir: Path) -> Path:
    # The conversations are finished, so the delivery parks the mail: what these tests read with
    # `check` is not taken by a card first (a card that went in whole is the message read).
    path = tmp_dir / "maestro.db"
    db.init_db(path)
    make_project(path, tmp_dir / "app")
    with closing(db.connect(path)) as conn:
        for session_id in (COORD, WORKER):
            conn.execute(
                "INSERT INTO sessions (session_id, project_id, cwd, title, created_at,"
                " last_activity_at, finished) VALUES (?, 1, '/tmp', 'S', 0, 0, 1)",
                (session_id,),
            )
    return path


@pytest.fixture
async def server(tmp_dir: Path, db_path: Path, monkeypatch) -> AsyncIterator[RuntimeServer]:
    sessions = SessionManager(db_path, lambda event: None, agent_factory=FakeAgentFactory())
    service = OrchestrationService(db_path, sessions, OrchestrationSettings)
    state = SimpleNamespace(sessions=sessions, orchestration=service)
    srv = RuntimeServer(tmp_dir / "runtime.sock", db_path, state)
    assert await srv.start() is True
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(srv.socket_path))
    monkeypatch.delenv(ENV_SESSION_TOKEN, raising=False)
    yield srv
    await srv.stop()


async def cli(*argv: str) -> int:
    """The CLI blocks; the server shares this event loop, so it runs in a thread."""

    def call() -> int:
        try:
            return main(list(argv))
        except SystemExit as stop:  # argparse ends the process on a wrong command line
            return int(stop.code or 0)

    return await asyncio.to_thread(call)


def as_session(monkeypatch, db_path: Path, session_id: str) -> None:
    monkeypatch.setenv(ENV_SESSION_TOKEN, identity.issue_token(db_path, session_id))


def fields(line: str) -> dict[str, str]:
    """`name=value` pairs of one line of a short view."""
    return dict(part.split("=", 1) for part in line.split() if "=" in part)


async def start_run_and_worker(monkeypatch, db_path, capsys) -> tuple[str, str, str]:
    """A Run with one Task dispatched to WORKER. Returns (run_id, task_id, dispatch_id)."""
    as_session(monkeypatch, db_path, COORD)
    assert await cli("--json", "orchestration", "run-create", "--objective", "Ship it") == 0
    run_id = json.loads(capsys.readouterr().out)["result"]["run"]["id"]
    assert await cli("--json", "orchestration", "task-create", "--spec", "Work") == 0
    task_id = json.loads(capsys.readouterr().out)["result"]["task"]["id"]
    with closing(db.connect(db_path)) as conn, db.transaction(conn):
        dispatch = create_dispatch(
            conn, task_id, WORKER, creator_session_id=COORD, depth=1, status="dispatched"
        )
    return run_id, task_id, dispatch["id"]


async def test_cli_short_json_full_and_exit_codes(server, db_path, monkeypatch, capsys):
    as_session(monkeypatch, db_path, COORD)
    assert await cli("orchestration", "run-create", "--objective", "Ship it") == 0
    short = capsys.readouterr()
    assert short.err == ""
    values = fields(short.out.splitlines()[0])
    assert values["runId"].startswith("run_") and short.out.splitlines()[0].endswith('objective="Ship it"')

    assert await cli("--json", "orchestration", "run-current") == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is True and envelope["result"]["run"]["id"] == values["runId"]

    assert await cli("--full", "orchestration", "run-current") == 0
    assert capsys.readouterr().out.strip().startswith("Run ")

    assert await cli("orchestration", "task-create", "--spec", "Write the parser") == 0
    created = fields(capsys.readouterr().out.splitlines()[0])
    assert created["status"] == "ready"
    assert await cli("orchestration", "task-list") == 0
    row = capsys.readouterr().out.splitlines()[0]
    assert f"id={created['taskId']}" in row and "status=ready" in row and 'title="Write the parser"' in row
    assert await cli("--full", "orchestration", "task-list") == 0
    assert f"{created['taskId']} [ready] Write the parser" in capsys.readouterr().out

    assert await cli("orchestration", "gate-create", "--task", created["taskId"], "--question", "Which db?") == 0
    gate = fields(capsys.readouterr().out.splitlines()[0])
    assert gate["status"] == "pending" and gate["taskId"] == created["taskId"]


async def test_cli_worker_commands_send_check_ask(server, db_path, monkeypatch, capsys):
    run_id, task_id, dispatch_id = await start_run_and_worker(monkeypatch, db_path, capsys)
    as_session(monkeypatch, db_path, WORKER)
    assert await cli("orchestration", "send", "--type", "escalation", "--subject", "Blocked", "--body", "need input") == 0
    sent = capsys.readouterr().out.splitlines()[0]
    assert sent.startswith("messageId=msg_")
    assert await cli("orchestration", "ask", "--question", "Use sqlite?", "--options", "yes,no") == 0
    asked = capsys.readouterr().out.splitlines()
    assert asked[0].startswith("Pergunta msg_") and asked[0].endswith("enviada.")
    assert asked[1].startswith("Next: Encerre o turno")

    as_session(monkeypatch, db_path, COORD)
    assert await cli("orchestration", "check") == 0
    checked = capsys.readouterr().out
    assert f"escalation de dispatch:{dispatch_id}" in checked and "Blocked" in checked
    assert "need input" in checked and "Responder: maestro orchestration reply --id" in checked
    assert await cli("--json", "orchestration", "check") == 0
    assert json.loads(capsys.readouterr().out)["result"]["count"] == 0
    assert await cli("orchestration", "check") == 0
    assert capsys.readouterr().out.startswith("Nenhuma mensagem.")

    payload_args = ("--task-id", task_id, "--dispatch-id", dispatch_id, "--outcome", "succeeded")
    as_session(monkeypatch, db_path, WORKER)
    assert await cli(
        "orchestration", "send", "--type", "worker_done", "--subject", "Done", "--body", "ok",
        *payload_args, "--files-modified", "a.py, b.py",
    ) == 0
    assert "Next: Registrado. Encerre o seu turno." in capsys.readouterr().out
    with closing(db.connect(db_path)) as conn:
        payload = conn.execute("SELECT payload FROM orch_messages WHERE type = 'worker_done'").fetchone()[0]
    assert json.loads(payload)["filesModified"] == ["a.py", "b.py"]


async def test_cli_error_line_and_exit_1(server, db_path, monkeypatch, capsys):
    as_session(monkeypatch, db_path, COORD)
    assert await cli("orchestration", "run-create", "--objective", "x") == 0
    capsys.readouterr()
    assert await cli("orchestration", "task-update", "--id", "task_nope", "--status", "completed") == 1
    out = capsys.readouterr()
    assert out.out == "" and out.err.startswith("erro: task_not_found: ")
    assert await cli("--json", "orchestration", "task-update", "--id", "task_nope", "--status", "failed") == 1
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is False and envelope["error"]["code"] == "task_not_found"
    monkeypatch.delenv(ENV_SESSION_TOKEN)
    assert await cli("orchestration", "task-create", "--spec", "x") == 1
    assert capsys.readouterr().err.startswith("erro: run_required: ")


async def test_cli_not_running_exit_3(tmp_dir, monkeypatch, capsys):
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(tmp_dir / "none.sock"))
    assert await cli("orchestration", "run-list") == 3
    assert "O Maestro não está rodando" in capsys.readouterr().err
    assert await cli("skills", "get", "orchestration") == 0  # the guide needs no runtime


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (("orchestration", "run-create"), "falta --objective"),
        (("orchestration", "task-create"), "falta --spec ou --spec-file"),
        (("orchestration", "task-create", "--spec", "a", "--spec-file", "b"), "Use --spec ou --spec-file, não os dois."),
        (("orchestration", "task-update", "--id", "t", "--status", "done"), "status inválido 'done'"),
        (("orchestration", "task-update", "--id", "t", "--status", "failed", "--note", "n"), "Use --status ou --note, não os dois."),
        (("orchestration", "task-update", "--id", "t", "--result", "r"), "--result precisa de --status."),
        (("orchestration", "check", "--peek", "--all"), "Escolha no máximo um modo de leitura"),
        (("orchestration", "ask", "--question", "q", "--resume", "m"), "Escolha exatamente um entre --question e --resume."),
        (("orchestration", "send", "--subject", "s", "--outcome", "succeeded"), "--outcome só vale com --type worker_done."),
        (("orchestration", "send", "--subject", "s", "--payload", "{}", "--task-id", "t"), "Use --payload ou as flags estruturadas, não os dois."),
        (("orchestration", "reset"), "Escolha exatamente um escopo de reset"),
        (("orchestration", "nope"), "comando desconhecido: nope"),
        (("orchestration",), "falta o comando"),
        (("orchestration", "run-list", "--limit", "abc"), "precisa ser um número inteiro"),
    ],
)
async def test_cli_usage_errors_in_portuguese_exit_2(server, argv, message, capsys):
    assert await cli(*argv) == 2
    err = capsys.readouterr().err
    assert message in err and "erro:" in err


async def test_special_characters_round_trip(server, db_path, monkeypatch, capsys):
    run_id, task_id, dispatch_id = await start_run_and_worker(monkeypatch, db_path, capsys)
    tricky = 'diz "oi", a=b, c\nsegunda linha 😀'
    as_session(monkeypatch, db_path, COORD)
    assert await cli("--json", "orchestration", "task-create", "--spec", tricky) == 0
    created = json.loads(capsys.readouterr().out)["result"]["task"]
    assert created["spec"] == tricky
    assert await cli("orchestration", "task-list", "--brief") == 0
    listed = capsys.readouterr().out
    assert 'title="diz \\"oi\\", a=b, c"' in listed and "\n  " not in listed.strip()
    assert await cli("--json", "orchestration", "task-list") == 0
    spec = [t for t in json.loads(capsys.readouterr().out)["result"]["tasks"] if t["id"] == created["id"]][0]["spec"]
    assert spec == tricky

    as_session(monkeypatch, db_path, WORKER)
    assert await cli("--json", "orchestration", "task-update", "--note", tricky) == 0
    noted = json.loads(capsys.readouterr().out)["result"]
    assert noted["note"] == tricky
    assert await cli("orchestration", "task-update", "--note", tricky) == 0
    line = capsys.readouterr().out.splitlines()[0]
    assert 'note="diz \\"oi\\", a=b, c\\nsegunda linha 😀"' in line

    assert await cli("orchestration", "send", "--type", "escalation", "--subject", tricky, "--body", tricky) == 0
    capsys.readouterr()
    as_session(monkeypatch, db_path, COORD)
    assert await cli("--json", "orchestration", "check", "--peek") == 0
    message = json.loads(capsys.readouterr().out)["result"]["messages"][0]
    assert message["body"] == tricky and message["subject"] == tricky
    assert await cli("orchestration", "check", "--peek") == 0
    assert "segunda linha 😀" in capsys.readouterr().out

    assert await cli("orchestration", "gate-create", "--task", task_id, "--question", tricky) == 0
    gate_id = fields(capsys.readouterr().out.splitlines()[0])["gateId"]
    assert await cli("orchestration", "gate-resolve", "--id", gate_id, "--resolution", tricky) == 0
    resolved = capsys.readouterr().out.splitlines()[0]
    assert 'resolution="diz \\"oi\\", a=b, c\\nsegunda linha 😀"' in resolved


async def test_text_and_stdin_inputs(server, db_path, monkeypatch, capsys, tmp_path):
    as_session(monkeypatch, db_path, COORD)
    assert await cli("orchestration", "run-create", "--objective", "x") == 0
    capsys.readouterr()
    monkeypatch.setattr("sys.stdin", io.StringIO("spec from stdin\nsecond line"))
    assert await cli("--json", "orchestration", "task-create", "--spec-file", "-") == 0
    assert json.loads(capsys.readouterr().out)["result"]["task"]["spec"] == "spec from stdin\nsecond line"
    path = tmp_path / "spec.md"
    path.write_text("from a file")
    assert await cli("--json", "orchestration", "task-create", "--spec-file", str(path)) == 0
    assert json.loads(capsys.readouterr().out)["result"]["task"]["spec"] == "from a file"
    assert await cli("orchestration", "task-create", "--spec-file", str(tmp_path / "none")) == 2


async def test_wait_prints_keepalive_and_times_out(server, db_path, monkeypatch, capsys):
    monkeypatch.setattr(cli_orchestration, "KEEPALIVE_SECONDS", 0.1)
    as_session(monkeypatch, db_path, COORD)
    assert await cli("orchestration", "run-create", "--objective", "x") == 0
    capsys.readouterr()
    assert await cli("orchestration", "check", "--wait", "--timeout-ms", "450") == 0
    out = capsys.readouterr()
    assert out.out.startswith("Nenhuma mensagem.") and "Espera esgotada" in out.out
    beats = [json.loads(line) for line in out.err.splitlines() if line.startswith("{")]
    assert beats and beats[0]["_keepalive"] is True and beats[0]["_heartbeat"] is True
    assert beats[0]["deadlineMs"] == 450 and beats[0]["elapsedMs"] >= 100


async def test_ask_timeout_fails_with_the_resume_command(server, db_path, monkeypatch, capsys):
    run_id, task_id, dispatch_id = await start_run_and_worker(monkeypatch, db_path, capsys)
    as_session(monkeypatch, db_path, WORKER)
    assert await cli("orchestration", "ask", "--question", "q?", "--wait", "--timeout-ms", "150") == 1
    err = capsys.readouterr().err
    assert err.startswith("erro: ask_timeout: ") and "ask --resume msg_" in err


async def test_skills_get(server, capsys):
    assert await cli("skills", "get", "orchestration") == 0
    guide = capsys.readouterr().out
    assert "maestro orchestration" in guide
    assert await cli("skills", "get", "orchestration", "--full") == 0
    assert len(capsys.readouterr().out) > len(guide)
    assert await cli("skills", "get", "orchestration", "--reference", "coordinator-loop") == 0
    assert capsys.readouterr().out.strip()
    assert await cli("skills", "get", "nope") == 1
    assert capsys.readouterr().err.startswith("erro: skill_not_found: ")
    assert await cli("skills", "get", "orchestration", "--full", "--reference", "x") == 1
    assert capsys.readouterr().err.startswith("erro: invalid_argument: ")


async def test_refusals_keep_or_lose_their_code_on_the_socket(server, db_path, monkeypatch, capsys):
    from claudio_maestro.maestro_cli import client

    run_id, task_id, dispatch_id = await start_run_and_worker(monkeypatch, db_path, capsys)
    token = identity.issue_token(db_path, COORD)

    def call(method: str, params: dict) -> dict:
        return client.call(method, params, socket_path=server.socket_path, token=token)

    # `task_not_found` goes through by name; an unknown gate is a plain `runtime_error`.
    missing = await asyncio.to_thread(call, "orchestration.taskUpdate", {"id": "task_x", "status": "failed"})
    assert missing["error"]["code"] == "task_not_found"
    gate = await asyncio.to_thread(call, "orchestration.gateResolve", {"id": "gate_x", "resolution": "r"})
    assert gate["error"]["code"] == "runtime_error" and "Gate" in gate["error"]["message"]
    # A rejected report is `runtime_error` too, with the facts kept in `data`.
    payload = json.dumps({"taskId": task_id, "dispatchId": dispatch_id, "outcome": "succeeded"})
    rejected = await asyncio.to_thread(
        call, "orchestration.send",
        {"type": "worker_done", "subject": "s", "body": "b", "payload": payload},
    )
    assert rejected["error"]["code"] == "runtime_error"
    assert rejected["error"]["data"]["messageId"].startswith("msg_")
    unknown = await asyncio.to_thread(call, "orchestration.nope", {})
    assert unknown["error"]["code"] == "unknown_method"


async def test_cli_other_commands_print_their_views(server, db_path, monkeypatch, capsys):
    run_id, task_id, dispatch_id = await start_run_and_worker(monkeypatch, db_path, capsys)
    as_session(monkeypatch, db_path, WORKER)
    assert await cli("orchestration", "send", "--type", "question", "--subject", "Q", "--body", "Which?") == 0
    capsys.readouterr()
    as_session(monkeypatch, db_path, COORD)
    assert await cli("orchestration", "inbox") == 0
    inbox = capsys.readouterr().out
    assert f"de dispatch:{dispatch_id} -> run:{run_id}" in inbox and "Which?" in inbox
    assert await cli("--json", "orchestration", "check", "--peek", "--types", "question") == 0
    message_id = json.loads(capsys.readouterr().out)["result"]["messages"][0]["id"]
    assert await cli("orchestration", "reply", "--id", message_id, "--body", "the first") == 0
    assert capsys.readouterr().out.splitlines()[0].startswith("messageId=msg_")
    assert await cli("orchestration", "run-list") == 0
    assert f"id={run_id}" in capsys.readouterr().out
    assert await cli("--full", "orchestration", "run-list") == 0
    assert f"{run_id}: Ship it" in capsys.readouterr().out
    assert await cli("orchestration", "run-show") == 0
    assert capsys.readouterr().out.startswith(f"runId={run_id}")
    assert await cli("orchestration", "dispatch-show", "--task", task_id, "--preamble") == 0
    assert "--- Preâmbulo ---" in capsys.readouterr().out
    assert await cli("orchestration", "dispatch", "--task", task_id, "--dry-run") == 1
    assert capsys.readouterr().err.startswith("erro: task_not_startable: ")
    assert await cli("orchestration", "send", "--to", "@all", "--subject", "All", "--body", "hi") == 0
    assert "recipients=dispatch:" in capsys.readouterr().out
    assert await cli("orchestration", "worker-list") == 0
    assert capsys.readouterr().out.startswith("workers=")
    assert await cli("orchestration", "reset", "--messages") == 0
    out = capsys.readouterr().out
    assert "Reset: messages." in out and "não para processos" in out
    assert await cli("orchestration", "reset", "--all") == 0
    out = capsys.readouterr().out
    assert "Removidos 1 tasks" in out and "não para processos" in out


async def raw_call(server, method: str, params: dict, token: str) -> dict:
    reader, writer = await asyncio.open_unix_connection(str(server.socket_path))
    writer.write(json.dumps({"id": "1", "method": method, "params": params, "token": token}).encode() + b"\n")
    await writer.drain()
    answer = json.loads(await reader.readline())
    writer.close()
    return answer


async def abandon_call(server, method: str, params: dict, token: str) -> None:
    """Send a request, wait a little and close the connection without reading the answer."""
    reader, writer = await asyncio.open_unix_connection(str(server.socket_path))
    request = {"id": "w", "method": method, "params": params, "token": token}
    writer.write(json.dumps(request).encode() + b"\n")
    await writer.drain()
    await asyncio.sleep(0.3)
    writer.close()
    await asyncio.sleep(0.3)


async def test_a_waiting_check_whose_client_died_leaves_the_mail_unread(server, db_path):
    coord_token = identity.issue_token(db_path, COORD)
    worker_token = identity.issue_token(db_path, WORKER)
    await raw_call(server, "orchestration.runCreate", {"objective": "x"}, coord_token)
    task = (await raw_call(server, "orchestration.taskCreate", {"spec": "s"}, coord_token))["result"]["task"]
    with closing(db.connect(db_path)) as conn, db.transaction(conn):
        create_dispatch(conn, task["id"], WORKER, creator_session_id=COORD, depth=1, status="dispatched")

    await abandon_call(
        server, "orchestration.check", {"wait": True, "timeout_ms": 3000}, coord_token
    )
    sent = await raw_call(
        server, "orchestration.send",
        {"type": "escalation", "subject": "Blocked", "body": "help"}, worker_token,
    )
    assert sent["ok"] is True
    await asyncio.sleep(0.3)
    with closing(db.connect(db_path)) as conn:
        assert conn.execute("SELECT read FROM orch_messages").fetchone()["read"] == 0
    again = await raw_call(server, "orchestration.check", {}, coord_token)
    assert again["result"]["count"] == 1


async def test_a_waiting_ask_whose_client_died_leaves_the_answer_unread(server, db_path):
    coord_token = identity.issue_token(db_path, COORD)
    worker_token = identity.issue_token(db_path, WORKER)
    await raw_call(server, "orchestration.runCreate", {"objective": "x"}, coord_token)
    task = (await raw_call(server, "orchestration.taskCreate", {"spec": "s"}, coord_token))["result"]["task"]
    with closing(db.connect(db_path)) as conn, db.transaction(conn):
        create_dispatch(conn, task["id"], WORKER, creator_session_id=COORD, depth=1, status="dispatched")

    await abandon_call(
        server, "orchestration.ask", {"question": "Which?", "wait": True, "timeout_ms": 5000}, worker_token
    )
    with closing(db.connect(db_path)) as conn:
        question_id = conn.execute("SELECT message_id FROM orch_questions").fetchone()["message_id"]
    replied = await raw_call(
        server, "orchestration.reply", {"id": question_id, "body": "the first"}, coord_token
    )
    assert replied["ok"] is True
    await asyncio.sleep(0.3)
    with closing(db.connect(db_path)) as conn:
        assert conn.execute("SELECT read FROM orch_messages WHERE reply_to IS NOT NULL").fetchone()["read"] == 0
    resumed = await raw_call(
        server, "orchestration.ask", {"resume": question_id, "wait": True, "timeout_ms": 1000}, worker_token
    )
    assert resumed["result"]["answer"] == "the first"


async def test_ask_without_wait_still_gets_the_long_socket_deadline(server, db_path, monkeypatch, capsys):
    """A question from a finished Dispatch blocks on the server even without --wait, so the
    socket must not give up after 30 s."""
    assert cli_orchestration._ask_wait_ms({"question": "q?"}) == cli_orchestration.ASK_WAIT_DEFAULT_MS
    assert cli_orchestration._ask_wait_ms({"question": "q?", "timeout_ms": 5000}) == 5000
    run_id, task_id, dispatch_id = await start_run_and_worker(monkeypatch, db_path, capsys)
    as_session(monkeypatch, db_path, WORKER)
    seen: list[float] = []
    real_call = cli_orchestration.client.call

    def spy(*args, **kwargs):
        seen.append(kwargs["timeout"])
        return real_call(*args, **kwargs)

    monkeypatch.setattr(cli_orchestration.client, "call", spy)
    assert await cli("orchestration", "ask", "--question", "q?") == 0
    assert seen and seen[0] > 600


async def test_inbox_has_no_terminal_flag(server, db_path, monkeypatch, capsys):
    await start_run_and_worker(monkeypatch, db_path, capsys)
    assert await cli("orchestration", "inbox", "--terminal", "run:x") == 2
    assert "--terminal" in capsys.readouterr().err


async def test_full_json_prints_the_whole_record_indented(server, db_path, monkeypatch, capsys):
    as_session(monkeypatch, db_path, COORD)
    assert await cli("--json", "orchestration", "run-create", "--objective", "Ship it") == 0
    compact = capsys.readouterr().out
    assert len(compact.splitlines()) == 1
    assert await cli("--json", "--full", "orchestration", "run-current") == 0
    indented = capsys.readouterr().out
    assert len(indented.splitlines()) > 5 and indented.startswith("{\n  ")
    record = json.loads(indented)
    assert record["ok"] is True and record["result"]["run"]["objective"] == "Ship it"


# --- worker-start ---------------------------------------------------------------------------------


@pytest.fixture
async def worker_server(tmp_dir, db_path, monkeypatch, git_home):
    """A runtime over a project that is a real git repository, with conversations that can be made
    to fail connecting."""
    repo = tmp_dir / "app"
    make_repo(repo)
    set_identity(repo)
    with closing(db.connect(db_path)) as conn:
        conn.execute("UPDATE sessions SET cwd = ?", (str(repo),))
    factory = FakeAgentFactory()
    sessions = SessionManager(db_path, lambda event: None, agent_factory=factory)
    service = OrchestrationService(db_path, sessions, OrchestrationSettings)
    state = SimpleNamespace(sessions=sessions, orchestration=service)
    srv = RuntimeServer(tmp_dir / "runtime.sock", db_path, state)
    assert await srv.start() is True
    monkeypatch.setenv(ENV_RUNTIME_SOCKET, str(srv.socket_path))
    monkeypatch.delenv(ENV_SESSION_TOKEN, raising=False)
    yield SimpleNamespace(server=srv, factory=factory, service=service, sessions=sessions)
    await service.aclose()
    await srv.stop()
    await sessions.shutdown()


async def test_cli_worker_start_receipt_and_exit_codes(worker_server, db_path, monkeypatch, capsys):
    as_session(monkeypatch, db_path, COORD)
    # Ready: the receipt in short form, exit 0.
    assert await cli("orchestration", "worker-start", "--agent", "claude", "--spec", "Fix it") == 0
    out = capsys.readouterr()
    values = fields(out.out.splitlines()[0])
    assert values["state"] == "ready" and values["agent"] == "claude" and values["runCreated"] == "true"
    assert values["dispatchId"].startswith("ctx_") and "sessionId" in values and out.err == ""

    assert await cli("--json", "orchestration", "worker-start", "--agent", "claude", "--spec", "Two") == 0
    result = json.loads(capsys.readouterr().out)["result"]
    assert result["state"] == "ready" and result["next"]

    # Not ready in time: the receipt still prints and the exit code is 0, with the warning on stderr.
    worker_server.factory.connect_error = AgentError("sem conexão")
    code = await cli(
        "orchestration", "worker-start", "--agent", "claude", "--spec", "Slow", "--timeout-ms", "150"
    )
    out = capsys.readouterr()
    assert code == 0 and fields(out.out.splitlines()[0])["state"] == "starting"
    assert "agent_not_ready" in out.err
    worker_server.factory.connect_error = None

    # With --full, anything but `ready` prints the text and exits 1; `ready` still exits 0.
    assert await cli("--full", "orchestration", "worker-start", "--agent", "claude", "--spec", "Full") == 0
    assert "Next:" in capsys.readouterr().out
    worker_server.factory.connect_error = AgentError("sem conexão")
    code = await cli(
        "--full", "orchestration", "worker-start", "--agent", "claude", "--spec", "Slow full",
        "--timeout-ms", "150",
    )
    out = capsys.readouterr()
    assert code == 1 and "starting" in out.out and "agent_not_ready" in out.err
    worker_server.factory.connect_error = None

    # Failed: the worktree could not be made, so the exit code is 1 and the stage is named.
    code = await cli(
        "orchestration", "worker-start", "--agent", "claude", "--spec", "Branchy",
        "--worktree", "new-top-level", "--base-branch", "nao-existe",
    )
    out = capsys.readouterr()
    assert code == 1 and out.out == ""
    assert "start_failed" in out.err and "worktree_create" in out.err

    # A refusal is exit 1 as well, with the message of the app.
    assert await cli("orchestration", "worker-start", "--spec", "No agent") == 1
    assert "agent_unconfigured" in capsys.readouterr().err
    assert await cli("orchestration", "worker-start", "--agent", "claude") == 1
    assert "invalid_argument" in capsys.readouterr().err


async def report_done(server, db_path, receipt: dict) -> None:
    answer = await raw_call(
        server.server, "orchestration.send",
        {"type": "worker_done", "subject": "done", "body": "Fez, achou, falta nada.", "payload": json.dumps(
            {"taskId": receipt["taskId"], "dispatchId": receipt["dispatchId"], "outcome": "succeeded"}
        )},
        identity.issue_token(db_path, receipt["sessionId"]),
    )
    assert answer["ok"] is True


async def test_cli_send_to_a_finished_worker_prints_the_follow_up(worker_server, db_path, monkeypatch, capsys):
    """Such a send leaves no message: it is a new Task and Dispatch, and the receipt says so."""
    worker_server.factory.script = lambda content: text_turn("s", "ok")
    as_session(monkeypatch, db_path, COORD)
    assert await cli("--json", "orchestration", "worker-start", "--agent", "claude", "--spec", "Look") == 0
    first = json.loads(capsys.readouterr().out)["result"]
    send = ("orchestration", "send", "--to", f"dispatch:{first['dispatchId']}", "--subject", "Mais", "--body", "b")

    await report_done(worker_server, db_path, first)
    assert await cli(*send) == 0
    out = capsys.readouterr()
    values = fields(out.out.splitlines()[0])
    assert values["delivery"] == "follow_up" and values["followUpOf"] == first["dispatchId"]
    assert values["dispatchId"].startswith("ctx_") and values["dispatchId"] != first["dispatchId"]
    assert values["taskId"].startswith("task_") and values["state"] == "ready"
    assert out.out.splitlines()[1].startswith("Next: ") and out.err == ""

    second = {**first, "taskId": values["taskId"], "dispatchId": values["dispatchId"]}
    await report_done(worker_server, db_path, second)
    assert await cli("--json", *send) == 0
    third = json.loads(capsys.readouterr().out)["result"]
    assert third["delivery"] == "follow_up" and third["followUpOf"] == second["dispatchId"]

    await report_done(worker_server, db_path, third)
    assert await cli("--full", *send) == 0
    full = capsys.readouterr().out
    assert third["dispatchId"] in full.splitlines()[0] and "follow_up" in full.splitlines()[0]
    assert "Next: " in full


async def test_cli_send_to_a_dispatch_waits_as_long_as_the_follow_up_may(server, monkeypatch, capsys):
    """The worker may still be ending its turn, and the app waits up to a minute for it: a socket
    that gave up first would report as failed a Task that was created."""
    seen: list[float] = []

    def spy(*args, **kwargs):
        seen.append(kwargs["timeout"])
        return {"ok": True, "result": {"messageId": "msg_1", "messageIds": ["msg_1"], "recipients": []}}

    monkeypatch.setattr(cli_orchestration.client, "call", spy)
    assert await cli("orchestration", "send", "--to", "dispatch:ctx_x", "--subject", "s") == 0
    assert await cli("orchestration", "send", "--to", "run:run_x", "--subject", "s") == 0
    assert seen[0] > 60 and seen[1] == 30


def test_send_prints_the_linked_item_of_a_follow_up():
    from claudio_maestro.bots.items_texts import ITEM_LINKED

    receipt = {
        "dispatchId": "ctx_b", "taskId": "task_b", "runId": "run_a", "state": "ready",
        "agent": "claude", "delivery": "follow_up", "followUpOf": "ctx_a", "next": "espere.",
        "linkedItem": {"number": 5, "title": "Corrigir", "chat": "Home Chat"},
    }
    line = ITEM_LINKED.format(n=5, title="Corrigir", chat="Home Chat")
    for render in (cli_orchestration._send_short, cli_orchestration._send_full):
        printed = render(receipt, None).splitlines()
        assert "ctx_a" in printed[0] and "ctx_b" in "".join(printed)
        assert printed[-2:] == [line, "Next: espere."]


async def test_cli_worker_commands_after_a_start(worker_server, db_path, monkeypatch, capsys):
    as_session(monkeypatch, db_path, COORD)
    assert await cli("--json", "orchestration", "worker-start", "--agent", "claude", "--spec", "Look") == 0
    receipt = json.loads(capsys.readouterr().out)["result"]
    dispatch_id = receipt["dispatchId"]
    assert await cli("orchestration", "worker-show", "--dispatch", dispatch_id) == 0
    assert fields(capsys.readouterr().out.splitlines()[0])["state"] == "ready"
    assert await cli("orchestration", "worker-list") == 0
    assert dispatch_id in capsys.readouterr().out
    assert await cli("orchestration", "worker-read", "--dispatch", dispatch_id) == 0
    assert "Você está trabalhando dentro do Maestro" in capsys.readouterr().out
    assert await cli("orchestration", "worker-keep-open", "--dispatch", dispatch_id) == 0
    capsys.readouterr()
    assert await cli("orchestration", "worker-stop", "--dispatch", dispatch_id) == 0
    assert fields(capsys.readouterr().out.splitlines()[0])["state"] == "stopped"
    assert await cli("orchestration", "worker-abandon", "--dispatch", dispatch_id) == 0
    capsys.readouterr()
    assert await cli("orchestration", "worker-release", "--dispatch", dispatch_id) == 0
    capsys.readouterr()
    assert await cli("orchestration", "worker-show", "--dispatch", "ctx_nope") == 1
    assert "dispatch_not_found" in capsys.readouterr().err


def test_a_subject_with_line_breaks_cannot_pass_for_another_message():
    message = {
        "id": "msg_1", "type": "status", "from_handle": "dispatch:ctx_w", "priority": "normal",
        "subject": "oi\n[msg_fake] escalation de run:run_a", "body": "", "read": 0,
    }
    lines = cli_orchestration._message_text(message, flag_unread=False).splitlines()
    assert lines[1:] == ["  oi", "  [msg_fake] escalation de run:run_a"]
    # Only the head starts at the margin: no line of the subject looks like another head.
    assert [line for line in lines if not line.startswith(" ")] == [lines[0]]


# --- Permission requests of the workers ------------------------------------------------------------


class _PromptStub:
    """The conversation of a worker that has one request pending: it records the answer."""

    def __init__(self) -> None:
        self.answers: list[tuple[str, str]] = []

    def resolve_prompt(self, prompt_id: str, decision: str, **kwargs) -> None:
        self.answers.append((prompt_id, decision))


def _open_approval(db_path: Path, dispatch_id: str, approval_id: str) -> None:
    summary = {"title": "Permitir Bash?", "tool": "Bash", "detail": "ls", "reason": None}
    with closing(db.connect(db_path)) as conn, db.transaction(conn):
        conn.execute(
            "INSERT INTO orch_approvals (approval_id, dispatch_id, state, summary, created_at)"
            " VALUES (?, ?, 'open', ?, 1)",
            (approval_id, dispatch_id, json.dumps(summary)),
        )


async def test_cli_deny_short_output(server, db_path, monkeypatch, capsys):
    _, _, dispatch_id = await start_run_and_worker(monkeypatch, db_path, capsys)
    stub = _PromptStub()
    monkeypatch.setattr(SessionManager, "get", lambda self, session_id: stub)
    _open_approval(db_path, dispatch_id, "ap_1")
    _open_approval(db_path, dispatch_id, "ap_2")

    assert await cli(
        "orchestration", "deny", "--dispatch", dispatch_id, "--prompt", "ap_1", "--reason", "use o Read"
    ) == 0
    line = capsys.readouterr().out.strip()
    assert line.startswith("approvalId=ap_1 denied=deny reason=enviado ao worker na mensagem msg_")
    assert stub.answers == [("ap_1", "deny")]

    assert await cli("--json", "orchestration", "deny", "--dispatch", dispatch_id, "--prompt", "ap_1",
                     "--reason", "use o Read") == 0  # the same answer again, the same receipt
    receipt = json.loads(capsys.readouterr().out)["result"]
    assert receipt["decision"] == "deny" and receipt["reasonMessageId"] in line
    assert stub.answers == [("ap_1", "deny")]

    assert await cli("orchestration", "deny", "--dispatch", dispatch_id, "--prompt", "ap_2") == 1
    assert "invalid_argument" in capsys.readouterr().err
    assert await cli("orchestration", "deny", "--dispatch", dispatch_id, "--prompt", "ap_1", "--reason", "x") == 0
    capsys.readouterr()
    assert await cli("orchestration", "deny", "--dispatch", dispatch_id, "--prompt", "nope", "--reason", "x") == 1
    assert "approval_not_open" in capsys.readouterr().err
    assert await cli("orchestration", "deny", "--dispatch", dispatch_id) == 2  # --prompt is required


async def test_cli_approve_hidden_in_help(server, db_path, monkeypatch, capsys):
    _, _, dispatch_id = await start_run_and_worker(monkeypatch, db_path, capsys)

    assert await cli("orchestration", "--help") == 0
    help_text = capsys.readouterr().out
    assert "deny" in help_text and "approve" not in help_text

    # Hidden, but it exists; by default only a person may allow.
    _open_approval(db_path, dispatch_id, "ap_1")
    assert await cli(
        "orchestration", "approve", "--dispatch", dispatch_id, "--prompt", "ap_1", "--reason", "pode"
    ) == 1
    assert "approval_requires_person" in capsys.readouterr().err


# --- worker-start --item ----------------------------------------------------------------------------


async def test_cli_worker_start_item_reaches_the_app(worker_server, db_path, monkeypatch, capsys):
    from claudio_maestro.bots.items_texts import ITEM_ORIGIN_ONLY_BOT

    as_session(monkeypatch, db_path, COORD)
    # Only the chat of a bot starts a worker for an item: the refusal is the app's, with nothing made.
    code = await cli("orchestration", "worker-start", "--agent", "claude", "--spec", "Fix", "--item", "12")
    out = capsys.readouterr()
    assert code == 1 and out.out == ""
    assert "invalid_argument" in out.err and ITEM_ORIGIN_ONLY_BOT in out.err
    with closing(db.connect(db_path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM orch_dispatches").fetchone()[0] == 0
    # A message to a worker takes `--item` too: it gets as far as the Dispatch it names.
    code = await cli(
        "orchestration", "send", "--to", "dispatch:ctx_x", "--subject", "s", "--body", "b", "--item", "3"
    )
    assert code == 1 and "dispatch_not_found" in capsys.readouterr().err


def test_worker_start_prints_the_linked_item_before_next():
    from claudio_maestro.bots.items_texts import ITEM_LINKED

    receipt = {
        "dispatchId": "ctx_a", "taskId": "task_a", "runId": "run_a", "state": "ready",
        "agent": "claude", "next": "espere.",
        "linkedItem": {"number": 12, "title": "Corrigir o bug", "chat": "Home Chat"},
    }
    line = ITEM_LINKED.format(n=12, title="Corrigir o bug", chat="Home Chat")
    assert line == 'Ligado ao item 12 "Corrigir o bug" (do chat "Home Chat")'
    short = cli_orchestration._worker_start_short(receipt, None).splitlines()
    assert short[-2:] == [line, "Next: espere."]
    full = cli_orchestration._worker_start_full(receipt, None).splitlines()
    assert full[-2:] == [line, "Next: espere."]
    plain = {key: value for key, value in receipt.items() if key != "linkedItem"}
    assert line not in cli_orchestration._worker_start_short(plain, None)
    assert line not in cli_orchestration._worker_start_full(plain, None)
