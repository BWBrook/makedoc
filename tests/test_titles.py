"""Read the real title properties and the rendered title independently."""

import xml.etree.ElementTree as ET
from zipfile import ZipFile

import pytest
from pypdf import PdfReader

from makedoc.cli import main
from support import docx_stats, manuscript, needs_pdf, needs_poppler, pdf_text, squash


@needs_pdf
@needs_poppler
@pytest.mark.parametrize("markdown,title,visible", [
    ("# Rain in Zürich\n\n## Abstract", "Rain in Zürich", "Rain in Zürich"),
    ("# CO₂ and α at 20% coverage\n\n## Methods", "CO₂ and α at 20% coverage", "coverage"),
    ("# Étude of $x^2$ & light\n\n## Abstract", "Étude of x² & light", "Étude of"),
    ("# Rain\n\n## The gauges {.subtitle}", "Rain — The gauges", "The gauges"),
    ("---\ntitle: Rainfall\nsubtitle: Across valleys\n---\n\n## Abstract",
     "Rainfall — Across valleys", "Rainfall"),
    ("---\ntitle-meta: Seasonal study\n---\n\n# A survey", "Seasonal study", "A survey"),
    ("A preface.\n\n# Later heading", "", "Later heading"),
])
def test_shared_title_property(tmp_path, markdown, title, visible):
    manuscript(tmp_path, markdown + "\n\nThe sample consists of ten gauges.\n")
    assert main(["verify", "-c", str(tmp_path / "build.yaml")]) == 0
    pdf, docx = tmp_path / "out/p.pdf", tmp_path / "out/p.docx"
    assert (PdfReader(pdf).metadata.title or "") == title
    with ZipFile(docx) as package:
        core = ET.fromstring(package.read("docProps/core.xml"))
        assert (core.findtext("{*}title") or "") == title
    for body in (squash(pdf_text(pdf)), squash(docx_stats(docx)[0])):
        assert body.count(visible) == 1
        assert "Seasonal study" not in body
