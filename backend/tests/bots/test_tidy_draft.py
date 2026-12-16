"""The draft of a tidy-up: its blocks, the eight checks against the MEMORY.md the run read, and the plan.

The example is the rendering of the reference (RA T 10.4), in Portuguese: eight facts, one pointer, one filed
pair, one replaced line and one moved line.
"""

from claudio_maestro.bots import memory, tidy_draft, tidy_texts
from claudio_maestro.bots.tidy_draft import Draft, Made, Plan, TidyRefusal

TODAY = "2026-12-11"
HEAD = f"# Memória\n{memory.MEMORY_INTRO}\n"

QUICK = '- 2026-12-03 O dono prefere respostas rápidas · from: Chat "x"'
THURSDAYS = "- 2026-11-02 O release sai às quintas"
FRIDAYS = '- 2026-12-02 O release sai às sextas · from: Chat "Release"'
STEP_1 = "- 2026-10-01 Passo 1 do release: rodar o check.sh"
STEP_2 = "- 2026-10-01 Passo 2 do release: subir a versão"
STAGING = "- 2026-09-01 Detalhe antigo do staging"
NEVER = "- Nunca dar push na main"
SHORT = "- 2026-12-01 O dono prefere respostas curtas"
POINTER = "- 2026-12-11 Passos de release e lições: memory/release.md"
TAG = "- 2026-12-11 Marcar os releases com v"

EXAMPLE_MEMORY = HEAD + "\n".join([SHORT, QUICK, THURSDAYS, FRIDAYS, STEP_1, STEP_2, STAGING, NEVER]) + "\n"
EXAMPLE_INDEX = HEAD + "\n".join([SHORT, FRIDAYS, POINTER, TAG, STAGING, NEVER]) + "\n"
EXAMPLE_TOPIC = ["# Passos de release e lições", STEP_1, STEP_2]


def reply(index: str, topics: dict[str, list[str]] | None = None, replaced: list[str] | None = None) -> str:
    parts = ["BEGIN MEMORY.md", index.rstrip("\n"), "END MEMORY.md"]
    for name, lines in (topics or {}).items():
        parts += [f"BEGIN memory/{name}.md", *lines, f"END memory/{name}.md"]
    if replaced is not None:
        parts += ["BEGIN REPLACED", *replaced, "END REPLACED"]
    return "\n".join(parts) + "\n"


def draft_of(index: str, topics=None, replaced=None) -> Draft:
    parsed = tidy_draft.parse(reply(index, topics, replaced))
    assert parsed is not None
    return parsed


def example_draft(index: str = EXAMPLE_INDEX) -> Draft:
    return draft_of(index, {"release": EXAMPLE_TOPIC}, [THURSDAYS])


def fact(n: int) -> str:
    return f"- 2026-01-{(n % 28) + 1:02d} fato {n}"


def memory_of(numbers) -> str:
    return "\n".join(fact(n) for n in numbers) + "\n"


def refusal(result) -> str:
    assert isinstance(result, TidyRefusal), result
    return result.code


def plan(result) -> Plan:
    assert isinstance(result, Plan), result
    return result


# --- The reference's example -------------------------------------------------------------------


def test_example_of_reference_applies():
    result = plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))

    assert result.index == EXAMPLE_INDEX
    assert result.topics == {"release": EXAMPLE_TOPIC}
    assert result.archive_lines(result.made, TODAY) == [
        f"{QUICK} · movida em {TODAY}",
        f"- 2026-11-02 ~~O release sai às quintas~~ · substituída em {TODAY}",
    ]
    assert result.summary == {
        "learned": ["Marcar os releases com v"],
        "replaced": ["O release sai às quintas"],
        "filed": [{"topic": "release", "count": 2}],
        "moved": 1,
        "merged": 0,
    }
    assert tidy_draft.change_count(result.summary) == 5


def test_archive_marks_come_from_the_texts():
    result = plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))

    moved, replaced = result.archive_lines(result.made, TODAY)
    assert moved == tidy_texts.ARCHIVE_MOVED.format(line=QUICK, today=TODAY)
    assert replaced == tidy_texts.ARCHIVE_REPLACED.format(
        date="2026-11-02 ", text="O release sai às quintas", today=TODAY
    )


def test_same_draft_with_staging_removed_is_too_many_removed():
    index = EXAMPLE_INDEX.replace(STAGING + "\n", "")

    result = tidy_draft.check(example_draft(index), EXAMPLE_MEMORY)

    assert refusal(result) == "tidyUpTooManyRemoved"
    assert result.text == tidy_texts.TIDY_FAILURES["tidyUpTooManyRemoved"]


