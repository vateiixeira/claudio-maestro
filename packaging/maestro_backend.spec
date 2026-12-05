from pathlib import Path

from PyInstaller.utils.hooks import collect_all, copy_metadata

ROOT = Path(SPECPATH).parent

sdk_datas, sdk_binaries, sdk_hidden = collect_all("claude_agent_sdk")

a = Analysis(
    [str(ROOT / "backend" / "claudio_maestro" / "desktop_server.py")],
    pathex=[str(ROOT / "backend")],
    binaries=sdk_binaries,
    datas=[*sdk_datas, *copy_metadata("claudio-maestro")],
    hiddenimports=sdk_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="maestro-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
