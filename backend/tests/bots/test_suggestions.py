"""The Suggestions of a Look around: the key and the credential checks, what `bot suggest` refuses and in which
order, the dedup between runs, the end of a look (success replaces, failure adds), the expiry, the dismissals,
Start and Dismiss, and what the screen reads (`up_next`, `unseen`). A real database, no conversations: a run is
a row of `bot_background_runs`, the clock is a number."""

import pytest

from bots.test_store import make_bot
from claudio_maestro.bots import look_texts as T
from claudio_maestro.bots import routines_store as routines
from claudio_maestro.bots import store, suggestions
from claudio_maestro.bots.errors import BotError

HOUR = 60 * 60 * 1000
DAY = 24 * HOUR
MINUTE = 60 * 1000
# A Monday, 07:00 UTC: the 12:00 look is the first one a bot armed now may make.
T0 = 1_797_231_600_000
NOW = T0
SECRET = "sk-abcdefghijklmnopqrstuvwxyz"


def reload(conn, bot) -> store.Bot:
    fresh = store.get_bot(conn, bot.id)
    assert fresh is not None
    return fresh


def begin(conn, bot, session: str, now: int = NOW, kind: str = "look") -> int:
    return routines.begin_background_run(conn, bot.id, kind, session, scheduled=True, now=now)


def make(conn, *, now: int = NOW, session: str = "r1"):
    """A bot with a Look around run that is open."""
    bot = make_bot(conn)
    begin(conn, bot, session, now)
    return bot


def suggest(conn, session="r1", title="Revisar o PR 12", why="Está esperando", ask="Revise o PR 12",
            link=None, now=NOW):
    return suggestions.suggest(conn, session, title, why, ask, link, now)


def refused(call, text: str) -> BotError:
    with pytest.raises(BotError) as caught:
        call()
    assert (caught.value.code, caught.value.message) == ("invalid_argument", text)
    return caught.value


def rows(conn, bot, status=None):
    return routines.suggestions(conn, bot.id, status=status)


# --- The key ---------------------------------------------------------------------------------------------


def test_key_without_a_link_is_the_title_folded():
    assert suggestions.key("  Revisar   o PR\t12 ", None) == "title:revisar o pr 12"
    assert suggestions.key("Revisar o PR 12", "") == "title:revisar o pr 12"


def test_key_with_a_link_is_host_and_path():
    assert suggestions.key("T", "https://www.GitHub.com/Acme/Repo/pull/12") == "link:github.com/acme/repo/pull/12"
    assert suggestions.key("T", "https://github.com/acme/repo?tab=x#frag") == "link:github.com/acme/repo"
    assert suggestions.key("T", "https://example.com") == "link:example.com/"


def test_key_pull_files_same_as_pull():
    pull = suggestions.key("A", "https://github.com/acme/repo/pull/12")
    assert suggestions.key("B", "https://github.com/acme/repo/pull/12/files#r1") == pull
    assert suggestions.key("B", "https://github.com/acme/repo/pull/12/commits?x=1") == pull
    issue = suggestions.key("A", "https://github.com/acme/repo/issues/7")
    assert suggestions.key("B", "https://github.com/acme/repo/issues/7#issuecomment-1") == issue
    assert issue == "link:github.com/acme/repo/issues/7"
    # `pull` with no number is just a path.
    assert suggestions.key("A", "https://github.com/acme/repo/pull") == "link:github.com/acme/repo/pull"


def test_key_of_a_link_that_is_not_a_url_falls_back_to_the_title():
    assert suggestions.key("Um Título", "http://") == "title:um título"


# --- The credential in a link ------------------------------------------------------------------------------


@pytest.mark.parametrize("link", [
    "https://github.com/x?access_token=abc",
    "https://github.com/x?API_KEY=1",
    "https://github.com/x?sig=1",
    "https://github.com/x#session=1",
    "https://github.com/x?X-Amz-Signature=1",
    "https://example.com/x?key=AIzaSyA1b2C3d4E5f6G7h8I9j0",
    "https://example.com/x?KEY=1",
    "https://example.com/x?jwt=eyJhbGciOiJIUzI1NiJ9",
    "https://example.com/x#pwd=x",
    "https://example.com/x?pwd=x",
    "https://example.com/x?a=1;token=x",
    "https://example.com/x#a=1;sig=x",
    "https://example.com/x?a=1&b=2;api-key=x",
    "https://u:p@github.com/x",
    "https://u@github.com/x",
    "http://",
    "not a url",
    "https://exa mple.com/x",
])
def test_credential_in_link_refused(link):
    assert suggestions.carries_credential(link) is True


