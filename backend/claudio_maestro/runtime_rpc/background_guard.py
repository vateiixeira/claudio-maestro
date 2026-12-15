"""What the conversations of a bot's routines may ask of the runtime socket (milestone 51, SPEC 4.13).

A Look around only reads: the methods of `look_policy.LOOK_READ_RPC_METHODS` pass and every other one is refused.
A tidy-up only answers: every method is refused. Any other conversation, and the person, are not touched.
The kind is the mark the conversation was born with (`sessions.background`), read from the database on each
call: the token names the conversation and nothing the caller says changes it.

A refusal leaves as the error of the runtime the CLI prints (`erro: <code>: <message>`).
"""

import asyncio
from contextlib import closing
from pathlib import Path

from claudio_maestro import db
from claudio_maestro.bots import background, look_policy, look_texts, tidy_texts
from claudio_maestro.runtime_rpc.protocol import RpcError

LOOK_REFUSED = "look_around_reads_only"
TIDY_REFUSED = "tidy_up_replies_only"

# The methods that write the items of a bot: a look is told to suggest the change instead.
ITEMS_PREFIX = "bots.items."

# The text a look is given for one method, over the two above: `bot look-around set` has its own, since a look
# that could turn itself off or widen its focus would not only read.
LOOK_METHOD_REFUSALS: dict[str, str] = {"bots.lookAround.set": look_texts.LOOK_SET_REFUSAL}


def refusal_for(kind: str | None, method: str) -> RpcError | None:
    """The refusal of `method` for a routine of `kind` (`look`, `tidy`), or None when it may run."""
    if kind == "tidy":
        return RpcError(TIDY_REFUSED, tidy_texts.TIDY_UP_REFUSAL)
    if kind != "look" or method in look_policy.LOOK_READ_RPC_METHODS:
        return None
    text = LOOK_METHOD_REFUSALS.get(method)
    if text is None:
        text = (
            look_texts.BACKGROUND_ITEMS_REFUSAL
            if method.startswith(ITEMS_PREFIX)
            else look_texts.LOOK_AROUND_REFUSAL
        )
    return RpcError(LOOK_REFUSED, text)


def _kind(db_path: Path, session_id: str) -> str | None:
    with closing(db.connect(db_path)) as conn:
        return background.is_background(conn, session_id)


async def refusal(db_path: Path, session_id: str, method: str) -> RpcError | None:
    """The refusal of a call of the conversation `session_id` to `method`, or None. The database is read in
    a thread."""
    kind = await asyncio.to_thread(_kind, db_path, session_id)
    return refusal_for(kind, method)
