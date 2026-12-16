"""The configuration of the Look around and of the tidy-up as a person or a bot may change it (milestone 51).

The presets of the Look around (`HOURS`), the cron they make (`cron`, read by `automations.schedule` on the
local clock), what a change may carry (`check_look_patch`, `check_tidy_patch`: the types are checked at the
door, the store saves what comes) and the line the chat shows when `maestro bot look-around set` changed it
(`change_text`). Saving is in `routines_store`; the schedule is in `look_schedule`.
"""

from typing import Any

from claudio_maestro.bots import look_texts
from claudio_maestro.bots.errors import BotError
from claudio_maestro.bots.routines_store import LOOK_EVERY, TIDY_EVERY

# The local hours each preset looks at; nothing runs at night.
HOURS: dict[str, tuple[int, ...]] = {
    "every-4h": (8, 12, 16, 20),
    "every-2h": (8, 10, 12, 14, 16, 18, 20),
    "twice-daily": (8, 13),
    "mornings": (8,),
}

HOUR_MS = 60 * 60 * 1000
FOCUS_MAX_LENGTH = 500
SEPARATOR = "; "

FIELD_NOT_BOOLEAN = "{name} precisa ser verdadeiro ou falso."
FIELD_NOT_TEXT = "{name} precisa ser um texto."
FIELD_UNKNOWN = "Campo que não existe: {name}."
# The refusals of the screen's `PATCH`, with no flag in them (the CLI keeps `LOOK_SET_EVERY_VALUES` and
# `LOOK_SET_FOCUS_LONG`); the tidy-up has no CLI, so its one refusal is the screen's.
LOOK_EVERY_INVALID_SCREEN = "Escolha uma das frequências da lista."
LOOK_FOCUS_LONG_SCREEN = "“Procurar por” passa de 500 caracteres."
TIDY_EVERY_INVALID = "Escolha toda noite ou uma vez por semana."
SET_FORBIDDEN = "Só um chat do próprio bot pode mudar o Look around dele."

assert tuple(HOURS) == LOOK_EVERY


def interval_ms(every: str) -> int:
    """The gap between two looks, from the first two hours of the preset; 24 h when it has only one."""
    hours = HOURS[every]
    gap = hours[1] - hours[0] if len(hours) > 1 else 24
    return gap * HOUR_MS


def cron(every: str, weekdays_only: bool) -> str:
    """The schedule as a cron line, for `automations.schedule` to read on the local clock."""
    return f"0 {','.join(str(hour) for hour in HOURS[every])} * * {'1-5' if weekdays_only else '*'}"


# --- What a change may carry ----------------------------------------------------------------------


def _boolean(name: str, value: Any) -> bool:
    if type(value) is not bool:
        raise BotError("invalid_argument", FIELD_NOT_BOOLEAN.format(name=name))
    return value


def _check(patch: dict[str, Any], fields: tuple[str, ...]) -> None:
    for name in patch:
        if name not in fields:
            raise BotError("invalid_argument", FIELD_UNKNOWN.format(name=name))


def check_look_patch(patch: dict[str, Any], *, screen: bool = False) -> dict[str, Any]:
    """The change of a Look around as the store takes it, or a `BotError`: `on` and `weekdaysOnly` are
    booleans, `every` is a preset, `focus` is a text up to 500 characters (`None` clears it). The refusals name
    the flags of `maestro bot look-around set`; with `screen` (the `PATCH` of the app) they name none."""
    _check(patch, ("on", "every", "weekdaysOnly", "focus"))
    checked: dict[str, Any] = {}
    for name, value in patch.items():
        if name in ("on", "weekdaysOnly"):
            checked[name] = _boolean(name, value)
        elif name == "every":
            if not isinstance(value, str) or value not in LOOK_EVERY:
                raise BotError(
                    "invalid_argument", LOOK_EVERY_INVALID_SCREEN if screen else look_texts.LOOK_SET_EVERY_VALUES
                )
            checked[name] = value
        else:
            if value is not None and not isinstance(value, str):
                raise BotError("invalid_argument", FIELD_NOT_TEXT.format(name=name))
            if value is not None and len(value) > FOCUS_MAX_LENGTH:
                raise BotError(
                    "invalid_argument", LOOK_FOCUS_LONG_SCREEN if screen else look_texts.LOOK_SET_FOCUS_LONG
                )
            checked[name] = value or ""
    return checked


def check_tidy_patch(patch: dict[str, Any]) -> dict[str, Any]:
    """The same for the tidy-up: `on` is a boolean and `every` is `night` or `week`."""
    _check(patch, ("on", "every"))
    checked: dict[str, Any] = {}
    for name, value in patch.items():
        if name == "on":
            checked[name] = _boolean(name, value)
        else:
            if not isinstance(value, str) or value not in TIDY_EVERY:
                raise BotError("invalid_argument", TIDY_EVERY_INVALID)
            checked[name] = value
    return checked


# --- The line the chat shows ----------------------------------------------------------------------


def change_text(before: dict[str, Any], after: dict[str, Any]) -> str:
    """What changed, in the words of the chat line: turned on or off; else the parts that changed, the focus
    first and then the frequency with the days; else that nothing changed."""
    if before["on"] != after["on"]:
        return look_texts.LOOK_CHANGE_ON if after["on"] else look_texts.LOOK_CHANGE_OFF
    parts: list[str] = []
    if before["focus"] != after["focus"]:
        parts.append(
            look_texts.LOOK_CHANGE_FOCUS.format(focus=after["focus"])
            if after["focus"] else look_texts.LOOK_CHANGE_FOCUS_CLEARED
        )
    if (before["every"], before["weekdaysOnly"]) != (after["every"], after["weekdaysOnly"]):
        parts.append(look_texts.LOOK_CHANGE_EVERY.format(
            label=look_texts.LOOK_EVERY_LABELS[after["every"]],
            days=look_texts.LOOK_CHANGE_WEEKDAYS if after["weekdaysOnly"] else look_texts.LOOK_CHANGE_EVERY_DAY,
        ))
    if not parts:
        return look_texts.LOOK_CHANGE_NONE
    return look_texts.LOOK_CHANGE_UPDATED.format(parts=SEPARATOR.join(parts))
