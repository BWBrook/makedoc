"""Exercise the commands a first-time user sees after init."""

import json
import shlex
from zipfile import ZipFile

import pytest

from makedoc.cli import main
from makedoc.receipt import load_snapshot
from support import needs_pdf


def test_init_preserves_private_ignore_rules_and_existing_work(tmp_path, capsys):
    dest = tmp_path / "new project"
    dest.mkdir()
    ignore = dest / ".gitignore"
    ignore.write_text("my-local-files/\n")
    assert main(["init", str(dest)]) == 0
    assert ignore.read_text() == "my-local-files/\n"
    output = capsys.readouterr().out
    assert "Kept the existing .gitignore" in output and "makedoc verify --packet review" in output
    (dest / "text/main.md").write_text("Work in progress")
    assert main(["init", str(dest)]) == 1
    assert (dest / "text/main.md").read_text() == "Work in progress"


@pytest.mark.parametrize("collision", ["link", "folder", "existing", "root"])
def test_init_preflights_every_destination_even_for_a_broken_link(tmp_path, collision):
    dest = tmp_path / "project"
    if collision == "root":
        dest.symlink_to(tmp_path, target_is_directory=True)
    else:
        dest.mkdir()
        if collision == "folder":
            (dest / "text").symlink_to(tmp_path, target_is_directory=True)
        else:
            (dest / "text").mkdir()
            if collision == "link":
                (dest / "text/figures.md").symlink_to(tmp_path / "other")
            else:
                (dest / "text/figures.md").write_text("Keep")
    assert main(["init", str(dest)]) == 1
    assert not (dest / "authors.yaml").exists() and not (tmp_path / "other").exists()
    assert not (tmp_path / "main.md").exists()


@needs_pdf
def test_start_from_a_clean_directory_and_export_only_the_review_copy(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    for folder in ("build", "proofs", "handoff"):
        assert f"/{folder}/" in (tmp_path / ".gitignore").read_text()
    assert main(["check", "--all", "--resolved"]) == 0
    assert main(["build", "--strict"]) == 0
    assert main(["verify", "--packet", "review", "--proof", "proofs/revision one"]) == 0
    expected = load_snapshot(tmp_path / "proofs/revision one")
    claim = [item for item in expected.details["profiles"]["blind"]["items"] if item["kind"] == "claim"]
    assert [item["text"] for item in claim] == ["42", "42"]
    command, = [line for line in capsys.readouterr().out.splitlines() if line.startswith("makedoc pack")]
    assert main([*shlex.split(command)[1:], "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["proof"]["fingerprint"] == expected.receipt["fingerprint"]
    assert [f.name for f in (tmp_path / "handoff/revision one").iterdir()] == ["manuscript.docx"]
    with ZipFile(tmp_path / "handoff/revision one/manuscript.docx") as file:
        assert b"First A. Author" not in file.read("word/document.xml")
        assert b"First A. Author" not in file.read("docProps/core.xml")
