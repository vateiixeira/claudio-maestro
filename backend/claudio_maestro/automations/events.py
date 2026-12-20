"""The syntax, validation and matching of GitHub automation triggers.

Ported from the Orca's `automation-event-trigger-spec.ts`, `automation-own-trigger-spec.ts`,
`automation-workflow-run-spec.ts`, `automation-trigger-options.ts` and `bot-event-sources.ts` (reference E 2, 7, 8.1).

"""

import hashlib
import json
import re
from collections.abc import Iterable
from typing import Any

from claudio_maestro.automations import texts
from claudio_maestro.bots.errors import BotError
from claudio_maestro.github.gh import validate_repo

SOURCE = "github"
CONVERSATION_EVENTS = frozenset({"comment", "review", "review_comment"})
SCAN_ONLY_EVENTS = frozenset({
    "mentioned", "issue_opened", "pr_opened", "review_requested", "assigned", "deploy_finished", "security_alert",
})
GH_STATUS_TEXT = {
    "missing": "Install the GitHub CLI (gh) on this computer, then run `gh auth login`.",
    "signed-out": "gh is signed out on this computer. Ask your owner to run `gh auth login` here.",
    "unread": "Maestro couldn't read gh's sign-in on this computer; `gh auth status` shows it.",
}
# `AUTOMATION_EVENT_KINDS.github` (reference E 3.1).
GITHUB_EVENTS = (
    "issue_opened", "pr_opened", "pr_pushed", "pr_merged", "comment", "review_comment", "review", "mentioned",
    "review_requested", "assigned", "ci_failed", "ci_passed", "ci_finished", "pr_conflicted", "pr_closed",
    "pr_ready", "labeled", "issue_closed", "deploy_finished", "security_alert", "workflow_finished",
)
MAX_RULES = 20
# The limits the cloud puts on the filters of a rule (reference E 2.1).
MAX_PLACES = 10
MAX_ID_LENGTH = 128
MAX_FILTER_LENGTH = 200
# The one event where the owner's own actions count (`OWN_EVENT_KINDS`): the bot works as the owner on GitHub.
OWN_EVENT = "pr_opened"
OWNER_WORD = "me"
# The events a pull request watch listens to (reference E 5.2), in the order the Orca lists them.
WATCH_PR_EVENTS = (
    "ci_finished", "pr_conflicted", "pr_merged", "pr_closed", "review", "review_comment", "comment",
)

_FILTER_KEYS = ("in", "contains", "subject", "from", "except", "label", "run")
# A word, or key="quoted value" where \" and \\ stand for themselves.
_TOKEN = re.compile(r'([a-z-]+)="((?:[^"\\]|\\.)*)"|(\S+)')
_PLACE = re.compile(r"^[\w.-]+/[\w.-]+$")
_SUBJECT = re.compile(r"^[\w.-]+/[\w.-]+#\d+$")
_RUN_LINK = re.compile(
    r"^https?://(?:www\.)?github\.com/([\w.-]+)/([\w.-]+)/actions/runs/(\d{1,20})(/attempts/\d+|/job/\d+)?/?(?:[?#].*)?$",
    re.IGNORECASE,
)
_RUN_ID = re.compile(r"^[0-9]{1,20}$")


class BotNoSource(BotError):
    """The bot cannot hear the event of a rule: no GitHub is connected (SPEC 3, decision 1)."""

    def __init__(self, message: str) -> None:
        super().__init__("bot_no_source", message)


def _invalid(message: str) -> BotError:
    return BotError("invalid_argument", message)


def _is_owner_word(who: str) -> bool:
    return who.removeprefix("@").lower() == OWNER_WORD


# --- the syntax -------------------------------------------------------------------------------------------------


def _entries(spec: str, tokens: list[re.Match[str]]) -> list[tuple[str, str, str]]:
    """Each `key=value` after the event, in order, with how it was written."""
    entries = []
    for token in tokens:
        quoted_key, quoted, word = token.groups()
        if quoted_key is not None:
            entries.append((quoted_key, re.sub(r"\\(.)", r"\1", quoted), quoted_key))
            continue
        if "=" not in word:
            raise _invalid(texts.ON_FILTER_NO_EQUALS.format(word=word, spec=spec))
        key, _, value = word.partition("=")
        entries.append((key, value, word))
    return entries


def _filters(spec: str, tokens: list[re.Match[str]]) -> dict[str, str]:
    filters: dict[str, str] = {}
    for key, value, written in _entries(spec, tokens):
        if key not in _FILTER_KEYS:
            raise _invalid(texts.ON_FILTER_UNKNOWN.format(written=written, spec=spec))
        if key in filters or not value:
            raise _invalid(texts.ON_ONE_VALUE.format(spec=spec, known=key))
        filters[key] = value
    return filters


