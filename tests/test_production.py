"""Original artwork in a packet must be explicitly bound, traceable and byte exact."""

import json
import shutil
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml
from PIL import Image
from pypdf import PdfWriter

from makedoc import build
from makedoc.cli import main
from makedoc.packet import delivery
from makedoc.receipt import load_snapshot
from support import TESTBED, docx_stats, needs_pandoc, needs_pdf, needs_poppler, pdf_text, squash
from test_proof import assert_links


def arrangements(root: Path):
    shutil.copytree(TESTBED, root / "paper", ignore=shutil.ignore_patterns("build"))
    base = root / "paper"
    return base / "settings/destinations.yaml", base / "study/layouts.md"


@needs_pdf
def test_explicit_production_deliveries_are_independent_of_docx(tmp_path):
    config, source = arrangements(tmp_path)
    proof, out = tmp_path / "private", tmp_path / "delivery"
    work = tmp_path / "intermediates"
    assert main(["verify", "--packet", "production", "-c", str(config), "--proof", str(proof),
                 "--workdir", str(work)]) == 0
    snap = load_snapshot(proof)
    assert_links(proof)
    names = delivery(snap.receipt)
    assert [f["export"] for f in names] == ["article.docx", "Fig1.tif", "Fig2.tif"]
    assert [(f["id"], f["pixels"], f["dpi"]) for f in names[1:]] == [
        ("fig-rain", [1980, 973], [360, 360]), ("fig-gauges", [1980, 973], [360, 360])]
    page = (proof / "index.html").read_text()
    assert "Supplied artwork" in page and "1980 × 973 px" in page
    assert str(source.parent) not in page
    assert "delivery" not in (work / "resolved.json").read_text()
    assert main(["pack", "production", "--from", str(proof), "--out", str(out)]) == 0
    with ZipFile(out / "article.docx") as doc:
        assert b".tif" not in doc.read("word/document.xml")
    assert {f.name for f in out.iterdir()} == {"article.docx", "Fig1.tif", "Fig2.tif"}
    for number, stem in enumerate(("rain", "coverage"), 1):
        assert (out / f"Fig{number}.tif").read_bytes() == (source.parent / f"art/{stem}.tif").read_bytes()


