import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "desktop_release.py"
_spec = importlib.util.spec_from_file_location("desktop_release_script", SCRIPT)
desktop_release = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(desktop_release)
collect_release = desktop_release.collect_release
configure_updater = desktop_release.configure_updater


def test_configure_updater_requires_https_and_writes_public_key(tmp_path: Path):
    template = tmp_path / "template.json"
    template.write_text(json.dumps({
        "plugins": {"updater": {"endpoints": ["https://example.com/latest.json"]}},
    }))
    output = tmp_path / "out.json"
    configure_updater(template, "public-key", output)
    assert json.loads(output.read_text())["plugins"]["updater"]["pubkey"] == "public-key"
    template.write_text(json.dumps({
        "plugins": {"updater": {"endpoints": ["http://insecure.example"]}},
    }))
    with pytest.raises(ValueError, match="HTTPS"):
        configure_updater(template, "key", output)


def test_collect_release_prefixes_targets_and_builds_manifest(tmp_path: Path):
    artifacts = tmp_path / "artifacts"
    linux = artifacts / "x86_64-unknown-linux-gnu" / "appimage"
    mac = artifacts / "aarch64-apple-darwin" / "macos"
    linux.mkdir(parents=True)
    mac.mkdir(parents=True)
    (linux / "Maestro.AppImage").write_bytes(b"linux")
    (linux / "Maestro.AppImage.sig").write_text("linux-signature")
    (linux / "Maestro.deb").write_bytes(b"deb")
    (mac / "Maestro.app.tar.gz").write_bytes(b"mac")
    (mac / "Maestro.app.tar.gz.sig").write_text("mac-signature")
    (mac / "Maestro.dmg").write_bytes(b"dmg")
    output = tmp_path / "release"
    manifest = collect_release(
        artifacts, output, tag="v0.14.0", version="0.14.0", notes="Notas", published_at="2026-12-05T12:00:00Z",
    )
    assert manifest["platforms"]["linux-x86_64"]["signature"] == "linux-signature"
    assert manifest["platforms"]["darwin-aarch64"]["signature"] == "mac-signature"
    assert manifest["platforms"]["linux-x86_64"]["url"].endswith(
        "x86_64-unknown-linux-gnu-Maestro.AppImage"
    )
    assert (output / "latest.json").is_file()
    assert (output / "aarch64-apple-darwin-Maestro.dmg").is_file()


def test_collect_release_refuses_signature_without_package(tmp_path: Path):
    folder = tmp_path / "artifacts" / "x86_64-unknown-linux-gnu"
    folder.mkdir(parents=True)
    (folder / "Maestro.AppImage.sig").write_text("signature")
    with pytest.raises(ValueError, match="sem pacote"):
        collect_release(
            tmp_path / "artifacts", tmp_path / "out", tag="v1", version="1", notes="", published_at="",
        )
