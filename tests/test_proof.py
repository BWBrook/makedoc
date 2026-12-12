"""An offline proof is a new, verified snapshot of the batch."""

import json
import os
import shutil
from html.parser import HTMLParser
from pathlib import Path

import pytest

from makedoc import proof
from makedoc.cli import main
from makedoc.manifest import sha256_file
from makedoc.receipt import fingerprint, load_snapshot
from support import manuscript, needs_pdf


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.anchors = set()

    def handle_starttag(self, tag, attrs):
        assert tag not in {"script", "iframe", "object", "embed", "form"}
        values = dict(attrs)
        if "id" in values:
            self.anchors.add(values["id"])
        for key in ("href", "src"):
            if key in values:
                self.links.append(values[key])


def assert_links(root: Path):
    page = Links()
    page.feed((root / "index.html").read_text())
    for link in page.links:
        if link.startswith("#"):
            assert link[1:] in page.anchors
        else:
            relative = link.split("#")[0]
            assert not relative.startswith("/") and ":" not in relative and ".." not in relative
            assert (root / relative).is_file()


@pytest.fixture(scope="module")
def proof_copy(tmp_path_factory):
    root = tmp_path_factory.mktemp("proof")
    manuscript(root, "# A winter study `<script>`\n\n## Results\n\nWe retained [42]{.C01 .V003} observations. "
               "The text `<script>alert('test')</script>` is a literal. []{.C01}\n")
    target = root / "proofs/r1"
    assert main(["verify", "-c", str(root / "build.yaml"), "--proof", str(target)]) == 0
    return target


@needs_pdf
def test_proof_is_self_contained_bound_and_escaped(proof_copy):
    snap = load_snapshot(proof_copy)
    receipt = snap.receipt
    assert receipt["profiles"] == ["p"] and receipt["packet"] is None
    assert receipt["fingerprint"] == fingerprint(receipt["files"])
    assert receipt["verification"] == "passed"
    assert {f["format"] for f in receipt["files"]} == {"docx", "pdf"}
    for f in receipt["files"]:
        path = proof_copy / f["path"]
        original = proof_copy.parents[1] / "out" / f["filename"]
        assert sha256_file(path) == f["sha256"] == sha256_file(original)
        assert not path.samefile(original) and not path.stat().st_mode & 0o222
    claims = [i for i in snap.details["profiles"]["p"]["items"] if i["kind"] == "claim"]
    assert [(c["keys"], c["text"]) for c in claims] == [(["C01", "V003"], "42"), (["C01"], "")]
    assert claims[0]["page"] == 1
    page = (proof_copy / "index.html").read_text()
    assert "&lt;script&gt;" in page and "<script>" not in page and "C01" in page and "Mention only" in page
    for path in ["receipt.json", "index.html", "details.json"]:
        assert str(proof_copy.parents[1]) not in (proof_copy / path).read_text()
    assert_links(proof_copy)


@needs_pdf
@pytest.mark.parametrize("damage", [
    "file", "added", "traversal", "link", "directory", "hardlink", "receipt", "unsupported", "index",
])
def test_refuse_damaged_or_redirected_proof(tmp_path, proof_copy, damage):
    root = tmp_path / "copy"
    shutil.copytree(proof_copy, root)
    path = root / "receipt.json"
    receipt = json.loads(path.read_text())
    first = root / receipt["files"][0]["path"]
    if damage in ("file", "index"):
        target = first if damage == "file" else root / "index.html"
        target.chmod(0o600)
        target.write_text("different")
    elif damage == "added":
        (root / "files/extra.docx").write_text("unreviewed")
    elif damage in ("link", "hardlink", "directory"):
        other = tmp_path / "outside"
        if damage == "directory":
            (root / "files").rename(other)
            (root / "files").symlink_to(other, target_is_directory=True)
        else:
            first.rename(other)
            if damage == "link":
                first.symlink_to(other)
            else:
                os.link(other, first)
    else:
        if damage == "unsupported":
            receipt["schema"] = 999
        elif damage == "traversal":
            receipt["files"][0]["path"] = "../outside.pdf"
            receipt["fingerprint"] = fingerprint(receipt["files"])
            del receipt["receipt_sha256"]
            receipt["receipt_sha256"] = fingerprint(receipt)
        else:
            receipt["run_id"] = "edited"
        path.chmod(0o600)
        path.write_text(json.dumps(receipt))
    with pytest.raises(ValueError):
        load_snapshot(root)


