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
