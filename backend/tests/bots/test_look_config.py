"""The Look around presets, the cron they make, what a patch may carry and the line the chat shows."""

import pytest

from claudio_maestro.bots import look_config, look_texts
from claudio_maestro.bots.errors import BotError

HOUR_MS = 60 * 60 * 1000


def test_the_hours_of_each_preset():
    assert look_config.HOURS == {
        "every-4h": (8, 12, 16, 20),
        "every-2h": (8, 10, 12, 14, 16, 18, 20),
        "twice-daily": (8, 13),
        "mornings": (8,),
    }


@pytest.mark.parametrize(
    ("every", "hours"),
    [("every-4h", 4), ("every-2h", 2), ("twice-daily", 5), ("mornings", 24)],
)
def test_interval_is_the_gap_of_the_first_two_hours(every, hours):
    assert look_config.interval_ms(every) == hours * HOUR_MS


def test_cron_with_and_without_weekdays_only():
    assert look_config.cron("every-4h", True) == "0 8,12,16,20 * * 1-5"
    assert look_config.cron("every-4h", False) == "0 8,12,16,20 * * *"
    assert look_config.cron("mornings", True) == "0 8 * * 1-5"
    assert look_config.cron("twice-daily", False) == "0 8,13 * * *"


# --- What a patch may carry --------------------------------------------------------------------


def test_a_valid_patch_is_kept_as_sent():
    patch = {"on": False, "every": "twice-daily", "weekdaysOnly": False, "focus": "PRs"}
    assert look_config.check_look_patch(patch) == patch
    assert look_config.check_look_patch({}) == {}


def test_an_empty_or_null_focus_clears_it():
    assert look_config.check_look_patch({"focus": ""}) == {"focus": ""}
    assert look_config.check_look_patch({"focus": None}) == {"focus": ""}


def test_the_focus_goes_up_to_500_characters():
    assert look_config.check_look_patch({"focus": "x" * 500}) == {"focus": "x" * 500}
    with pytest.raises(BotError) as caught:
        look_config.check_look_patch({"focus": "x" * 501})
    assert (caught.value.code, caught.value.message) == ("invalid_argument", look_texts.LOOK_SET_FOCUS_LONG)


@pytest.mark.parametrize("patch", [{"on": "sim"}, {"on": 1}, {"weekdaysOnly": "true"}, {"weekdaysOnly": 0}])
def test_the_booleans_must_be_booleans(patch):
    with pytest.raises(BotError) as caught:
        look_config.check_look_patch(patch)
    assert caught.value.code == "invalid_argument"
    assert next(iter(patch)) in caught.value.message


@pytest.mark.parametrize("value", ["never", "", None, 4, "Every-4h"])
def test_every_must_be_a_preset(value):
    with pytest.raises(BotError) as caught:
        look_config.check_look_patch({"every": value})
    assert (caught.value.code, caught.value.message) == ("invalid_argument", look_texts.LOOK_SET_EVERY_VALUES)


@pytest.mark.parametrize("value", [5, True, ["a"]])
def test_the_focus_must_be_text(value):
    with pytest.raises(BotError) as caught:
        look_config.check_look_patch({"focus": value})
    assert caught.value.code == "invalid_argument"


def test_a_key_that_is_not_a_field_is_refused():
    with pytest.raises(BotError) as caught:
        look_config.check_look_patch({"since": 5})
    assert caught.value.code == "invalid_argument" and "since" in caught.value.message


def test_the_tidy_patch():
    assert look_config.check_tidy_patch({"on": False, "every": "week"}) == {"on": False, "every": "week"}
    for patch in ({"on": "x"}, {"every": "day"}, {"every": None}, {"focus": "x"}, {"since": 1}):
        with pytest.raises(BotError) as caught:
            look_config.check_tidy_patch(patch)
        assert caught.value.code == "invalid_argument"


# --- The line the chat shows -------------------------------------------------------------------

BEFORE = {"on": True, "every": "every-4h", "weekdaysOnly": True, "focus": ""}


def test_turning_on_or_off_wins_over_the_other_changes():
    assert look_config.change_text(BEFORE, {**BEFORE, "on": False, "focus": "PRs"}) == "Look around desligado"
    assert look_config.change_text({**BEFORE, "on": False}, {**BEFORE, "on": True}) == "Look around ligado"


def test_the_parts_are_the_focus_then_the_frequency_with_the_days():
    after = {**BEFORE, "every": "every-2h", "weekdaysOnly": False, "focus": "PRs"}
    assert look_config.change_text(BEFORE, after) == (
        "Look around alterado: procura: PRs; A cada 2 horas, das 8h às 20h, todo dia"
    )
    assert look_config.change_text(BEFORE, {**BEFORE, "weekdaysOnly": False}) == (
        "Look around alterado: A cada 4 horas, das 8h às 20h, todo dia"
    )
    assert look_config.change_text({**BEFORE, "weekdaysOnly": False}, BEFORE) == (
        "Look around alterado: A cada 4 horas, das 8h às 20h, dias úteis"
    )
    assert look_config.change_text({**BEFORE, "focus": "PRs"}, BEFORE) == (
        "Look around alterado: procura qualquer coisa que espere por você"
    )


def test_nothing_changed():
    assert look_config.change_text(BEFORE, dict(BEFORE)) == "Look around sem mudança"