@pytest.mark.parametrize("link", [
    "https://github.com/acme/repo/pull/12",
    "https://github.com/acme/repo/pull/12/files?diff=split#r1",
    "https://example.com/a?page=2&q=teste",
    "https://example.com/signature-page",
    "https://example.com/x?keyboard=1",
    "https://example.com/x?monkey=1",
    "https://example.com/x?a=1;b=2",
    "https://example.com/x?turkey=1&donkey=2",
])
def test_ordinary_links_are_not_credentials(link):
    assert suggestions.carries_credential(link) is False


def test_a_secret_looking_link_is_a_credential():
    assert suggestions.carries_credential(f"https://example.com/{SECRET}") is True


# --- `suggest`: the refusals, in order ---------------------------------------------------------------------


def test_the_fields_are_checked_first(conn):
    bot = make(conn)
    refused(lambda: suggest(conn, title="  "), T.SUGGEST_TITLE_MISSING)
    refused(lambda: suggest(conn, why=""), T.SUGGEST_WHY_MISSING)
    refused(lambda: suggest(conn, ask="\n"), T.SUGGEST_ASK_MISSING)
    refused(lambda: suggest(conn, title="x" * 81), T.SUGGEST_TOO_LONG.format(field="title", limit=80))
    refused(lambda: suggest(conn, why="x" * 401), T.SUGGEST_TOO_LONG.format(field="why", limit=400))
    refused(lambda: suggest(conn, ask="x" * 2001), T.SUGGEST_TOO_LONG.format(field="ask", limit=2000))
    refused(lambda: suggest(conn, link="ftp://x.org/a"), T.SUGGEST_LINK_NOT_HTTP)
    refused(lambda: suggest(conn, link="github.com/a/b"), T.SUGGEST_LINK_NOT_HTTP)
    refused(lambda: suggest(conn, link="https://x.org/" + "a" * 2048), T.SUGGEST_TOO_LONG.format(field="link", limit=2048))
    assert rows(conn, bot) == []
    # The limits are inclusive, and the text is trimmed.
    done = suggest(conn, title=" " + "x" * 80 + " ", why="w" * 400, ask="a" * 2000)
    assert done["suggestion"]["title"] == "x" * 80


def test_fields_come_before_the_run(conn):
    # A caller that is no look is told about the fields first, as the Orca's schema does.
    refused(lambda: suggest(conn, session="nenhuma", title=""), T.SUGGEST_TITLE_MISSING)


def test_only_a_look_run_that_is_going_may_suggest(conn):
    bot = make(conn)
    refused(lambda: suggest(conn, session="ninguem"), T.SUGGEST_NOT_A_LOOK)
    # A tidy-up is no look.
    begin(conn, bot, "t1", kind="tidy")
    refused(lambda: suggest(conn, session="t1"), T.SUGGEST_NOT_A_LOOK)
    # A run that already ended is no look either.
    routines.end_background_run(conn, routines.background_runs(conn, bot.id, "look")[0]["id"], now=NOW + 1)
    refused(lambda: suggest(conn), T.SUGGEST_NOT_A_LOOK)
    assert rows(conn, bot) == []


def test_the_same_key_in_a_run_is_refused(conn):
    bot = make(conn)
    suggest(conn, link="https://github.com/acme/repo/pull/12")
    refused(lambda: suggest(conn, title="Outro", link="https://github.com/acme/repo/pull/12/files"),
            T.SUGGEST_REPEATED)
    suggest(conn, title="  revisar   O PR 13 ")
    refused(lambda: suggest(conn, title="Revisar o pr 13"), T.SUGGEST_REPEATED)
    assert len(rows(conn, bot)) == 2


def test_the_sixth_in_a_run_is_refused(conn):
    bot = make(conn)
    for number in range(5):
        suggest(conn, title=f"Passo {number}")
    refused(lambda: suggest(conn, title="Passo 5"), T.SUGGEST_FULL.format(max=5))
    # The repeat is told before the full list.
    refused(lambda: suggest(conn, title="Passo 0"), T.SUGGEST_REPEATED)
    assert len(rows(conn, bot)) == 5
    # Another run has its own five.
    begin(conn, bot, "r2", NOW + 1)
    suggest(conn, session="r2", title="Passo 5")


