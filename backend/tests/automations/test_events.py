"""The model of `--on` (reference E 2.3, 8.1, 7): the syntax and its refusals, the refusal of every rule for a bot
without GitHub (SPEC 3, decision 1), `trigger-options` and the refusal of `watch-pr`."""

import pytest

from claudio_maestro.automations import events, texts
from claudio_maestro.bots.errors import BotError

# --- parse_rule: the rules that parse ------------------------------------------------------------------------


def test_a_subject_rule_has_the_stable_id_of_the_reference():
    rule = events.parse_rule("github.ci_failed subject=stablyai/orca#482")
    assert rule == {"id": "on-6cac12aac91221b9", "source": "github", "event": "ci_failed", "subject": "stablyai/orca#482"}


def test_a_workflow_rule_takes_its_repo_from_the_link():
    rule = events.parse_rule(
        'github.workflow_finished run=https://github.com/a/b/actions/runs/123 contains="[conclusion=failure]"'
    )
    assert rule == {
        "id": "on-1c1596f921e60e66", "source": "github", "event": "workflow_finished", "in": ["a/b"],
        "textContains": "[conclusion=failure]", "run": "123",
    }


def test_people_are_sorted_and_the_owner_word_is_a_flag():
    rule = events.parse_rule("github.pr_opened in=b/a,A/B from=me,@dana except=bot2,bot1")
    assert rule["in"] == ["a/b", "b/a"]
    assert rule["from"] == ["@dana"] and rule["fromOwner"] is True and rule["exceptFrom"] == ["bot1", "bot2"]
    assert events.parse_rule("github.pr_opened from=@ME")["fromOwner"] is True


def test_the_same_text_is_the_same_id_and_a_filter_changes_it():
    first = events.parse_rule("github.comment in=a/b")
    assert events.parse_rule("github.comment   in=a/b")["id"] == first["id"]
    assert events.parse_rule("github.comment in=a/c")["id"] != first["id"]
    assert events.parse_rule("github.labeled label=Bug")["label"] == "Bug"


def test_a_quoted_value_keeps_spaces_and_escapes():
    rule = events.parse_rule(r'github.comment contains="two words \"quoted\" and \\"')
    assert rule["textContains"] == 'two words "quoted" and \\'


# --- parse_rule: the refusals ---------------------------------------------------------------------------------


@pytest.mark.parametrize("spec,expected", [
    ("", texts.ON_NO_HEAD.format(spec="")),
    ("in=a/b", texts.ON_UNKNOWN_EVENT.format(head="in=a/b")),
    ('contains="x" github.comment', texts.ON_NO_HEAD.format(spec='contains="x" github.comment')),
    ("slack.mentioned", texts.ON_UNKNOWN_EVENT.format(head="slack.mentioned")),
    ("github.nothing", texts.ON_UNKNOWN_EVENT.format(head="github.nothing")),
    ("github.comment in", texts.ON_FILTER_NO_EQUALS.format(word="in", spec="github.comment in")),
    ("github.comment project=x", texts.ON_FILTER_UNKNOWN.format(
        written="project=x", spec="github.comment project=x")),
    ("github.comment on=mine", texts.ON_FILTER_UNKNOWN.format(written="on=mine", spec="github.comment on=mine")),
    ("github.comment in=a/b in=c/d", texts.ON_ONE_VALUE.format(spec="github.comment in=a/b in=c/d", known="in")),
    ("github.comment contains=", texts.ON_ONE_VALUE.format(spec="github.comment contains=", known="contains")),
    ("github.comment in=a/b,", texts.ON_IN_EMPTY.format(spec="github.comment in=a/b,")),
    ("github.comment label=x", texts.ON_LABEL_ONLY.format(spec="github.comment label=x")),
    ("github.comment from=a,,b", texts.ON_FROM_EMPTY.format(spec="github.comment from=a,,b")),
    ("github.comment from=me", texts.ON_FROM_ME.format(spec="github.comment from=me")),
    ("github.comment except=a,", texts.ON_EXCEPT_EMPTY.format(spec="github.comment except=a,")),
    ("github.comment except=me", texts.ON_EXCEPT_ME.format(spec="github.comment except=me")),
    ("github.comment except=@Me", texts.ON_EXCEPT_ME.format(spec="github.comment except=@Me")),
    ("github.comment run=1", texts.ON_RUN_ONLY.format(spec="github.comment run=1")),
    ("github.workflow_finished run=12", texts.ON_RUN_ID_NEEDS_IN.format(spec="github.workflow_finished run=12")),
    ("github.workflow_finished run=nope", texts.ON_RUN_LINK.format(spec="github.workflow_finished run=nope")),
    ("github.workflow_finished run=https://github.com/a/b/actions/runs/1/attempts/2", texts.ON_RUN_ATTEMPTS.format(
        spec="github.workflow_finished run=https://github.com/a/b/actions/runs/1/attempts/2")),
    ("github.workflow_finished run=https://github.com/a/b/actions/runs/1 in=c/d", texts.ON_RUN_OTHER_REPO.format(
        spec="github.workflow_finished run=https://github.com/a/b/actions/runs/1 in=c/d", named="a/b")),
])
def test_each_refusal_of_the_syntax(spec, expected):
    with pytest.raises(BotError) as refused:
        events.parse_rule(spec)
    assert refused.value.code == "invalid_argument"
    assert refused.value.message == expected


