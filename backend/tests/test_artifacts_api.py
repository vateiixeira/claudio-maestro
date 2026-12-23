"""Identifier-based reads for artifacts and safe reads for files cited in replies."""

import os
import shutil
import time
from hashlib import sha256

import pytest
from test_git_api import add_project, api, factory, spawn  # noqa: F401 (fixtures)

from claudio_maestro import sessiontemp
from claudio_maestro.cliwatch import history_folder_name


@pytest.fixture
def artifacts(tmp_path, monkeypatch):
    root = tmp_path / "artifacts"
    root.mkdir()
    monkeypatch.setattr("claudio_maestro.api.artifacts.ARTIFACT_ROOT", root)
    return root


def artifact_url(*parts):
    key = ".".join(sha256(part.encode()).hexdigest() for part in parts)
    return f"/api/artifacts/{key}"


def test_reads_file_as_attachment_and_requires_app_header(api, artifacts):  # noqa: F811
    name = "Prévia A.html"
    content = b"<!doctype html><h1>Preview</h1>"
    (artifacts / name).write_bytes(content)

    response = api.get(artifact_url(name))
    assert response.status_code == 200
    assert response.content == content
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.headers["content-disposition"] == "attachment"
    assert response.headers["cache-control"] == "no-store"
    assert api.get(artifact_url(name), headers={"X-Maestro": ""}).status_code == 403


def test_refuses_missing_hidden_nested_link_and_special_files(api, artifacts, tmp_path):  # noqa: F811
    outside = tmp_path / "outside.html"
    outside.write_text("secret")
    (artifacts / ".oculto.html").write_text("hidden")
    (artifacts / "pasta").mkdir()
    (artifacts / "pasta" / "index.html").write_text("nested")
    (artifacts / "atalho.html").symlink_to(outside)
    os.link(outside, artifacts / "vinculo.html")
    os.mkfifo(artifacts / "pipe.html")

    for name in (
        "fora.html", ".oculto.html", "pasta", "pasta/index.html", "atalho.html",
        "vinculo.html", "pipe.html", "../outside.html",
    ):
        assert api.get(artifact_url(name)).status_code == 404, name
    assert api.get("/api/artifacts/outside.html").status_code == 404


def test_rejects_oversized_file(api, artifacts, monkeypatch):  # noqa: F811
    monkeypatch.setattr("claudio_maestro.api.artifacts.MAX_ARTIFACT_BYTES", 2)
    (artifacts / "grande.html").write_bytes(b"123")
    assert api.get(artifact_url("grande.html")).status_code == 413


def test_reads_nested_artifacts_by_directory_identifiers(api, artifacts, tmp_path):  # noqa: F811
    folder = artifacts / "entregas" / "comparação"
    folder.mkdir(parents=True)
    (folder / "menu.html").write_text("<h1>Propostas</h1>")
    response = api.get(artifact_url("entregas", "comparação", "menu.html"))
    assert response.status_code == 200
    assert response.text == "<h1>Propostas</h1>"
    assert response.headers["content-disposition"] == "attachment"

    (tmp_path / "menu.html").write_text("privado")
    (artifacts / "atalho").symlink_to(tmp_path, target_is_directory=True)
    (folder / "link.html").symlink_to(tmp_path / "menu.html")
    (folder / ".oculto.html").write_text("oculto")
    os.link(tmp_path / "menu.html", folder / "hard.html")
    for parts in [
        ("atalho", "menu.html"), ("..", "menu.html"),
        *(('entregas', 'comparação', name) for name in ("link.html", ".oculto.html", "hard.html")),
    ]:
        assert api.get(artifact_url(*parts)).status_code == 404

    folder.chmod(0o777)
    assert api.get(artifact_url("entregas", "comparação", "menu.html")).status_code == 404


def make_session(api, root):  # noqa: F811
    project = add_project(api, root)
    response = api.post(f"/api/projects/{project['id']}/sessions")
    assert response.status_code == 201
    return response.json()["session_id"]


def scratchpad_url(sid, path):
    key = sha256(os.fsencode(path)).hexdigest()
    return f"/api/sessions/{sid}/scratchpad/{key}"


@pytest.fixture
def scratchpad(api, home, tmp_path, monkeypatch):  # noqa: F811
    root = home / "meu-projeto"
    sid = make_session(api, root)
    monkeypatch.setattr("claudio_maestro.api.artifacts.gettempdir", lambda: str(tmp_path))
    folder = (
        tmp_path / f"claude-{os.getuid()}" / history_folder_name(str(root)) / sid / "scratchpad"
    )
    folder.mkdir(parents=True)
    return sid, folder


