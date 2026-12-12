from __future__ import annotations

import json
import urllib.request
from io import BytesIO
from pathlib import Path

import pytest

from makedoc.cli import main
from makedoc.csl import independent_parent
from makedoc.manifest import sha256_file
from support import FIXTURE_CSL, manuscript, needs_pandoc


def style(style_id: str, title: str, parent: str = "") -> bytes:
    link = f'<link rel="independent-parent" href="{parent}"/>' if parent else ""
    return (
        '<style xmlns="http://purl.org/net/xbiblio/csl"><info>'
        f"<title>{title}</title><id>http://www.zotero.org/styles/{style_id}</id>"
        f"{link}</info></style>"
    ).encode()


@pytest.fixture
def repository(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    Path("csl").mkdir()
    cache = tmp_path / ".cache" / "makedoc" / "zotero_styles.json"
    cache.parent.mkdir(parents=True)
    entries = []
    responses = {}
    cache.write_text("[]")

    def add(style_id: str, title: str, payload: bytes | None = None):
        href = f"https://example.org/{style_id}"
        entries.append({"name": style_id, "title": title, "href": href})
        cache.write_text(json.dumps(entries))
        responses[href] = payload if payload is not None else style(style_id, title)

    def download(request, **kwargs):
        return BytesIO(responses[request.full_url])

    monkeypatch.setattr(urllib.request, "urlopen", download)
    return add


def test_exact_remote_beats_weak_local_and_reports_style_id(repository, capsys) -> None:
    Path("csl/other.csl").write_bytes(style("journal-of-ecology", "Journal of Ecology"))
    repository("ecology-letters", "Ecology Letters")
    assert main(["csl", "search", "Ecology Letters"]) == 0
    listing = capsys.readouterr().out
    assert "[journal-of-ecology]" in listing and "[ecology-letters]" in listing
    assert "--style-id" in listing
    assert main(["csl", "fetch", "Ecology Letters", "--dest", "styles"]) == 0
    assert "[ecology-letters]" in capsys.readouterr().out
    assert Path("styles/ecology-letters.csl").is_file()


def test_equal_local_match_is_kept_until_forced(repository, capsys) -> None:
    local = Path("csl/field.csl")
    local.write_bytes(style("field", "Local edition"))
    repository("field", "Revised edition")
    assert main(["csl", "fetch", "Field"]) == 0
    assert "Resolved local" in capsys.readouterr().out
    assert local.read_bytes() == style("field", "Local edition")
    assert main(["csl", "fetch", "Field", "--force"]) == 0
    assert local.read_bytes() == style("field", "Revised edition")


@pytest.mark.parametrize("query", ["Field", "Field Science", "One Two Three Four Five Six Study"])
def test_fuzzy_or_tied_choices_require_explicit_id(repository, capsys, query) -> None:
    for name in ("alpha", "beta"):
        repository(name, "Field Science")
    repository("other", "One Two Three Four Five Six Unrelated")
    cmd = ["csl", "fetch", query]
    assert main(cmd) == 1
    error = capsys.readouterr().err
    assert "csl search" in error and "--style-id" in error
    assert main(cmd + ["--style-id", "unknown"]) == 1
    assert not list(Path("csl").iterdir())
    chosen = "other" if query.startswith("One") else "beta"
    assert main(cmd + ["--style-id", chosen]) == 0
    assert Path(f"csl/{chosen}.csl").is_file()


@pytest.mark.parametrize("payload", [b"<html><style/></html>", b"<style>", b"<style/>", style("wrong", "Field")])
def test_forced_invalid_download_preserves_prior_style(repository, payload, capsys) -> None:
    local = Path("csl/field.csl")
    local.write_bytes(style("field", "Local edition"))
    repository("field", "Field", payload)
    assert main(["csl", "fetch", "Field", "--force"]) == 1
    assert "Failed to download" in capsys.readouterr().err
    assert local.read_bytes() == style("field", "Local edition")


def test_index_error_allows_local_id_but_not_forced_refresh(repository, capsys) -> None:
    (Path.home() / ".cache/makedoc/zotero_styles.json").write_text("{")
    Path("csl/renamed.csl").write_bytes(style("field", "Local edition"))
    cmd = ["csl", "fetch", "Field"]
    assert main(cmd) == 0
    output = capsys.readouterr()
    assert "Remote index warning" in output.err and "renamed.csl" in output.out
    assert main(cmd + ["--force"]) == 1
    assert not Path("csl/field.csl").exists()


def test_dependent_style_is_preserved_and_names_its_parent(repository, capsys) -> None:
    parent = "https://example.org/parent"
    child = style("field", "Field", parent)
    repository("field", "Field", child)
    assert main(["csl", "fetch", "Field"]) == 0
    assert parent in capsys.readouterr().err
    downloaded = Path("csl/field.csl")
    assert downloaded.read_bytes() == child
    assert independent_parent(downloaded) == parent


@needs_pandoc
def test_build_tracks_local_parent_as_resolved_by_pandoc(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    parent = tmp_path / "parent.csl"
    parent.write_bytes(FIXTURE_CSL.read_bytes())
    child = tmp_path / "styles/child.csl"
    child.parent.mkdir()
    child.write_bytes(style("child", "Child", "parent.csl"))
    manuscript(tmp_path, "# Study\n\nBody.", csl=str(child))
    assert main(["build", "--strict", "--docx", "-c", "build.yaml"]) == 0
    manifest = json.loads(Path("out/p_build_manifest.json").read_bytes())
    hashes = {item["path"]: item["sha256"] for item in manifest["inputs"]}
    assert hashes[str(parent)] == sha256_file(parent)
    assert hashes[str(child)] == sha256_file(child)
    capsys.readouterr()
    assert main(["check", "--resolved", "--json", "-c", "build.yaml"]) == 0
    details = json.loads(capsys.readouterr().out)["measurements"]["p"]["citations"]
    assert details["style_sha256"] == [hashes[str(child)], hashes[str(parent)]]


@needs_pandoc
@pytest.mark.parametrize("parent,expected", [
    ("https://example.org/style", "Pin its independent-parent"),
    ("missing.csl", "Missing local CSL independent-parent"),
    ("child.csl", "Circular CSL independent-parent"),
])
def test_strict_rejects_unusable_parent_before_citeproc(tmp_path: Path, monkeypatch, capsys,
                                                       parent: str, expected: str) -> None:
    monkeypatch.chdir(tmp_path)
    Path("child.csl").write_bytes(style("child", "Child", parent))
    manuscript(tmp_path, "# Study\n\nBody.", csl="child.csl")
    assert main(["build", "--strict", "--docx", "-c", "build.yaml"]) == 1
    assert expected in capsys.readouterr().err
