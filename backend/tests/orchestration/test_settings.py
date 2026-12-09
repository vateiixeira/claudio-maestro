import json
from contextlib import closing

import pytest

from claudio_maestro import db
from claudio_maestro.orchestration import (
    SETTINGS_KEY,
    OrchestrationSettings,
    load_settings,
)


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "maestro.db"
    db.init_db(path)
    return path


def save(db_path, value) -> None:
    with closing(db.connect(db_path)) as conn, conn:
        conn.execute(
            "INSERT OR REPLACE INTO app_state (key, value) VALUES (?, ?)",
            (SETTINGS_KEY, value if isinstance(value, str) else json.dumps(value)),
        )


def test_without_the_key_the_defaults_apply(db_path):
    assert load_settings(db_path) == OrchestrationSettings()


def test_saved_values_override_the_defaults(db_path):
    save(db_path, {"nested_worker_max_depth": 2, "worker_auto_release": False, "coordinator_approvals": True})
    assert load_settings(db_path) == OrchestrationSettings(2, False, True)


def test_a_partial_object_keeps_the_other_defaults(db_path):
    save(db_path, {"nested_worker_max_depth": 6})
    assert load_settings(db_path) == OrchestrationSettings(nested_worker_max_depth=6)


@pytest.mark.parametrize(
    "value",
    ["not json", "[1, 2]", {"nested_worker_max_depth": "3"}, {"nested_worker_max_depth": 0},
     {"worker_auto_release": 1}, {"coordinator_approvals": "yes"}],
)
def test_garbage_falls_back_to_the_defaults(db_path, value):
    save(db_path, value)
    assert load_settings(db_path) == OrchestrationSettings()


def test_the_app_reads_the_settings_from_app_state(client):
    service = client.app.state.orchestration
    assert service.settings == OrchestrationSettings()
    save(client.app.state.settings.db_path, {"nested_worker_max_depth": 3})
    assert service.settings.nested_worker_max_depth == 3