def test_dismissal_blocks_30_days(conn):
    bot = make(conn)
    first = suggest(conn)["suggestion"]["id"]
    suggestions.dismiss(conn, bot.id, first, NOW)
    begin(conn, bot, "r2", NOW + HOUR)
    refused(lambda: suggest(conn, session="r2", title="Revisar o PR 12", now=NOW + HOUR), T.SUGGEST_DISMISSED)
    # Folded the same, wherever it comes from.
    refused(lambda: suggest(conn, session="r2", title=" REVISAR o  pr 12", now=NOW + 29 * DAY), T.SUGGEST_DISMISSED)
    refused(lambda: suggest(conn, session="r2", now=NOW + 30 * DAY), T.SUGGEST_DISMISSED)
    done = suggest(conn, session="r2", now=NOW + 30 * DAY + 1)
    assert done["suggestion"]["title"] == "Revisar o PR 12"


def test_dismissal_of_a_link_blocks_the_other_wording(conn):
    bot = make(conn)
    link = "https://github.com/acme/repo/pull/12"
    first = suggest(conn, title="Revisar", link=link)["suggestion"]["id"]
    suggestions.dismiss(conn, bot.id, first, NOW)
    begin(conn, bot, "r2", NOW + 1)
    refused(lambda: suggest(conn, session="r2", title="Algo bem diferente", link=link + "/files"), T.SUGGEST_DISMISSED)


def test_credential_in_the_link_is_refused(conn):
    bot = make(conn)
    for link in ("https://github.com/x?access_token=x", "https://u:p@github.com/x", "http://"):
        refused(lambda link=link: suggest(conn, link=link), T.SUGGEST_SECRET)
    assert rows(conn, bot) == []


@pytest.mark.parametrize("field", ["title", "why", "ask"])
def test_secret_in_ask_refused(conn, field):
    bot = make(conn)
    refused(lambda: suggest(conn, **{field: f"Use {SECRET} para entrar"}), T.SUGGEST_SECRET)
    refused(lambda: suggest(conn, **{field: "API_KEY=abcdefghij0123456789"}), T.SUGGEST_SECRET)
    assert rows(conn, bot) == []


def test_the_order_of_the_refusals(conn):
    bot = make(conn)
    dismissed = suggest(conn, title="Dispensada")["suggestion"]["id"]
    suggestions.dismiss(conn, bot.id, dismissed, NOW)
    begin(conn, bot, "r2", NOW + 1)
    # Dismissed before the credential.
    refused(lambda: suggest(conn, session="r2", title="Dispensada", ask=SECRET), T.SUGGEST_DISMISSED)
    # Repeated before dismissed: the run has "Nova" and "Nova" is dismissed too.
    suggest(conn, session="r2", title="Nova")
    one = [row for row in rows(conn, bot) if row["title"] == "Nova"][0]
    suggestions.dismiss(conn, bot.id, one["id"], NOW + 2)
    refused(lambda: suggest(conn, session="r2", title="Nova"), T.SUGGEST_REPEATED)


# --- `suggest`: what is saved ----------------------------------------------------------------------------


def test_a_suggestion_is_saved_open_with_its_source(conn):
    bot = make(conn)
    done = suggest(conn, title=" Revisar ", link="https://github.com/acme/repo/pull/12/files")
    assert set(done) == {"suggestion"} and set(done["suggestion"]) == {"id", "title"}
    [row] = rows(conn, bot)
    assert done["suggestion"] == {"id": row["id"], "title": "Revisar"}
    assert len(row["id"]) == 36
    assert (row["bot_id"], row["run_session_id"], row["status"], row["created_at"], row["resolved_at"]) == (
        bot.id, "r1", "open", NOW, None)
    assert row["key"] == "link:github.com/acme/repo/pull/12"
    assert (row["source"], row["link"]) == ("github", "https://github.com/acme/repo/pull/12/files")
    suggest(conn, title="Sem link")
    suggest(conn, title="Outro host", link="https://example.com/a")
    by_title = {r["title"]: r for r in rows(conn, bot)}
    assert (by_title["Sem link"]["source"], by_title["Sem link"]["link"]) == (None, None)
    assert by_title["Outro host"]["source"] is None


