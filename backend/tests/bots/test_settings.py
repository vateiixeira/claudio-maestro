"""The settings of the bots the person tunes: `confirm_delete_automation` (marco 52, task 2) is on by default, can be
turned off, and is saved apart from the others."""

import pytest

from claudio_maestro.bots import store


def test_confirm_delete_automation_defaults_on_and_can_be_turned_off(conn, db_path):
    assert store.BotsSettings().confirm_delete_automation is True
    assert store.load_bots_settings(db_path).confirm_delete_automation is True
    saved = store.save_bots_settings(conn, {"confirm_delete_automation": False})
    assert saved == store.BotsSettings(enabled=True, confirm_new_home=True, confirm_delete_automation=False)
    assert store.load_bots_settings(db_path).confirm_delete_automation is False
    # The others stay as they were, and it can be turned on again.
    assert store.save_bots_settings(conn, {"enabled": False}).confirm_delete_automation is False
    assert store.save_bots_settings(conn, {"confirm_delete_automation": True}).confirm_delete_automation is True
    assert store.load_bots_settings(db_path).enabled is False


def test_confirm_delete_automation_only_takes_a_boolean(conn, db_path):
    with pytest.raises(ValueError, match="A opção precisa ser verdadeiro ou falso."):
        store.save_bots_settings(conn, {"confirm_delete_automation": "não"})
    assert store.load_bots_settings(db_path).confirm_delete_automation is True


def test_a_saved_value_of_the_wrong_type_keeps_the_default(conn, db_path):
    conn.execute(
        "INSERT INTO app_state (key, value) VALUES (?, ?)",
        (store.BOTS_SETTINGS_KEY, '{"confirm_delete_automation": "x", "enabled": false}'),
    )
    conn.commit()
    loaded = store.load_bots_settings(db_path)
    assert loaded.confirm_delete_automation is True and loaded.enabled is False
