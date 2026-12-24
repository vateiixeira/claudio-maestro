"""The routes of the person for a bot's soul, memory and skills."""

import asyncio
import os
import re
import time
from collections.abc import Iterator
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claudio_maestro import db
from claudio_maestro.agent.fake import FakeAgentFactory, text_turn
from claudio_maestro.app import create_app
from claudio_maestro.bots import home as bot_home
from claudio_maestro.bots import home_edit, memory, store, texts
from claudio_maestro.config import Settings

APP_ORIGIN = "http://localhost:6600"
BACKEND_URL = "http://127.0.0.1:6660"
FACT = "- 2026-12-08 usa respostas curtas"
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def api(home: Path, data_dir: Path) -> Iterator[TestClient]:
    factory = FakeAgentFactory(script=lambda content: text_turn("s", "ok"))
    app = create_app(
        settings=Settings(home_dir=home, data_dir=data_dir),
        agent_factory=factory,
        history_exists=lambda sid, cwd: any(
            c.options.session_id == sid and c.sent for c in factory.clients
        ),
    )
    with TestClient(
        app, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN, "x-maestro": "1"}
    ) as client:
        client.app_state = app
        client.published = []
        client.off_loop = []
        original = app.state.hub.publish

        def record(event):
            client.published.append(event)
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                # The hub is not thread-safe: a publish from a worker thread lands here.
                client.off_loop.append(event)
            return original(event)

        app.state.hub.publish = record
        yield client


def wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, "tempo esgotado"
        time.sleep(0.02)


def conn_of(api: TestClient):
    return closing(db.connect(api.app_state.state.settings.db_path))


def make_bot(api: TestClient, name: str = "Ana") -> dict:
    response = api.post("/api/bots", json={"name": name})
    assert response.status_code == 201, response.text
    bot = response.json()

    def settled() -> bool:
        with conn_of(api) as conn:
            turns = conn.execute("SELECT 1 FROM bot_turns WHERE bot_id = ?", (bot["id"],)).fetchall()
        session = api.app_state.state.sessions.get(bot["chat_session_id"])
        # Before the first turn begins there is no turn either: its answer says that it ran.
        answered = any(item.type == "text" for item in session.builder.items)
        return answered and not turns and session.state == "idle"

    wait_for(settled)
    return bot


def url(bot: dict, tail: str) -> str:
    return f"/api/bots/{bot['id']}/{tail}"


def memory_file(bot: dict) -> Path:
    return Path(bot["home"]) / "MEMORY.md"


def put_memory(bot: dict, *lines: str) -> None:
    memory_file(bot).write_text(
        bot_home.MEMORY_SEED + "".join(f"{line}\n" for line in lines), encoding="utf-8"
    )


def history(api: TestClient, bot: dict) -> list[dict]:
    with conn_of(api) as conn:
        return memory.list_history(conn, bot["id"])


# --- Soul -------------------------------------------------------------------------------------------


def test_soul_roundtrip_and_version(api):
    bot = make_bot(api)
    got = api.get(url(bot, "soul")).json()
    disk = (Path(bot["home"]) / "SOUL.md").read_bytes()
    assert got == {"text": disk.decode(), "version": home_edit.version_of(disk)}
    assert len(got["version"]) == 16
    saved = api.put(
        url(bot, "soul"), json={"text": "# Ana\n\nRevisa código.\n", "base_version": got["version"]}
    )
    assert saved.status_code == 200
    body = saved.json()
    assert body["text"] == "# Ana\n\nRevisa código.\n"
    assert body["version"] == home_edit.version_of("# Ana\n\nRevisa código.\n".encode())
    assert api.get(url(bot, "soul")).json() == body
    assert (Path(bot["home"]) / "SOUL.md").read_text(encoding="utf-8") == body["text"]
    # The description of the bot is the soul's first paragraph.
    assert api.get(f"/api/bots/{bot['id']}").json()["description"] == "Revisa código."


def test_soul_save_announces_that_the_bots_changed(api):
    bot = make_bot(api)
    version = api.get(url(bot, "soul")).json()["version"]
    api.published.clear()
    api.put(url(bot, "soul"), json={"text": "# Ana\n\nOutra.\n", "base_version": version})
    assert any(event.get("type") == "bots.changed" for event in api.published)
    # Published in the event loop, never from the thread that wrote the file.
    assert api.off_loop == []


