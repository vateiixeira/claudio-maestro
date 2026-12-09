"""The preamble in the system prompt of every bot session (RB A.1)."""

import hashlib

from claudio_maestro.bots import preamble, texts

NAME_LINE_OF_ADA = "Seu nome é Ada. Se o SOUL.md chamar você de outro jeito, use Ada."


def _facts(count: int) -> str:
    return "\n".join(f"- 2026-01-02 Fato: item {i}" for i in range(count))


def test_order_of_sections():
    text = preamble.build_preamble(name="Ada", soul="# Ada\n\nFaz coisas.", memory="- 2026-01-02 Fato: x")
    opening = texts.OPENING.format(name="Ada")
    positions = [
        text.index(opening), text.index("## Tools"), text.index("## SOUL.md"),
        text.index(NAME_LINE_OF_ADA), text.index("## MEMORY.md"), text.index("## Rules"),
    ]
    assert positions == sorted(positions)
    assert text.startswith(opening + "\n\n## Tools\n\n")
    assert "## SOUL.md\n\n# Ada\n\nFaz coisas.\n\n" + NAME_LINE_OF_ADA + "\n\n## MEMORY.md\n\n" in text
    assert text.index(texts.MEMORY_LABEL) > text.index("## MEMORY.md")


def test_soul_is_trimmed_and_not_fenced():
    text = preamble.build_preamble(name="Ada", soul="\n\n  Minha alma.  \n\n", memory="")
    soul_block = text.split("## SOUL.md\n\n", 1)[1].split("\n\n" + NAME_LINE_OF_ADA, 1)[0]
    assert soul_block == "Minha alma."


def test_empty_soul():
    text = preamble.build_preamble(name="Ada", soul="", memory="")
    assert "## SOUL.md\n\n(vazio)" in text
    assert preamble.build_preamble(name="Ada", soul="  \n ", memory="") == text


def test_empty_memory():
    text = preamble.build_preamble(name="Ada", soul="x", memory="")
    assert "## MEMORY.md\n\n" + texts.MEMORY_LABEL + "\n<<<\n(vazio)\n>>>\n\n## Rules" in text


def test_memory_cap():
    text = preamble.build_preamble(name="Ada", soul="x", memory=_facts(205))
    memory = text.split("## MEMORY.md\n\n", 1)[1].split("\n\n## Rules", 1)[0]
    lines = memory.splitlines()
    assert lines[0] == texts.MEMORY_LABEL and lines[1] == "<<<"
    assert lines[-1] == ">>>"
    assert lines[-2] == "(5 linhas a mais no MEMORY.md não carregadas)"
    assert sum(1 for line in lines if line.startswith("- 2026-01-02")) == 200

    one = preamble.build_preamble(name="Ada", soul="x", memory=_facts(201))
    assert "\n(1 linha a mais no MEMORY.md não carregada)\n>>>" in one
    exact = preamble.build_preamble(name="Ada", soul="x", memory=_facts(200))
    assert "a mais no MEMORY.md" not in exact


def test_memory_cap_counts_lines():
    # the cut is at the first 200 lines, headings and blanks included (RB A.1.1)
    memory = "# Memória\n\n" + _facts(200)
    quoted = preamble.quoted_memory(memory)
    assert "(2 linhas a mais no MEMORY.md não carregadas)\n>>>" in quoted
    assert "# Memória" in quoted
    assert "- 2026-01-02 Fato: item 197" in quoted and "item 198" not in quoted


def test_memory_fence_grows():
    quoted = preamble.quoted_memory("- 2026-01-02 Fato: a >>>> b")
    assert quoted.endswith("\n>>>>>")
    assert quoted.startswith(texts.MEMORY_LABEL + "\n<<<\n")


def test_memory_fence_grows_with_the_omitted_line_present():
    quoted = preamble.quoted_memory("- 2026-01-02 Fato: z >>>>>> z\n" + _facts(200))
    assert "(1 linha a mais no MEMORY.md não carregada)\n>>>>>>>" in quoted
    assert quoted.endswith("\n>>>>>>>")


def test_no_cut_commands():
    text = preamble.build_preamble(name="Ada", soul="", memory="").lower()
    for word in (
        "slack", "linear", "connectors", "bot reply", "automations", "look-around", "webhook",
        "composio", "google", "--on ", "bot tools", "bot create", "orca",
    ):
        assert word not in text, word


