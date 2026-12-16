import itertools
import sqlite3

import pytest

from claudio_maestro import projects
from claudio_maestro.bots import store
from claudio_maestro.bots.errors import BotError

_counter = itertools.count(1)


def make_bot(conn: sqlite3.Connection, name: str = "Revisor", **overrides) -> store.Bot:
    """A bot row with its hidden `bot` project."""
    number = next(_counter)
    folder = f"/tmp/maestro-bots/{number}"
    cursor = conn.execute(
        "INSERT INTO projects (name, path, color, position, created_at, kind)"
        " VALUES (?, ?, '#b3dbf4', 0, 0, 'bot')",
        (name, folder),
    )
    values = {
        "name": name,
        "folder": folder,
        "project_id": cursor.lastrowid,
        "mascot": "A1",
        "color": store.DEFAULT_COLOR,
        "model": None,
        "effort": None,
        "permission_mode": None,
        "clock": lambda: 100.0,
        **overrides,
    }
    return store.insert_bot(conn, **values)


def test_insert_and_find_by_name_casefold(conn):
    bot = make_bot(conn)
    assert bot.id.startswith("bot_")
    assert bot.name == "Revisor"
    assert bot.notifications == store.DEFAULT_NOTIFICATIONS
    assert bot.paused is False and bot.first_run is True and bot.kickoff_retried is False
    assert bot.items_stale == "5" and bot.items_seen == 0
    assert bot.created_at == bot.updated_at == 100
    assert bot.project_path == bot.folder
    assert store.find_bot(conn, "REVISOR").id == bot.id
    assert store.find_bot(conn, bot.id).id == bot.id
    assert store.find_bot(conn, "nenhum") is None
    assert store.get_bot(conn, bot.id) == bot
    assert store.get_bot(conn, "bot_zzz") is None


def test_name_taken_casefold(conn):
    make_bot(conn, "Revisor")
    with pytest.raises(BotError) as raised:
        make_bot(conn, "revisor")
    assert raised.value.code == "invalid_argument"
    assert raised.value.message == "Já existe outro bot com esse nome."


def test_validate_name():
    assert store.validate_name("  Ana  ") == "Ana"
    with pytest.raises(BotError, match="O nome vai até 64 caracteres."):
        store.validate_name("a" * 65)
    assert store.validate_name("a" * 64) == "a" * 64
    with pytest.raises(BotError, match="O nome não pode ter caracteres de controle."):
        store.validate_name("a\x07b")
    with pytest.raises(BotError, match="Dê um nome ao bot."):
        store.validate_name("   ")
    with pytest.raises(BotError) as raised:
        store.validate_name("")
    assert raised.value.code == "invalid_argument"


def test_free_name(conn):
    assert store.free_name(conn) == "Novo bot"
    make_bot(conn, "Novo bot")
    make_bot(conn, "novo bot 2")
    assert store.free_name(conn) == "Novo bot 3"


def test_bot_of_session_and_project(conn):
    bot = make_bot(conn)
    conn.execute(
        "INSERT INTO projects (id, name, path, color, position, created_at)"
        " VALUES (900, 'p', '/tmp/p', '#fff', 0, 0)"
    )
    for session_id, project_id in (("in-bot", bot.project_id), ("elsewhere", 900)):
        conn.execute(
            "INSERT INTO sessions (session_id, project_id, cwd, title, created_at, last_activity_at)"
            " VALUES (?, ?, '/tmp', 't', 0, 0)",
            (session_id, project_id),
        )
    assert store.bot_of_session(conn, "in-bot").id == bot.id
    assert store.bot_of_session(conn, "elsewhere") is None
    assert store.bot_of_session(conn, "unknown") is None
    assert store.bot_of_project(conn, bot.project_id).id == bot.id
    assert store.bot_of_project(conn, 900) is None


def test_list_projects_hides_bots(conn):
    bot = make_bot(conn)
    assert bot.project_id not in [p.id for p in projects.list_projects(conn)]
    shown = projects.list_projects(conn, include_bots=True)
    assert [p.kind for p in shown if p.id == bot.project_id] == [projects.BOT_KIND]


