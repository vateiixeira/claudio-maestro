import json
import os
import re
import stat
from pathlib import Path

import pytest

from claudio_maestro.bots import home as bot_home
from claudio_maestro.bots.errors import BotError


def _make(tmp_path: Path, name: str = "Ana", soul: str | None = None) -> Path:
    root = bot_home.bots_root(tmp_path)
    path = bot_home.create_home(root, "ana-1a2b", name=name, soul=soul)
    bot_home.ensure_home(path, bot_id="bot-1", name=name, mascot="fox", color="#ff8800")
    return path


def _skill(home: Path, folder: str, body: str) -> Path:
    path = home / "skills" / folder
    path.mkdir(parents=True)
    (path / "SKILL.md").write_text(body, encoding="utf-8")
    return path


def test_bots_root(tmp_path: Path) -> None:
    assert bot_home.BOTS_DIRNAME == "bots"
    assert bot_home.bots_root(tmp_path) == tmp_path / "bots"


def test_create_home_seeds_and_generates(tmp_path: Path) -> None:
    home = _make(tmp_path)

    assert (home / "SOUL.md").read_text(encoding="utf-8") == bot_home.STARTER_SOUL.format(name="Ana")
    assert (home / "MEMORY.md").read_text(encoding="utf-8") == bot_home.MEMORY_SEED
    assert (home / "memory").is_dir()
    assert (home / "CLAUDE.md").read_text(encoding="utf-8") == "@AGENTS.md\n"
    agents = (home / "AGENTS.md").read_text(encoding="utf-8")
    assert agents.startswith("# Ana\n\nVocê é Ana, um bot que roda no Maestro. Esta pasta é a sua casa.\n")
    assert agents.endswith(
        "O Maestro escreve este arquivo, o CLAUDE.md e o bot.json; mudanças neles são substituídas.\n"
    )
    raw = (home / "bot.json").read_text(encoding="utf-8")
    assert raw.endswith("\n")
    assert json.loads(raw) == {"id": "bot-1", "name": "Ana", "mascot": "fox", "color": "#ff8800"}
    assert raw == json.dumps(json.loads(raw), indent=2, ensure_ascii=False) + "\n"
    assert stat.S_IMODE(home.stat().st_mode) == 0o700


def test_create_home_with_identity_soul(tmp_path: Path) -> None:
    root = bot_home.bots_root(tmp_path)
    home = bot_home.create_home(root, "rev-0000", name="Rev", soul="Revisa PRs.")
    assert (home / "SOUL.md").read_text(encoding="utf-8") == "# Rev\n\nRevisa PRs.\n"


def test_create_home_strips_trailing_newlines_of_identity(tmp_path: Path) -> None:
    root = bot_home.bots_root(tmp_path)
    home = bot_home.create_home(root, "rev-0000", name="Rev", soul="Revisa PRs.\n\n")
    assert (home / "SOUL.md").read_text(encoding="utf-8") == "# Rev\n\nRevisa PRs.\n"


def test_create_home_refuses_existing_folder(tmp_path: Path) -> None:
    root = bot_home.bots_root(tmp_path)
    bot_home.create_home(root, "ana-1a2b", name="Ana", soul=None)
    with pytest.raises(BotError) as info:
        bot_home.create_home(root, "ana-1a2b", name="Outra", soul=None)
    assert info.value.code == "bot_folder_exists"


@pytest.mark.parametrize("folder", ["", ".", "..", "a/b", "../x", "/abs", "a\\b"])
def test_create_home_refuses_unsafe_folder(tmp_path: Path, folder: str) -> None:
    root = bot_home.bots_root(tmp_path)
    with pytest.raises(BotError) as info:
        bot_home.create_home(root, folder, name="Ana", soul=None)
    assert info.value.code == "invalid_argument"
    assert not (tmp_path / "x").exists()


