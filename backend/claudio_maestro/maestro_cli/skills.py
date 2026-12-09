"""The guides `maestro skills get` prints, read from `skill_docs/` inside the package.

Each skill has a folder `skill_docs/<name>/` with:
- `SKILL.md`, the stub a person installs in `~/.claude/skills/` (it tells the agent to run
  `maestro skills get <name>`);
- `guide.md`, the guide `skills get` prints;
- `references/<file>.md`, the documents the guide names at its action gates.
"""

from importlib.resources import files
from importlib.resources.abc import Traversable

_DOCS = files("claudio_maestro.maestro_cli") / "skill_docs"

_FULL_HEADER = (
    "\n\n---\n\n# Referências incluídas\n\n"
    "Estas referências pertencem ao guia acima, na mesma versão. Leia só os documentos "
    "que as portas de ação dele citarem.\n"
)


def _skill_dir(name: str) -> Traversable:
    if name not in skill_names():
        raise KeyError(name)
    return _DOCS / name


def skill_names() -> list[str]:
    """The skills that can be loaded, sorted."""
    return sorted(
        entry.name
        for entry in _DOCS.iterdir()
        if entry.is_dir() and (entry / "guide.md").is_file()
    )


def reference_names(name: str) -> list[str]:
    """The references of a skill, sorted, without folder or `.md` (`KeyError` if no such skill)."""
    folder = _skill_dir(name) / "references"
    if not folder.is_dir():
        return []
    return sorted(
        entry.name.removesuffix(".md")
        for entry in folder.iterdir()
        if entry.is_file() and entry.name.endswith(".md")
    )


def _normalize_reference(value: str) -> str:
    return value.strip().removeprefix("references/").removesuffix(".md")


def load_skill(name: str, *, full: bool = False, reference: str | None = None) -> str:
    """The guide of a skill; with `full`, the guide followed by every reference; with
    `reference`, only that one (`references/x.md`, `x.md` and `x` all name it).

    Raises `KeyError` for an unknown skill or reference and `ValueError` when `full` and
    `reference` are both given.
    """
    if full and reference is not None:
        raise ValueError("Use --full ou --reference, não os dois.")
    folder = _skill_dir(name)
    if reference is not None:
        selector = _normalize_reference(reference)
        # Only names found in the folder are ever turned into a path.
        if selector not in reference_names(name):
            raise KeyError(reference)
        return (folder / "references" / f"{selector}.md").read_text(encoding="utf-8")
    guide = (folder / "guide.md").read_text(encoding="utf-8")
    if not full:
        return guide
    documents = "".join(
        f"\n<!-- bundled-reference: references/{ref}.md -->\n\n"
        f"{(folder / 'references' / f'{ref}.md').read_text(encoding='utf-8').rstrip()}\n"
        for ref in reference_names(name)
    )
    if not documents:
        return guide
    return f"{guide.rstrip()}{_FULL_HEADER}{documents}"


def load_stub(name: str) -> str:
    """The `SKILL.md` stub that tells an agent to load the guide with `skills get`."""
    return (_skill_dir(name) / "SKILL.md").read_text(encoding="utf-8")
