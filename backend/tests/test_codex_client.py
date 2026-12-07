"""Codex app-server adapter against a local, scripted JSON-RPC process."""

import asyncio
import json
import os
import sys
from contextlib import closing
from pathlib import Path

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    PermissionResultDeny,
    ResultMessage,
    StreamEvent,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)
from test_sessions import Recorder, make_project, wait_until

from claudio_maestro import db, providers
from claudio_maestro.agent.agentd_client import AgentdClient
from claudio_maestro.agent.base import AgentError, AgentOptions, AttachInfo
from claudio_maestro.agent.codex_client import CodexAgentClient
from claudio_maestro.agent.codex_transport import (
    CodexTransport,
    codex_binary,
    list_codex_models,
)
from claudio_maestro.sessions import DEFAULT_TITLE, SessionManager
from claudio_maestro.termformat import ATTACH_HEADER, SNIPPET_TITLE

THREAD = "11111111-1111-4111-8111-111111111111"
FAKE_SERVER = r"""
import json
import os
import sys
import time
from pathlib import Path

thread = "11111111-1111-4111-8111-111111111111"
turn = "turn-1"
ready = False
running = False

def output(**message):
    print(json.dumps(message), flush=True)

def event(method, **params):
    output(method=method, params={"threadId": thread, "turnId": turn, **params})

def finish(status="completed"):
    global running
    running = False
    event("thread/tokenUsage/updated", tokenUsage={
        "last": {"totalTokens": 120, "inputTokens": 100, "cachedInputTokens": 50,
                 "outputTokens": 20, "reasoningOutputTokens": 5},
        "total": {"totalTokens": 349},
        "modelContextWindow": 1000,
    })
    event("turn/completed", turn={"id": turn, "items": [], "status": status})

for line in sys.stdin:
    msg = json.loads(line)
    method, params = msg.get("method"), msg.get("params", {})
    req_id = msg.get("id")
    if method == "initialize":
        assert params["capabilities"]["experimentalApi"]
        output(id=req_id, result={"userAgent": "Codex CLI test"})
        continue
    if method == "initialized":
        ready = True
        continue
    assert ready
    if req_id in ("tool-approval", "network-approval", "file-approval"):
        assert msg["result"] == {"decision": "decline"}
        if req_id == "tool-approval":
            event("item/completed", item={"id": "cmd", "type": "commandExecution",
                                        "command": "pwd", "status": "declined",
                                        "aggregatedOutput": "Bloqueado"})
            if os.environ.get("FAKE_CODEX_STREAM_REATTACH"):
                event("item/agentMessage/delta", itemId="stream", delta="reconectada")
                event("item/completed", item={"id": "stream", "type": "agentMessage",
                                             "text": "Resposta reconectada"})
        if req_id == "file-approval":
            event("item/completed", item={"id": "patch", "type": "fileChange", "status": "declined"})
        finish()
        continue
    if method == "config/read":
        output(id=req_id, result={"config": {"model": "cli-model",
                                            "model_reasoning_effort": "medium",
                                            "mcp_servers": {"custom": {"enabled": True}}}})
    elif method == "model/list":
        if not params.get("cursor"):
            output(id=req_id, result={"data": [
                {"id": "catalog-first", "model": "cli-model", "displayName": "CLI",
                 "isDefault": True, "defaultReasoningEffort": "medium",
                 "supportedReasoningEfforts": [{"reasoningEffort": "medium"}]},
                {"model": "invisible", "hidden": True},
            ], "nextCursor": "more"})
        else:
            assert params["cursor"] == "more"
            output(id=req_id, result={"data": [
                {"id": "catalog-second", "model": "chosen", "displayName": "Escolha",
                 "defaultReasoningEffort": "ultra",
                 "supportedReasoningEfforts": [{"reasoningEffort": "ultra"}]},
            ]})
    elif method == "thread/read":
        assert params["threadId"] == thread
        output(id=req_id, result={"thread": {"id": thread, "cwd": os.environ.get(
            "FAKE_CODEX_CWD", os.getcwd()), "historyMode": "paginated",
            "path": os.environ.get("FAKE_CODEX_ROLLOUT")}})
    elif method == "thread/start" and params.get("ephemeral"):
        thread = "temporary-title"
        # The title folder comes from $TMPDIR, a symlink on macOS (/var -> /private/var).
        assert os.path.realpath(params["cwd"]) == os.getcwd()
        assert params["modelProvider"] == "fake-provider"
        assert params["permissions"] == ":read-only"
        assert params["approvalPolicy"] == "never"
        assert params["environments"] == params["runtimeWorkspaceRoots"] == []
        assert params["config"]["mcp_servers"] == {"custom": {"enabled": False}}
        assert not params["config"]["features.shell_tool"]
        assert not params["config"]["features.hooks"]
        assert params["config"]["web_search"] == "disabled"
        sandbox = "workspaceWrite" if os.environ.get("FAKE_CODEX_UNSAFE_TITLE") else "readOnly"
        output(id=req_id, result={"thread": {"id": thread, "ephemeral": True},
                                 "modelProvider": "fake-provider",
                                 "sandbox": {"type": sandbox, "networkAccess": False}})
    elif method in ("thread/start", "thread/resume"):
        assert params["cwd"] == os.getcwd()
        if method == "thread/resume":
            assert params["threadId"] == thread and params["excludeTurns"]
        output(id=req_id, result={"thread": {"id": thread, "turns": []},
                                 "modelProvider": "fake-provider",
                                 "model": params.get("model", "cli-model"),
                                 "reasoningEffort": params.get("config", {}).get("model_reasoning_effort", "medium")})
    elif method == "thread/turns/list":
        assert params["threadId"] == thread
        assert params["sortDirection"] == "asc" and params["itemsView"] == "full"
        page = [{"id": "turn-last", "items": [
            {"id": "agent-last", "type": "agentMessage", "text": "Outra resposta"},
        ]}] if params.get("cursor") else [{"id": "turn-past", "items": [
            {"id": "user-past", "clientId": "in-app-id", "type": "userMessage",
             "content": [{"type": "text", "text": "Pergunta histórica"}]},
            {"id": "agent-past", "type": "agentMessage", "text": "Resposta histórica"},
        ]}]
        if os.environ.get("FAKE_CODEX_IMAGES") and params.get("cursor"):
            page[0]["items"] += [{"id": "user-img", "type": "userMessage", "content": [
                {"type": "image", "url": "data:image/png;base64,AA=="},
                {"type": "image", "url": "https://example.com/private-session-image"},
                {"type": "localImage", "path": "/private/secret-image.png"},
            ]}]
        if os.environ.get("FAKE_CODEX_SLOW_REPLAY"):
            time.sleep(0.15)
        output(id=req_id, result={"data": page, "nextCursor": None if params.get("cursor") else "next"})
    elif method == "turn/start":
        assert not running
        assert params["threadId"] == thread
        turn = "turn-" + str(req_id)
        running = True
        event("turn/started", turn={"id": turn, "items": [], "status": "inProgress"})
        output(id=req_id, result={"turn": {"id": turn, "items": [], "status": "inProgress"}})
        prompt = params["input"][0].get("text", "")
        if thread == "temporary-title":
            assert params["outputSchema"]["required"] == ["title"]
            assert "Precisamos consertar o login" in prompt
            assert params["permissions"] == ":read-only"
            gate = Path(os.environ["FAKE_CODEX_TITLE_GATE"])
            marker = gate.with_suffix(".pid")
            marker.write_text(str(os.getpid()))
            marker.replace(gate.with_suffix(".started"))
            while not gate.exists():
                time.sleep(0.005)
            if os.environ.get("FAKE_CODEX_FAIL_TITLE"):
                finish("failed")
                continue
            event("item/completed", item={"id": "title", "type": "agentMessage",
                                          "text": json.dumps({"title": "Corrigir o login"})})
            finish()
            continue
        if prompt == "Esperar":
            continue
        if prompt == "Sair":
            sys.exit(1)
        assert not prompt.startswith("/plan ")
        if prompt == "Planeje":
            assert params["collaborationMode"]["mode"] == "plan"
            assert params["sandboxPolicy"]["type"] == "readOnly"
        if prompt == "Plano":
            assert params["collaborationMode"]["mode"] == "plan"
            assert params["sandboxPolicy"]["type"] == "readOnly"
            assert params["collaborationMode"]["settings"]["model"] == "chosen"
            assert params["collaborationMode"]["settings"]["reasoning_effort"] == "ultra"
            assert params["input"][1]["url"] == "data:image/png;base64,AA=="
        if prompt == "Padrão":
            assert params["collaborationMode"]["mode"] == "default"
            assert params["model"] == "cli-model" and params["effort"] == "medium"
            assert params["sandboxPolicy"]["type"] == "workspaceWrite"
            assert params["approvalPolicy"] == "never"
        if prompt == "Modelo com esforço padrão":
            assert params["model"] == "chosen" and params["effort"] == "ultra"
        if prompt == "Esforço padrão do CLI":
            assert params["model"] == "cli-model" and params["effort"] == "medium"
        if prompt == "Rede":
            output(id="network-approval", method="item/commandExecution/requestApproval",
                   params={"threadId": thread, "turnId": turn, "itemId": "cmd",
                           "networkApprovalContext": {"host": "example.com:443", "protocol": "https"},
                           "cwd": os.getcwd()})
            continue
        if prompt == "Ferramenta":
            if os.environ.get("FAKE_CODEX_STREAM_REATTACH"):
                event("item/agentMessage/delta", itemId="stream", delta="Resposta ")
            event("item/started", item={"id": "cmd", "type": "commandExecution",
                                       "command": "pwd", "status": "inProgress"})
            output(id="tool-approval", method="item/commandExecution/requestApproval",
                   params={"threadId": thread, "turnId": turn, "itemId": "cmd",
                           "command": "pwd", "cwd": os.getcwd()})
            continue
        if prompt == "Arquivo":
            event("item/started", item={"id": "patch", "type": "fileChange", "status": "inProgress",
                  "changes": [{"path": "app.py", "kind": {"type": "add"}, "diff": "x = 1"}]})
            output(id="file-approval", method="item/fileChange/requestApproval",
                   params={"threadId": thread, "turnId": turn, "itemId": "patch"})
            continue
        event("item/reasoning/summaryTextDelta", itemId="reason", summaryIndex=0, delta="Pens")
        event("item/reasoning/summaryTextDelta", itemId="reason", summaryIndex=0, delta="ando")
        event("item/completed", item={"id": "reason", "type": "reasoning",
                                     "summary": ["Pensando"]})
        answer_id = f"{turn}-agent"
        event("item/agentMessage/delta", itemId=answer_id, delta="Res")
        event("item/agentMessage/delta", itemId=answer_id, delta="posta")
        event("item/completed", item={"id": answer_id, "type": "agentMessage", "text": "Resposta"})
        finish()
    elif method == "skills/list":
        assert params["cwds"] == [os.getcwd()]
        output(id=req_id, result={"data": [{"skills": [
            {"name": "testar", "enabled": True}, {"name": "oculta", "enabled": False}
        ]}]})
    elif method == "mcpServerStatus/list":
        assert params["threadId"] == thread
        output(id=req_id, result={"data": [{"name": "arquivos", "runtimeStatus": "connected",
                                            "httpUrl": "oculta"}]})
    elif method == "thread/backgroundTerminals/list":
        assert params["threadId"] == thread
        output(id=req_id, result={"data": [{"osPid": 4321, "command": "oculta"}]})
    elif method == "thread/settings/update":
        assert params["threadId"] == thread and params["sandboxPolicy"]["type"] == "readOnly"
        output(id=req_id, result={})
        settings_updated = True
    elif method == "review/start":
        assert settings_updated and params["target"] == {"type": "uncommittedChanges"}
        turn = "review"
        output(id=req_id, result={"turn": {"id": turn, "status": "inProgress"}})
        event("turn/started", turn={"id": turn})
        event("item/completed", item={"id": "r", "type": "exitedReviewMode", "review": "Revisado"})
        finish()
    elif method == "thread/goal/set":
        assert settings_updated and params["origin"] == "user" and params["threadId"] == thread
        goal = {"objective": params.get("objective", "Testar login"), "status": params["status"]}
        output(id=req_id, result={"goal": goal})
        if goal["status"] == "active":
            turn = "goal-" + str(req_id)
            event("turn/started", turn={"id": turn, "status": "inProgress"})
            finish()
    elif method == "thread/goal/get":
        output(id=req_id, result={"goal": goal})
    elif method == "thread/goal/clear":
        assert params == {"threadId": thread, "origin": "user"}
        goal = None
        output(id=req_id, result={"cleared": True})
    elif method == "thread/compact/start":
        assert set(params) == {"threadId"} and params["threadId"] == thread
        turn = "compact-" + str(req_id)
        event("turn/started", turn={"id": turn, "items": [], "status": "inProgress"})
        output(id=req_id, result={})
        event("item/completed", item={"type": "contextCompaction", "id": "compaction"})
        finish()
    elif method == "secret/error":
        output(id=req_id, error={"code": -32603, "message": "internal api-key=credential-123"})
    elif method == "turn/interrupt":
        assert params["threadId"] == thread and params["turnId"] == turn
        finish("interrupted")
        output(id=req_id, result={})
    else:
        output(id=req_id, error={"code": -32601, "message": "Method not found"})
"""


