"""Keep long tables native and give an author a place to look when a row clips."""

from xml.etree import ElementTree as ET

import pytest

from makedoc.cli import main
from makedoc.docx import NS
from support import docx_xml, manuscript, needs_pandoc, needs_pdf, needs_poppler, pdf_text, squash


def numbered_table(head, rows):
    return ("# Field observations\n\nSee [](#tbl-site){.xref}.\n\n::: {#tbl-site .numbered}\n\n"
            + head + rows + "\n: Winter readings from the survey.\n\n:::\n\nFinal paragraph.")


@needs_pdf
@needs_poppler
@pytest.mark.parametrize("wide", [False, True])
def test_native_scientific_table_retains_units_signs_and_repeating_headers(tmp_path, wide):
    extra = " Site | Mass (mg) | Days |" if wide else ""
    line = "-----|------:|----:|" if wide else ""
    head = f"| Code | Depth (cm) | Flux (g m^-2^) | Value |{extra}\n|------|-----:|------:|------:|{line}\n"
    expected = [[f"W{i:03d}", str(20 + i), f"−{i}.21", str(i * 3)] +
                (["North", "215", "14"] if wide else []) for i in range(14 if wide else 75)]
    rows = "".join("| " + " | ".join(row) + " |\n" for row in expected)
    manuscript(tmp_path, numbered_table(head, rows), line_numbering="none")
    assert main(["verify", "-c", str(tmp_path / "build.yaml")]) == 0
    root = ET.fromstring(docx_xml(tmp_path / "out/p.docx"))
    header, *data = root.findall(".//w:tbl/w:tr", NS)
    assert header.find("w:trPr/w:tblHeader", NS) is not None
    assert header.find(".//w:vertAlign[@w:val='superscript']", NS) is not None
    assert all(p.find("w:pPr/w:keepNext", NS) is not None for p in header.findall("w:tc/w:p", NS))
    assert [["".join(c.itertext()) for c in row.findall("w:tc", NS)] for row in data] == expected
    pages = [squash(p) for p in pdf_text(tmp_path / "out/p.pdf").split("\f") if p.strip()]
    if not wide:
        assert len(pages) >= 2
    assert any("Winter readings" in page and "W000" in page for page in pages)
    for page in pages:
        if "W0" in page:
            assert "Depth (cm)" in page and "Flux" in page and "m-2" in page
    for row in expected:
        assert sum(page.count(" ".join(row)) for page in pages) == 1


def oversized(tmp_path):
    text = " ".join(f"Row {i}." for i in range(450))
    manuscript(tmp_path, numbered_table("| Treatment | Field notes |\n|---------|----------|\n",
                                         f"| T1 | {text} |\n"), line_numbering="none")
    return str(tmp_path / "build.yaml")


@needs_pandoc
def test_oversized_row_in_word_can_continue(tmp_path, capsys):
    assert main(["build", "--docx", "--strict", "-c", oversized(tmp_path)]) == 0
    assert "DOCX table 1, row 2" in capsys.readouterr().out
    root = ET.fromstring(docx_xml(tmp_path / "out/p.docx"))
    header, row = root.findall(".//w:tbl/w:tr", NS)
    assert row.find("w:trPr/w:cantSplit[@w:val='0']", NS) is not None
    assert "Row 449." in "".join(row.itertext())


@needs_pdf
def test_clipped_pdf_hints_at_large_cell_and_rejects_strict_build(tmp_path, capsys):
    assert main(["build", "--pdf", "--strict", "-c", oversized(tmp_path)]) != 0
    error = capsys.readouterr().err
    assert "Overfull" in error and "table 1, row 2, column 2" in error
    assert not (tmp_path / "out/p.pdf").exists()