def test_require_regular_refuses_bot(conn):
    bot = make_bot(conn)
    project = projects.get_project(conn, bot.project_id)
    with pytest.raises(projects.ProjectError, match="A pasta de um bot não é um projeto."):
        projects.require_regular(project)
    assert projects.BOT_NO_PROJECT_FEATURES_MESSAGE == "A pasta de um bot não é um projeto."


def test_update_and_delete_project_refuse_bot(conn):
    bot = make_bot(conn)
    with pytest.raises(projects.ProjectError, match="A pasta de um bot não é um projeto."):
        projects.update_project(conn, bot.project_id, name="x")
    with pytest.raises(projects.ProjectError, match="A pasta de um bot não é um projeto."):
        projects.delete_project(conn, bot.project_id)
    assert projects.get_project(conn, bot.project_id).name == "Revisor"


def test_unicode_name_roundtrip(conn):
    bot = make_bot(conn, "Ána 🙂")
    assert store.get_bot(conn, bot.id).name == "Ána 🙂"
    assert store.find_bot(conn, "ÁNA 🙂").id == bot.id
    assert make_bot(conn, "Ana/../x").name == "Ana/../x"


def test_list_bots_order(conn):
    first = make_bot(conn, "A", clock=lambda: 1.0)
    second = make_bot(conn, "B", clock=lambda: 2.0)
    third = make_bot(conn, "C", clock=lambda: 3.0)
    assert [b.id for b in store.list_bots(conn)] == [third.id, second.id, first.id]
    store.update_bot(conn, first.id, sidebar_order=0)
    store.update_bot(conn, second.id, sidebar_order=1)
    assert [b.id for b in store.list_bots(conn)] == [first.id, second.id, third.id]


def test_update_bot(conn):
    bot = make_bot(conn, "Revisor")
    updated = store.update_bot(
        conn,
        bot.id,
        name="Outro",
        paused=True,
        model="haiku",
        notifications={**store.DEFAULT_NOTIFICATIONS, "muted": True},
        first_run=False,
        clock=lambda: 500.0,
    )
    assert updated.name == "Outro" and updated.paused is True and updated.model == "haiku"
    assert updated.notifications["muted"] is True and updated.first_run is False
    assert updated.updated_at == 500 and updated.created_at == 100
    assert store.find_bot(conn, "OUTRO").id == bot.id
    assert store.find_bot(conn, "revisor") is None


def test_update_bot_rejects_bad_input(conn):
    bot = make_bot(conn, "Revisor")
    other = make_bot(conn, "Outro")
    with pytest.raises(ValueError):
        store.update_bot(conn, bot.id, folder="/x")
    with pytest.raises(BotError, match="Já existe outro bot com esse nome."):
        store.update_bot(conn, bot.id, name="outro")
    # A bot keeps its own name when "changed" to a different case.
    assert store.update_bot(conn, other.id, name="OUTRO").name == "OUTRO"
    with pytest.raises(BotError) as raised:
        store.update_bot(conn, "bot_zzz", paused=True)
    assert raised.value.code == "bot_not_found"


def test_delete_bot_row(conn):
    bot = make_bot(conn)
    store.delete_bot_row(conn, bot.id)
    assert store.get_bot(conn, bot.id) is None
    assert projects.get_project(conn, bot.project_id).kind == "bot"


def test_palettes():
    assert len(store.MASCOTS) == 20 and "S2" in store.MASCOTS
    assert "S2" not in store.PICKABLE_MASCOTS and len(store.PICKABLE_MASCOTS) == 19
    assert store.COLORS == (
        "#b3dbf4", "#ffffff", "#c9b8e8", "#f4c4cf", "#f8cfa8", "#f6e3a1",
        "#c5dfb5", "#b5e3d8", "#8fa3b8", "#3a3f4b", "#1f2126",
    )
    assert store.DEFAULT_COLOR == "#b3dbf4"


@pytest.mark.parametrize("mascot", ["Z9", "", "a1", "S2"])
def test_insert_refuses_unknown_or_retired_mascot(conn, mascot):
    with pytest.raises(BotError) as raised:
        make_bot(conn, mascot=mascot)
    assert raised.value.code == "invalid_argument"
    assert "mascote" in raised.value.message.lower()