@pytest.fixture
def command(tmp_path: Path) -> list[str]:
    path = tmp_path / "fake_codex.py"
    path.write_text(FAKE_SERVER)
    return [sys.executable, str(path)]


async def deny(*_args):
    return PermissionResultDeny(message="Bloqueado")


def create_client(tmp_path, command, *, can_use_tool=deny, resume=False, **options):
    return CodexAgentClient(
        AgentOptions(
            cwd=tmp_path,
            session_id="maestro-session",
            resume=resume,
            provider="codex",
            provider_session_id=THREAD if resume else None,
            can_use_tool=can_use_tool,
            **options,
        ),
        command=command,
    )


async def completed_turn(messages):
    received = []
    async with asyncio.timeout(4):
        async for message in messages:
            received.append(message)
            if isinstance(message, ResultMessage):
                return received
    pytest.fail("Resposta sem evento de fim do turno")


@pytest.mark.anyio
@pytest.mark.parametrize("finished_offline", [False, True])
async def test_agentd_reattaches_to_codex_and_restores_turn(tmp_path, command, finished_offline):
    first_daemon = AgentdClient(tmp_path / "maestro")
    second_daemon = AgentdClient(tmp_path / "maestro", spawn_allowed=False)
    requested = asyncio.Event()

    async def wait_for_user(*args):
        requested.set()
        await asyncio.Future()

    old = create_client(
        tmp_path, command, agentd=first_daemon, can_use_tool=wait_for_user,
        env={"FAKE_CODEX_STREAM_REATTACH": "1"},
    )
    attached = None
    approvals = []

    async def reject(name, *_args):
        approvals.append(name)
        return PermissionResultDeny(message="Bloqueado")

    try:
        await old.connect()
        await old.send("Ferramenta")
        await asyncio.wait_for(requested.wait(), 4)
        (before,) = await first_daemon.list()
        assert await old.detach()
        await first_daemon.aclose()

        await second_daemon.ensure_running(start=False)
        (child,) = await second_daemon.list()
        if finished_offline:
            await second_daemon.write(
                child.id, json.dumps({"id": "tool-approval", "result": {"decision": "decline"}}) + "\n",
            )
            async with asyncio.timeout(4):
                while child.turn_status != "completed":
                    await asyncio.sleep(0.01)
                    (child,) = await second_daemon.list()
        assert child.pid == before.pid
        assert child.turn_pos is not None
        attached = create_client(
            tmp_path, command, resume=True, can_use_tool=reject, agentd=second_daemon,
            attach=AttachInfo(
                child.id, child.turn_pos, None, turn_open=True,
                turn_id=child.turn_id, turn_status=child.turn_status,
            ),
        )
        await attached.connect()
        messages = await completed_turn(attached.messages())
        assert not messages[-1].is_error
        resumed_replies = [
            block.text for message in messages if isinstance(message, AssistantMessage)
            for block in message.content if isinstance(block, TextBlock)
            and block.text.startswith("Resposta reconectada")
        ]
        assert resumed_replies == ["Resposta reconectada"]
        assert approvals == ([] if finished_offline else ["Bash"])
        assert (await second_daemon.list())[0].pid == before.pid
        await attached.send("Continua")
        assert not (await completed_turn(attached.messages()))[-1].is_error
    finally:
        await old.close()
        if attached is not None:
            await attached.close()
        if second_daemon.connected:
            await second_daemon.shutdown_server()
        elif first_daemon.connected:
            await first_daemon.shutdown_server()
        await second_daemon.aclose()
        await first_daemon.aclose()


