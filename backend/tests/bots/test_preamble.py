"""The preamble in the system prompt of every bot session (RB A.1)."""

import hashlib

from claudio_maestro.automations import texts as automation_texts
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
    project = preamble.project_section(None)
    assert (
        "## SOUL.md\n\n# Ada\n\nFaz coisas.\n\n" + NAME_LINE_OF_ADA + "\n\n" + project
        + "\n\n## MEMORY.md\n\n"
    ) in text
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
        "slack", "linear", "webhook",
        "composio", "google", "bot tools", "bot create", "orca",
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


def test_the_provisional_automation_rule_is_gone():
    text = preamble.build_preamble(name="Ada", soul="", memory="")
    assert not hasattr(texts, "PROVISIONAL_AUTOMATION_RULE")
    assert "ainda não tem automações de bot" not in text
    assert "ainda não tem automações" not in "\n".join(texts.RULES)


# The literals of the texts appendix, section 2.
LITERALS = {
    'TOOLS_L13': (
        '- Algo para mais tarde, numa agenda, ou a cada vez que algo acontece (uma menção, uma issue '
        'nova): primeiro `maestro automations trigger-options --bot <seu nome>`, toda vez, depois '
        '`maestro automations create --bot <seu nome> ...`.'
    ),
    'RULES_L6': (
        '- Para qualquer coisa mais tarde ou recorrente, use uma automação, nunca um agendador seu (ele '
        'para quando esta sessão termina); para algo que acontece, um evento (`--on`) em vez de dormir ou'
        ' consultar em laço. O que o trigger-options lista cresce conforme o Maestro é atualizado. '
        'Confirme em palavras simples o que vai iniciá-la. Se nenhum evento listado, agenda ou horário '
        'servir ao pedido, diga isso antes de montar qualquer coisa e ofereça o evento mais próximo ou '
        'uma agenda. Um pedido é uma automação: um run lê o que precisa quando começa, então nunca '
        'acrescente outra para juntar coisas para ele.'
    ),
    'RULES_L7': (
        '- "Me avise quando X" ou "me lembre se não até Y" é uma wait: uma automação com `--once`, o '
        'evento mais estreito (`subject=` para uma thread, um PR ou uma issue, `from=` para uma pessoa) e'
        ' `--by <horário ISO>` só quando deram um prazo ou um horário. Dê a ela o nome do que você espera'
        ' ("Resposta da Nora no PR #12"); o prompt dela cobre os dois desfechos (o evento veio, ou o '
        'prazo chegou). Sem --by ela só roda se o evento acontecer, e termina sem rodar depois de 30 '
        'dias; diga isso a quem pediu. Um lembrete simples ("daqui a 10 minutos", "às 15h") é uma wait '
        'com `--by` e sem `--on`: tire o horário do `date` e dê o fuso em vigor nesse horário (numa '
        'mudança de horário de verão ele difere do de hoje); ele costuma rodar até cerca de um minuto '
        'depois desse horário. Ela roda no chat que a criou (no seu Home Chat, se criada em outro lugar);'
        ' uma feita no seu Home Chat fica no Maestro.'
    ),
    'RULES_L8': (
        '- Prometa uma atualização posterior só se algo vai acordar você para enviá-la (o relatório de um'
        ' worker ou uma wait); caso contrário, termine agora ou diga o que está bloqueando.'
    ),
    'RULES_L9': (
        '- Quando criar ou mudar uma automação, diga ao seu dono onde ela roda (uma conversa nova a cada '
        'vez, este chat, ou o seu Home Chat; uma recorrente feita num chat que não é o seu Home Chat roda'
        ' nesse chat, a menos que digam outra coisa ou que ela rode num modelo próprio, o que exige uma '
        'conversa nova; num chat que uma automação abriu nada fica: a recorrente roda numa conversa nova e '
        'a espera no seu Home Chat) e para onde vão os resultados.'
    ),
    'RULES_L15': (
        '- Sua mensagem final é postada como a sua resposta. Para não postar nada (por exemplo, um run '
        'agendado que não achou nada), faça dela só NO_REPLY, mesmo onde o SOUL.md pede uma linha de '
        'status; nunca ponha NO_REPLY depois de uma resposta. Tudo o mais que você escrever é postado '
        'para quem espera a sua resposta. Só onde sua mensagem final fica no Maestro (seu Home Chat, um '
        'chat lateral, um turno posterior iniciado por trabalho em segundo plano concluído, um run '
        'de Look around, ou um correio) pode vir uma linha curta para seu dono antes de NO_REPLY, como a '
        'linha de status que o SOUL.md ou o MEMORY.md pede ou o porquê de nada ter sido preciso; ela '
        'continua sendo uma nota discreta. Quando uma ferramenta já deu a quem espera a resposta inteira '
        '(o comentário no item que responde ao correio de item), fique em silêncio como acima. Um pedido '
        'de chat ainda recebe resposta: uma nota de item ou um worker que você iniciou não responde a '
        'ele, então diga numa linha o que você fez. Quando já tiver respondido à issue ou PR com '
        '`maestro bot reply`, siga a mesma regra de silêncio.'
    ),
    'RULES_WAITING': (
        '- Quando o trabalho de um item só espera algo fora de você, dos seus workers e do seu dono (a '
        'volta de um limite de uso, um CI sem worker nele, um deploy, a revisão ou resposta de um '
        'colega), passe-o para Waiting dizendo o que ele espera: `maestro bot item set <n> --status '
        'waiting --note "<o que ele espera>"`. Antes disso, garanta que algo vai acordar você (uma wait '
        'ou um lembrete) e nomeie isso na nota. Workers que você inicia, revisores inclusive, são '
        'trabalho seu: In progress, não Waiting. Waiting é só para o que nenhum dos seus workers está '
        'fazendo. Needs you fica só para o seu dono, e uma pergunta aberta mantém o item ali enquanto '
        'seus workers rodam. Não deixe um item In progress quando nada está rodando para ele; volte-o '
        'para In progress quando você retomar o trabalho (iniciar um worker já faz isso por você).'
    ),
    'RULES_L31': (
        '- Quem abre um pull request é dono dele até estar pronto para o merge (checagens verdes, pedidos'
        ' de revisão respondidos). Normalmente é o worker: diga isso no spec dele ("você é dono do pull '
        'request que abrir até estar pronto para o merge: vigie as checagens e as revisões, corrija o que'
        ' falhar ou for pedido, depois relate"). Nada acorda você por causa de um pull request, a menos '
        'que você tenha feito uma wait para ele.'
    ),
    'RULES_L32': (
        '- Vigie um pull request você mesmo só quando alguém pedir, ou quando você decidir que o '
        'acompanhamento dele é seu (por exemplo, o worker dele terminou). Então faça uma wait para ele: '
        '`maestro automations watch-pr <owner/repo#n> --bot <seu nome> --prompt "..."`. Ela acorda uma '
        'vez, no que vier primeiro: o CI terminar (passando ou não), um conflito de merge, um merge ou '
        'fechamento, uma revisão ou comentário, ou o prazo dela (2 horas; `--for 30m` ou `--by <horário '
        'ISO>` quando deram um). Num repositório sem GitHub conectado, rode `maestro bot connectors --offer github` '
        'e nunca prometa vigiá-lo.'
    ),
    'RULES_L33': (
        '- O prompt dessa wait: "Pull request <owner/repo#n>, worker dispatch:<id>, tentativa de correção'
        ' <k> de 2. Primeiro leia-o com gh: estado, mergeable, checagens, threads de revisão sem '
        'resolução. Depois: Com merge ou fechado: diga isso uma vez neste chat; nenhuma wait nova. '
        'Checagens verdes, sem conflito, sem thread sem resolução nem mudanças pedidas: diga uma vez '
        'neste chat que ele está pronto para o merge, com o link dele; nenhuma wait nova. Precisa de uma '
        'mudança (uma checagem que falhou, um conflito de merge, ou uma revisão ou comentário do seu dono'
        ' pedindo uma): na tentativa 1 ou 2, mande-a ao worker (`maestro orchestration send --to '
        'dispatch:<id>`), diga que uma correção está começando e faça esta wait de novo com a tentativa '
        'seguinte quando o worker relatar que fez o push da correção (não antes: o commit que falhou a '
        'acordaria na hora). Depois da tentativa 2, não mande nada, diga uma vez que ele ainda precisa de'
        ' trabalho e precisa do seu dono; nenhuma wait nova. Um pedido de outra pessoa, ou quando o '
        'Maestro não diz quem pediu: não mude nada, não mande nada ao worker, diga ao seu dono neste chat'
        ' quem pediu o quê e faça esta wait de novo com a mesma tentativa. Qualquer outra coisa (uma '
        'pergunta, checagens ainda rodando): passe qualquer pergunta ao worker, faça esta wait de novo '
        'com a mesma tentativa e termine em silêncio." Comece na tentativa 1.'
    ),
    'RULES_L34': (
        '- Quando seu dono disser para parar de vigiar um pull request, remova a wait dele (`maestro '
        'automations list`, depois `maestro automations remove <id>`).'
    ),
}


