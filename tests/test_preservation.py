"""Plant failures before hashing. A structural pass on the same bytes is the control."""

import json
import shutil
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


@pytest.fixture(scope="module")
def control(tmp_path_factory):
    root = tmp_path_factory.mktemp("preservation")
    source = f"""# Winter survey

## Methods

All recorders started at the same time.

The calculated difference was **−2.31** mm across the two regions.

These data describe the first winter only.^[An independent note contains the secondary observation.]

| Region | Change (mm) |
|--------|------------:|
| South  |       −2.31 |
| North  |        0.24 |

![The southern estimate after calibration.]({FIG}){{#fig-south width=44%}}

$$ d = a - b $$

More than one reading was available.
"""
    profile = manuscript(root, source, figures={"placement": "in_place"}, line_numbering="none")
    work = root / "draft"
    assert main(["verify", "-c", str(root / "build.yaml"), "--workdir", str(work)]) == 0
    document, inventory, _ = build._parse(profile, root, inspect=True)
    inventory.check_arrangement(document)
    return root / "out", inventory, work / "latex/input.aux"


@needs_pdf
@pytest.mark.parametrize("issue,kind", [
    ("paragraph", "paragraph"), ("sign", "paragraph"), ("caption", "caption"),
    ("note", "note"), ("table_sign", "table"), ("expression", "math"),
])
def test_word_detects_tampering_before_hash(tmp_path, control, issue, kind):
    source, inventory, aux = control
    path = tmp_path / "damaged.docx"
    path.write_bytes((source / "p.docx").read_bytes())

    def damage(root):
        if issue == "paragraph":
            body = root.find("w:body", NS)
            body.remove(next(p for p in body.findall("w:p", NS) if "All recorders" in "".join(p.itertext())))
        elif issue == "expression":
            for expression in root.findall(".//m:oMath", NS):
                expression.tag = "missing"
        else:
            terms = {"sign": "−2.31", "caption": "The southern", "note": "An independent", "table_sign": "−2.31"}
            pattern = ".//w:tc//w:t" if issue == "table_sign" else ".//w:t"
            node = next(t for t in root.findall(pattern, NS) if terms[issue] in (t.text or ""))
            node.text = node.text.replace("−", "") if issue.endswith("sign") else ""

    rewrite_word(path, damage, "word/footnotes.xml" if issue == "note" else "word/document.xml")
    assert verify_outputs({path: path}, False)["docx"]["drawings"] == 1
    evidence = Evidence(inventory, aux)
    with pytest.raises(ValueError, match="DOCX"):
        verify_outputs({path: path}, False, evidence=evidence)
    assert any(o["kind"] == kind and o["status"] == "contradicted" for o in evidence.observations)


@needs_pdf
def test_word_split_runs_and_equation_uncertainty(tmp_path, control):
    source, inventory, aux = control
    path = tmp_path / "split.docx"
    path.write_bytes((source / "p.docx").read_bytes())

    def split(root):
        run = next(r for r in root.findall(".//w:r", NS) if "All recorders" in "".join(r.itertext()))
        text = run.find("w:t", NS)
        tail = text.text[5:]
        text.text = text.text[:5]
        p = next(p for p in root.findall(".//w:p", NS) if run in p)
        extra = ET.Element(f"{{{W_NS}}}r")
        ET.SubElement(extra, f"{{{W_NS}}}t").text = tail
        p.insert(list(p).index(run) + 1, extra)

    rewrite_word(path, split)
    results = verify_outputs({path: path}, False, evidence=Evidence(inventory, aux))
    for kind in ("native_math", "table", "note", "caption", "paragraph"):
        assert any(o["kind"] == kind and o["status"] == "confirmed" for o in results["observations"])
    assert any(o["kind"] == "math" and o["status"] == "needs_inspection" for o in results["observations"])