@pytest.mark.anyio
async def test_manager_restarts_during_codex_file_approval_and_slow_history(tmp_path, command, monkeypatch):
    data = tmp_path / "data"
    db_path = data / "maestro.db"
    db.init_db(db_path)
    project = make_project(db_path, tmp_path / "project")
    monkeypatch.setattr(providers, "codex_enabled", lambda _prefs: True)
    monkeypatch.setattr(providers, "codex_available", lambda: True)
    monkeypatch.setenv("FAKE_CODEX_SLOW_REPLAY", "1")
    monkeypatch.setattr("claudio_maestro.sessions.REATTACH_TOTAL_TIMEOUT", 0.05)
    daemons = [AgentdClient(data), AgentdClient(data, spawn_allowed=False)]
    managers = [
        SessionManager(
            db_path, Recorder(), agentd=daemon,
            agent_factory=lambda opts: CodexAgentClient(opts, command=command),
        )
        for daemon in daemons
    ]

    async def wait_for(predicate):
        async with asyncio.timeout(4):
            while not predicate():
                await asyncio.sleep(0.01)

    first, second = managers
    sid = first.create_session(project, provider="codex").session_id
    try:
        await first.send(sid, "Arquivo")
        await wait_for(lambda: first.get(sid).state == "awaiting_decision")
        (child,) = await daemons[0].list()
        await first.shutdown()
        await daemons[0].aclose()

        assert await second.reattach_all() == {sid}
        resumed = second.get(sid)
        await wait_for(lambda: resumed.state == "awaiting_decision")
        pending = next(iter(resumed.prompts.values()))
        assert pending.input["file_path"] == "app.py"
        assert (await daemons[1].list())[0].pid == child.pid
        resumed.resolve_prompt(next(iter(resumed.prompts)), "deny")
        await wait_for(lambda: resumed.state == "idle")
        assert resumed.record.turn_open is False
    finally:
        await asyncio.gather(*(manager.shutdown() for manager in managers))
        for daemon in daemons:
            if daemon.connected:
                await daemon.shutdown_server()
            await daemon.aclose()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "scenario",
    ["generated", "after_image", "after_snippet", "renamed", "same_title", "manual",
     "failed", "unsafe", "closed", "shutdown"],
)
async def test_automatic_title_for_new_codex_conversation(tmp_path, command, monkeypatch, scenario):
    db_path = tmp_path / "data" / "maestro.db"
    db.init_db(db_path)
    project = make_project(db_path, tmp_path / "project")
    monkeypatch.setattr(providers, "codex_enabled", lambda _prefs: True)
    monkeypatch.setattr(providers, "codex_available", lambda: True)
    gate = tmp_path / "title-gate"
    monkeypatch.setenv("FAKE_CODEX_TITLE_GATE", str(gate))
    if scenario == "failed":
        monkeypatch.setenv("FAKE_CODEX_FAIL_TITLE", "1")
    if scenario == "unsafe":
        monkeypatch.setenv("FAKE_CODEX_UNSAFE_TITLE", "1")
    events = Recorder()
    manager = SessionManager(
        db_path, events, agent_factory=lambda opts: CodexAgentClient(opts, command=command)
    )
    sid = manager.create_session(project, provider="codex").session_id
    prompt = "Precisamos consertar o login"
    manual_title = prompt if scenario == "same_title" else "Meu título"
    try:
        session = manager.get(sid)
        if scenario == "manual":
            await manager.update(sid, title=manual_title)
        if scenario == "generated":
            await manager.send(sid, "/status")
            await wait_until(lambda: session.state == "idle")
            assert session.record.title == DEFAULT_TITLE and session._title_task is None
        if scenario == "after_image":
            await manager.send(sid, "", [{"media_type": "image/png", "data": "AA=="}])
            await wait_until(lambda: session.state == "idle")
            assert session.record.title == DEFAULT_TITLE
            assert session._title_task is None
        elif scenario == "after_snippet":
            await manager.send(sid, f"{ATTACH_HEADER}\n> Saída do terminal")
            await wait_until(lambda: session.state == "idle")
            assert session.record.title == SNIPPET_TITLE
            assert session._title_task is None
        await manager.send(sid, prompt)
        await wait_until(lambda: session.state == "idle")
        assert session.record.title == (manual_title if scenario == "manual" else prompt)
        if scenario in {"manual", "unsafe"}:
            await wait_until(lambda: session._title_task is None)
            assert not gate.with_suffix(".started").exists()
        else:
            await wait_until(gate.with_suffix(".started").exists)
            if scenario in {"renamed", "same_title"}:
                await manager.update(sid, title=manual_title)
            if scenario in {"closed", "shutdown"}:
                task = session._title_task
                pid = int(gate.with_suffix(".started").read_text())
                if scenario == "shutdown":
                    await manager.shutdown()
                else:
                    await session.close()
                assert task is not None and task.cancelled()
                with pytest.raises(ProcessLookupError):
                    os.kill(pid, 0)
            else:
                gate.touch()
                await wait_until(lambda: session._title_task is None)

        expected = {
            "generated": "Corrigir o login",
            "after_image": "Corrigir o login",
            "after_snippet": "Corrigir o login",
            "failed": prompt,
            "same_title": prompt,
            "unsafe": prompt,
            "closed": prompt,
            "shutdown": prompt,
        }.get(scenario, manual_title)
        assert session.record.title == expected
        with closing(db.connect(db_path)) as conn:
            title, custom = conn.execute(
                "SELECT title, title_custom FROM sessions WHERE session_id = ?", (sid,)
            ).fetchone()
        assert (title, bool(custom)) == (expected, scenario in {"manual", "renamed", "same_title"})
        titles = [event["data"]["title"] for event in events.of(sid, "session.title")]
        expected_events = {
            "generated": [prompt, expected],
            "after_image": [prompt, expected],
            "after_snippet": [SNIPPET_TITLE, prompt, expected],
            "manual": [],
        }.get(scenario, [prompt])
        assert titles == expected_events
        snapshot = session.snapshot()
        response_count = 2 if scenario in {"after_image", "after_snippet"} else 1
        texts = [item["text"] for item in snapshot["items"] if item["type"] == "text"]
        if scenario == "generated":
            assert "cli-model" in texts.pop(0)
        assert texts == ["Resposta"] * response_count
    finally:
        gate.touch()
        await manager.shutdown()