def test_replaced_line_is_marked_in_the_archive():
    before = HEAD + "\n".join([SHORT, "- Sem data aqui", STAGING]) + "\n"
    index = HEAD + "\n".join([SHORT, "- Sem data aqui"]) + "\n"

    result = plan(tidy_draft.check(draft_of(index, None, [STAGING]), before))

    assert result.archive_lines(result.made, TODAY) == [f"- 2026-09-01 ~~Detalhe antigo do staging~~ · substituída em {TODAY}"]


# --- Reading the reply -------------------------------------------------------------------------


def test_prose_before_blocks_ignored():
    text = "Claro! Aqui está a arrumação.\n\n" + reply(EXAMPLE_INDEX) + "\nQualquer coisa me diga.\n"

    parsed = tidy_draft.parse(text)

    assert parsed is not None
    assert parsed.index == EXAMPLE_INDEX
    assert parsed.topics == {}
    assert parsed.replaced == []


def test_unclosed_block_dropped():
    text = f"BEGIN MEMORY.md\n{EXAMPLE_INDEX}END MEMORY.md\nBEGIN memory/release.md\n{STEP_1}\n"

    parsed = tidy_draft.parse(text)

    assert parsed is not None
    assert parsed.topics == {}


def test_no_memory_block_is_none():
    assert tidy_draft.parse("BEGIN memory/release.md\n- 2026-10-01 x\nEND memory/release.md\n") is None
    assert tidy_draft.parse("só prosa") is None
    assert tidy_draft.parse(f"BEGIN MEMORY.md\n{EXAMPLE_INDEX}") is None


def test_repeated_block_keeps_the_last():
    text = "BEGIN MEMORY.md\n- 2026-01-01 velho\nEND MEMORY.md\nBEGIN MEMORY.md\n- 2026-01-02 novo\nEND MEMORY.md\n"

    parsed = tidy_draft.parse(text)

    assert parsed is not None
    assert parsed.index == "- 2026-01-02 novo\n"


def test_markers_are_trimmed_and_blank_lines_of_topics_and_replaced_dropped():
    text = (
        "  BEGIN MEMORY.md  \n- 2026-01-02 novo   \n\n\nEND MEMORY.md\n"
        "BEGIN memory/lessons.md\n\n- 2026-01-02 a   \n\n- 2026-01-03 b\nEND memory/lessons.md\n"
        "BEGIN REPLACED\n- 2026-01-01 c\n\nEND REPLACED\n"
    )

    parsed = tidy_draft.parse(text)

    assert parsed is not None
    assert parsed.index == "- 2026-01-02 novo\n"  # the end of the whole block is trimmed
    assert parsed.topics == {"lessons": ["- 2026-01-02 a", "- 2026-01-03 b"]}
    assert parsed.replaced == ["- 2026-01-01 c"]


def test_a_begin_inside_a_block_is_text_of_that_block():
    text = "BEGIN MEMORY.md\n- 2026-01-02 a\nBEGIN REPLACED\n- 2026-01-03 b\nEND MEMORY.md\n"

    parsed = tidy_draft.parse(text)

    assert parsed is not None
    assert parsed.index == "- 2026-01-02 a\nBEGIN REPLACED\n- 2026-01-03 b\n"
    assert parsed.replaced == []


# --- The topic names ---------------------------------------------------------------------------


def test_archive_topic_is_bad_topic():
    draft = draft_of(EXAMPLE_MEMORY, {"archive": ["# Arquivo morto", STEP_1]})

    assert refusal(tidy_draft.check(draft, EXAMPLE_MEMORY)) == "tidyUpBadTopic"


def test_uppercase_topic_is_bad_topic():
    draft = draft_of(EXAMPLE_MEMORY, {"Release": [STEP_1]})

    assert refusal(tidy_draft.check(draft, EXAMPLE_MEMORY)) == "tidyUpBadTopic"


def test_topic_names_outside_the_pattern_are_bad_topics():
    for name in ["lições", "a/b", "-x", "x" * 41, "with space"]:
        draft = Draft(index=EXAMPLE_MEMORY, topics={name: [STEP_1]}, replaced=[])
        assert refusal(tidy_draft.check(draft, EXAMPLE_MEMORY)) == "tidyUpBadTopic", name
    draft = Draft(index=EXAMPLE_MEMORY, topics={"x" * 40: [], "0-a": []}, replaced=[])
    assert isinstance(tidy_draft.check(draft, EXAMPLE_MEMORY), Plan)


