import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def target_triple() -> str:
    result = subprocess.run(
        ["rustc", "--print", "host-tuple"], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def build(target: str) -> Path:
    dist = ROOT / "build" / "sidecar"
    work = ROOT / "build" / "pyinstaller"
    subprocess.run(
        [
            sys.executable, "-m", "PyInstaller", "--clean", "--noconfirm",
            "--distpath", str(dist), "--workpath", str(work),
            str(ROOT / "packaging" / "maestro_backend.spec"),
        ],
        cwd=ROOT,
        check=True,
    )
    suffix = ".exe" if "windows" in target else ""
    source = dist / f"maestro-backend{suffix}"
    destination = ROOT / "frontend" / "src-tauri" / "binaries" / f"maestro-backend-{target}{suffix}"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    destination.chmod(destination.stat().st_mode | 0o111)
    return destination


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", default=None)
    args = parser.parse_args()
    print(build(args.target or target_triple()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