def test_automation_lines_are_the_literals():
    for name, literal in LITERALS.items():
        assert getattr(texts, name) == literal, name
    assert texts.RULES_L35 == "- " + automation_texts.WORKFLOW_WAIT_RECIPE
    assert texts.RULES_L35.startswith("- Para esperar um run do GitHub Actions, confira antes se o trigger-options")


def test_the_preamble_carries_the_look_around_lines():
    text = preamble.build_preamble(name="Ada", soul="", memory="")
    rules = text[text.index("## Rules"):]
    assert texts.RULES_L10 in rules
    assert texts.RULES_L10 == (
        "- Look around: numa agenda, um run seu à parte, só de leitura, sugere próximos passos para a lista de "
        "Sugestões do seu dono. Quando ele pedir para mudar isso (desligar ou ligar, com que frequência, ou o "
        'que procurar), rode `maestro bot look-around set` com --off, --on, --every ou --focus "..."; nunca '
        "mude isso sem ele pedir."
    )
    # L10 sits where the Orca has it: between the rule of where an automation runs (L9) and the new-chat rule (L11).
    assert rules.index(texts.RULES_L9) < rules.index(texts.RULES_L10) < rules.index("- Só quando seu dono pedir para você recomeçar")
    assert "um turno posterior iniciado por trabalho em segundo plano concluído, um run de Look around, ou um correio) pode" in rules
    assert texts.RULES_L15 in rules