# --- The filed lines ---------------------------------------------------------------------------


def test_filed_line_not_in_memory_is_not_copied():
    topic = ["# Passos", STEP_1, "- 2026-10-01 Um fato que o MEMORY.md não tem"]

    result = tidy_draft.check(draft_of(EXAMPLE_INDEX, {"release": topic}), EXAMPLE_MEMORY)

    assert refusal(result) == "tidyUpNotCopied"


def test_a_title_is_only_allowed_on_the_first_line():
    topic = [STEP_1, "# Passos"]

    assert refusal(tidy_draft.check(draft_of(EXAMPLE_INDEX, {"release": topic}), EXAMPLE_MEMORY)) == "tidyUpNotCopied"


def test_a_filed_line_is_copied_in_the_exact_form_of_memory():
    # The draft changed the date and dropped the mark of the line it filed: the file takes the line as it was read.
    topic = ["- 2026-12-02 O release sai às sextas"]

    result = plan(tidy_draft.check(draft_of(EXAMPLE_MEMORY, {"release": topic}), EXAMPLE_MEMORY))

    assert result.topics == {"release": [FRIDAYS]}


def test_21_filed_lines_too_many():
    before = memory_of(range(30))
    index = memory_of(range(21, 30))
    topic = [fact(n) for n in range(21)]

    result = tidy_draft.check(draft_of(index, {"antigos": topic}), before)

    assert refusal(result) == "tidyUpTooManyFiled"
    assert result.text == tidy_texts.TIDY_FAILURES["tidyUpTooManyFiled"].format(max=20)


def test_20_filed_lines_pass():
    before = memory_of(range(30))
    index = memory_of(range(20, 30))
    topic = [fact(n) for n in range(20)]

    result = plan(tidy_draft.check(draft_of(index, {"antigos": topic}), before))

    assert result.summary["filed"] == [{"topic": "antigos", "count": 20}]
    assert result.summary["moved"] == 0


# --- Removed and added -------------------------------------------------------------------------


def test_a_fifth_may_be_removed_and_one_more_may_not():
    before = memory_of(range(10))

    assert isinstance(tidy_draft.check(draft_of(memory_of(range(2, 10))), before), Plan)
    assert refusal(tidy_draft.check(draft_of(memory_of(range(3, 10))), before)) == "tidyUpTooManyRemoved"


def test_over_the_target_more_may_be_removed():
    before = memory_of(range(100))

    # max(ceil(100 / 5), 100 - 60) = 40
    assert isinstance(tidy_draft.check(draft_of(memory_of(range(40, 100))), before), Plan)
    assert refusal(tidy_draft.check(draft_of(memory_of(range(41, 100))), before)) == "tidyUpTooManyRemoved"


def test_filed_lines_do_not_count_as_removed():
    before = memory_of(range(10))
    topic = [fact(n) for n in range(5)]

    result = plan(tidy_draft.check(draft_of(memory_of(range(5, 10)), {"antigos": topic}), before))

    assert result.summary["filed"] == [{"topic": "antigos", "count": 5}]


def test_7_added_without_removal_too_many_added():
    before = memory_of(range(10))
    new = [f"- 2026-12-11 novo {n}" for n in range(7)]

    result = tidy_draft.check(draft_of(before + "\n".join(new) + "\n"), before)

    assert refusal(result) == "tidyUpTooManyAdded"


def test_6_added_without_removal_pass():
    before = memory_of(range(10))
    new = [f"- 2026-12-11 novo {n}" for n in range(6)]

    result = plan(tidy_draft.check(draft_of(before + "\n".join(new) + "\n"), before))

    assert result.summary["learned"] == [f"novo {n}" for n in range(6)]


def test_removals_give_room_for_added():
    before = memory_of(range(10))
    new = [f"- 2026-12-11 novo {n}" for n in range(8)]

    result = tidy_draft.check(draft_of(memory_of(range(2, 10)) + "\n".join(new) + "\n"), before)

    assert isinstance(result, Plan)  # 8 added <= 2 removed + 6