def test_resuggest_keeps_id_and_age(conn):
    bot = make(conn)
    link = "https://github.com/acme/repo/pull/12"
    first = suggest(conn, title="Antigo", why="velho", ask="pedido velho", link=link)["suggestion"]
    begin(conn, bot, "r2", NOW + DAY)
    again = suggest(conn, session="r2", title="Novo", why="novo", ask="pedido novo", link=link + "/files",
                    now=NOW + DAY)["suggestion"]
    assert again == {"id": first["id"], "title": "Novo"}
    [row] = rows(conn, bot)
    assert (row["created_at"], row["run_session_id"], row["status"]) == (NOW, "r2", "open")
    assert (row["title"], row["why"], row["ask"], row["link"]) == ("Novo", "novo", "pedido novo", link + "/files")
    # It counts for the run that suggested it again: five more fill that run.
    for number in range(4):
        suggest(conn, session="r2", title=f"P{number}", now=NOW + DAY)
    refused(lambda: suggest(conn, session="r2", title="P4", now=NOW + DAY), T.SUGGEST_FULL.format(max=5))


def test_a_started_suggestion_is_not_updated_but_suggested_again(conn):
    bot = make(conn)
    link = "https://github.com/acme/repo/pull/12"
    first = suggest(conn, link=link)["suggestion"]["id"]
    suggestions.start(conn, bot.id, first, NOW + 1)
    begin(conn, bot, "r2", NOW + HOUR)
    again = suggest(conn, session="r2", link=link, now=NOW + HOUR)["suggestion"]["id"]
    assert again != first
    assert sorted(r["status"] for r in rows(conn, bot)) == ["open", "started"]


# --- The end of a look -------------------------------------------------------------------------------------


def test_successful_look_replaces_failed_look_appends(conn):
    bot = make(conn)
    old = suggest(conn, title="Do run antigo")["suggestion"]["id"]
    begin(conn, bot, "r2", NOW + HOUR)
    new = suggest(conn, session="r2", title="Do run novo", now=NOW + HOUR)["suggestion"]["id"]

    # A look that failed leaves the older list alone.
    suggestions.end_look(conn, bot.id, "r2", ok=False, now=NOW + 2 * HOUR)
    assert {r["id"]: r["status"] for r in rows(conn, bot)} == {old: "open", new: "open"}

    # One that finished replaces what other runs left open, and keeps its own.
    suggestions.end_look(conn, bot.id, "r2", ok=True, now=NOW + 3 * HOUR)
    by_id = {r["id"]: r for r in rows(conn, bot)}
    assert (by_id[old]["status"], by_id[old]["resolved_at"]) == ("replaced", NOW + 3 * HOUR)
    assert (by_id[new]["status"], by_id[new]["resolved_at"]) == ("open", None)


def test_a_successful_look_leaves_started_and_dismissed_alone(conn):
    bot = make(conn)
    first = suggest(conn, title="Começada")["suggestion"]["id"]
    second = suggest(conn, title="Dispensada")["suggestion"]["id"]
    suggestions.start(conn, bot.id, first, NOW + 1)
    suggestions.dismiss(conn, bot.id, second, NOW + 2)
    begin(conn, bot, "r2", NOW + HOUR)
    suggestions.end_look(conn, bot.id, "r2", ok=True, now=NOW + 2 * HOUR)
    assert {r["title"]: r["status"] for r in rows(conn, bot)} == {"Começada": "started", "Dispensada": "dismissed"}


def test_end_look_touches_only_its_bot(conn):
    bot = make(conn)
    other = make_bot(conn, "Outro")
    begin(conn, other, "o1")
    suggest(conn, session="o1", title="Do outro")
    suggest(conn, title="Meu")
    begin(conn, bot, "r2", NOW + HOUR)
    suggestions.end_look(conn, bot.id, "r2", ok=True, now=NOW + 2 * HOUR)
    assert [(r["title"], r["status"]) for r in rows(conn, other)] == [("Do outro", "open")]


def test_open_expires_after_3_days(conn):
    bot = make(conn)
    suggest(conn, title="Velha")
    suggest(conn, title="Quase", now=NOW + 1)
    begin(conn, bot, "r2", NOW + 3 * DAY + 10)
    # Even a failed look expires what is too old; the age is counted from when it was first made.
    suggestions.end_look(conn, bot.id, "r2", ok=False, now=NOW + 3 * DAY + 1)
    assert {r["title"]: r["status"] for r in rows(conn, bot)} == {"Velha": "replaced", "Quase": "open"}
    assert {r["title"]: r["resolved_at"] for r in rows(conn, bot)}["Velha"] == NOW + 3 * DAY + 1


