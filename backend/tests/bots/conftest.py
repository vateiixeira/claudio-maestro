from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest

from claudio_maestro import db


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "bots.db"
    db.init_db(path)
    return path


@pytest.fixture
def conn(db_path: Path) -> Iterator[db.sqlite3.Connection]:
    with closing(db.connect(db_path)) as connection:
        yield connection