def test_the_order_of_the_checks_is_the_documented_one():
    # Bad topic first, even with a line that was not copied and a draft that adds and removes too much.
    draft = Draft(index="- 2026-12-11 outro\n", topics={"archive": ["- 2026-01-01 que não existe"]}, replaced=[])
    assert refusal(tidy_draft.check(draft, memory_of(range(10)))) == "tidyUpBadTopic"
    # Not copied before too many filed.
    topic = [f"- 2026-01-01 que não existe {n}" for n in range(25)]
    draft = Draft(index="- 2026-12-11 outro\n", topics={"x": topic}, replaced=[])
    assert refusal(tidy_draft.check(draft, memory_of(range(10)))) == "tidyUpNotCopied"
    # Too many removed before too many added.
    new = "".join(f"- 2026-12-11 novo {n}\n" for n in range(20))
    assert refusal(tidy_draft.check(draft_of(new), memory_of(range(10)))) == "tidyUpTooManyRemoved"


# --- The line cap ------------------------------------------------------------------------------


def test_over_200_and_not_shorter_too_long():
    before = memory_of(range(280))
    index = memory_of([*range(279), 999])

    result = tidy_draft.check(draft_of(index), before)

    assert refusal(result) == "tidyUpTooLong"
    assert result.text == tidy_texts.TIDY_FAILURES["tidyUpTooLong"].format(max=200)


def test_over_200_but_shorter_passes():
    before = memory_of(range(280))

    result = plan(tidy_draft.check(draft_of(memory_of(range(260))), before))

    assert len(result.index.splitlines()) == 260


def test_over_200_shortened_only_by_undated_lines_is_too_long():
    # The undated lines stay whatever the draft says, so the file does not get shorter.
    before = "".join(f"- nota {n}\n" for n in range(280))
    index = "".join(f"- nota {n}\n" for n in range(20, 280))

    assert refusal(tidy_draft.check(draft_of(index), before)) == "tidyUpTooLong"


def test_each_repeated_fact_is_kept_once():
    twice = memory_of([*range(140), *range(140)])

    result = plan(tidy_draft.check(draft_of(memory_of(range(140))), twice))

    assert len(result.index.splitlines()) == 140
    assert result.index == memory_of(range(140))
    assert result.summary["merged"] == 140


def test_a_repeated_fact_takes_the_form_of_the_draft_at_the_first_place():
    before = "- 2026-01-05 mesmo fato\n- 2026-01-01 outro\n- 2026-01-02 mesmo fato · from: Chat \"a\"\n"
    index = "- 2026-01-01 mesmo fato\n- 2026-01-01 outro\n"

    result = plan(tidy_draft.check(draft_of(index), before))

    assert result.index == "- 2026-01-01 mesmo fato\n- 2026-01-01 outro\n"
    assert result.summary["merged"] == 1
    assert result.summary["moved"] == 0
    assert result.archive_lines(result.made, TODAY) == []


# --- Undated lines and secrets -----------------------------------------------------------------


def test_undated_line_never_removed():
    before = HEAD + "\n".join([SHORT, NEVER, STAGING]) + "\n"
    index = HEAD + "\n".join([SHORT, STAGING]) + "\n"

    result = plan(tidy_draft.check(draft_of(index), before))

    assert result.index == before
    assert result.summary["moved"] == 0
    assert result.archive_lines(result.made, TODAY) == []


def test_the_undated_line_does_not_count_against_the_limit():
    # Ten facts, two of them undated: dropping both undated ones removes nothing.
    before = "- nota a\n- nota b\n" + memory_of(range(8))

    result = plan(tidy_draft.check(draft_of(memory_of(range(8))), before))

    assert result.index == before


def test_new_secret_line_dropped_silently():
    secret = "- 2026-12-11 a chave é sk-ant-api03-abcdefghijklmnop1234"
    before = memory_of(range(5))

    result = plan(tidy_draft.check(draft_of(before + secret + "\n- 2026-12-11 fato novo\n"), before))

    assert "sk-ant" not in result.index
    assert result.index == before + "- 2026-12-11 fato novo\n"
    assert result.summary["learned"] == ["fato novo"]


def test_a_secret_the_memory_already_had_is_not_touched():
    secret = "- 2026-12-11 a chave é sk-ant-api03-abcdefghijklmnop1234"
    before = memory_of(range(5)) + secret + "\n"

    result = plan(tidy_draft.check(draft_of(before), before))

    assert result.index == before


# --- Where new lines go, and other lines of the file --------------------------------------------


