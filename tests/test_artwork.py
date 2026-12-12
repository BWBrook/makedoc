from __future__ import annotations

import json
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from pypdf import PdfWriter

from makedoc import build
from makedoc.cli import main
from makedoc.docx import STANDARD_NAMESPACES as NS
from support import FIGURES_DIR, docx_stats, manuscript, needs_pandoc, needs_poppler

FIG = FIGURES_DIR / "fig1_dummy.png"


@needs_pandoc
@needs_poppler
@pytest.mark.parametrize("raster", [False, True])
def test_two_uses_have_separate_descriptions_and_dimensions(tmp_path, raster):
    path = FIG
    if not raster:
        path = tmp_path / "map.pdf"
        writer = PdfWriter()
        writer.add_blank_page(width=144, height=72)
        writer.write(path)
    manuscript(tmp_path, f'# Survey\n\n![]({path}){{#fig-n width=3cm fig-alt="North & west."}}\n\n'
               f'![South.]({path}){{#fig-s width=4.5cm fig-alt="South, 53 mm."}}',
               figures={"placement": "in_place"}, limits={"require_figure_alt": True})
    assert main(["build", "--docx", "--strict", "-c", str(tmp_path / "build.yaml")]) == 0
    word = tmp_path / "out/p.docx"
    with ZipFile(word) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
    assert [e.get("descr") for e in root.findall(".//wp:docPr", NS)] == ["North & west.", "South, 53 mm."]
    text = docx_stats(word)[0]
    assert "North" not in text and "53 mm" not in text and "Fig. 1." in text and "Fig. 2." not in text
    a, b = json.loads((tmp_path / "out/p_build_manifest.json").read_bytes())["measurements"]["artwork"]
    assert [a["id"], b["id"]] == ["fig-n", "fig-s"]
    assert a["docx"] == b["docx"] == "confirmed"
    assert a["embedded_sha256"] == b["embedded_sha256"]
    assert (a["requested_width"], b["requested_width"]) == ("3cm", "4.5cm")
    assert (a["placed_mm"][0], b["placed_mm"][0]) == pytest.approx((30.0, 45.0), abs=0.2)
    if raster:
        assert a["pixels"] == b["pixels"] and a["placed_dpi"][0] > b["placed_dpi"][0]
    else:
        assert a["page_pt"] == [144, 72] and a["preview_pixels"] == [600, 300]
        assert a["preview_dpi"][0] > b["preview_dpi"][0]
        assert "placed_dpi" not in a and "pixels" not in a


@needs_pandoc
def test_explicit_description_requirement_is_separate_from_caption(tmp_path, capsys):
    manuscript(tmp_path, f"![Caption.]({FIG}){{#fig-map}}", limits={"require_figure_alt": True})
    for command in (["check", "--resolved"], ["build", "--docx"], ["build", "--pdf"]):
        assert main([*command, "-c", str(tmp_path / "build.yaml"), "--json"]) != 0
        finding = json.loads(capsys.readouterr().out)["findings"][0]
        assert finding["code"] == "FIGURE_ALT_MISSING" and "fig-map" in finding["message"]


@pytest.mark.parametrize("invalid", ["true", 0, 1, None])
def test_require_alt_is_boolean(tmp_path, invalid):
    with pytest.raises(ValueError, match="require_figure_alt"):
        manuscript(tmp_path, "Text", limits={"require_figure_alt": invalid})


@needs_pandoc
@pytest.mark.parametrize("damage,code", [("description", "DRAWING_DESCRIPTION"),
                                         ("image", "DRAWING_CHANGED"), ("drop", "DRAWING_LOST")])
def test_damage_before_hashing_blocks_publication(tmp_path, monkeypatch, capsys, damage, code):
    manuscript(tmp_path, f'![Area.]({FIG}){{#fig-map fig-alt="Southern region."}}\n\n'
               f'![Area.]({FIG}){{#fig-other fig-alt="Northern region."}}',
               limits={"require_figure_alt": True})
    normalize = build.normalize_docx

    def damage_word(path, *args, **kwargs):
        normalize(path, *args, **kwargs)
        with ZipFile(path) as archive:
            parts = {name: archive.read(name) for name in archive.namelist()}
        key = "word/document.xml"
        if damage == "image":
            parts[next(k for k in parts if k.startswith("word/media/"))] = b"substitution"
        elif damage == "description":
            parts[key] = parts[key].replace(b"Northern region.", b"Southern region.")
        else:
            root = ET.fromstring(parts[key])
            run = root.findall(".//w:drawing/..", NS)[-1]
            run.remove(run.find("w:drawing", NS))
            parts[key] = ET.tostring(root)
        with ZipFile(path, "w") as archive:
            for name, payload in parts.items():
                archive.writestr(name, payload)

    monkeypatch.setattr(build, "normalize_docx", damage_word)
    assert main(["build", "--docx", "-c", str(tmp_path / "build.yaml"), "--json"]) != 0
    assert json.loads(capsys.readouterr().out)["findings"][0]["code"] == code
    assert not (tmp_path / "out/p.docx").exists()