def test_reads_only_the_scratchpad_of_a_claude_session(api, home, scratchpad):  # noqa: F811
    sid, folder = scratchpad
    target = folder / "migração SQL.sql"
    target.write_bytes(b"SELECT 1;\n")
    url = scratchpad_url(sid, target)

    response = api.get(url)
    assert response.status_code == 200
    assert response.content == b"SELECT 1;\n"
    assert response.headers["content-disposition"] == "attachment"
    assert api.get(url, headers={"X-Maestro": ""}).status_code == 403

    other = make_session(api, home / "outro-projeto")
    assert api.get(scratchpad_url(other, target)).status_code == 404
    record = api.app.state.sessions.get(sid).record
    record.provider = "codex"
    assert api.get(url).status_code == 404


def test_scratchpad_answers_404_after_the_cleanup(api, home, scratchpad, monkeypatch):  # noqa: F811
    sid, folder = scratchpad
    target = folder / "relatorio.txt"
    target.write_bytes(b"resultado")
    url = scratchpad_url(sid, target)
    assert api.get(url).status_code == 200
    monkeypatch.setattr("claudio_maestro.sessiontemp.gettempdir", lambda: str(folder.parents[3]))

    # The sweep drops the whole session folder: the link in the chat is a clean 404.
    found = sessiontemp.stale_session_folders(24 * 3600, time.time() + 3 * 86_400)
    assert [item.session_id for item in found] == [sid]
    assert sessiontemp.delete_session_folder(found[0], 24 * 3600, time.time() + 3 * 86_400)
    assert not folder.exists()
    assert api.get(url).status_code == 404

    # Same when only the scratchpad is gone and the slug folder is left.
    folder.mkdir(parents=True)
    target.write_bytes(b"resultado")
    assert api.get(url).status_code == 200
    shutil.rmtree(folder)
    assert api.get(url).status_code == 404


def test_scratchpad_rejects_links_hidden_files_and_untrusted_directories(api, scratchpad):  # noqa: F811
    sid, folder = scratchpad
    outside = folder.parent / "fora.sql"
    outside.write_text("privado")
    (folder / ".oculto.sql").write_text("oculto")
    (folder / "simbolico.sql").symlink_to(outside)
    os.link(outside, folder / "fisico.sql")
    os.mkfifo(folder / "fifo.sql")
    for path in (outside, *(folder / name for name in (".oculto.sql", "simbolico.sql", "fisico.sql", "fifo.sql"))):
        assert api.get(scratchpad_url(sid, path)).status_code == 404

    target = folder / "visivel.sql"
    target.write_text("ok")
    folder.chmod(0o777)
    assert api.get(scratchpad_url(sid, target)).status_code == 404
    real_folder = folder.rename(folder.with_name("scratchpad-real"))
    folder.symlink_to(real_folder, target_is_directory=True)
    assert api.get(scratchpad_url(sid, target)).status_code == 404


def test_reads_files_in_folders_of_the_scratchpad(api, scratchpad):  # noqa: F811
    sid, folder = scratchpad
    target = folder / "prints" / "antes" / "tela 1.png"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"png")

    def url(*names):
        # The first key is the whole path of the entry in the scratchpad; the next ones, names.
        first = sha256(os.fsencode(folder / names[0])).hexdigest()
        return "/".join((f"/api/sessions/{sid}/scratchpad", ".".join(
            [first, *(sha256(name.encode()).hexdigest() for name in names[1:])]
        )))

    assert api.get(url("prints", "antes", "tela 1.png")).content == b"png"
    assert api.get(url("prints", "antes")).status_code == 404
    assert api.get(url("prints", "antes", "..")).status_code == 404
    outside = folder.parent / "fora"
    outside.mkdir()
    (outside / "segredo.txt").write_text("privado")
    (folder / "atalho").symlink_to(outside, target_is_directory=True)
    assert api.get(url("atalho", "segredo.txt")).status_code == 404
    (folder / "prints").chmod(0o777)
    assert api.get(url("prints", "antes", "tela 1.png")).status_code == 404


def test_reads_project_file_without_allowing_outside_paths(api, home, tmp_path):  # noqa: F811
    root = home / "projeto"
    sid = make_session(api, root)
    target = root / "reserva.py"
    target.write_text("print('oi')\n")
    outside = tmp_path / "segredo.py"
    outside.write_text("privado")
    (root / "fora.py").symlink_to(outside)
    url = f"/api/sessions/{sid}/arquivo"

    for path in (target.name, str(target)):
        response = api.get(url, params={"path": path})
        assert response.status_code == 200
        assert response.content == target.read_bytes()
        assert response.headers["x-content-type-options"] == "nosniff"
    for path in (str(outside), "fora.py", "../segredo.py"):
        assert api.get(url, params={"path": path}).status_code == 403