def test_commands_are_maestro_commands():
    text = preamble.build_preamble(name="Ada", soul="", memory="")
    for command in (
        "maestro skills get bots", "maestro bot list", "maestro bot chats", "maestro bot work list",
        "maestro bot item list", "maestro bot item add", "maestro bot memory forget",
        "maestro orchestration send --to bot:<name> --chat <id> --type question",
        "maestro worktree ps --since 7d", "maestro repo list", "maestro orchestration worker-start",
    ):
        assert command in text, command


def test_provisional_automation_rule():
    rule = (
        "- Para algo mais tarde ou recorrente, diga ao seu dono que o Maestro ainda não tem "
        "automações de bot; nunca use um agendador seu (ele para quando esta sessão termina) "
        "nem fique esperando ou consultando em laço."
    )
    assert rule in preamble.build_preamble(name="Ada", soul="", memory="")
    assert rule in texts.RULES


def test_github_only_rules():
    text = "\n".join(texts.RULES)
    assert (
        "- Em qualquer outro lugar, faça o trabalho com a ferramenta do próprio serviço, como seu dono: "
        "GitHub com `gh`. Aprove, peça mudanças ou faça merge só quando seu dono pedir; "
        "uma revisão para outra pessoa é uma revisão de comentário."
    ) in text
    assert (
        "- Quando o `gh` recusar você como deslogado (mandar rodar `gh auth login`), diga ao seu dono "
        "essa uma linha; nunca contorne e nunca peça um token."
    ) in text


def test_tools_keep_the_short_forms():
    text = "\n".join(texts.TOOLS)
    assert "- Texto longo vai na sua mensagem final. Nunca dê só um caminho local." in texts.TOOLS
    assert "worktree ps --since 7d`." in text and "Take over" not in text and "assumir" not in text
    assert "(on a paired server" not in text and "servidor pareado" not in text


def test_final_message_rule_has_the_claude_variant_and_no_thread_places():
    rule = next(line for line in texts.RULES if line.startswith("- Sua mensagem final é postada"))
    assert "um turno posterior iniciado por trabalho em segundo plano concluído" in rule
    assert "thread" not in rule.lower()
    assert "bot reply" not in rule


def test_pull_request_rule_without_wait():
    rule = next(line for line in texts.RULES if "Quem abre um pull request" in line)
    assert "espera" not in rule.lower()


def test_status_rule_is_the_orchestration_one():
    rule = next(line for line in texts.RULES if "trabalho fora do seu propósito" in line.lower())
    assert texts.AGENT_STATUS_RULE in rule


def test_status_rule_line_ends_with_the_item_tail():
    rule = next(line for line in texts.RULES if line.startswith("- Para trabalho fora do seu propósito"))
    assert rule.endswith(texts.AGENT_STATUS_RULE + " " + texts.STATUS_RULE_TAIL)
    assert "O seu é o seu item (`maestro bot item comment <n>`)" in preamble.build_preamble(name="Ada", soul="", memory="")
    assert rule.endswith("nem se ofereça para mandá-lo como mensagem.")
    assert texts.STATUS_RULE_TAIL not in texts.AGENT_MAIL_PARAGRAPH


def test_rules_update_wording():
    assert texts.RULES_UPDATE_HEAD.startswith("[Atualização das regras do Maestro:")
    assert any('"[Atualização das regras do Maestro]"' in line for line in texts.RULES)


def test_kickoff_text():
    assert texts.KICKOFF == "Maestro: você acabou de ser criado. Comece a configuração inicial."
    assert texts.KICKOFF_STATUS == "Configurando"


def test_rules_block_and_key():
    block = preamble.rules_block("Ada")
    assert block.startswith(NAME_LINE_OF_ADA + "\n\n## Tools\n\n")
    assert "\n\n## Rules\n\n" in block
    assert "## SOUL.md" not in block and "## MEMORY.md" not in block
    full = preamble.build_preamble(name="Ada", soul="s", memory="m")
    tools, rules = block.split("\n\n## Tools\n\n", 1)[1].split("\n\n## Rules\n\n", 1)
    assert "## Tools\n\n" + tools in full and "## Rules\n\n" + rules in full
    assert preamble.rules_key("Ada") == hashlib.sha256(("v2\n" + block).encode("utf-8")).hexdigest()


def test_rules_key_changes_with_name():
    assert preamble.rules_key("A") != preamble.rules_key("B")
    assert preamble.rules_key("A") == preamble.rules_key("A")