@pytest.mark.parametrize("color", ["#FFFFFF", "#fff", "red", "#12345g", "#1234567", ""])
def test_color_must_be_lowercase_hex(conn, color):
    with pytest.raises(BotError) as raised:
        make_bot(conn, color=color)
    assert raised.value.code == "invalid_argument"
    bot = make_bot(conn, "Outro")
    with pytest.raises(BotError):
        store.update_bot(conn, bot.id, color=color)


def test_any_hex_color_is_accepted(conn):
    assert make_bot(conn, color="#0a1b2c").color == "#0a1b2c"


def test_update_mascot_rules(conn):
    bot = make_bot(conn)
    assert store.update_bot(conn, bot.id, mascot="T1").mascot == "T1"
    with pytest.raises(BotError):
        store.update_bot(conn, bot.id, mascot="Z9")
    # A retired mascot stays for a bot that already has it, and can be picked again only by keeping it.
    conn.execute("UPDATE bots SET mascot = 'S2' WHERE id = ?", (bot.id,))
    assert store.update_bot(conn, bot.id, mascot="S2", paused=True).mascot == "S2"
    assert store.update_bot(conn, bot.id, name="Renomeado").mascot == "S2"
    other = make_bot(conn, "Outro")
    with pytest.raises(BotError):
        store.update_bot(conn, other.id, mascot="S2")


@pytest.mark.parametrize(
    "notifications",
    [
        None,
        "x",
        {},
        {"needsPermission": True},
        {**store.DEFAULT_NOTIFICATIONS, "extra": True},
        {**store.DEFAULT_NOTIFICATIONS, "muted": "sim"},
        {**store.DEFAULT_NOTIFICATIONS, "muted": 1},
    ],
)
def test_update_refuses_bad_notifications(conn, notifications):
    bot = make_bot(conn)
    with pytest.raises(BotError) as raised:
        store.update_bot(conn, bot.id, notifications=notifications)
    assert raised.value.code == "invalid_argument"
    assert store.get_bot(conn, bot.id).notifications == store.DEFAULT_NOTIFICATIONS


def test_insert_translates_integrity_errors(conn):
    first = make_bot(conn)
    with pytest.raises(BotError, match="Esta pasta já pertence a outro bot."):
        store.insert_bot(
            conn, name="Outro", folder=first.folder, project_id=first.project_id + 1,
            mascot="A1", color=store.DEFAULT_COLOR, model=None, effort=None, permission_mode=None,
        )
    with pytest.raises(BotError, match="Esta pasta já pertence a outro bot."):
        store.insert_bot(
            conn, name="Outro", folder="/tmp/x-unique", project_id=first.project_id,
            mascot="A1", color=store.DEFAULT_COLOR, model=None, effort=None, permission_mode=None,
        )
    with pytest.raises(BotError, match="Projeto inexistente.") as raised:
        store.insert_bot(
            conn, name="Outro", folder="/tmp/y-unique", project_id=987654,
            mascot="A1", color=store.DEFAULT_COLOR, model=None, effort=None, permission_mode=None,
        )
    assert raised.value.code == "invalid_argument"


def test_name_key_race_is_a_bot_error(conn, monkeypatch):
    """Another writer takes the name between the check and the write."""
    first = make_bot(conn, "Revisor")
    second = make_bot(conn, "Outro")
    monkeypatch.setattr(store, "_name_in_use", lambda *args, **kwargs: False)
    with pytest.raises(BotError, match="Já existe outro bot com esse nome."):
        make_bot(conn, "revisor")
    with pytest.raises(BotError, match="Já existe outro bot com esse nome."):
        store.update_bot(conn, second.id, name=first.name)
    assert store.get_bot(conn, second.id).name == "Outro"


def test_bots_settings_roundtrip(conn, db_path):
    assert store.load_bots_settings(db_path) == store.BotsSettings(True, True, True)
    saved = store.save_bots_settings(conn, {"enabled": False})
    assert saved == store.BotsSettings(enabled=False, confirm_new_home=True, confirm_delete_automation=True)
    assert store.load_bots_settings(db_path) == saved
    with pytest.raises(ValueError, match="Configuração desconhecida: x."):
        store.save_bots_settings(conn, {"x": 1})
    with pytest.raises(ValueError, match="A opção precisa ser verdadeiro ou falso."):
        store.save_bots_settings(conn, {"enabled": "sim"})
    assert store.load_bots_settings(db_path) == saved