def test_seeds_are_never_overwritten(tmp_path: Path) -> None:
    home = _make(tmp_path)
    (home / "SOUL.md").write_text("# Ana\n\nMinha alma.\n", encoding="utf-8")
    (home / "MEMORY.md").write_text("- fato\n", encoding="utf-8")
    (home / "AGENTS.md").write_text("editado", encoding="utf-8")
    (home / "CLAUDE.md").write_text("editado", encoding="utf-8")
    (home / "bot.json").write_text("{}", encoding="utf-8")

    bot_home.ensure_home(home, bot_id="bot-1", name="Ana", mascot="fox", color="#ff8800")

    assert (home / "SOUL.md").read_text(encoding="utf-8") == "# Ana\n\nMinha alma.\n"
    assert (home / "MEMORY.md").read_text(encoding="utf-8") == "- fato\n"
    assert "Você é Ana" in (home / "AGENTS.md").read_text(encoding="utf-8")
    assert (home / "CLAUDE.md").read_text(encoding="utf-8") == "@AGENTS.md\n"
    assert json.loads((home / "bot.json").read_text(encoding="utf-8"))["id"] == "bot-1"


def test_ensure_home_regenerates_after_rename(tmp_path: Path) -> None:
    home = _make(tmp_path)
    bot_home.ensure_home(home, bot_id="bot-1", name="Beta", mascot="fox", color="#ff8800")
    assert (home / "AGENTS.md").read_text(encoding="utf-8").startswith("# Beta\n")
    assert json.loads((home / "bot.json").read_text(encoding="utf-8"))["name"] == "Beta"


def test_ensure_home_refuses_broken_memory_link(tmp_path: Path) -> None:
    home = _make(tmp_path)
    (home / "memory").rmdir()
    (home / "memory").symlink_to(tmp_path / "nowhere")

    with pytest.raises(BotError) as info:
        bot_home.ensure_home(home, bot_id="bot-1", name="Ana", mascot="fox", color="#ff8800")
    assert info.value.code == "invalid_argument"


def test_ensure_home_refuses_memory_file(tmp_path: Path) -> None:
    home = _make(tmp_path)
    (home / "memory").rmdir()
    (home / "memory").write_text("x", encoding="utf-8")

    with pytest.raises(BotError):
        bot_home.ensure_home(home, bot_id="bot-1", name="Ana", mascot="fox", color="#ff8800")


