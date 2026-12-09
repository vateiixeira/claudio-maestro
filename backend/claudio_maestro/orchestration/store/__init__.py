"""Stores of the orchestration records.

Every function takes the connection first and runs inside the transaction of its caller:
none of them opens one (a function that writes several rows wraps itself in a
SAVEPOINT, see `savepoint.py`). Dates are epoch seconds, read from an injectable `clock`.
"""
