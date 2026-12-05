import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "release.py"
_spec = importlib.util.spec_from_file_location("release_desktop_script", SCRIPT)
release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release)


def desktop_files(repo: Path) -> None:
    folder = repo / "frontend/src-tauri"
    folder.mkdir(parents=True)
    (folder / "tauri.conf.json").write_text('{"version": "0.13.0"}\n')
    (folder / "Cargo.toml").write_text('[package]\nname = "claudio-maestro-desktop"\nversion = "0.13.0"\n')
    (folder / "Cargo.lock").write_text(
        '[[package]]\nname = "other"\nversion = "1.0.0"\n\n'
        '[[package]]\nname = "claudio-maestro-desktop"\nversion = "0.13.0"\n'
    )


def test_desktop_version_changes_cover_all_manifests(tmp_path: Path):
    desktop_files(tmp_path)
    changes = release.desktop_version_changes(tmp_path, "0.14.0")
    assert len(changes) == 3
    for path, text in changes:
        assert '"0.14.0"' in text or 'version = "0.14.0"' in text
        path.write_text(text)
    release.validate_desktop_versions(tmp_path, "0.14.0")
    assert 'name = "other"\nversion = "1.0.0"' in (tmp_path / "frontend/src-tauri/Cargo.lock").read_text()


def test_desktop_version_validation_rejects_drift(tmp_path: Path):
    desktop_files(tmp_path)
    with pytest.raises(release.ReleaseError, match="não é 0.14.0"):
        release.validate_desktop_versions(tmp_path, "0.14.0")


def test_old_repositories_without_desktop_files_are_unchanged(tmp_path: Path):
    assert release.desktop_version_changes(tmp_path, "0.14.0") == []
