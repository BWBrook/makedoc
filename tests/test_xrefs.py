"""Author-facing reference syntax and the destinations actually written in each file."""

from zipfile import ZipFile
from xml.etree import ElementTree as ET

import pytest
from pypdf import PdfReader

from makedoc.build import BuildError
from makedoc.cli import main
from support import (FIGURES_DIR, W_NS, manuscript, needs_pandoc, needs_pdf,
                     needs_poppler, nodes, pdf_text, resolve, squash, text)

FIG = FIGURES_DIR / "fig1_dummy.png"
FIGURE = f"![River catchment.]({FIG}){{#fig-river width=55%}}"
MAP = f"![Sites.]({FIG}){{#fig-map width=55%}}"
SUPPLEMENT = f"![Sensitivity.]({FIG}){{#fig-sites-s1 width=55%}}"


@needs_pandoc
@pytest.mark.parametrize("order, expected", [
    ([FIGURE, MAP], ["Fig. 1", "2", "Fig. S1"]),
    ([MAP, FIGURE], ["Fig. 2", "1", "Fig. S1"]),
])
def test_rename_by_source_order_preserves_manual_links_and_cites(tmp_path, order, expected):
    source = ["# Rainfall", "See [](#fig-river){.xref}, Fig. [](#fig-map){.number}a and "
              "[](#fig-sites-s1){.xref}. See [the sites](#fig-map) and [@fig-map].", *order, SUPPLEMENT]
    result = resolve(manuscript(tmp_path, "\n\n".join(source)))
    assert [text(n["c"][1]) for n in nodes(result.blocks, "Link")] == [*expected, "the sites"]
    assert nodes(result.blocks, "Cite")[0]["c"][0][0]["citationId"] == "fig-map"
    assert result.warnings == []


@needs_pandoc
@pytest.mark.parametrize("link,figure,message", [
    ("[1](#fig-river){.xref}", FIGURE, "empty"),
    ("[](#fig-river){.xref .number}", FIGURE, "one"),
    ("[](https://example.org){.xref}", FIGURE, "target"),
    ("[](#fig-river){.xref}", MAP, "missing"),
    ("[](#fig-river){.xref}", FIGURE + "\n\n" + FIGURE, "ambiguous"),
    ("[](#fig-river){.xref}", FIGURE.replace("River catchment.", ""), "unnumbered"),
    ("[](#fig-river){.xref}", FIGURE + "\n\n## Other {#fig-river}", "ambiguous"),
])
def test_automatic_references_cannot_guess(tmp_path, link, figure, message):
    profile = manuscript(tmp_path, f"# Survey\n\nSee {link}.\n\n{figure}", figures={"placement": "in_place"})
    with pytest.raises(BuildError, match=message):
        resolve(profile)


@needs_pdf
@needs_poppler
def test_automatic_numbers_reach_both_outputs_and_the_correct_targets(tmp_path):
    manuscript(tmp_path, f"# Survey\n\nSee [](#fig-river){{.xref}} and Fig. [](#fig-map){{.number}}a."
               f"\n\n{MAP}\n\n{FIGURE}")
    assert main(["verify", "-c", str(tmp_path / "build.yaml")]) == 0
    docx, pdf = tmp_path / "out/p.docx", tmp_path / "out/p.pdf"
    assert "See Fig. 2 and Fig. 1a." in squash(pdf_text(pdf))
    with ZipFile(docx) as archive:
        root = ET.fromstring(archive.read("word/document.xml"))
        word = root.findall(".//w:hyperlink", W_NS)
        assert "See Fig. 2 and Fig. 1a." in "".join(root.itertext())
        w = "{%s}" % W_NS["w"]
        destinations = {bookmark.get(w + "name"): "".join(p.itertext()) for p in root.iter(w + "p")
                        for bookmark in p.iter(w + "bookmarkStart")}
        assert [destinations[link.get(w + "anchor")] for link in word] == [
            "Fig. 2. River catchment.", "Fig. 1. Sites."]
    reader = PdfReader(pdf)
    destinations = [a.get_object().get("/A", {}).get("/D") or a.get_object().get("/Dest")
                    for a in reader.pages[0].annotations]
    assert [reader.get_destination_page_number(reader.named_destinations[d]) for d in destinations] == [2, 1]
