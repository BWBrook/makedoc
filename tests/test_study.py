"""User-facing pilot with independent text, link and pagination expectations."""

import json
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from zipfile import ZipFile

from pypdf import PdfReader

from makedoc.cli import main
from support import TESTBED, docx_stats, needs_pdf, needs_poppler, pdf_pages, pdf_text, squash


def copy_study(tmp_path: Path) -> Path:
    shutil.copytree(TESTBED, tmp_path / "paper", ignore=shutil.ignore_patterns("build"))
    return tmp_path / "paper/settings/study.yaml"


@needs_pdf
@needs_poppler
def test_article_supplement_and_brief(tmp_path):
    config = copy_study(tmp_path)
    out = config.parent.parent / "build/study"
    assert main(["verify", "--all", "-c", str(config)]) == 0
    for stem in ("rainfall", "anonymous"):
        word, tables, drawings = docx_stats(out / f"{stem}.docx")
        assert (tables, drawings) == (1, 1)
        for body in (squash(word), squash(pdf_text(out / f"{stem}.pdf"))):
            assert all(term in body for term in ("42", "29", "Table 1", "Eq. 1", "Fig. 1", "Fig. S1"))
            names = ["Lila M. Carter", "Noah R. Bennett", "Department of Synthetic Ecology",
                     "Centre for Reproducible Workflows"]
            if stem == "rainfall":
                positions = [body.index(name) for name in names]
                assert positions == sorted(positions)
            else:
                assert all(name not in body for name in names)
            assert "C01" not in body and "V001" not in body
        with ZipFile(out / f"{stem}.docx") as archive:
            core = ET.fromstring(archive.read("docProps/core.xml"))
            assert (core.findtext("{*}creator") or "") == (
                "Lila M. Carter; Noah R. Bennett" if stem == "rainfall" else "")
            assert core.findtext("{*}title") == PdfReader(out / f"{stem}.pdf").metadata.title == (
                "Winter rainfall across two catchments")
        data = json.loads((out / f"{stem}_build_manifest.json").read_bytes())
        assert data["measurements"]["abstract_words"] == 23
        assert data["measurements"]["references"][0]["text"] == "Fig. S1"
    assert pdf_pages(out / "brief.pdf") == 2
    assert "Fig. 1" not in pdf_text(out / "brief.pdf")
    assert "Fig. S1" in pdf_text(out / "supplement.pdf")