@needs_pandoc
@pytest.mark.parametrize("change,pattern", [
    ("missing", "Missing delivery"), ("absent", "Add delivery"), ("repeat", "already uses"),
    ("double", "more than one"), ("web", "local artwork"), ("nested", "top-level"),
    ("type", "does not match"), ("invalid", "does not match"), ("multi", "single image"),
    ("pages", "single-page"), ("empty", "local artwork"), ("eps", "bounding box"),
])
def test_bad_art_is_named_at_resolved_check(tmp_path, capsys, change, pattern):
    config, source = arrangements(tmp_path)
    art = source.parent / "art/rain.tif"
    replacement = {
        "missing": 'delivery="art/absent.tif"', "absent": "", "repeat": 'delivery="art/coverage.tif"',
        "double": 'delivery="art/one.tif" delivery="art/two.tif"',
        "web": 'delivery="https://example.org/art.tif"', "empty": 'delivery=""',
        "pages": 'delivery="art/pair.pdf"', "eps": 'delivery="art/fault.eps"',
    }.get(change)
    if replacement is not None:
        source.write_text(source.read_text().replace('delivery="art/rain.tif"', replacement))
    if change == "type":
        shutil.copyfile(source.parent / "rain.png", art)
    elif change == "invalid":
        art.write_bytes(b"not tiff")
    elif change == "multi":
        image = Image.new("RGB", (4, 4))
        image.save(art, save_all=True, append_images=[image.copy()])
    elif change == "pages":
        pdf = PdfWriter()
        for _ in range(2):
            pdf.add_blank_page(120, 120)
        pdf.write(art.parent / "pair.pdf")
    elif change == "nested":
        source.write_text(source.read_text() + '\n\nA ![site](rain.png){delivery="art/rain.tif"} in text.\n')
    elif change == "eps":
        (art.parent / "fault.eps").write_bytes(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 1 0 2\n")
    assert main(["check", "-c", str(config), "--resolved", "-p", "production", "--json"]) == 1
    results = json.loads(capsys.readouterr().out)
    assert any(pattern in item["message"] for item in results["findings"]), results["findings"]
    assert not (config.parents[1] / "build").exists()


@needs_pdf
@pytest.mark.parametrize("problem", ["opaque", "metadata", "collision", "missing", "not_selected"])
def test_reject_bad_delivery_before_writers(tmp_path, monkeypatch, capsys, problem):
    config, source = arrangements(tmp_path)
    values = yaml.safe_load(config.read_text())
    raw = values["packets"]["production"]
    raw["anonymous"] = True
    def forbidden(*args, **kwargs):
        pytest.fail("invalid packet reached the writer")
    monkeypatch.setattr(build, "_render", forbidden)
    if problem == "opaque":
        pdf = PdfWriter()
        pdf.add_blank_page(120, 120)
        pdf.write(source.parent / "art/rain.pdf")
        source.write_text(source.read_text().replace("rain.tif", "rain.pdf"))
    elif problem == "metadata":
        Image.new("RGB", (32, 32)).save(source.parent / "art/rain.tif", tiffinfo={315: "Hidden Artist"})
    elif problem == "collision":
        raw["files"][0].update(format="pdf", **{"as": "fig1.pdf"})
        pdf = PdfWriter()
        pdf.add_blank_page(120, 120)
        pdf.write(source.parent / "art/rain.pdf")
        source.write_text(source.read_text().replace("rain.tif", "rain.pdf"))
        raw["anonymous"] = False
    elif problem == "missing":
        source.write_text(source.read_text().replace('delivery="art/rain.tif"', ""))
    else:
        raw["figures_from"] = ["review"]
    config.write_text(yaml.safe_dump(values))
    target = tmp_path / "new"
    assert main(["verify", "-c", str(config), "--packet", "production", "--proof", str(target), "--json"]) == 1
    output = capsys.readouterr().out
    assert "Hidden Artist" not in output and not target.exists()
    error = json.loads(output)["findings"][0]
    assert error["code"] == {"opaque": "ANONYMOUS_CONTENT", "metadata": "ANONYMOUS_CONTENT",
                             "missing": "ARTWORK_MISSING"}.get(problem, "PACKET_CONFIG")


@needs_pdf
def test_asset_mutation_aborts_publication(tmp_path, monkeypatch):
    config, source = arrangements(tmp_path)
    target = tmp_path / "new"
    render = build._render
    def altered(*args, **kwargs):
        staged = render(*args, **kwargs)
        image = source.parent / "art/rain.tif"
        image.write_bytes(image.read_bytes() + b"new art")
        return staged
    monkeypatch.setattr(build, "_render", altered)
    assert main(["verify", "-c", str(config), "--packet", "production", "--proof", str(target)]) == 1
    assert not target.exists()
    assert not list((config.parents[1] / "build").rglob("*.docx"))


@needs_pdf
def test_anonymous_raster_delivery_and_revision_of_only_the_supplied_file(tmp_path):
    config, source = arrangements(tmp_path)
    values = yaml.safe_load(config.read_text())
    values["packets"]["production"]["anonymous"] = True
    config.write_text(yaml.safe_dump(values))
    command = ["verify", "--packet", "production", "-c", str(config), "--proof"]
    a, b = tmp_path / "first", tmp_path / "second"
    assert main([*command, str(a)]) == 0
    # Re-encode one of the production files, leaving proof art and manuscript untouched.
    path = source.parent / "art/coverage.tif"
    with Image.open(path) as image:
        updated = image.copy()
    updated.save(path, compression="tiff_lzw", dpi=(300, 300))
    assert main([*command, str(b), "--against", str(a)]) == 0
    change, = load_snapshot(b).details["changes"]
    assert change["summary"] == "Production file changed · #fig-gauges"
    assert change["before"] == change["after"] == "Fig2.tif"
    assert_links(b)


@needs_pdf
@needs_poppler
def test_legends_at_end_with_originals_even_for_private_preview(tmp_path):
    config, _ = arrangements(tmp_path)
    target = tmp_path / "preview"
    assert main(["verify", "-c", str(config), "-p", "production", "--proof", str(target)]) == 0
    receipt = load_snapshot(target).receipt
    assert delivery(receipt) == []
    files = {f["filename"]: target / f["path"] for f in receipt["files"]}
    assert set(files) == {"production.pdf", "production.docx", "Fig1.tif", "Fig2.tif"}
    word, tables, drawings = docx_stats(files["production.docx"])
    assert (tables, drawings) == (2, 0)
    for body in (squash(word), squash(pdf_text(files["production.pdf"]))):
        order = ["regional totals appear in Fig. 2", "References", "Synthetic Workflow", "Figure legends",
                 "Fig. 1. The northern catchment", "Fig. 2. Two more gauges"]
        positions = [body.index(s) for s in order]
        assert positions == sorted(positions)
        assert all(body.count(s) == 1 for s in order)
    assert main(["pack", "production", "--from", str(target), "--out", str(tmp_path / "bad")]) == 1


@pytest.mark.parametrize("bad", ["absent", "omitted", "second"])
def test_legends_only_requires_matching_packet_declaration(tmp_path, capsys, bad):
    config, _ = arrangements(tmp_path)
    data = yaml.safe_load(config.read_text())
    if bad == "absent":
        data.pop("packets")
    elif bad == "omitted":
        del data["packets"]["production"]["figures_from"]
    else:
        data["packets"]["other"] = {"anonymous": False, "files": data["packets"]["production"]["files"]}
    config.write_text(yaml.safe_dump(data))
    assert main(["check", "-c", str(config), "-p", "production"]) == 1
    assert "figures_from" in capsys.readouterr().err


@needs_pdf
@needs_poppler
def test_all_arrangements_reuse_sources_and_match_first_call_in_both_formats(tmp_path):
    config, source = arrangements(tmp_path)
    original = source.read_bytes()
    out = config.parents[1] / "build/destinations"
    assert main(["verify", "-c", str(config), "--all"]) == 0
    for name, drawings in (("review", 2), ("production", 0), ("first", 0)):
        word, tables, art = docx_stats(out / f"{name}.docx")
        assert (tables, art) == (2, drawings)
    first = tmp_path / "first"
    assert main(["verify", "--packet", "first", "-c", str(config), "--proof", str(first)]) == 0
    assert source.read_bytes() == original
    labels = ["appear in Fig. 1 and Table 1", "Fig. 1. Two more gauges", "Table 1. Number of gauges",
              "Results", "appear in Table 2 and Fig. 2", "Table 2. Mean winter rainfall",
              "Fig. 2. The northern catchment", "Interpretation", "References"]
    for body in (squash(word), squash(pdf_text(out / "first.pdf"))):
        assert [body.index(x) for x in labels] == sorted(body.index(x) for x in labels)
        assert all(body.count(x) == 1 for x in labels)
    proof = load_snapshot(first)
    doc = proof.details["profiles"]["first"]
    assert doc["settings"]["tables"] == {"placement": "at_call"}
    for fmt in ("pdf", "docx"):
        checked = [item for item in doc["observations"] if item["format"] == fmt and item["kind"] == "link"]
        assert [item["id"] for item in checked] == ["fig-gauges", "tbl-gauges", "tbl-rain", "fig-rain"]
        assert all(item["status"] == "confirmed" for item in checked)
        table_ids = [(item["id"], item["block"]) for item in doc["observations"]
                     if item["format"] == fmt and item["kind"] == "table"]
        assert table_ids == [("tbl-gauges", 7), ("tbl-rain", 6)]
    handoff = tmp_path / "handoff"
    assert main(["pack", "first", "--from", str(first), "--out", str(handoff)]) == 0
    for number, stem in enumerate(("coverage", "rain"), 1):
        assert (handoff / f"Fig{number}.tif").read_bytes() == (source.parent / f"art/{stem}.tif").read_bytes()


@pytest.mark.parametrize("setting", ["auto", "never", 1, None])
def test_unknown_table_placement_fails_before_a_build(tmp_path, setting):
    config, _ = arrangements(tmp_path)
    data = yaml.safe_load(config.read_text())
    data["profiles"]["first"]["tables"]["placement"] = setting
    config.write_text(yaml.safe_dump(data))
    assert main(["check", "-p", "first", "-c", str(config)]) == 1