def test_non_fact_lines_of_the_file_stay_where_they_are():
    before = "# Memória\n\n## Pessoas\n- 2026-01-01 Ana\n\n| a | b |\n- 2026-01-02 Bia\n"
    index = "# Outro título\n- 2026-01-01 Ana\n- 2026-01-02 Bia\n- 2026-12-11 Caio\n"

    result = plan(tidy_draft.check(draft_of(index), before))

    assert result.index == "# Memória\n\n## Pessoas\n- 2026-01-01 Ana\n\n| a | b |\n- 2026-01-02 Bia\n- 2026-12-11 Caio\n"


def test_a_new_fact_goes_after_the_line_it_followed_in_the_draft():
    before = "- 2026-01-01 a\n- 2026-01-02 b\n- 2026-01-03 c\n"
    index = "- 2026-01-01 a\n- 2026-12-11 novo\n- 2026-01-02 b\n- 2026-01-03 c\n"

    assert plan(tidy_draft.check(draft_of(index), before)).index == index


def test_a_new_fact_at_the_top_goes_to_the_top():
    before = "- 2026-01-01 a\n"
    index = "- 2026-12-11 novo\n- 2026-01-01 a\n"

    assert plan(tidy_draft.check(draft_of(index), before)).index == index


def test_a_new_fact_is_never_put_inside_a_code_block():
    before = "- 2026-01-01 a\n```\n- 2026-01-02 dentro\n```\n"
    index = "- 2026-01-01 a\n- 2026-12-11 novo\n```\n- 2026-01-02 dentro\n```\n"

    result = plan(tidy_draft.check(draft_of(index), before))

    assert result.index == "- 2026-01-01 a\n- 2026-12-11 novo\n```\n- 2026-01-02 dentro\n```\n"


def test_the_line_key_ignores_marker_date_and_origin():
    before = '- 2026-01-01 mesmo fato · from: Chat "a"\n- 2026-01-02 outro\n'
    index = "* 2026-02-01 mesmo   fato\n- 2026-01-02 outro\n"

    result = plan(tidy_draft.check(draft_of(index), before))

    assert result.index == before
    assert result.summary == {"learned": [], "replaced": [], "filed": [], "moved": 0, "merged": 0}


# --- The plan applied to the file as it is now --------------------------------------------------


def test_index_for_the_same_file_is_the_index():
    result = plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))

    made = result.index_for(EXAMPLE_MEMORY)

    assert isinstance(made, Made)
    assert made.text == EXAMPLE_INDEX


def test_index_for_a_file_that_lost_a_line_is_changed():
    result = plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))
    now = EXAMPLE_MEMORY.replace(THURSDAYS + "\n", "")

    refused = result.index_for(now)

    assert isinstance(refused, TidyRefusal)
    assert refused.code == "tidyUpChanged"
    assert refused.text == tidy_texts.TIDY_FAILURES["tidyUpChanged"]


def test_index_for_a_file_with_new_lines_keeps_them():
    result = plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))
    now = EXAMPLE_MEMORY.replace(SHORT + "\n", SHORT + "\n- 2026-12-11 algo que um chat escreveu\n")

    made = result.index_for(now)

    assert isinstance(made, Made)
    assert "algo que um chat escreveu" in made.text
    assert POINTER in made.text
    assert QUICK not in made.text


def test_index_for_a_file_that_grew_past_the_cap_is_too_long():
    before = memory_of(range(10))
    result = plan(tidy_draft.check(draft_of(before + "- 2026-12-11 novo\n"), before))
    now = memory_of(range(205))

    refused = result.index_for(now)

    assert isinstance(refused, TidyRefusal)
    assert refused.code == "tidyUpTooLong"


def test_index_for_a_file_over_the_cap_that_gets_no_longer_passes():
    before = memory_of(range(10))
    result = plan(tidy_draft.check(draft_of(memory_of(range(1, 10)) + "- 2026-12-11 novo\n"), before))
    now = memory_of(range(205))  # the draft takes out fact 0 and puts one in: the same size

    assert isinstance(result.index_for(now), Made)


def test_the_summary_of_what_the_file_really_did():
    result = plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))
    now = EXAMPLE_MEMORY.replace(SHORT + "\n", SHORT + "\n- 2026-12-11 algo que um chat escreveu\n")
    made = result.index_for(now)
    assert isinstance(made, Made)

    same = tidy_draft.summary_of(result, written={"release": 2}, made=made)
    # The topic already had its lines, so nothing was written: the lines MEMORY.md gave up still count.
    already = tidy_draft.summary_of(result, written={}, made=made)

    assert same == result.summary
    assert already == result.summary