@needs_pdf
@pytest.mark.parametrize("before,after,reason", [
    ("All recorders started at the same time.", "", "No text between"),
    ("**−2.31**", "**2.31**", "signed value"),
    ("|       −2.31 |", "|        2.31 |", "table row"),
])
def test_pdf_contradictions_require_distinct_context(tmp_path, control, before, after, reason):
    if not shutil.which("pdftotext"):
        pytest.skip("Positioned evidence needs Poppler")
    source, inventory, aux = control
    text = (source.parent / "main.md").read_text()
    assert text.count(before) == 1
    profile = manuscript(tmp_path, text.replace(before, after), figures={"placement": "in_place"},
                         line_numbering="none")
    path, = build.build_profile(profile, tmp_path / "build.yaml", ("pdf",)).outputs
    assert verify_outputs({path: path}, False)["pdf"]["pages"] > 0
    evidence = Evidence(inventory, aux)
    with pytest.raises(ValueError, match=reason):
        verify_outputs({path: path}, False, profile, evidence=evidence)


def test_ambiguous_pdf_evidence_and_ligatures_do_not_invent_an_alarm():
    from makedoc.pdftext import _changed_number, _literal, _page
    pages = [_page(["42", "A ﬁeld sta-", "tion had −2.31 mm.", "42"]),
             _page(["The catchment received 78 mm.", "The catchment received 79 mm."])]
    assert _literal("42", pages) is None
    assert _literal("absent", pages) is None
    assert "field station had −2.31" in pages[0].joined
    assert _changed_number("The catchment received 80 mm.", pages) is None
    assert _changed_number("2.31", pages) is None
    assert _changed_number("A field station had -2.31 mm.", pages) is None


@needs_pdf
def test_text_extraction_is_optional_and_may_be_inconclusive(tmp_path, control, monkeypatch):
    from makedoc import pdftext
    source, inventory, aux = control
    path = source / "p.pdf"
    monkeypatch.setattr(pdftext, "extract_pages", lambda *args: ([], False))
    results = verify_outputs({path: path}, False, evidence=Evidence(inventory, aux))
    paragraphs = [o for o in results["observations"] if o["kind"] == "paragraph"]
    assert paragraphs and all(o["status"] == "not_run" for o in paragraphs)


@needs_pdf
@pytest.mark.parametrize("repeat", [True, False])
def test_pdf_checks_drawing_operations_not_just_the_resource_dictionary(tmp_path, repeat):
    from support import TESTBED
    north = TESTBED / "study/rain.png"
    south = north if repeat else TESTBED / "study/coverage.png"
    profile = manuscript(tmp_path, f'# Study\n\n![One.]({north}){{#fig-one width=32%}}\n\n'
                         f'![Two.]({south}){{#fig-two width=32%}}', figures={"placement": "in_place"})
    work = tmp_path / "work"
    path, = build.build_profile(profile, tmp_path / "build.yaml", ("pdf",), work).outputs
    document, inventory, _ = build._parse(profile, tmp_path, inspect=True)
    inventory.check_arrangement(document)
    aux = work / "latex/input.aux"
    control = Evidence(inventory, aux)
    verify_outputs({path: path}, False, profile, evidence=control)
    assert len(control.placements) == 2
    for facts in control.placements.values():
        assert facts["placed_dpi"][0] == pytest.approx(1980 * 25.4 / facts["placed_mm"][0], rel=0.001)
    writer = PdfWriter(clone_from=BytesIO(path.read_bytes()))
    page = writer.pages[0]
    contents = page.get_contents()
    ops = contents.operations
    first, second = [n for n, (_, op) in enumerate(ops) if op == b"Do"]
    if repeat:
        del ops[second]
    else:
        ops[first], ops[second] = ops[second], ops[first]
    contents.operations = ops
    page.replace_contents(contents)
    writer.write(path)
    assert verify_outputs({path: path}, False)["pdf"]["pages"] == 1
    with pytest.raises(ValueError, match="PDF #fig-one"):
        verify_outputs({path: path}, False, profile, evidence=Evidence(inventory, aux))
