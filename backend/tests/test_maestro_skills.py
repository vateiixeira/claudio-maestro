"""The guides `maestro skills get` prints: the short guide, `--full` and one reference."""

import re

import pytest

from claudio_maestro.maestro_cli import skills

EXPECTED_REFERENCES = [
    "coordinator-loop",
    "messaging-and-gates",
    "parallel-start",
    "recovery-and-cleanup",
    "worker-teardown",
]

# Flags and words of the Orca that the Maestro does not have (SPEC "Fora do escopo").
FORBIDDEN = [
    "orca",
    "--on ",
    "--terminal",
    "--setup",
    "--retry-request",
    "--from ",
    "--environment",
    "--include-remote",
    "--takeover-legacy",
    "orchestration dispatch",
    "worktree ps",
    "paired",
]

# Every `maestro orchestration <command>` the guides cite must be one the CLI will have.
ORCHESTRATION_COMMANDS = {
    "run-create",
    "run-use",
    "run-current",
    "run-list",
    "run-show",
    "task-create",
    "task-list",
    "task-update",
    "deny",
    "approve",
    "worker-start",
    "worker-show",
    "worker-read",
    "worker-list",
    "worker-stop",
    "worker-abandon",
    "worker-release",
    "worker-keep-open",
    "send",
    "check",
    "inbox",
    "reply",
    "ask",
    "gate-create",
    "gate-resolve",
    "gate-list",
    "reset",
}


def _all_texts() -> dict[str, str]:
    texts = {
        "short": skills.load_skill("orchestration"),
        "full": skills.load_skill("orchestration", full=True),
        "stub": skills.load_stub("orchestration"),
    }
    for name in skills.reference_names("orchestration"):
        texts[f"reference:{name}"] = skills.load_skill("orchestration", reference=name)
    return texts


def test_skill_names_lists_the_skills():
    assert skills.skill_names() == ["automations", "bots", "orchestration"]


def test_short_and_full_guides_load():
    short = skills.load_skill("orchestration")
    full = skills.load_skill("orchestration", full=True)

    assert short.startswith("---\nname: orchestration\n")
    assert "maestro orchestration worker-start" in short
    assert "worker_done" in short
    assert "Referências incluídas" not in short
    assert full.startswith(short.rstrip())
    assert "Referências incluídas" in full
    assert len(full) > len(short)
    for name in EXPECTED_REFERENCES:
        assert f"<!-- bundled-reference: references/{name}.md -->" in full


def test_every_reference_loads_and_lists():
    assert skills.reference_names("orchestration") == EXPECTED_REFERENCES
    for name in EXPECTED_REFERENCES:
        text = skills.load_skill("orchestration", reference=name)
        assert text.startswith("# ")
        assert text in skills.load_skill("orchestration", full=True)


@pytest.mark.parametrize(
    "selector",
    ["coordinator-loop", "coordinator-loop.md", "references/coordinator-loop.md"],
)
def test_reference_accepts_the_published_spellings(selector):
    assert skills.load_skill("orchestration", reference=selector) == skills.load_skill(
        "orchestration", reference="coordinator-loop"
    )


def test_guide_table_cites_only_references_that_exist():
    short = skills.load_skill("orchestration")
    cited = set(re.findall(r"references/([a-z-]+)\.md", short))
    assert cited
    assert cited <= set(skills.reference_names("orchestration"))
    # Each shipped reference is reachable from the guide's own table.
    assert set(skills.reference_names("orchestration")) <= cited


def test_guides_never_mention_orca_or_out_of_scope_flags():
    for label, text in _all_texts().items():
        lowered = text.lower()
        for word in FORBIDDEN:
            assert word.lower() not in lowered, f"{label} cita {word!r}"


def test_guides_only_cite_orchestration_commands_the_cli_has():
    for label, text in _all_texts().items():
        cited = set(re.findall(r"maestro orchestration ([a-z]+(?:-[a-z]+)*)", text))
        assert cited <= ORCHESTRATION_COMMANDS, (
            f"{label}: {sorted(cited - ORCHESTRATION_COMMANDS)}"
        )


def test_guide_names_the_agents_of_the_maestro():
    short = skills.load_skill("orchestration")
    assert "--agent <agente>" in short
    for agent in ("`claude`", "`codex`", "`kimi`"):
        assert agent in short


def test_guide_warns_about_the_permission_mode_of_the_worker():
    """The worker inherits the mode of the account (never `plan`): with `auto` or `bypassPermissions` it never asks."""
    short = skills.load_skill("orchestration")
    assert "modo de permissão" in short
    assert "`plan`" in short and "`default`" in short
    assert "`auto`" in short and "`bypassPermissions`" in short


def test_stub_points_to_the_guide():
    stub = skills.load_stub("orchestration")
    assert stub.startswith("---\nname: maestro-orchestration\n")
    assert "maestro skills get orchestration" in stub
    assert "maestro skills get orchestration --reference references/<arquivo>.md" in stub
    assert "--references" in stub


def test_unknown_name_raises():
    with pytest.raises(KeyError):
        skills.load_skill("nao-existe")
    with pytest.raises(KeyError):
        skills.load_stub("nao-existe")
    with pytest.raises(KeyError):
        skills.reference_names("nao-existe")


def test_unknown_reference_raises():
    with pytest.raises(KeyError):
        skills.load_skill("orchestration", reference="nao-existe")
    with pytest.raises(KeyError):
        skills.load_skill("orchestration", reference="placement-and-remote")


def test_reference_cannot_walk_out_of_the_references_folder():
    for hostile in ["../guide", "references/../guide.md", "/etc/passwd", ""]:
        with pytest.raises(KeyError):
            skills.load_skill("orchestration", reference=hostile)


def test_full_and_reference_are_exclusive():
    with pytest.raises(ValueError):
        skills.load_skill("orchestration", full=True, reference="coordinator-loop")