def _split(value: str) -> list[str]:
    return [part.strip() for part in value.split(",")]


def _place(raw: str) -> str:
    """A repository in its one spelling (`owner/name`, lower case) when it is one, else as written."""
    place = raw.strip()
    return place.lower() if _PLACE.match(place) else place


def _from_people(spec: str, event: str, value: str | None) -> tuple[list[str] | None, bool]:
    people = _split(value) if value is not None else None
    if people is not None and any(not who for who in people):
        raise _invalid(texts.ON_FROM_EMPTY.format(spec=spec))
    owner = people is not None and any(_is_owner_word(who) for who in people)
    if owner and event != OWN_EVENT:
        raise _invalid(texts.ON_FROM_ME.format(spec=spec))
    others = None if people is None else [who for who in people if not _is_owner_word(who)]
    return others, owner


def _except_people(spec: str, value: str | None) -> list[str] | None:
    people = _split(value) if value is not None else None
    if people is None:
        return None
    if any(not who for who in people):
        raise _invalid(texts.ON_EXCEPT_EMPTY.format(spec=spec))
    if any(_is_owner_word(who) for who in people):
        raise _invalid(texts.ON_EXCEPT_ME.format(spec=spec))
    return sorted(set(people))


def _run_filter(spec: str, event: str, raw: str | None, places: list[str] | None) -> tuple[str | None, list[str] | None]:
    """The run a rule waits on, and its repo as `in` when the link names it (reference E 6.1)."""
    if raw is None:
        return None, None
    if event != "workflow_finished":
        raise _invalid(texts.ON_RUN_ONLY.format(spec=spec))
    value = raw.strip()
    if _RUN_ID.match(value):
        if places is None or len(places) != 1:
            raise _invalid(texts.ON_RUN_ID_NEEDS_IN.format(spec=spec))
        return str(int(value)), None
    link = _RUN_LINK.match(value)
    if link is None:
        raise _invalid(texts.ON_RUN_LINK.format(spec=spec))
    owner, repo, run, tail = link.groups()
    if tail is not None and tail.lower().startswith("/attempts/"):
        raise _invalid(texts.ON_RUN_ATTEMPTS.format(spec=spec))
    named = f"{owner}/{repo}".lower()
    if places and (len(places) != 1 or places[0].lower() != named):
        raise _invalid(texts.ON_RUN_OTHER_REPO.format(spec=spec, named=named))
    return str(int(run)), list(places) if places else [named]