def test_old_resolved_suggestions_and_dismissals_are_dropped_after_30_days(conn):
    bot = make(conn)
    first = suggest(conn, title="Dispensada")["suggestion"]["id"]
    second = suggest(conn, title="Começada")["suggestion"]["id"]
    third = suggest(conn, title="Recente")["suggestion"]["id"]
    suggestions.dismiss(conn, bot.id, first, NOW)
    suggestions.start(conn, bot.id, second, NOW)
    suggestions.dismiss(conn, bot.id, third, NOW + 5 * DAY)
    begin(conn, bot, "r2", NOW + 30 * DAY)
    suggestions.end_look(conn, bot.id, "r2", ok=False, now=NOW + 30 * DAY)
    assert len(rows(conn, bot)) == 3  # exactly 30 days: still kept
    suggestions.end_look(conn, bot.id, "r2", ok=False, now=NOW + 30 * DAY + 1)
    assert [r["title"] for r in rows(conn, bot)] == ["Recente"]
    assert [d["title"] for d in routines.dismissals(conn, bot.id)] == ["Recente"]


def test_at_most_200_suggestions_are_kept(conn):
    bot = make(conn)
    for number in range(210):
        conn.execute(
            "INSERT INTO bot_suggestions (id, bot_id, run_session_id, key, title, why, ask, status, created_at)"
            " VALUES (?, ?, 'x', ?, ?, 'w', 'a', 'dismissed', ?)",
            (f"s{number}", bot.id, f"k{number}", f"T{number}", NOW),
        )
        conn.execute("UPDATE bot_suggestions SET resolved_at = ? WHERE id = ?", (NOW, f"s{number}"))
    suggestions.end_look(conn, bot.id, "r1", ok=False, now=NOW + 1)
    left = rows(conn, bot)
    assert len(left) == 200
    # The newest 200 stay: the first ten went.
    assert {r["id"] for r in left} == {f"s{number}" for number in range(10, 210)}


# --- Start and Dismiss -------------------------------------------------------------------------------------


def test_start_once_returns_ask(conn):
    bot = make(conn)
    sid = suggest(conn, ask="Revise o PR 12 agora")["suggestion"]["id"]
    assert suggestions.start(conn, bot.id, sid, NOW + 5) == "Revise o PR 12 agora"
    [row] = rows(conn, bot)
    assert (row["status"], row["resolved_at"]) == ("started", NOW + 5)
    assert routines.dismissals(conn, bot.id) == []
    for call in (suggestions.start, suggestions.dismiss):
        with pytest.raises(BotError) as caught:
            call(conn, bot.id, sid, NOW + 6)
        assert (caught.value.code, caught.value.message) == (
            "already_started", T.SUGGESTION_REFUSALS["already_started"])


def test_dismiss_records_what_to_refuse(conn):
    bot = make(conn)
    sid = suggest(conn, title="Revisar o PR 12")["suggestion"]["id"]
    assert suggestions.dismiss(conn, bot.id, sid, NOW + 5) is None
    [row] = rows(conn, bot)
    assert (row["status"], row["resolved_at"]) == ("dismissed", NOW + 5)
    assert [(d["key"], d["title"], d["at"]) for d in routines.dismissals(conn, bot.id)] == [
        ("title:revisar o pr 12", "Revisar o PR 12", NOW + 5)]
    for call in (suggestions.start, suggestions.dismiss):
        with pytest.raises(BotError) as caught:
            call(conn, bot.id, sid, NOW + 6)
        assert (caught.value.code, caught.value.message) == (
            "already_dismissed", T.SUGGESTION_REFUSALS["already_dismissed"])


def test_a_new_dismissal_of_the_same_key_replaces_the_old_one(conn):
    bot = make(conn)
    first = suggest(conn, title="Revisar o PR 12")["suggestion"]["id"]
    suggestions.dismiss(conn, bot.id, first, NOW)
    # Thirty days later the same thing comes back and is dismissed again.
    begin(conn, bot, "r2", NOW + 31 * DAY)
    second = suggest(conn, session="r2", title="revisar o pr 12", now=NOW + 31 * DAY)["suggestion"]["id"]
    suggestions.dismiss(conn, bot.id, second, NOW + 32 * DAY)
    assert [(d["key"], d["at"]) for d in routines.dismissals(conn, bot.id)] == [
        ("title:revisar o pr 12", NOW + 32 * DAY)]