@pytest.mark.anyio
async def test_model_catalog_paginates_and_normalizes(tmp_path, command):
    async with CodexTransport(tmp_path, command=command) as transport:
        models = await list_codex_models(transport)
    assert [model["value"] for model in models] == ["cli-model", "chosen"]
    assert models[0]["isDefault"]
    assert models[0]["defaultEffort"] == "medium"
    assert models[1]["supportedEffortLevels"] == ["ultra"]


@pytest.mark.anyio
async def test_turn_streams_reasoning_text_context_and_resolved_model(tmp_path, command):
    client = create_client(tmp_path, command)
    try:
        await client.connect()
        assert client.provider_session_id == THREAD
        await client.send("Olá")
        messages = await completed_turn(client.messages())
        assert any(isinstance(msg, StreamEvent) and msg.event["type"] == "content_block_delta"
                   for msg in messages)
        content = [block for msg in messages if isinstance(msg, AssistantMessage)
                   for block in msg.content]
        assert content == [ThinkingBlock(thinking="Pensando", signature=""), TextBlock(text="Resposta")]
        result = messages[-1]
        assert not result.is_error and result.usage["output_tokens"] == 20
        summary = await client.get_context_usage("summary")
        assert summary["totalTokens"] == 120
        assert summary["rawMaxTokens"] == 1000
        details = await client.get_context_usage()
        assert sum(category["tokens"] for category in details["categories"] if category["kind"] == "used") == 120
    finally:
        await client.close()


