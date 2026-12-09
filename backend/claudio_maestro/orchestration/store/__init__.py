"""Stores of the orchestration records.

Every function takes the connection first and runs inside the transaction of its caller:
none of them opens one. Dates are epoch seconds, read from an injectable `clock`.
"""