def test_refusals_of_start_and_dismiss(conn):
    bot = make(conn)
    other = make_bot(conn, "Outro")
    sid = suggest(conn)["suggestion"]["id"]
    for call in (suggestions.start, suggestions.dismiss):
        for bot_id, suggestion in ((bot.id, "nao-existe"), (other.id, sid)):
            with pytest.raises(BotError) as caught:
                call(conn, bot_id, suggestion, NOW)
            assert (caught.value.code, caught.value.message) == ("not_found", T.SUGGESTION_REFUSALS["not_found"])
    # Replaced by a later look: no longer listed.
    begin(conn, bot, "r2", NOW + 1)
    suggestions.end_look(conn, bot.id, "r2", ok=True, now=NOW + 2)
    for call in (suggestions.start, suggestions.dismiss):
        with pytest.raises(BotError) as caught:
            call(conn, bot.id, sid, NOW + 3)
        assert (caught.value.code, caught.value.message) == (
            "no_longer_listed", T.SUGGESTION_REFUSALS["no_longer_listed"])
    assert [r["status"] for r in rows(conn, bot)] == ["replaced"]


def test_start_and_dismiss_are_atomic_in_a_caller_transaction(conn):
    bot = make(conn)
    sid = suggest(conn)["suggestion"]["id"]
    conn.execute("BEGIN")
    suggestions.dismiss(conn, bot.id, sid, NOW)
    conn.execute("ROLLBACK")
    assert [r["status"] for r in rows(conn, bot)] == ["open"]
    assert routines.dismissals(conn, bot.id) == []


# --- What the screen reads ---------------------------------------------------------------------------------


def test_up_next_is_none_while_the_look_is_off(conn):
    bot = make_bot(conn)
    routines.patch_look(conn, bot.id, {"on": False}, NOW)
    assert suggestions.up_next(conn, reload(conn, bot), NOW, "UTC") is None


def test_up_next_of_a_bot_that_never_looked(conn):
    bot = make_bot(conn)
    assert suggestions.up_next(conn, bot, NOW, "UTC") == {
        "state": {"running": False, "dueNow": False, "seenAt": 0}, "items": [],
    }


def test_up_next_state_running_and_last_look(conn):
    bot = make_bot(conn)
    first = begin(conn, bot, "r1", NOW)
    routines.end_background_run(conn, first, now=NOW + 7 * MINUTE)
    begin(conn, bot, "r2", NOW + HOUR)
    state = suggestions.up_next(conn, bot, NOW + HOUR + MINUTE, "UTC")["state"]
    assert state == {
        "running": True, "runSessionId": "r2", "dueNow": False, "seenAt": 0,
        "lastLookedAt": NOW + 7 * MINUTE, "tookMs": 7 * MINUTE, "lastSessionId": "r1",
    }


def test_up_next_state_of_a_failed_look_carries_the_failure(conn):
    bot = make_bot(conn)
    run = begin(conn, bot, "r1", NOW)
    text = T.LOOK_FAILURES["lookTimedOut"].format(minutes=10)
    routines.end_background_run(conn, run, now=NOW + 10 * MINUTE, error=text, error_code="lookTimedOut")
    state = suggestions.up_next(conn, bot, NOW + HOUR, "UTC")["state"]
    assert state["error"] == text and state["failure"] == {"code": "lookTimedOut"}
    assert (state["lastLookedAt"], state["tookMs"], state["lastSessionId"]) == (NOW + 10 * MINUTE, 10 * MINUTE, "r1")
    assert state["running"] is False and "runSessionId" not in state


def test_up_next_state_next_and_due(conn):
    bot = make_bot(conn)
    routines.arm_look(conn, bot.id, T0)
    bot = reload(conn, bot)
    # Armed at 07:00 on a Monday: the first look is the 12:00 one.
    state = suggestions.up_next(conn, bot, T0 + HOUR, "UTC")["state"]
    assert (state["nextAt"], state["dueNow"]) == (T0 + 5 * HOUR, False)
    state = suggestions.up_next(conn, bot, T0 + 5 * HOUR + MINUTE, "UTC")["state"]
    assert state["dueNow"] is True
    # Never due while a look is going.
    begin(conn, bot, "r1", T0 + 5 * HOUR + MINUTE)
    state = suggestions.up_next(conn, bot, T0 + 5 * HOUR + 2 * MINUTE, "UTC")["state"]
    assert state["running"] is True and state["dueNow"] is False