@pytest.mark.anyio
async def test_tool_approval_and_result_are_forwarded(tmp_path, command):
    calls = []

    async def on_approval(name, tool_input, context):
        calls.append((name, tool_input, context.tool_use_id))
        return PermissionResultDeny(message="Bloqueado")

    client = create_client(tmp_path, command, can_use_tool=on_approval)
    try:
        await client.connect()
        await client.send("Ferramenta")
        messages = await completed_turn(client.messages())
        uses = [block for msg in messages if isinstance(msg, AssistantMessage)
                for block in msg.content if isinstance(block, ToolUseBlock)]
        assert len(uses) == 1 and uses[0].input["command"] == "pwd"
        assert calls == [("Bash", {"command": "pwd", "cwd": str(tmp_path)}, uses[0].id)]
        results = [block for msg in messages if isinstance(msg, UserMessage)
                   for block in msg.content if isinstance(block, ToolResultBlock)]
        assert results == [ToolResultBlock(tool_use_id=uses[0].id, content="Bloqueado", is_error=True)]
    finally:
        await client.close()


@pytest.mark.anyio
async def test_plan_effort_image_and_restoring_cli_defaults(tmp_path, command):
    client = create_client(tmp_path, command)
    try:
        await client.connect()
        await client.set_model("chosen")
        await client.set_effort("ultra")
        await client.set_permission_mode("plan")
        await client.send([
            {"type": "text", "text": "Plano"},
            {"type": "image", "source": {"media_type": "image/png", "data": "AA=="}},
        ])
        messages = client.messages()
        assert not (await completed_turn(messages))[-1].is_error
        await client.set_model(None)
        await client.set_effort("default")
        await client.set_permission_mode("dontAsk")
        await client.send("Padrão")
        assert not (await completed_turn(messages))[-1].is_error
        await messages.aclose()
    finally:
        await client.close()