def test_soul_missing_file_is_empty(api):
    bot = make_bot(api)
    (Path(bot["home"]) / "SOUL.md").unlink()
    assert api.get(url(bot, "soul")).json() == {"text": "", "version": "e3b0c44298fc1c14"}
    saved = api.put(url(bot, "soul"), json={"text": "# Ana\n", "base_version": "e3b0c44298fc1c14"})
    assert saved.status_code == 200


def test_soul_conflict_returns_disk(api):
    bot = make_bot(api)
    version = api.get(url(bot, "soul")).json()["version"]
    # The bot changed the file after the screen read it.
    (Path(bot["home"]) / "SOUL.md").write_text("# Ana\n\nO bot mudou.\n", encoding="utf-8")
    refused = api.put(url(bot, "soul"), json={"text": "# Ana\n\nMinha.\n", "base_version": version})
    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["code"] == "soul_conflict"
    assert detail["message"]
    assert detail["disk"] == {
        "text": "# Ana\n\nO bot mudou.\n", "version": home_edit.version_of(b"# Ana\n\nO bot mudou.\n"),
    }
    assert (Path(bot["home"]) / "SOUL.md").read_text(encoding="utf-8") == "# Ana\n\nO bot mudou.\n"
    # "Keep mine": the screen confirms the disk's version and the write goes through.
    again = api.put(
        url(bot, "soul"), json={"text": "# Ana\n\nMinha.\n", "base_version": detail["disk"]["version"]}
    )
    assert again.status_code == 200
    assert (Path(bot["home"]) / "SOUL.md").read_text(encoding="utf-8") == "# Ana\n\nMinha.\n"


def test_soul_bodies_are_checked(api):
    bot = make_bot(api)
    for body in (
        {}, {"text": "x"}, {"base_version": "a"}, {"text": 1, "base_version": "a"},
        {"text": "x", "base_version": 1}, {"text": "x", "base_version": "a", "extra": 1}, [1],
    ):
        response = api.put(url(bot, "soul"), json=body)
        assert response.status_code == 400, body
        assert response.json()["detail"]["code"] == "invalid_argument"


def test_unknown_bot_is_a_404(api):
    for method, tail, body in (
        ("get", "soul", None), ("put", "soul", {"text": "x", "base_version": "a"}),
        ("get", "memory", None), ("post", "memory/facts", {"text": "x"}),
        ("patch", "memory/facts", {"line": "- x", "text": "y"}),
        ("post", "memory/forget", {"line": "- x"}), ("get", "memory/history", None),
        ("post", "memory/history/1/undo", None), ("get", "skills", None),
    ):
        response = getattr(api, method)(f"/api/bots/bot_nada/{tail}", **({"json": body} if body else {}))
        assert response.status_code == 404, tail
        assert response.json()["detail"]["code"] == "bot_not_found"


# --- Memory -----------------------------------------------------------------------------------------


def test_memory_view(api):
    bot = make_bot(api)
    put_memory(bot, FACT + " · from: outro agente", "- 2026-12-07 gosta de café")
    (Path(bot["home"]) / "memory" / "tema.md").write_text("x", encoding="utf-8")
    got = api.get(url(bot, "memory")).json()
    assert got["facts"] == [
        {"line": FACT + " · from: outro agente", "text": "2026-12-08 usa respostas curtas",
         "source": "outro agente"},
        {"line": "- 2026-12-07 gosta de café", "text": "2026-12-07 gosta de café", "source": None},
    ]
    assert got["cap"] == 200
    assert got["lines"] == len((bot_home.MEMORY_SEED + "x\ny\n").splitlines())
    assert got["topics"] == [
        {"name": "tema.md", "path": str(Path(bot["home"]) / "memory" / "tema.md")}
    ]
    assert got["path"] == str(memory_file(bot))


