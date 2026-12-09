"""A SAVEPOINT around a write that spans several statements, so it lands whole or not at all.

The stores never open a transaction (the caller does). A function that writes more than one
row wraps itself in a savepoint: inside the caller's transaction it can be undone on its own,
and without one the savepoint is the transaction.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import count

_names = count(1)


@contextmanager
def savepoint(conn: sqlite3.Connection) -> Iterator[None]:
    name = f"orch_sp_{next(_names)}"
    conn.execute(f"SAVEPOINT {name}")
    try:
        yield
    except BaseException:
        conn.execute(f"ROLLBACK TO {name}")
        conn.execute(f"RELEASE {name}")
        raise
    conn.execute(f"RELEASE {name}")