@pytest.mark.anyio
async def test_resume_replays_all_pages_without_opening_turn(tmp_path, command):
    client = create_client(tmp_path, command, resume=True)
    try:
        await client.connect()
        await client.send("Continuar")
        messages = await completed_turn(client.messages())
        user, first, second = (msg for msg in messages[:5] if isinstance(msg, (UserMessage, AssistantMessage)))
        assert user.uuid == "in-app-id" and user.content == "Pergunta histórica"
        assert first.content == [TextBlock(text="Resposta histórica")]
        assert second.content == [TextBlock(text="Outra resposta")]
        assert not any(isinstance(msg, StreamEvent) for msg in messages[:4])
    finally:
        await client.close()


@pytest.mark.anyio
async def test_resume_rejects_thread_from_another_directory(tmp_path, command):
    client = create_client(tmp_path, command, resume=True, env={"FAKE_CODEX_CWD": "/outra-pasta"})
    with pytest.raises(AgentError, match="outra pasta"):
        await client.connect()


@pytest.mark.anyio
async def test_interrupt_releases_the_next_queued_turn(tmp_path, command):
    client = create_client(tmp_path, command)
    try:
        await client.connect()
        await client.send("Esperar")
        await client.send("Próxima")
        await client.interrupt()
        messages = client.messages()
        assert (await completed_turn(messages))[-1].terminal_reason == "aborted_streaming"
        assert not (await completed_turn(messages))[-1].is_error
        await messages.aclose()
    finally:
        await client.close()