def test_a_blank_label_is_refused():
    with pytest.raises(BotError) as refused:
        events.parse_rule('github.labeled label=" "')
    assert refused.value.message == texts.ON_LABEL_EMPTY.format(spec='github.labeled label=" "')


def test_a_run_id_with_its_one_repo_parses():
    rule = events.parse_rule("github.workflow_finished run=99 in=A/B")
    assert (rule["run"], rule["in"]) == ("99", ["a/b"])


# --- check_rules: no GitHub for any bot ----------------------------------------------------------------------


def test_any_rule_is_refused_for_a_bot_without_github():
    rule = events.parse_rule("github.ci_failed subject=o/r#1")
    with pytest.raises(events.BotNoSource) as refused:
        events.check_rules([rule], bot="ranger")
    assert refused.value.message == (
        texts.NO_GITHUB_REFUSAL.format(bot="ranger", events="github.ci_failed")
        + " " + events.GH_STATUS_TEXT["signed-out"]
    )
    assert refused.value.code == "bot_no_source"


def test_the_refusal_names_each_event_once_in_order():
    rules = [events.parse_rule(spec) for spec in (
        "github.pr_merged subject=a/b#1", "github.ci_failed subject=a/b#2", "github.pr_merged subject=c/d#3",
    )]
    with pytest.raises(events.BotNoSource) as refused:
        events.check_rules(rules, bot="Ana")
    assert "github.pr_merged, github.ci_failed" in refused.value.message


def test_no_rule_is_no_refusal():
    events.check_rules([], bot="ranger")


# --- parse_rules: the list a request carries ----------------------------------------------------------------


def test_a_list_takes_texts_and_rules_and_merges_the_same_id():
    rules = events.parse_rules(["github.comment in=a/b", events.parse_rule("github.comment in=a/b"), "github.review"])
    assert [rule["event"] for rule in rules] == ["comment", "review"]


def test_more_than_twenty_events_are_refused():
    many = [f"github.comment in=a/r{n}" for n in range(21)]
    with pytest.raises(BotError) as refused:
        events.parse_rules(many)
    assert refused.value.message == texts.ON_TOO_MANY
    assert len(events.parse_rules(many[:20])) == 20