def test_remember_edit_forget_write_history_as_person(api):
    bot = make_bot(api)
    today = date.today().isoformat()
    added = api.post(url(bot, "memory/facts"), json={"text": "usa respostas curtas"})
    assert added.status_code == 200, added.text
    line = f"- {today} usa respostas curtas"
    assert [fact["line"] for fact in added.json()["facts"]] == [line]
    assert memory_file(bot).read_text(encoding="utf-8") == (
        bot_home.MEMORY_SEED + line + "\n"
    )
    edited = api.patch(
        url(bot, "memory/facts"), json={"line": line, "text": f"{today} usa respostas longas"}
    )
    assert edited.status_code == 200, edited.text
    new_line = f"- {today} usa respostas longas"
    assert [fact["line"] for fact in edited.json()["facts"]] == [new_line]
    forgot = api.post(url(bot, "memory/forget"), json={"line": new_line})
    assert forgot.status_code == 200
    assert forgot.json()["facts"] == []
    assert memory_file(bot).read_text(encoding="utf-8") == bot_home.MEMORY_SEED
    got = api.get(url(bot, "memory/history")).json()
    assert [(row["added"], row["removed"]) for row in got[:3]] == [
        ([], [new_line]), ([new_line], [line]), ([line], []),
    ]
    assert all(row["author"] == {"kind": "person"} for row in got[:3])
    assert all(isinstance(row["at"], int) and row["at"] == row["created_at"] * 1000 for row in got)
    assert got[0]["id"] > got[1]["id"]
    assert len(got) <= 100


def test_remember_refusals_keep_file(api):
    bot = make_bot(api)
    put_memory(bot, FACT)
    before = memory_file(bot).read_text(encoding="utf-8")
    rows = len(history(api, bot))
    for text, code in (
        ("", "bot_memory_no_fact"), ("   ", "bot_memory_no_fact"),
        ("USA respostas   curtas", "bot_memory_duplicate"),
    ):
        response = api.post(url(bot, "memory/facts"), json={"text": text})
        assert response.status_code == 400, text
        assert response.json()["detail"]["code"] == code
        assert response.json()["detail"]["message"]
    memory_file(bot).write_text(
        "".join(f"- 2026-01-01 f{n}\n" for n in range(memory.CAP)), encoding="utf-8"
    )
    full = memory_file(bot).read_text(encoding="utf-8")
    response = api.post(url(bot, "memory/facts"), json={"text": "passa do teto"})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "bot_memory_full"
    assert memory_file(bot).read_text(encoding="utf-8") == full
    assert before and len(history(api, bot)) == rows
    # The body is checked too.
    for body in ({}, {"text": 1}, {"text": "x", "outro": 1}, [1]):
        assert api.post(url(bot, "memory/facts"), json=body).status_code == 400


def test_fact_gone_is_409(api):
    bot = make_bot(api)
    put_memory(bot, "- 2026-12-07 gosta de café")
    for method, tail, body in (
        ("patch", "memory/facts", {"line": FACT, "text": "novo"}),
        ("post", "memory/forget", {"line": FACT}),
    ):
        response = getattr(api, method)(url(bot, tail), json=body)
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert detail == {"code": "memory_fact_gone", "message": texts.MEMORY_FACT_GONE}
    for body in ({}, {"line": 1, "text": "x"}, {"line": FACT}):
        assert api.patch(url(bot, "memory/facts"), json=body).status_code == 400
    assert api.post(url(bot, "memory/forget"), json={}).status_code == 400
    # A blank line is no fact of the file: it is gone, not a malformed request.
    assert api.post(url(bot, "memory/forget"), json={"line": "   "}).status_code == 409


def test_undo_roundtrip_and_stale_is_409(api):
    bot = make_bot(api)
    api.post(url(bot, "memory/facts"), json={"text": "um fato"})
    entry = api.get(url(bot, "memory/history")).json()[0]
    undone = api.post(url(bot, f"memory/history/{entry['id']}/undo"))
    assert undone.status_code == 200
    assert undone.json()["facts"] == []
    assert memory_file(bot).read_text(encoding="utf-8") == bot_home.MEMORY_SEED
    assert api.get(url(bot, "memory/history")).json()[0]["undone_at"] is not None
    again = api.post(url(bot, f"memory/history/{entry['id']}/undo"))
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "bot_memory_undo_stale"
    # The facts the entry added are gone from the file: stale.
    api.post(url(bot, "memory/facts"), json={"text": "outro fato"})
    entry = api.get(url(bot, "memory/history")).json()[0]
    put_memory(bot)
    stale = api.post(url(bot, f"memory/history/{entry['id']}/undo"))
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "bot_memory_undo_stale"
    missing = api.post(url(bot, "memory/history/999999/undo"))
    assert missing.status_code == 404
    assert missing.json()["detail"]["code"] == "bot_memory_history_not_found"
    assert api.post(url(bot, "memory/history/abc/undo")).status_code == 404


def test_history_belongs_to_the_bot(api):
    ana = make_bot(api, "Ana")
    bia = make_bot(api, "Bia")
    api.post(url(ana, "memory/facts"), json={"text": "da Ana"})
    entry = api.get(url(ana, "memory/history")).json()[0]
    assert api.get(url(bia, "memory/history")).json() == []
    assert api.post(url(bia, f"memory/history/{entry['id']}/undo")).status_code == 404