@pytest.mark.anyio
async def test_process_exit_surfaces_in_message_stream(tmp_path, command):
    client = create_client(tmp_path, command)
    try:
        await client.connect()
        await client.send("Sair")
        with pytest.raises(AgentError, match="encerrou"):
            await completed_turn(client.messages())
    finally:
        await client.close()


@pytest.mark.anyio
async def test_bypass_cannot_be_selected_when_disabled(tmp_path, command):
    client = create_client(tmp_path, command, allow_bypass=False)
    try:
        await client.connect()
        with pytest.raises(AgentError) as error:
            await client.set_permission_mode("bypassPermissions")
        assert error.value.refused
    finally:
        await client.close()


@pytest.mark.anyio
async def test_codex_information_commands(tmp_path, command):
    client = create_client(tmp_path, command)
    try:
        await client.connect()
        await client.send("Olá")
        await completed_turn(client.messages())
        await client.set_permission_mode("dontAsk")
        for prompt, expected in [
            ("/status", "Só o pré-aprovado"),
            ("/status", "cli-model"), ("/status", "120 / 1000"), ("/pwd", str(tmp_path)),
            ("/cwd", str(tmp_path)), ("/skills", "$testar"), ("/mcp", "arquivos"),
            ("/ps", "4321"),
        ]:
            await client.send(prompt)
            messages = await completed_turn(client.messages())
            assert not messages[-1].is_error
            texts = [b.text for m in messages if isinstance(m, AssistantMessage)
                     for b in m.content if isinstance(b, TextBlock)]
            assert len(texts) == 1 and expected in texts[0] and "oculta" not in texts[0]
    finally:
        await client.close()


@pytest.mark.anyio
async def test_codex_slash_commands(tmp_path, command):
    client = create_client(tmp_path, command)
    try:
        await client.connect()
        await client.send("/review")
        messages = await completed_turn(client.messages())
        assert any(isinstance(m, AssistantMessage) and m.content == [TextBlock("Revisado")]
                   for m in messages)
        await client.set_permission_mode("dontAsk")
        for text in ["/plan Planeje", "Padrão"]:
            await client.send(text)
            assert not (await completed_turn(client.messages()))[-1].is_error
        await client.send([
            {"type": "text", "text": "/goal tarefa"},
            {"type": "image", "source": {"media_type": "image/png", "data": "AA=="}},
        ])
        assert "anexos" in (await completed_turn(client.messages()))[-1].result
    finally:
        await client.close()


@pytest.mark.anyio
async def test_native_goal_commands(tmp_path, command):
    client = create_client(tmp_path, command)
    try:
        await client.connect()
        for prompt, expected in [
            ("/goal Testar login", None), ("/goal", "Testar login"),
            ("/goal pause", "pausada"), ("/goal resume", None),
            ("/goal clear", "removida"), ("/goal", "/goal <objetivo>"),
        ]:
            await client.send(prompt)
            messages = await completed_turn(client.messages())
            assert not messages[-1].is_error
            texts = [block.text for msg in messages if isinstance(msg, AssistantMessage)
                     for block in msg.content if isinstance(block, TextBlock)]
            if expected:
                assert any(expected in text for text in texts)
            else:
                assert not texts
    finally:
        await client.close()


@pytest.mark.anyio
async def test_native_compaction_reports_completion(tmp_path, command):
    client = create_client(tmp_path, command)
    try:
        await client.connect()
        await client.send("/compact")
        messages = await completed_turn(client.messages())
        assert messages[-1].subtype == "success"
        assert any(isinstance(msg, UserMessage) and "Conversa compactada" in msg.content
                   for msg in messages)
    finally:
        await client.close()


@pytest.mark.anyio
async def test_resume_context_uses_only_rollouts_inside_codex_home(tmp_path, command):
    home = tmp_path / "codex-home"
    sessions = home / "sessions"
    sessions.mkdir(parents=True)
    path = sessions / f"rollout-2026-11-24-{THREAD}.jsonl"
    info = {"model_context_window": 1000, "last_token_usage": {
        "total_tokens": 113, "input_tokens": 100, "cached_input_tokens": 10, "output_tokens": 13,
    }}
    path.write_text(json.dumps({"type": "event_msg", "payload": {
        "type": "token_count", "info": info,
    }}) + "\n")
    client = create_client(tmp_path, command, resume=True, replay_history=False, env={
        "CODEX_HOME": str(home), "FAKE_CODEX_ROLLOUT": str(path),
    })
    try:
        await client.connect()
        assert (await client.get_context_usage())["totalTokens"] == 113
    finally:
        await client.close()
    other = tmp_path / path.name
    path.rename(other)
    path.symlink_to(other)
    client = create_client(tmp_path, command, resume=True, env={
        "CODEX_HOME": str(home), "FAKE_CODEX_ROLLOUT": str(path),
    })
    try:
        await client.connect()
        assert await client.get_context_usage() is None
    finally:
        await client.close()


