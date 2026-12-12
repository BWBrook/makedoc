from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from makedoc.build import build_profile
from makedoc.docx import A_NS, EMU_PER_TWIP, NS, R_NS, W_NS, WP_NS, normalize_line_numbering
from support import FIGURES_DIR, docx_xml, manuscript, needs_pandoc


@needs_pandoc
@pytest.mark.parametrize("position", ["top", "bottom"])
def test_portrait_figure_and_caption_across_sections(tmp_path: Path, position: str) -> None:
    image = FIGURES_DIR / "fig1_dummy.png"
    source = (
        "# Title\n\nOpening.\n\n# Introduction\n\nBefore figure.\n\n"
        f"![Survey results.]({image}){{height=45cm width=15cm}}\n\nAfter figure.\n"
    )
    profile = manuscript(tmp_path, source, line_numbering="section", line_spacing=2,
                         figures={"placement": "in_place", "caption_position": position},
                         margins=dict(unit="in", paper_size="letter", left=1, right=1, top=1, bottom=1))
    path, = build_profile(profile, tmp_path / "build.yaml", ("docx",)).outputs
    root = ET.fromstring(docx_xml(path))
    paragraphs = root.findall("w:body/w:p", NS)
    _, opening, introduction, before, first, second, after = paragraphs
    caption, picture = (first, second) if position == "top" else (second, first)
    assert opening.find("w:pPr/w:sectPr", NS) is not None
    assert introduction.find("w:pPr/w:pageBreakBefore", NS) is not None
    assert [p.find("w:pPr/w:keepNext", NS) is not None for p in (before, first, second, after)] == [
        False, True, False, False
    ]
    assert caption.find("w:pPr/w:keepLines", NS) is not None
    assert picture.find("w:pPr/w:jc[@w:val='center']", NS) is not None
    assert picture.find("w:pPr/w:spacing[@w:line='240']", NS) is not None
    outer = picture.find(f".//{{{WP_NS}}}extent")
    inner = picture.find(f".//{{{A_NS}}}ext[@cx]")
    assert outer.attrib == inner.attrib
    cx, cy = int(outer.get("cx")), int(outer.get("cy"))
    assert abs(cy - 3 * cx) <= 2
    assert 6 * 1440 * EMU_PER_TWIP < cy <= 8 * 1440 * EMU_PER_TWIP
    sections = root.findall(".//w:sectPr", NS)
    assert len(sections) == 2
    for section in sections:
        assert section.find("w:pgSz[@w:h='15840']", NS) is not None
        assert section.find("w:pgMar[@w:top='1440']", NS) is not None
        assert len(section.findall("w:footerReference", NS)) == 3
        assert section.find("w:lnNumType[@w:restart='newSection']", NS) is not None
    assert sections[1].find("w:type[@w:val='continuous']", NS) is not None


@needs_pandoc
def test_long_caption_reports_pagination_risk(tmp_path: Path) -> None:
    image = FIGURES_DIR / "fig1_dummy.png"
    source = f"# Paper\n\n![{'Survey results. ' * 120}]({image}){{width=90%}}\n"
    profile = manuscript(tmp_path, source, line_spacing=2)
    result = build_profile(profile, tmp_path / "build.yaml", ("docx",))
    assert any("may not fit on one DOCX page: Fig. 1." in warning for warning in result.warnings)


def test_section_restarts_after_table_keep_existing_page_and_note_settings() -> None:
    source = f'''<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>
        <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>One</w:t></w:r></w:p>
        <w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>Subheading</w:t></w:r></w:p>
        <w:tbl><w:tr><w:tc><w:p/></w:tc></w:tr></w:tbl>
        <w:bookmarkStart w:id="1" w:name="two"/>
        <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Two</w:t></w:r></w:p>
        <w:bookmarkEnd w:id="1"/>
        <w:sectPr>
          <w:headerReference w:type="default" r:id="rH"/><w:footerReference w:type="default" r:id="rF"/>
          <w:footnotePr><w:numRestart w:val="eachSect"/></w:footnotePr>
          <w:lnNumType w:start="1"/><w:pgNumType w:fmt="decimal" w:start="5"/>
        </w:sectPr>
    </w:body></w:document>'''.encode()
    output = normalize_line_numbering(source, "section")
    assert output == normalize_line_numbering(output, "section")
    body = ET.fromstring(output).find("w:body", NS)
    first, second = body.findall(".//w:sectPr", NS)
    assert body[3].find("w:pPr/w:sectPr", NS) is first
    assert body[3].find("w:pPr/w:suppressLineNumbers", NS) is not None
    assert first.find("w:pgNumType[@w:start='5']", NS) is not None
    assert second.find("w:pgNumType", NS).get(f"{{{W_NS}}}start") is None
    assert second.find("w:footnotePr/w:numRestart[@w:val='continuous']", NS) is not None
    for section in (first, second):
        assert section.find("w:lnNumType", NS).get(f"{{{W_NS}}}start") is None
        assert section.find("w:headerReference[@r:id='rH']", NS) is not None
        assert section.find("w:footerReference[@r:id='rF']", NS) is not None