def test_the_archive_takes_the_lines_the_write_really_removes_from_the_current_file():
    # A chat wrote another copy (another date) of a fact the plan takes out: both copies are gone, both archived.
    result = plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))
    copy = "- 2026-12-10 O dono prefere respostas rápidas"
    now = EXAMPLE_MEMORY.replace(SHORT + "\n", SHORT + "\n" + copy + "\n")
    made = result.index_for(now)
    assert isinstance(made, Made)

    lines = result.archive_lines(made, TODAY)

    assert lines == [
        f"{copy} · movida em {TODAY}",
        f"{QUICK} · movida em {TODAY}",
        f"- 2026-11-02 ~~O release sai às quintas~~ · substituída em {TODAY}",
    ]
    assert tidy_draft.summary_of(result, written={"release": 2}, made=made)["moved"] == 2


def test_a_line_the_plan_takes_out_that_is_gone_from_the_current_file_is_refused():
    result = plan(tidy_draft.check(example_draft(), EXAMPLE_MEMORY))

    assert isinstance(result.index_for(EXAMPLE_MEMORY.replace(QUICK + "\n", "")), TidyRefusal)


# --- The key follows the Orca ------------------------------------------------------------------


def test_the_key_keeps_the_case():
    before = "- 2026-01-01 Use API v2\n- 2026-01-02 use api V2\n"

    result = plan(tidy_draft.check(draft_of(before), before))

    assert result.index == before
    assert result.summary["merged"] == 0


def test_the_mark_of_origin_is_cut_at_the_last_exact_separator():
    before = "- 2026-01-01 a · from: b · from: Chat\n- 2026-01-02 a · from: Chat\n"

    result = plan(tidy_draft.check(draft_of(before), before))

    assert result.index == before  # "a · from: b" and "a" are two facts
    assert result.summary["merged"] == 0
    merged = plan(tidy_draft.check(draft_of("- 2026-01-01 a\n"), "- 2026-01-01 a · from: Chat 1\n- 2026-01-02 a · from: Chat 2\n"))
    assert merged.index == "- 2026-01-01 a\n"
    assert merged.summary["merged"] == 1


def test_a_lookalike_of_the_separator_is_part_of_the_fact():
    before = "- 2026-01-01 fato ·from: chat says X\n- 2026-01-02 fato ·from: chat says Y\n"

    result = plan(tidy_draft.check(draft_of(before), before))

    assert result.index == before
    assert result.summary["merged"] == 0


def test_the_facts_are_counted_without_splitting_on_other_line_breaks():
    # One fact holds ten U+2028: `str.splitlines` would count eleven facts for it and widen the limit.
    odd = "- 2026-01-01 fato\u2028" + "\u2028".join("x" * 10)
    before = odd + "\n" + memory_of(range(9))  # ten facts: a fifth is two

    assert isinstance(tidy_draft.check(draft_of(odd + "\n" + memory_of(range(2, 9))), before), Plan)
    refused = tidy_draft.check(draft_of(odd + "\n" + memory_of(range(3, 9))), before)

    assert refusal(refused) == "tidyUpTooManyRemoved"


def test_title_and_20_lines_is_too_many_filed():
    before = memory_of(range(30))
    topic = ["# Antigos", *[fact(n) for n in range(20)]]

    result = tidy_draft.check(draft_of(memory_of(range(20, 30)), {"antigos": topic}), before)

    assert refusal(result) == "tidyUpTooManyFiled"


def test_the_words_of_a_replaced_fact_keep_their_spaces():
    line = "- 2026-11-02 O release   sai  às quintas"
    before = HEAD + "\n".join([SHORT, line, STAGING]) + "\n"
    index = HEAD + "\n".join([SHORT, STAGING]) + "\n"

    result = plan(tidy_draft.check(draft_of(index, None, [line]), before))

    assert result.archive_lines(result.made, TODAY) == [
        f"- 2026-11-02 ~~O release   sai  às quintas~~ · substituída em {TODAY}"
    ]
    assert result.summary["replaced"] == ["O release   sai  às quintas"]


def test_change_count_adds_everything_up():
    summary = {
        "learned": ["a", "b"],
        "replaced": ["c"],
        "filed": [{"topic": "x", "count": 3}, {"topic": "y", "count": 4}],
        "moved": 5,
        "merged": 6,
    }

    assert tidy_draft.change_count(summary) == 2 + 1 + 7 + 5 + 6