def test_up_next_items_are_the_open_ones_in_order(conn):
    bot = make(conn)
    first = suggest(conn, title="Primeira", link="https://github.com/acme/repo/pull/1")["suggestion"]["id"]
    suggest(conn, title="Segunda", now=NOW + 1)
    third = suggest(conn, title="Terceira", now=NOW + 2)["suggestion"]["id"]
    started = suggest(conn, title="Começada", now=NOW + 3)["suggestion"]["id"]
    suggestions.start(conn, bot.id, started, NOW + 4)
    suggestions.dismiss(conn, bot.id, third, NOW + 4)
    # Too old to be listed, though not yet marked.
    conn.execute(
        "INSERT INTO bot_suggestions (id, bot_id, run_session_id, key, title, why, ask, status, created_at)"
        " VALUES ('velha', ?, 'x', 'k', 'Velha', 'w', 'a', 'open', ?)", (bot.id, NOW - 4 * DAY))
    items = suggestions.up_next(conn, bot, NOW + 10, "UTC")["items"]
    assert [item["title"] for item in items] == ["Primeira", "Segunda"]
    assert items[0] == {
        "id": first, "title": "Primeira", "why": "Está esperando", "ask": "Revise o PR 12",
        "link": "https://github.com/acme/repo/pull/1", "source": "github", "createdAt": NOW,
    }
    assert set(items[1]) == {"id", "title", "why", "ask", "createdAt"}


def test_unseen_counts_only_new(conn):
    bot = make(conn)
    quiet_bot = make_bot(conn, "Quieto")
    off = make_bot(conn, "Desligado")
    begin(conn, off, "f1")
    suggest(conn, session="f1", title="Do desligado")
    routines.patch_look(conn, off.id, {"on": False}, NOW)
    suggest(conn, title="Velha", now=NOW)
    suggest(conn, title="Nova", now=NOW + 2 * HOUR)
    suggest(conn, title="Outra nova", now=NOW + 3 * HOUR)
    assert suggestions.unseen(conn, NOW + 4 * HOUR) == {bot.id: 3}
    routines.mark_look_seen(conn, bot.id, NOW + HOUR)
    assert suggestions.unseen(conn, NOW + 4 * HOUR) == {bot.id: 2}
    # Dismissed and expired ones are not new.
    sid = [r for r in rows(conn, bot) if r["title"] == "Nova"][0]["id"]
    suggestions.dismiss(conn, bot.id, sid, NOW + 4 * HOUR)
    assert suggestions.unseen(conn, NOW + 4 * HOUR) == {bot.id: 1}
    assert suggestions.unseen(conn, NOW + 3 * DAY + 3 * HOUR + 1) == {}
    assert quiet_bot.id not in suggestions.unseen(conn, NOW + 4 * HOUR)


def test_mark_seen_only_writes_when_something_was_new(conn):
    bot = make(conn)
    assert suggestions.mark_seen(conn, bot.id, NOW + 1) is False
    assert reload(conn, bot).look_seen_at is None
    suggest(conn, title="Nova", now=NOW + 2)
    assert suggestions.mark_seen(conn, bot.id, NOW + 5) is True
    assert reload(conn, bot).look_seen_at == NOW + 5
    assert suggestions.mark_seen(conn, bot.id, NOW + 9) is False
    assert reload(conn, bot).look_seen_at == NOW + 5


def test_history_for_the_prompt(conn):
    bot = make(conn)
    suggest(conn, title="Aberta")
    started = suggest(conn, title="Começada")["suggestion"]["id"]
    dismissed = suggest(conn, title="Dispensada")["suggestion"]["id"]
    suggestions.start(conn, bot.id, started, NOW + 1)
    suggestions.dismiss(conn, bot.id, dismissed, NOW + 2)
    assert suggestions.history(conn, bot.id, NOW + 3) == {
        "open": ["Aberta"], "started": ["Começada"], "dismissed": ["Dispensada"]}
    assert suggestions.history(conn, bot.id, NOW + 3 * DAY + 1)["open"] == []
    assert suggestions.history(conn, bot.id, NOW + 14 * DAY + 2)["started"] == []
    assert suggestions.history(conn, bot.id, NOW + 30 * DAY + 3)["dismissed"] == []
