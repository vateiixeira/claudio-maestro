"""Give each pytest run a disposable temporary root, including xdist runs."""

import os
import shutil
import tempfile
from pathlib import Path

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    root = Path(tempfile.mkdtemp(prefix="maestro-pytest-"))
    os.environ["PYTEST_DEBUG_TEMPROOT"] = str(root)
    config.add_cleanup(lambda: shutil.rmtree(root, ignore_errors=True))