def test_binary_entrypoint_is_absolute_without_resolving_symlinks(tmp_path, monkeypatch):
    script = tmp_path / "binary"
    script.touch(mode=0o755)
    link = tmp_path / "codex"
    link.symlink_to(script)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MAESTRO_CODEX_CLI", "codex")
    assert codex_binary() == str(link)
    monkeypatch.setenv("MAESTRO_CODEX_CLI", "missing")
    assert codex_binary() is None


@pytest.mark.anyio
async def test_rpc_errors_keep_server_credentials_out_of_messages(tmp_path, command):
    async with CodexTransport(tmp_path, command=command) as transport:
        with pytest.raises(AgentError) as error:
            await transport.call("secret/error")
    assert "credential-123" not in str(error.value)


@pytest.mark.anyio
async def test_reset_effort_after_explicit_startup_config_and_model_switch(tmp_path, command):
    client = create_client(tmp_path, command, effort="high")
    try:
        await client.connect()
        await client.set_effort("default")
        messages = client.messages()
        await client.send("Esforço padrão do CLI")
        assert not (await completed_turn(messages))[-1].is_error
        await client.set_model("chosen")
        await client.send("Modelo com esforço padrão")
        assert not (await completed_turn(messages))[-1].is_error
        await messages.aclose()
    finally:
        await client.close()


@pytest.mark.anyio
async def test_network_approval_shows_destination_and_protocol(tmp_path, command):
    calls = []

    async def on_approval(name, tool_input, context):
        calls.append((name, tool_input, context.title))
        return PermissionResultDeny(message="Bloqueado")

    client = create_client(tmp_path, command, can_use_tool=on_approval)
    try:
        await client.connect()
        await client.send("Rede")
        await completed_turn(client.messages())
        assert calls == [(
            "Rede do Codex", {"host": "example.com:443", "protocol": "https"},
            "Permissão para acessar a rede",
        )]
    finally:
        await client.close()


@pytest.mark.anyio
async def test_immediate_interrupt_after_prior_turn(tmp_path, command):
    client = create_client(tmp_path, command)
    try:
        await client.connect()
        await client.send("Primeira")
        messages = client.messages()
        assert not (await completed_turn(messages))[-1].is_error
        await asyncio.sleep(0)
        await client.send("Esperar")
        await client.interrupt()
        assert (await completed_turn(messages))[-1].terminal_reason == "aborted_streaming"
        await messages.aclose()
    finally:
        await client.close()


@pytest.mark.anyio
async def test_resume_preserves_image_only_turn_without_source_urls(tmp_path, command):
    client = create_client(tmp_path, command, resume=True, env={"FAKE_CODEX_IMAGES": "1"})
    try:
        await client.connect()
        await client.send("Continuar")
        messages = await completed_turn(client.messages())
        image_only = next(msg for msg in messages if isinstance(msg, UserMessage) and msg.content == "")
        assert image_only.origin == {
            "kind": "codex_replay",
            "images": [
                {"type": "image", "media_type": "image/png", "size": 1},
                {"type": "image", "media_type": None, "size": None},
                {"type": "image", "media_type": None, "size": None},
            ],
        }
    finally:
        await client.close()


@pytest.mark.anyio
async def test_title_process_gets_no_session_identity(tmp_path, command, monkeypatch):
    seen: dict = {}

    async def fake_title(text, *, model, model_provider, command, env):
        seen["env"] = env
        return "Título"

    monkeypatch.setattr("claudio_maestro.agent.codex_client.generate_codex_title", fake_title)
    env = {
        "MAESTRO_SESSION_ID": "sid", "MAESTRO_SESSION_TOKEN": "tok",
        "MAESTRO_RUNTIME_SOCKET": "/data/runtime.sock", "PATH": "/data/bin:/usr/bin",
    }
    client = create_client(tmp_path, command, env=env)
    assert await client.generate_title("oi") == "Título"
    assert seen["env"] == {"PATH": "/data/bin:/usr/bin"}
    assert client.options.env == env  # the session's own process keeps its identity
