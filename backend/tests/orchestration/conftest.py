from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from claudio_maestro import db


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[db.sqlite3.Connection]:
    path = tmp_path / "orch.db"
    db.init_db(path)
    with closing(db.connect(path)) as connection:
        yield connection