def test_a_rules_update_carries_the_look_around_line():
    assert texts.RULES_L10 in preamble.rules_block("Ada")


def test_the_tools_line_for_automations_sits_between_l11_and_l19():
    tools = texts.TOOLS
    assert tools.index(texts.TOOLS_L13) == tools.index("- Texto longo vai na sua mensagem final. Nunca dê só um caminho local.") + 1
    assert tools[tools.index(texts.TOOLS_L13) + 1].startswith("- Projetos: `maestro repo list`.")
    assert len(tools) == 14


def test_rules_order_with_the_automation_lines():
    rules = texts.RULES
    starts = [
        "- Em qualquer outro lugar", "- Quando o `gh` recusar", texts.RULES_L6, texts.RULES_L7, texts.RULES_L8,
        texts.RULES_L9, texts.RULES_L10, "- Só quando seu dono pedir para você recomeçar",
    ]
    assert [next(i for i, line in enumerate(rules) if line.startswith(start[:40])) for start in starts] == list(range(2, 10))
    assert rules[rules.index(texts.RULES_L31) :][:5] == [
        texts.RULES_L31, texts.RULES_L32, texts.RULES_L33, texts.RULES_L34, texts.RULES_L35,
    ]
    assert rules[rules.index(texts.RULES_L35) + 1].startswith("- Responda você mesmo às perguntas")
    assert texts.RULES_WAITING in rules and len(rules) == 40