def test_a_rule_made_by_hand_is_checked():
    with pytest.raises(BotError) as unknown:
        events.parse_rules([{"id": "x", "source": "slack", "event": "mentioned"}])
    assert unknown.value.message == texts.ON_UNKNOWN.format(source="slack", event="mentioned")
    with pytest.raises(BotError) as no_id:
        events.parse_rules([{"source": "github", "event": "comment"}])
    assert no_id.value.message == texts.ON_NEEDS_ID
    with pytest.raises(BotError) as own:
        events.parse_rules([{"id": "x", "source": "github", "event": "comment", "fromOwner": True}])
    assert own.value.message == texts.ON_OWN_ONLY_PR_OPENED.format(source="github", event="comment")
    with pytest.raises(BotError) as long:
        events.parse_rules([{"id": "x", "source": "github", "event": "comment", "textContains": "x" * 201}])
    assert long.value.message == texts.ON_FILTERS_TOO_LONG.format(source="github", event="comment")


def test_a_list_must_be_a_list():
    with pytest.raises(BotError) as refused:
        events.parse_rules("github.comment")
    assert refused.value.message == texts.ON_NEEDS_EVENT


# --- trigger-options ------------------------------------------------------------------------------------------

ALL_EVENTS = [
    "issue_opened", "pr_opened", "pr_pushed", "pr_merged", "comment", "review_comment", "review", "mentioned",
    "review_requested", "assigned", "ci_failed", "ci_passed", "ci_finished", "pr_conflicted", "pr_closed",
    "pr_ready", "labeled", "issue_closed", "deploy_finished", "security_alert", "workflow_finished",
]


def test_the_github_events_are_the_twenty_one_of_the_reference():
    assert list(events.GITHUB_EVENTS) == ALL_EVENTS


def test_trigger_options_offline_explains_local_signin():
    options = events.trigger_options("ranger", None, status="missing")
    assert events.GH_STATUS_TEXT["missing"] in options["guide"]
    assert options["events"] == {"github": []}
    assert options["unavailable"] == {"github": ALL_EVENTS}


def test_trigger_options_refuses_another_source():
    with pytest.raises(BotError) as refused:
        events.trigger_options("ranger", "slack")
    assert (refused.value.code, refused.value.message) == ("invalid_argument", texts.SOURCE_VALUES)


def test_connected_github_accepts_named_events_and_rejects_repository_wide_rules():
    events.check_rules([events.parse_rule("github.comment subject=org/repo#1")], bot="Ana", status="signed-in")
    for spec in (
        "github.comment in=org/repo", "github.mentioned subject=org/repo#1",
        "github.comment subject=-org/repo#1", "github.comment subject=org/repo#9223372036854775808",
    ):
        with pytest.raises(BotError, match="Maestro only watches"):
            events.check_rules([events.parse_rule(spec)], bot="Ana", status="signed-in")


def test_connected_trigger_options_only_mark_named_target_events_available():
    options = events.trigger_options("Ana", "github", status="signed-in")
    assert "workflow_finished" in options["events"]["github"]
    assert "mentioned" in options["unavailable"]["github"]
    assert "mentioned" not in options["events"]["github"]


def test_trigger_options_includes_the_actions_recipe_when_available():
    assert texts.WORKFLOW_WAIT_RECIPE in events.trigger_options(None, None, status="signed-in")["guide"]
    assert texts.WORKFLOW_WAIT_RECIPE not in events.trigger_options(None, None, status="missing")["guide"]


@pytest.mark.parametrize("spec", [
    "github.ci_finished subject=o/r#1 from=joe",
    "github.pr_conflicted subject=o/r#1 except=joe",
    "github.workflow_finished run=13 in=o/r from=joe",
    "github.workflow_finished run=13 in=o/r subject=o/r#1",
    "github.comment subject=o/r#1 in=unrelated/repo",
])
def test_reject_impossible_filter_combinations(spec):
    with pytest.raises(BotError):
        events.check_rules([events.parse_rule(spec)], bot="Ana", status="signed-in")
