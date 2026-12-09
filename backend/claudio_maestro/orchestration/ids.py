"""Ids of the orchestration records: `<prefix>_<12 hex>` (6 random bytes), as in Orca."""

import secrets


def new_id(prefix: str) -> str:
    """`run`, `task`, `ctx` (a dispatch), `msg`, `gate` or `delivery`, then 12 hex characters."""
    return f"{prefix}_{secrets.token_hex(6)}"
