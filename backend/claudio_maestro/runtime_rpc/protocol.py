"""Envelope of the runtime socket: one JSON line per request and per answer.

The shape follows Orca's runtime RPC (`runtime-rpc-envelope.ts`):
`{"id", "method", "params", "token"?}` in, and
`{"id", "ok": true, "result", "_meta": {"runtimeId"}}` or
`{"id", "ok": false, "error": {"code", "message", "data"?}, "_meta": {"runtimeId"}}` out.
"""

from dataclasses import dataclass
from typing import Any

# Longest request line the server reads (the line without its newline).
MAX_LINE_BYTES = 1 << 20

BAD_REQUEST = "bad_request"
REQUEST_TOO_LARGE = "request_too_large"
UNKNOWN_METHOD = "unknown_method"
INVALID_TOKEN = "invalid_token"
INTERNAL_ERROR = "internal_error"


class RpcError(Exception):
    """A method refusing a call: `code` and `message` reach the caller, `data` rides along."""

    def __init__(self, code: str, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


@dataclass(frozen=True)
class PersonCaller:
    """A call with no token: the person at the terminal."""


@dataclass(frozen=True)
class SessionCaller:
    """A call with the token of a session."""

    session_id: str


Caller = PersonCaller | SessionCaller


def success(id: str, result: Any, runtime_id: str) -> dict[str, Any]:
    return {"id": id, "ok": True, "result": result, "_meta": {"runtimeId": runtime_id}}


def failure(
    id: str | None, code: str, message: str, runtime_id: str, data: Any = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"id": id, "ok": False, "error": error, "_meta": {"runtimeId": runtime_id}}
