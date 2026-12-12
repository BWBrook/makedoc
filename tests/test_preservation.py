"""Plant failures before hashing. A structural pass on the same bytes is the control."""

import json
from io import BytesIO
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from pypdf import PdfWriter
from pypdf.generic import NameObject

from makedoc import build
from makedoc.cli import main
from makedoc.docx import STANDARD_NAMESPACES as NS, W_NS
from makedoc.evidence import Evidence
from makedoc.inventory import Inventory
from makedoc.links import pdf_links
from makedoc.verify import verify_outputs
from support import FIGURES_DIR, manuscript, needs_pdf

FIG = FIGURES_DIR / "fig1_dummy.png"


def rewrite_word(path, edit, part="word/document.xml"):
    with ZipFile(path) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    document = ET.fromstring(parts[part])
    edit(document)
    parts[part] = ET.tostring(document)
    with ZipFile(path, "w") as archive:
        for name, payload in parts.items():
            archive.writestr(name, payload)


def swap_word(document):
    key = f"{{{W_NS}}}anchor"
    left, right = [a for a in document.findall(".//w:hyperlink", NS) if key in a.attrib]
    left.attrib[key], right.attrib[key] = right.attrib[key], left.attrib[key]


def swap_pdf(path):
    writer = PdfWriter(clone_from=BytesIO(path.read_bytes()))
    links = [a.get_object() for page in writer.pages for a in page.annotations or []]
    first, second = [(a, NameObject("/Dest")) if "/Dest" in a else (a["/A"], NameObject("/D"))
                     for a in links if "/Dest" in a or a.get("/A", {}).get("/S") == "/GoTo"]
    (a, x), (b, y) = first, second
    assert a[x] != b[y]
    a[x], b[y] = b[y], a[x]
    writer.write(path)


@needs_pdf
@pytest.mark.parametrize("fmt", ["docx", "pdf"])
def test_swap_valid_targets_before_verification(tmp_path, monkeypatch, capsys, fmt):
    manuscript(tmp_path, "# Report\n\nCompare [](#fig-left){.xref} and [](#fig-right){.xref}.\n\n"
               f"![Left.]({FIG}){{#fig-left}}\n\n![Right.]({FIG}){{#fig-right}}")
    command = ["verify", "-c", str(tmp_path / "build.yaml"), "--json"]
    original = build.verify_outputs

    def swapped(outputs, *args, **kwargs):
        for target, path in outputs.items():
            if target.suffix == "." + fmt:
                if fmt == "docx":
                    rewrite_word(path, swap_word)
                else:
                    swap_pdf(path)
                # Both links still resolve. Earlier structural checks would pass.
                assert verify_outputs({target: path}, False)[fmt]["internal_links"] == 2
        return original(outputs, *args, **kwargs)

    monkeypatch.setattr(build, "verify_outputs", swapped)
    assert main(command) != 0
    data = json.loads(capsys.readouterr().out)
    assert data["findings"][0]["code"] == "LINK_DESTINATION"
    issues = data["measurements"]["p"]["contradictions"]
    assert {(i["id"], i["format"]) for i in issues} == {("fig-left", fmt), ("fig-right", fmt)}
    assert not (tmp_path / "out/p.pdf").exists()


def test_wrap_or_ambiguous_repetition(tmp_path):
    aux = tmp_path / "input.aux"
    aux.write_text("\\newlabel{left}{{}{1}{Heading {with braces}}{section*.3}{}}\n"
                   "\\newlabel{right}{{}{1}{Heading}{section*.4}{}}\n")
    a, b = "section*.3", "section*.4"
    def observe(ids):
        inventory = Inventory([], planned=[
            {"kind": "link", "target": "#" + key, "context": "body", "attrs": {}} for key in ids
        ])
        evidence = Evidence(inventory, aux)
        pdf_links(evidence, [(1, a), (1, a), (1, b)], {a: 1, b: 1})
        return [x["status"] for x in evidence.observations]

    assert observe(["left", "right"]) == ["confirmed", "confirmed"]
    assert observe(["left", "left", "right", "right"]) == ["needs_inspection"] * 4
