"""Texts the screen copies from the backend must be the same text (the frontend cannot import Python)."""

import re
from pathlib import Path

from claudio_maestro.bots import items_texts as T

ROOT = Path(__file__).resolve().parents[3]
TEXTS = ROOT / "frontend" / "src" / "bots" / "textsItems.ts"


def constant(name: str) -> str:
    """The string a `export const NAME = '...'` of the frontend holds, as written in the file."""
    source = TEXTS.read_text(encoding="utf-8")
    found = re.search(rf"^export const {name}\s*=\s*(['\"])(.*?)(?<!\\)\1\s*$", source, re.MULTILINE)
    assert found, f"{name} não está em textsItems.ts como uma constante de texto numa linha só"
    return found.group(2).replace("\\'", "'")


def test_stale_reason_matches_frontend():
    # `{count}` in the frontend is the `{count}` the backend formats with the days of the bot.
    assert constant("ITEMS_STALE_REASON") == T.STALE_CANCEL_REASON


def test_stale_reason_still_names_the_days():
    # The test above would pass with both texts empty of it: the days must reach the bot.
    assert "{count}" in T.STALE_CANCEL_REASON
    assert T.STALE_CANCEL_REASON.format(count=7) == "Sem atividade há 7 dias."