def test_private_folders_are_0700(tmp_path: Path) -> None:
    home = _make(tmp_path)
    _skill(home, "rev", "---\nname: rev\ndescription: x\n---\n")
    bot_home.link_skills(home)

    for folder in (home / "memory", home / ".claude", home / ".claude" / "skills"):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_ensure_home_does_not_write_through_symlink(tmp_path: Path) -> None:
    home = _make(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("fora", encoding="utf-8")
    (home / "AGENTS.md").unlink()
    (home / "AGENTS.md").symlink_to(outside)

    bot_home.ensure_home(home, bot_id="bot-1", name="Ana", mascot="fox", color="#ff8800")

    assert outside.read_text(encoding="utf-8") == "fora"
    assert not (home / "AGENTS.md").is_symlink()
    assert "Você é Ana" in (home / "AGENTS.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("raw", ["Ana/../x", "..", "🙂", "  ", "Revisão de PRs", "a" * 200])
def test_folder_name_is_safe(raw: str) -> None:
    result = bot_home.folder_name(raw)
    assert re.fullmatch(r"[a-z0-9-]{1,40}-[0-9a-f]{4}", result)
    assert ".." not in result and "/" not in result


def test_folder_name_slug() -> None:
    assert bot_home.folder_name("Revisão de PRs").startswith("revisao-de-prs-")
    assert bot_home.folder_name("🙂").startswith("bot-")
    assert bot_home.folder_name("  ").startswith("bot-")
    assert len({bot_home.folder_name("x") for _ in range(50)}) > 1


def test_link_skills_creates_relative_links(tmp_path: Path) -> None:
    home = _make(tmp_path)
    _skill(home, "rev", "---\nname: rev\ndescription: x\n---\n# Rev\n")

    assert bot_home.link_skills(home) == ["rev"]

    link = home / ".claude" / "skills" / "rev"
    assert link.is_symlink()
    assert not os.path.isabs(os.readlink(link))
    assert link.resolve() == (home / "skills" / "rev").resolve()
    assert bot_home.link_skills(home) == []


def test_link_skills_without_skills_folder(tmp_path: Path) -> None:
    home = _make(tmp_path)
    assert bot_home.link_skills(home) == []


def test_link_skills_skips_unsafe(tmp_path: Path) -> None:
    home = _make(tmp_path)
    outside = tmp_path / "outside-skill"
    outside.mkdir()
    (outside / "SKILL.md").write_text("---\nname: mal\ndescription: x\n---\n", encoding="utf-8")
    (home / "skills").mkdir()
    (home / "skills" / "mal").symlink_to(outside)
    _skill(home, "bad name", "---\nname: bad name\ndescription: x\n---\n")
    _skill(home, ".hidden", "---\nname: hidden\ndescription: x\n---\n")
    (home / "skills" / "sem").mkdir()
    _skill(home, "nodesc", "---\nname: nodesc\n---\n")
    _skill(home, "emptydesc", "---\nname: emptydesc\ndescription:\n---\n")
    _skill(home, "nofront", "# sem frontmatter\nname: nofront\ndescription: x\n")
    _skill(home, "rev", "---\nname: rev\ndescription: x\n---\n")
    existing = home / ".claude" / "skills" / "rev"
    existing.mkdir(parents=True)
    (existing / "mine.txt").write_text("meu", encoding="utf-8")

    assert bot_home.link_skills(home) == []

    names = sorted(p.name for p in (home / ".claude" / "skills").iterdir())
    assert names == ["rev"]
    assert not existing.is_symlink()
    assert (existing / "mine.txt").read_text(encoding="utf-8") == "meu"


def test_link_skills_uses_folder_name_not_declared_name(tmp_path: Path) -> None:
    home = _make(tmp_path)
    _skill(home, "my-skill", "---\nname: My Skill\ndescription: x\n---\n")
    _skill(home, "odd", "---\nname: ../fora\ndescription: x\n---\n")

    assert bot_home.link_skills(home) == ["my-skill", "odd"]

    skills_dir = home / ".claude" / "skills"
    assert sorted(p.name for p in skills_dir.iterdir()) == ["my-skill", "odd"]
    assert not (home / ".claude" / "fora").exists()
    assert (skills_dir / "odd").resolve() == (home / "skills" / "odd").resolve()


def test_link_skills_skips_symlinked_skill_file(tmp_path: Path) -> None:
    home = _make(tmp_path)
    real = tmp_path / "real.md"
    real.write_text("---\nname: rev\ndescription: x\n---\n", encoding="utf-8")
    (home / "skills" / "rev").mkdir(parents=True)
    (home / "skills" / "rev" / "SKILL.md").symlink_to(real)
    assert bot_home.link_skills(home) == []


def test_link_skills_refuses_claude_dir_outside_home(tmp_path: Path) -> None:
    home = _make(tmp_path)
    _skill(home, "rev", "---\nname: rev\ndescription: x\n---\n")
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (home / ".claude").symlink_to(outside)

    assert bot_home.link_skills(home) == []
    assert list(outside.iterdir()) == []


def test_link_skills_quoted_frontmatter_values(tmp_path: Path) -> None:
    home = _make(tmp_path)
    _skill(home, "rev", "---\nname: \"rev\"\ndescription: 'Revisa PRs'\n---\n")
    assert bot_home.link_skills(home) == ["rev"]


def test_read_soul_and_memory(tmp_path: Path) -> None:
    home = _make(tmp_path)
    assert bot_home.read_soul(home).startswith("# Ana")
    assert bot_home.read_memory(home) == bot_home.MEMORY_SEED
    (home / "SOUL.md").unlink()
    (home / "MEMORY.md").unlink()
    assert bot_home.read_soul(home) == ""
    assert bot_home.read_memory(home) == ""


def test_read_soul_refuses_symlink_outside_home(tmp_path: Path) -> None:
    home = _make(tmp_path)
    secret = tmp_path / "secret.txt"
    secret.write_text("segredo", encoding="utf-8")
    (home / "SOUL.md").unlink()
    (home / "SOUL.md").symlink_to(secret)
    assert bot_home.read_soul(home) == ""


def test_soul_description() -> None:
    soul = "# Ana\n\nRevisa PRs\ncom cuidado.\n\nOutro parágrafo.\n"
    assert bot_home.soul_description(soul) == "Revisa PRs com cuidado."
    assert bot_home.soul_description("# Só título\n") is None
    assert bot_home.soul_description("") is None
    assert bot_home.soul_description(bot_home.STARTER_SOUL.format(name="Ana")) is None
    assert bot_home.soul_description("# Ana\n\n## Como trabalho\n\nTexto.\n") == "Texto."
