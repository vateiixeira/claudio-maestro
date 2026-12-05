import argparse
import json
import shutil
from pathlib import Path
from urllib.parse import quote

REPO = "vateiixeira/claudio-maestro"
PLATFORMS = {
    "x86_64-unknown-linux-gnu": "linux-x86_64",
    "aarch64-apple-darwin": "darwin-aarch64",
    "x86_64-apple-darwin": "darwin-x86_64",
}
UPDATER_SUFFIXES = (".AppImage.sig", ".app.tar.gz.sig")
ASSET_SUFFIXES = (".AppImage", ".deb", ".dmg", ".app.tar.gz", *UPDATER_SUFFIXES)


def configure_updater(template: Path, public_key: str, output: Path) -> None:
    if not public_key.strip():
        raise ValueError("A chave pública do updater está vazia.")
    config = json.loads(template.read_text(encoding="utf-8"))
    updater = config["plugins"]["updater"]
    if not updater.get("endpoints"):
        raise ValueError("O updater precisa de pelo menos um endpoint HTTPS.")
    if any(not endpoint.startswith("https://") for endpoint in updater["endpoints"]):
        raise ValueError("Os endpoints do updater precisam usar HTTPS.")
    updater["pubkey"] = public_key.strip()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def copy_asset(source: Path, target: str, output: Path) -> str:
    name = f"{target}-{source.name}"
    destination = output / name
    if destination.exists():
        raise ValueError(f"Nome de artefato duplicado: {name}")
    shutil.copy2(source, destination)
    return name


def collect_release(
    artifacts: Path, output: Path, *, tag: str, version: str, notes: str, published_at: str
) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    platforms: dict[str, dict[str, str]] = {}
    for target, platform in PLATFORMS.items():
        folder = artifacts / target
        if not folder.is_dir():
            continue
        files = [path for path in folder.rglob("*") if path.is_file()]
        copied: dict[Path, str] = {}
        for source in files:
            if source.name.endswith(ASSET_SUFFIXES):
                copied[source] = copy_asset(source, target, output)
        for signature, unsigned_name in copied.items():
            if not signature.name.endswith(UPDATER_SUFFIXES):
                continue
            unsigned = signature.with_name(signature.name[:-4])
            if unsigned not in copied:
                raise ValueError(f"Assinatura sem pacote correspondente: {signature}")
            if platform in platforms:
                raise ValueError(f"Plataforma duplicada: {platform}")
            content = signature.read_text(encoding="utf-8").strip()
            if not content:
                raise ValueError(f"Assinatura vazia: {signature}")
            asset_name = copied[unsigned]
            platforms[platform] = {
                "signature": content,
                "url": f"https://github.com/{REPO}/releases/download/{tag}/{quote(asset_name)}",
            }
    if not platforms:
        raise ValueError("Nenhum pacote de atualização assinado foi encontrado.")
    manifest = {
        "version": version,
        "notes": notes,
        "pub_date": published_at,
        "platforms": platforms,
    }
    (output / "latest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    configure = commands.add_parser("configure")
    configure.add_argument("--template", type=Path, required=True)
    configure.add_argument("--public-key", required=True)
    configure.add_argument("--output", type=Path, required=True)
    manifest = commands.add_parser("manifest")
    manifest.add_argument("--artifacts", type=Path, required=True)
    manifest.add_argument("--output", type=Path, required=True)
    manifest.add_argument("--tag", required=True)
    manifest.add_argument("--version", required=True)
    manifest.add_argument("--notes", type=Path, required=True)
    manifest.add_argument("--published-at", required=True)
    args = parser.parse_args()
    if args.command == "configure":
        configure_updater(args.template, args.public_key, args.output)
    else:
        collect_release(
            args.artifacts, args.output, tag=args.tag, version=args.version,
            notes=args.notes.read_text(encoding="utf-8"), published_at=args.published_at,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