def test_history_is_limited_to_100(api):
    bot = make_bot(api)
    with conn_of(api) as conn:
        for number in range(120):
            memory.record_history(
                conn, bot_id=bot["id"], session_id=None, author={"kind": "person"},
                change=memory.Change(added=[f"- {number}"], removed=[]), files=["MEMORY.md"],
                clock=lambda: 1_000_000.0 + number,
            )
    got = api.get(url(bot, "memory/history")).json()
    assert len(got) == 100
    assert got[0]["added"] == ["- 119"]


def test_a_memory_that_is_a_link_is_refused(api, tmp_path):
    bot = make_bot(api)
    target = tmp_path / "fora.md"
    target.write_text("# fora\n", encoding="utf-8")
    memory_file(bot).unlink()
    memory_file(bot).symlink_to(target)
    response = api.post(url(bot, "memory/facts"), json={"text": "um fato"})
    assert response.status_code == 400
    assert target.read_text(encoding="utf-8") == "# fora\n"


# --- Skills -----------------------------------------------------------------------------------------


def test_skills_only_own(api):
    bot = make_bot(api)
    home = Path(bot["home"])
    for folder, name in (("zeta", "zeta"), ("alfa", "alfa")):
        (home / "skills" / folder).mkdir(parents=True)
        (home / "skills" / folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: faz {name}\n---\n", encoding="utf-8"
        )
    (home / "skills" / "sem").mkdir()
    # A skill of a project, linked into `.claude/skills`, is not the bot's own.
    outside = home.parent / "fora"
    outside.mkdir()
    (outside / "SKILL.md").write_text("---\nname: p\ndescription: d\n---\n", encoding="utf-8")
    (home / ".claude" / "skills").mkdir(parents=True, exist_ok=True)
    (home / ".claude" / "skills" / "projeto").symlink_to(outside)
    got = api.get(url(bot, "skills")).json()
    assert got == [
        {"name": "alfa", "description": "faz alfa", "path": str(home / "skills" / "alfa")},
        {"name": "zeta", "description": "faz zeta", "path": str(home / "skills" / "zeta")},
    ]


# --- Guards -------------------------------------------------------------------------------------------


def test_routes_need_header_and_origin(api):
    bot = make_bot(api)
    bare = TestClient(api.app_state, base_url=BACKEND_URL, headers={"origin": APP_ORIGIN})
    no_origin = TestClient(api.app_state, base_url=BACKEND_URL, headers={"x-maestro": "1"})
    foreign = TestClient(
        api.app_state, base_url=BACKEND_URL,
        headers={"x-maestro": "1", "origin": "http://evil.example"},
    )
    reads = ("soul", "memory", "memory/history", "skills")
    for tail in reads:
        assert bare.get(url(bot, tail)).status_code == 403, tail
    writes = (
        ("put", "soul", {"text": "x", "base_version": "a"}),
        ("post", "memory/facts", {"text": "x"}),
        ("patch", "memory/facts", {"line": "- x", "text": "y"}),
        ("post", "memory/forget", {"line": "- x"}),
        ("post", "memory/history/1/undo", None),
    )
    before = (Path(bot["home"]) / "SOUL.md").read_text(encoding="utf-8")
    for method, tail, body in writes:
        kwargs = {"json": body} if body is not None else {}
        for client in (bare, no_origin, foreign):
            assert getattr(client, method)(url(bot, tail), **kwargs).status_code == 403, tail
    assert (Path(bot["home"]) / "SOUL.md").read_text(encoding="utf-8") == before
    assert memory_file(bot).read_text(encoding="utf-8") == bot_home.MEMORY_SEED


def test_paused_bot_can_edit_soul_and_memory(api):
    bot = make_bot(api)
    assert api.post(url(bot, "pause")).status_code == 200
    version = api.get(url(bot, "soul")).json()["version"]
    assert api.put(url(bot, "soul"), json={"text": "# Ana\n", "base_version": version}).status_code == 200
    assert api.post(url(bot, "memory/facts"), json={"text": "pausado também lembra"}).status_code == 200
    # Bots turned off in the settings: the folder is still the person's to read and write.
    assert api.put("/api/bots/settings", json={"enabled": False}).status_code == 200
    version = api.get(url(bot, "soul")).json()["version"]
    assert api.put(url(bot, "soul"), json={"text": "# Ana\n\nOi.\n", "base_version": version}).status_code == 200
    line = api.get(url(bot, "memory")).json()["facts"][0]["line"]
    assert api.post(url(bot, "memory/forget"), json={"line": line}).status_code == 200
    assert api.get(url(bot, "skills")).status_code == 200
    assert api.get(url(bot, "memory/history")).status_code == 200