def _rule_id(rule: dict) -> str:
    """`on-` and 16 hex of the SHA-256 of the fields that make the rule what it is: the same text keeps its id,
    and the later filters join it only when set, so older rules keep theirs (reference E 2.3)."""
    parts: list[Any] = [
        rule["source"], rule["event"], rule.get("in", []), rule.get("textContains", ""), rule.get("subject", ""),
    ]
    if rule.get("from"):
        parts += [rule["from"], False]
    if rule.get("fromOwner"):
        parts.append(OWNER_WORD)
    if rule.get("exceptFrom") is not None:
        parts.append(f"except:{','.join(rule['exceptFrom'])}")
    if rule.get("label"):
        parts.append(f"label:{rule['label'].lower()}")
    if rule.get("run"):
        parts.append(f"run:{rule['run']}")
    digest = hashlib.sha256(json.dumps(parts, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    return f"on-{digest[:16]}"


def parse_rule(text: str) -> dict:
    """One `--on "<source>.<event> key=value ..."` as the rule it saves (reference E 2.3).

    `{id, source, event, in?, textContains?, subject?, from?, fromOwner?, exceptFrom?, label?, run?}`: the lists
    sorted and without repeats, so one rule has one id. Raises `BotError` (`invalid_argument`) with the refusal
    text when the syntax is wrong or the event is not known.
    """
    spec = text if isinstance(text, str) else ""
    tokens = list(_TOKEN.finditer(spec))
    if not tokens or tokens[0].group(3) is None:
        raise _invalid(texts.ON_NO_HEAD.format(spec=spec))
    head = tokens[0].group(3)
    filters = _filters(spec, tokens[1:])
    source, _, event = head.partition(".")
    if source != SOURCE or event not in GITHUB_EVENTS:
        raise _invalid(texts.ON_UNKNOWN_EVENT.format(head=head))
    places = [_place(place) for place in _split(filters["in"])] if "in" in filters else None
    if places is not None and any(not place for place in places):  # a blank place would widen the rule to everywhere
        raise _invalid(texts.ON_IN_EMPTY.format(spec=spec))
    others, owner = _from_people(spec, event, filters.get("from"))
    excepted = _except_people(spec, filters.get("except"))
    label = filters["label"].strip() if "label" in filters else None
    if label is not None and event != "labeled":
        raise _invalid(texts.ON_LABEL_ONLY.format(spec=spec))
    if label == "":  # a blank label would widen the rule to every label
        raise _invalid(texts.ON_LABEL_EMPTY.format(spec=spec))
    run, run_places = _run_filter(spec, event, filters.get("run"), places)
    where = run_places or places
    subject = filters["subject"].strip() if "subject" in filters else None
    rule: dict[str, Any] = {"id": "", "source": source, "event": event}
    if where:
        rule["in"] = sorted(set(where))
    if "contains" in filters:
        rule["textContains"] = filters["contains"]
    if label:
        rule["label"] = label
    if run:
        rule["run"] = run
    if subject:
        match = _SUBJECT.fullmatch(subject)
        if match:
            repo, _, number = subject.partition("#")
            if _RUN_ID.fullmatch(number):
                subject = f"{repo.lower()}#{int(number)}"
        rule["subject"] = subject
    if others:
        rule["from"] = sorted(set(others))
    if excepted is not None:
        rule["exceptFrom"] = excepted
    if owner:
        rule["fromOwner"] = True
    rule["id"] = _rule_id(rule)
    return rule


# --- the rules of an automation -------------------------------------------------------------------------------


def _assert_rule(rule: dict) -> None:
    """What a rule made by hand must satisfy to be saved (reference E 2.2): a known event, an id, the filters in
    size, and the owner's own events only where they count."""
    source, event = rule.get("source"), rule.get("event")
    if source != SOURCE or event not in GITHUB_EVENTS:
        raise _invalid(texts.ON_UNKNOWN.format(source=source, event=event))
    if not isinstance(rule.get("id"), str) or not rule["id"]:
        raise _invalid(texts.ON_NEEDS_ID)
    for key in ("in", "from", "exceptFrom"):
        if key in rule and (
            not isinstance(rule[key], list)
            or any(not isinstance(item, str) or not item.strip() for item in rule[key])
        ):
            raise _invalid(texts.ON_NEEDS_EVENT)
    for key in ("textContains", "subject", "label", "run"):
        if key in rule and not isinstance(rule[key], str):
            raise _invalid(texts.ON_NEEDS_EVENT)
    lists = [rule.get(key) for key in ("in", "from", "exceptFrom")]
    singles = [rule.get(key) for key in ("textContains", "subject", "label")]
    if (
        len(rule["id"]) > MAX_ID_LENGTH
        or any(isinstance(value, list) and len(value) > MAX_PLACES for value in lists)
        or any(isinstance(value, str) and len(value) > MAX_FILTER_LENGTH for value in singles)
    ):
        raise _invalid(texts.ON_FILTERS_TOO_LONG.format(source=source, event=event))
    if rule.get("fromOwner") and event != OWN_EVENT:
        raise _invalid(texts.ON_OWN_ONLY_PR_OPENED.format(source=source, event=event))


def parse_rules(items: Any) -> list[dict]:
    """The `on` of a request: a list of `--on` texts and of rules already parsed, as the rules to save.

    A rule that repeats an id is kept once; more than 20 are refused. An empty list is no rules at all.
    """
    if not isinstance(items, list | tuple):
        raise _invalid(texts.ON_NEEDS_EVENT)
    rules: dict[str, dict] = {}
    for item in items:
        if isinstance(item, str):
            rule = parse_rule(item)
        elif isinstance(item, dict):
            rule = dict(item)
        else:
            raise _invalid(texts.ON_NEEDS_EVENT)
        _assert_rule(rule)
        rules.setdefault(rule["id"], rule)
    if len(rules) > MAX_RULES:
        raise _invalid(texts.ON_TOO_MANY)
    return list(rules.values())


def _names(rules: Iterable[dict]) -> str:
    return ", ".join(dict.fromkeys(f"{rule['source']}.{rule['event']}" for rule in rules))


_SQLITE_MAX_INTEGER = (1 << 63) - 1


def _has_target(rule: dict) -> bool:
    if rule["event"] in SCAN_ONLY_EVENTS:
        return False
    if rule["event"] in {"ci_passed", "ci_failed", "ci_finished", "pr_conflicted", "workflow_finished"} and (
        rule.get("from") or rule.get("exceptFrom")
    ):
        return False
    if rule.get("label") and rule["event"] != "labeled":
        return False
    if rule["event"] == "workflow_finished":
        if rule.get("subject"):
            return False
        places = rule.get("in") or []
        run = rule.get("run")
        if not isinstance(places, list) or len(places) != 1:
            return False
        repo, number = places[0], run
    else:
        subject = rule.get("subject")
        if not isinstance(subject, str):
            return False
        repo, _, number = subject.partition("#")
        if rule.get("run") or rule.get("in") and repo.casefold() not in {p.casefold() for p in rule["in"]}:
            return False
    if not isinstance(repo, str) or not isinstance(number, str) or not _RUN_ID.fullmatch(number):
        return False
    if number.startswith("0") or (rule["event"] != "workflow_finished" and int(number) > _SQLITE_MAX_INTEGER):
        return False
    try:
        validate_repo(repo)
    except ValueError:
        return False
    return True


def check_rules(rules: Iterable[dict], *, bot: str, status: str = "signed-out") -> None:
    """Only named targets can be watched on this computer."""
    rules = list(rules)
    unsupported = [rule for rule in rules if not _has_target(rule)]
    if unsupported:
        raise _invalid(texts.ON_NEEDS_TARGET.format(events=_names(unsupported)))
    if rules and status in {"missing", "signed-out"}:
        raise BotNoSource(f"{texts.NO_GITHUB_REFUSAL.format(bot=bot, events=_names(rules))} {GH_STATUS_TEXT[status]}")


def _person(value: str) -> str:
    return value.removeprefix("@").casefold()


def grouping_key(event: dict) -> str:
    subject = event["subject"].casefold()
    if event["event"] == "workflow_finished":
        return f"{subject}/actions/runs/{event['runId']}"
    return subject


def event_text(event: dict) -> str:
    text = event.get("text") or ""
    if event["event"] == "workflow_finished" and event.get("result"):
        token = f"[conclusion={event['result']}]"
        if token not in text:
            text = f"{token} {text}".strip()
    return text


def matches(rule: dict, event: dict) -> bool:
    """Match a normalized event after the watcher has excluded the owner's own messages and signed bot posts."""
    if event["source"] != rule["source"] or event["event"] != rule["event"] or not _has_target(rule):
        return False
    subject = event["subject"].casefold()
    if rule.get("subject") and rule["subject"].casefold() != subject:
        return False
    repo = subject.partition("#")[0]
    if rule.get("in") and repo not in {place.casefold() for place in rule["in"]}:
        return False
    if rule.get("run") and str(event.get("runId")) != rule["run"]:
        return False
    if rule.get("label") and (event.get("label") or "").casefold() != rule["label"].casefold():
        return False
    identities = {_person(str(event[key])) for key in ("actor", "actorId") if event.get(key)}
    if identities.intersection(_person(who) for who in rule.get("exceptFrom", [])):
        return False
    allowed = rule.get("from", [])
    own = rule.get("fromOwner") and event.get("fromOwner")
    if (allowed or rule.get("fromOwner")) and not own and not identities.intersection(_person(who) for who in allowed):
        return False
    contains = rule.get("textContains")
    return not contains or contains.casefold() in event_text(event).casefold()


def trigger_options(bot: str | None, source: str | None, *, status: str = "signed-out") -> dict:
    """Available events by source and the CLI guide to using them."""
    if source is not None and source != SOURCE:
        raise _invalid(texts.SOURCE_VALUES)
    supported = [event for event in GITHUB_EVENTS if event not in SCAN_ONLY_EVENTS]
    connected = status == "signed-in"
    available = supported if connected else []
    unavailable = [event for event in GITHUB_EVENTS if event not in available]
    pending = ", ".join(f"{SOURCE}.{event}" for event in GITHUB_EVENTS if event in SCAN_ONLY_EVENTS)
    listed = ", ".join(f"{SOURCE}.{event}" for event in supported)
    github = (
        f"github: {bot or 'o bot'} pode ouvir {listed}. Use subject=owner/repo#n ou run= para nomear o alvo."
        if connected else f"github: indisponível. {GH_STATUS_TEXT.get(status, '')}"
    )
    guide = "\n\n".join([
        texts.TRIGGER_OPTIONS_HEAD, github, f"Eventos indisponíveis no Maestro por exigirem varredura ampla: {pending}.",
        texts.TRIGGER_OPTIONS_TIME, texts.TRIGGER_OPTIONS_RUN_GETS,
        *([texts.WORKFLOW_WAIT_RECIPE] if connected else []),
    ])
    return {"events": {SOURCE: available}, "unavailable": {SOURCE: unavailable}, "guide": guide}
