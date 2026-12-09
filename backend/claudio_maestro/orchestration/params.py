"""Validation of the parameters of an RPC method, with the messages of Orca's zod contracts."""

import json
from collections.abc import Sequence
from typing import Any

from claudio_maestro.orchestration import texts
from claudio_maestro.orchestration.errors import OrchestrationError


def invalid(message: str, **data: Any) -> OrchestrationError:
    return OrchestrationError("invalid_argument", message, data)


def text(
    params: dict[str, Any], key: str, *, flag: str | None = None, required: bool = False
) -> str | None:
    """A text parameter: absent or empty counts as missing, a non-text value is refused."""
    value = params.get(key)
    flag = flag or "--" + key.replace("_", "-")
    if value is None or value == "":
        if required:
            raise invalid(texts.MISSING_FLAG.format(flag=flag))
        return None
    if not isinstance(value, str):
        raise invalid(texts.FLAG_MUST_BE_TEXT.format(flag=flag))
    return value


def required_text(params: dict[str, Any], key: str, flag: str | None = None) -> str:
    return text(params, key, flag=flag, required=True) or ""


def boolean(params: dict[str, Any], key: str) -> bool:
    return params.get(key) is True


def integer(
    params: dict[str, Any], key: str, *, low: int, high: int, flag: str | None = None
) -> int | None:
    value = params.get(key)
    if value is None:
        return None
    flag = flag or "--" + key.replace("_", "-")
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise invalid(texts.INVALID_LIMIT.format(flag=flag, low=low, high=high))
    return value


def choice(
    params: dict[str, Any], key: str, allowed: Sequence[str], message: str
) -> str | None:
    value = params.get(key)
    if value is None:
        return None
    if value not in allowed:
        raise invalid(message.format(value=value, allowed=", ".join(allowed)))
    return value


def _json_list(value: Any, message: str, *, bare_words: bool) -> list[str]:
    if isinstance(value, list):
        items: Any = value
    else:
        try:
            items = json.loads(value)
        except (TypeError, ValueError):
            # `[task_a,task_b]` without quotes is accepted for ids.
            raw = value.strip() if isinstance(value, str) else ""
            if not (bare_words and raw.startswith("[") and raw.endswith("]")):
                raise invalid(message) from None
            items = [part.strip() for part in raw[1:-1].split(",") if part.strip()]
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        raise invalid(message)
    return items


def task_ids(params: dict[str, Any], key: str = "deps") -> list[str]:
    value = params.get(key)
    if value is None or value == "":
        return []
    return _json_list(value, texts.INVALID_DEPS, bare_words=True)


def option_list(params: dict[str, Any], key: str = "options") -> list[str] | None:
    """`--options`: a JSON array of texts (a list is taken as is)."""
    value = params.get(key)
    if value is None or value == "":
        return None
    return _json_list(value, texts.INVALID_OPTIONS, bare_words=False)


def csv_options(params: dict[str, Any], key: str = "options") -> list[str] | None:
    """`ask --options`: comma separated, or a JSON array."""
    value = params.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, list):
        return _json_list(value, texts.INVALID_OPTIONS, bare_words=False)
    raw = str(value).strip()
    if raw.startswith("["):
        return _json_list(raw, texts.INVALID_OPTIONS, bare_words=False)
    return [part.strip() for part in raw.split(",") if part.strip()]


def json_object(params: dict[str, Any], key: str = "payload") -> dict[str, Any] | None:
    """`--payload`: a JSON text. Anything that parses is kept; only an object is read from."""
    value = params.get(key)
    if value is None or value == "":
        return None
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        raise invalid(texts.INVALID_PAYLOAD) from None
    return parsed if isinstance(parsed, dict) else {}