# --- The lists of the screen --------------------------------------------------------------------------


def test_mascots_and_colors_match_frontend():
    source = (ROOT / "frontend" / "src" / "bots" / "mascots.ts").read_text(encoding="utf-8")

    def listed(name: str) -> tuple[str, ...]:
        found = re.search(rf"\b{name}\b[^=\n]*=\s*\[(.*?)\]", source, re.DOTALL)
        assert found, f"{name} não está em mascots.ts"
        return tuple(re.findall(r"""['"]([^'"]+)['"]""", found.group(1)))

    assert listed("MASCOTS") == store.MASCOTS
    assert listed("PICKABLE_MASCOTS") == store.PICKABLE_MASCOTS
    assert listed("COLORS") == store.COLORS
    assert re.search(rf"""DEFAULT_COLOR[^=\n]*=\s*['"]{store.DEFAULT_COLOR}['"]""", source)


def test_nothing_the_routes_do_publishes_from_a_thread(api):
    bot = make_bot(api)
    api.published.clear()
    api.post(url(bot, "memory/facts"), json={"text": "um fato"})
    entry = api.get(url(bot, "memory/history")).json()[0]
    api.post(url(bot, f"memory/history/{entry['id']}/undo"))
    api.get(url(bot, "skills"))
    assert api.off_loop == []


def test_memory_that_is_a_pipe_does_not_hang_the_view(api):
    bot = make_bot(api)
    memory_file(bot).unlink()
    os.mkfifo(memory_file(bot))
    got = api.get(url(bot, "memory"))
    assert got.status_code == 200
    assert got.json()["facts"] == []


def test_a_history_id_past_what_sqlite_takes_is_a_404(api):
    bot = make_bot(api)
    for number in (2**63, 2**80, 0, -1):
        response = api.post(url(bot, f"memory/history/{number}/undo"))
        assert response.status_code == 404, number
        assert response.json()["detail"]["code"] == "bot_memory_history_not_found"


def test_undo_with_no_memory_file_keeps_the_seed(api):
    bot = make_bot(api)
    api.post(url(bot, "memory/facts"), json={"text": "um fato"})
    entry = api.get(url(bot, "memory/history")).json()[0]
    memory_file(bot).unlink()
    # The fact the entry added is gone with the file: the undo is stale (409). It writes the seed
    # before it checks (the file is made, and it is nothing but the seed the reading already
    # supposes)...
    stale = api.post(url(bot, f"memory/history/{entry['id']}/undo"))
    assert stale.status_code == 409
    assert memory_file(bot).read_text(encoding="utf-8") == bot_home.MEMORY_SEED
    # ...and one that can be undone starts from the seed, not from nothing.
    api.post(url(bot, "memory/facts"), json={"text": "outro"})
    api.post(url(bot, "memory/forget"), json={"line": api.get(url(bot, "memory")).json()["facts"][0]["line"]})
    memory_file(bot).unlink()
    forgot = api.get(url(bot, "memory/history")).json()[0]
    assert forgot["removed"]
    undone = api.post(url(bot, f"memory/history/{forgot['id']}/undo"))
    assert undone.status_code == 200
    assert memory_file(bot).read_text(encoding="utf-8").startswith(bot_home.MEMORY_SEED)


def test_editing_a_fact_into_a_heading_is_refused(api):
    bot = make_bot(api)
    # A fact with no list marker: what the edit writes is the whole line.
    put_memory(bot, "texto solto")
    for text in ("# título", "<!-- nota", "---", "```"):
        response = api.patch(url(bot, "memory/facts"), json={"line": "texto solto", "text": text})
        assert response.status_code == 400, text
        assert response.json()["detail"]["code"] == "bot_memory_no_fact"
    assert memory_file(bot).read_text(encoding="utf-8").endswith("texto solto\n")
    # With a marker the line is still a fact, whatever follows it.
    put_memory(bot, FACT)
    assert api.patch(url(bot, "memory/facts"), json={"line": FACT, "text": "# título"}).status_code == 200