@needs_pdf
def test_occupied_proof_and_failed_staging_leave_previous_outputs(tmp_path, capsys, monkeypatch):
    manuscript(tmp_path, "# Report\n\nA new revision.")
    older = tmp_path / "out/p.pdf"
    older.parent.mkdir()
    older.write_bytes(b"old copy")
    occupied, target = tmp_path / "saved", tmp_path / "fresh"
    occupied.mkdir()
    command = ["verify", "-c", str(tmp_path / "build.yaml"), "--json", "--proof"]
    assert main([*command, str(occupied)]) == 1
    assert json.loads(capsys.readouterr().out)["findings"][0]["code"] == "DIRECTORY_OCCUPIED"

    def broken(*args):
        raise OSError("storage full")

    monkeypatch.setattr(proof, "copy_member", broken)
    assert main([*command, str(target)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["not_run"] == ["publish"] and not result["installed"] and "proof" not in result
    assert older.read_bytes() == b"old copy" and not target.exists()
    assert list(older.parent.iterdir()) == [older]
    assert not list(tmp_path.rglob(".makedoc-*"))


@needs_pdf
def test_gallery_uses_safe_shared_previews_and_escaped_alt(tmp_path):
    from support import TESTBED
    original = TESTBED / "study/rain.png"
    manuscript(tmp_path, f'# Report\n\n![]({original}){{#fig-brief width=30% fig-alt="North < south?"}}\n\n'
               f'![Average.]({original}){{#fig-main width=30% fig-alt="Photo & map."}}',
               figures={"placement": "in_place"})
    target = tmp_path / "proof"
    assert main(["verify", "-c", str(tmp_path / "build.yaml"), "--proof", str(target)]) == 0
    snap = load_snapshot(target)
    assert len(list((target / "media").iterdir())) == 1
    entries = [i for i in snap.details["profiles"]["p"]["items"] if i["kind"] == "image"]
    assert entries[0]["thumbnail"] == entries[1]["thumbnail"]
    page = (target / "index.html").read_text()
    assert "North &lt; south?" in page and "Photo &amp; map." in page and "dpi" in page
    assert_links(target)


@needs_pdf
def test_repeat_build_ignores_packaging_and_preserves_lists(tmp_path, proof_copy, capsys):
    config = proof_copy.parents[1] / "build.yaml"
    assert main(["verify", "-c", str(config), "--against", str(proof_copy)]) == 1
    assert "requires --proof" in capsys.readouterr().err
    command = ["verify", "-c", str(config), "--against", str(proof_copy), "--proof", str(tmp_path / "repeat")]
    assert main([*command, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["proof"]["changes"] == 0
    result = load_snapshot(tmp_path / "repeat")
    assert result.details["changes"] == []
    assert result.receipt["against"]["receipt_sha256"] == load_snapshot(proof_copy).receipt["receipt_sha256"]
    assert_links(result.root)


@needs_pdf
def test_changed_value_artwork_numbering_record_and_omitted_profile(tmp_path):
    import yaml
    from support import TESTBED

    a, b = tmp_path / "first", tmp_path / "next"
    shutil.copytree(TESTBED, tmp_path / "pilot", ignore=shutil.ignore_patterns("build"))
    study = tmp_path / "pilot/study"
    source = study / "article.md"
    fig = next(line for line in source.read_text().splitlines() if line.startswith("!["))
    added = '![Sampling.](coverage.png){#fig-second width=40% fig-alt="Coverage."}'
    source.write_text(source.read_text().replace(fig, fig + "\n\n" + added))
    config = tmp_path / "pilot/settings/study.yaml"
    raw = yaml.safe_load(config.read_text())
    raw.pop("packets")
    raw["default_profile"] = "blind"
    raw["profiles"] = {k: raw["profiles"][k] for k in ("blind", "si")}
    config.write_text(yaml.safe_dump(raw))
    command = ["verify", "-c", str(config), "--proof"]
    assert main([*command, str(a), "--all"]) == 0
    source.write_text(source.read_text().replace(fig + "\n\n" + added, added + "\n\n" + fig)
                      .replace("[29]", "[32]").replace("Gauge counts and regional means.", "Revised means."))
    shutil.copyfile(study / "coverage.png", study / "rain.png")
    bib = tmp_path / "pilot/references/fixture_refs.yaml"
    bib.write_text(bib.read_text().replace("Synthetic workflow validation", "Edited title"))
    assert main([*command, str(b), "-p", "blind", "--against", str(a)]) == 0
    changes = load_snapshot(b).details["changes"]
    kinds = [entry["kind"] for entry in changes]
    assert kinds.count("number") == 2
    assert {"claim", "artwork", "order", "record", "membership", "object"} <= set(kinds)
    assert not {"layout", "passage"}.intersection(kinds)
    assert any("caption" in entry["summary"] for entry in changes)
    claim = next(entry for entry in changes if entry["kind"] == "claim")
    assert (claim["before"], claim["after"], claim["claim"]) == ("29", "32", "C02")
    assert claim["location"]["section"] == "abstract"
    images = next(entry["images"] for entry in changes if entry["kind"] == "artwork")
    assert len(set(images)) == 2 and all((b / path).is_file() for path in images)
    a.rename(tmp_path / "moved")
    assert_links(b)
    html = (b / "index.html").read_text()
    assert "Check all occurrences of C02" in html and "Profile omitted" in html
    assert "Edited title" in html and "Synthetic workflow validation" in html
    assert "No differences" not in html and str(a) not in html


@needs_pdf
def test_compared_excerpts_reach_a_late_sign_change_in_prose_and_a_numbered_table(tmp_path):
    text = ("# Winter surveys\n\n## Results\n\n"
            "We followed the same route at each station throughout the survey period. "
            "The winter observations were restricted to the sites without any recent construction, "
            "and the net difference across all sites was −0.58 mm.\n\n"
            "::: {#tbl-late .numbered}\n\n| Station | Net change (mm) |\n|:--------|----------------:|\n"
            + "".join(f"| S{i} | {i}.5 |\n" for i in range(1, 10))
            + "| S10 | −0.58 |\n\n: Changes by site.\n\n:::\n")
    manuscript(tmp_path, text)
    args = ["verify", "-c", str(tmp_path / "build.yaml"), "--proof"]
    original, revised = tmp_path / "a", tmp_path / "b"
    assert main([*args, str(original)]) == 0
    (tmp_path / "main.md").write_text(text.replace("−0.58", "0.58"))
    assert main([*args, str(revised), "--against", str(original)]) == 0
    table, passage = load_snapshot(revised).details["changes"]
    assert "row 11 (including headings)" in table["summary"]
    assert (table["before"], table["after"]) == ("S10 | −0.58", "S10 | 0.58")
    assert passage["before"].endswith("was −0.58 mm.") and passage["after"].endswith("was 0.58 mm.")
    assert passage["before"].replace("−", "") == passage["after"]
    assert "−0.58" in (revised / "index.html").read_text()


def test_a_row_added_in_the_middle_is_not_paired_with_the_next_station():
    from makedoc.compare import _table_edit

    def rows(*names):
        return {"row_index": [{"text": row, "sha256": fingerprint(row)} for row in names]}

    a, b = rows("Site", "A", "C"), rows("Site", "A", "B", "C")
    where, before, after = _table_edit(a, b)
    assert "row 3" in where and (before, after) == ("", "B")
    assert _table_edit(b, a)[1:] == ("B", "")


@needs_pdf
def test_identity_and_output_roles_count_even_with_no_new_text(tmp_path, proof_copy):
    from copy import deepcopy
    from makedoc.compare import compare

    old = load_snapshot(proof_copy)
    receipt = deepcopy(old.receipt)
    receipt["files"][0]["export"] = "article.pdf"
    receipt["build"]["tool_versions"]["pandoc"] = "other"
    changes = compare(tmp_path, old, receipt, old.details)
    assert [c["kind"] for c in changes] == ["toolchain", "membership"]
    assert changes[-1]["after"].endswith("article.pdf")


@pytest.mark.parametrize("flag,absent", [
    ("--render-docx", {"soffice", "libreoffice"}), ("--thumbnails", {"pdftoppm"}),
])
def test_explicit_preview_needs_tool_and_proof(tmp_path, monkeypatch, flag, absent, capsys):
    manuscript(tmp_path, "# A document")
    real = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: None if name in absent else real(name))
    command = ["verify", "-c", str(tmp_path / "build.yaml"), flag, "--json"]
    assert main(command) == 1
    assert "requires --proof" in json.loads(capsys.readouterr().out)["findings"][0]["message"]
    assert main([*command, "--proof", str(tmp_path / "new")]) == 1
    issue = json.loads(capsys.readouterr().out)["findings"][0]
    assert issue["code"] == "PREVIEW_TOOL" and flag in issue["remedy"]
    assert not (tmp_path / "new").exists()


@needs_pdf
@pytest.mark.skipif(not shutil.which("pdftoppm"), reason="needs Poppler")
@pytest.mark.parametrize("office", [False, True])
def test_page_previews_are_private_and_bound(tmp_path, proof_copy, office):
    if office and not (shutil.which("soffice") or shutil.which("libreoffice")):
        pytest.skip("needs LibreOffice")
    target = tmp_path / "pages"
    cmd = ["verify", "-c", str(proof_copy.parents[1] / "build.yaml"), "--proof", str(target),
           "--against", str(proof_copy), "--thumbnails"]
    assert main([*cmd, *(["--render-docx"] if office else [])]) == 0
    result = load_snapshot(target)
    previews = result.details["profiles"]["p"]["previews"]
    assert set(previews) == ({"pdf", "docx"} if office else {"pdf"})
    assert not result.details["changes"]
    assert len(result.receipt["files"]) == 2
    for view in previews.values():
        assert len(view["thumbnails"]) == view["pages"] == 1
        assert (target / view["thumbnails"][0]).read_bytes().startswith(b"\x89PNG")
    assert_links(target)
    if office:
        assert result.receipt["docx_renderer"].startswith("LibreOffice ")
        assert (target / previews["docx"]["path"]).read_bytes().startswith(b"%PDF")
        assert "Open the original files in Word" in (target / "index.html").read_text()
    path = target / previews["pdf"]["thumbnails"][0]
    path.chmod(0o600)
    path.write_bytes(b"bad image")
    with pytest.raises(ValueError, match="reviewed bytes"):
        load_snapshot(target)


def test_office_profile_is_disposable_and_missing_output_fails(tmp_path, monkeypatch):
    from makedoc import preview

    calls = []
    def fake(command, *args):
        calls.append(command)
        return "LibreOffice 24.8"

    monkeypatch.setattr(preview, "_run", fake)
    with pytest.raises(ValueError, match="no preview"):
        preview._office(tmp_path, "office", [{"path": "files/001-paper.docx", "format": "docx"}])
    assert calls[0][1] == calls[1][1] and calls[1][1].startswith("-env:UserInstallation=file:")
    assert "--headless" in calls[1] and "--convert-to" in calls[1]
    assert not Path(calls[1][calls[1].index("--outdir") + 1]).exists()


def test_a_repeated_binding_locates_the_first_changed_occurrence():
    from makedoc.compare import _bound_edits

    def doc(*values):
        return {"items": [{"kind": "claim", "keys": ["C01", "V003"], "block": n, "text": value,
                           "text_sha256": fingerprint(value)} for n, value in enumerate(values, 1)]}
    edits = []
    _bound_edits(doc("42", "42"), doc("42", "43"), lambda *args, **kw: edits.append(args))
    assert len(edits) == 1 and edits[0][4]["block"] == 2