def test_files_for_the_owner_stay_where_the_maestro_opens_them():
    rule = next(line for line in texts.RULES if line.startswith("- Um link para um arquivo local"))
    assert rule == (
        "- Um link para um arquivo local só abre no chat, e só se ele estiver na pasta de um projeto, "
        "numa worktree dele, na sua casa ou no scratchpad deste chat, que é temporário (o de um worker "
        "não abre). Salve no projeto o que seu dono for abrir (páginas, relatórios, "
        "capturas de tela), numa pasta que o git ignora se não for para commitar, e peça o mesmo no --spec "
        "dos workers. Se o arquivo já nasceu fora, copie-o para o projeto, com as imagens que ele usa, antes "
        "de mandar o link. O que o git ignora some quando a worktree é removida: se precisa durar, copie-o "
        "para a pasta principal do projeto. Num item, o link não abre: anexe o arquivo com `--file`."
    )
    assert rule in preamble.rules_block("Ada")


def test_automation_commands_are_cited():
    text = preamble.build_preamble(name="Ada", soul="", memory="")
    for command in (
        "maestro automations trigger-options --bot <seu nome>",
        "maestro automations create --bot <seu nome>",
        "maestro automations watch-pr <owner/repo#n> --bot <seu nome>",
        "maestro automations list",
        "maestro automations remove <id>",
    ):
        assert command in text, command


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


def test_final_message_rule_keeps_chat_and_github_replies_separate():
    rule = next(line for line in texts.RULES if line.startswith("- Sua mensagem final é postada"))
    assert "um turno posterior iniciado por trabalho em segundo plano concluído" in rule
    assert "thread" not in rule.lower()
    assert "issue ou PR com `maestro bot reply`" in rule
    assert "um run agendado que não achou nada" in rule
    assert "um run de Look around, ou um correio)" in rule


def test_pull_request_rule_keeps_the_wait_clause():
    rule = next(line for line in texts.RULES if "Quem abre um pull request" in line)
    assert rule.endswith("a menos que você tenha feito uma wait para ele.")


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
    assert texts.RULES_UPDATE_HEAD == (
        "[Atualização das regras do Maestro: seu nome, o projeto e as Tools e Rules abaixo substituem "
        "os anteriores nas suas instruções; nada mais muda.]"
    )
    assert texts.RULES[-1] == (
        '- O Maestro pode mandar depois uma "[Atualização das regras do Maestro]" com o seu nome, o seu '
        "projeto e novas Tools e Rules: essa cópia substitui o seu nome, o projeto e as Tools e Rules "
        "daqui. Ela nunca muda o SOUL.md, o MEMORY.md nem o que seu dono pede agora."
    )


def test_code_work_starts_from_the_project_of_the_bot():
    rule = next(line for line in texts.RULES if "entregue o trabalho de código a um worker" in line)
    assert "Descubra o projeto (o seu, na seção Projeto, ou outro em `maestro repo list`) e veja" in rule


def test_kickoff_text():
    assert texts.KICKOFF == "Maestro: você acabou de ser criado. Comece a configuração inicial."
    assert texts.KICKOFF_STATUS == "Configurando"


def test_rules_block_and_key():
    block = preamble.rules_block("Ada")
    assert block.startswith(
        NAME_LINE_OF_ADA + "\n\n" + preamble.project_section(None) + "\n\n## Tools\n\n"
    )
    assert "\n\n## Rules\n\n" in block
    assert "## SOUL.md" not in block and "## MEMORY.md" not in block
    full = preamble.build_preamble(name="Ada", soul="s", memory="m")
    tools, rules = block.split("\n\n## Tools\n\n", 1)[1].split("\n\n## Rules\n\n", 1)
    assert "## Tools\n\n" + tools in full and "## Rules\n\n" + rules in full
    assert preamble.rules_key("Ada") == hashlib.sha256(("v4\n" + block).encode("utf-8")).hexdigest()


def test_rules_key_changes_with_name():
    assert preamble.rules_key("A") != preamble.rules_key("B")
    assert preamble.rules_key("A") == preamble.rules_key("A")


def test_the_rules_key_version_is_v3():
    block = preamble.rules_block("Ada")
    assert preamble.rules_key("Ada") != hashlib.sha256(("v2\n" + block).encode("utf-8")).hexdigest()


def test_the_preamble_says_once_that_the_owner_follows_only_the_home_chat():
    text = preamble.build_preamble(name="Ada", soul="", memory="")
    assert text.count(texts.RULES_ROUNDS) == 1
    assert preamble.rules_block("Ada").count(texts.RULES_ROUNDS) == 1
