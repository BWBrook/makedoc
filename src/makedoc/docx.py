"""Normalize DOCX style/layout defaults for manuscript output."""

from __future__ import annotations

import io
import re
import shutil
import tempfile
import zipfile
from copy import deepcopy
from math import ceil
from pathlib import Path
from xml.etree import ElementTree as ET

from .prepare import load_author_metadata
from .profile import Profile
from .report import warn
from .schema import (
    DEFAULT_MARGINS, LINE_NUMBERING_CHOICES, LINE_SPACING_CHOICES,
    MARGIN_PAPER_SIZE_CHOICES, MARGIN_UNIT_CHOICES,
    PAGE_NUMBERING_CHOICES, PAGE_NUMBERING_DEFAULT, PAPER_TWIPS,
)


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
CP_NS = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
DC_NS = "http://purl.org/dc/elements/1.1/"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
NS = {"w": W_NS, "r": R_NS}
STANDARD_NAMESPACES = {
    "w": W_NS, "r": R_NS, "wp": WP_NS, "pic": PIC_NS,
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "v": "urn:schemas-microsoft-com:vml",
    "o": "urn:schemas-microsoft-com:office:office",
    "cp": CP_NS, "dc": DC_NS,
}
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
EMU_PER_TWIP = 635
INTERNAL_CUSTOM_PROPERTIES = {
    "bibliography", "csl", "citation-abbreviations", "resource-path",
    "reference-doc", "template", "include-in-header", "include-before-body",
    "include-after-body", "css", "title-meta",
}
HEADING_STYLE_IDS = {f"Heading{index}" for index in range(1, 10)}
CAPTION_OFFSETS = {"MakedocCaptionTop": 1, "MakedocCaptionBottom": -1}
COLOR_TAG = f"{{{W_NS}}}color"
RPR_TAG = f"{{{W_NS}}}rPr"
STYLE_ID_ATTR = f"{{{W_NS}}}styleId"
STYLE_TYPE_ATTR = f"{{{W_NS}}}type"
PPR_TAG = f"{{{W_NS}}}pPr"
SPACING_TAG = f"{{{W_NS}}}spacing"
SECTPR_TAG = f"{{{W_NS}}}sectPr"
LNNUMTYPE_TAG = f"{{{W_NS}}}lnNumType"
LINE_ATTR = f"{{{W_NS}}}line"
LINE_RULE_ATTR = f"{{{W_NS}}}lineRule"
LINE_RULE_AUTO = "auto"
LINE_NUMBERING_RESTART_ATTR = f"{{{W_NS}}}restart"
LINE_NUMBERING_COUNTBY_ATTR = f"{{{W_NS}}}countBy"
LINE_NUMBERING_DISTANCE_ATTR = f"{{{W_NS}}}distance"
LINE_NUMBERING_START_ATTR = f"{{{W_NS}}}start"
LINE_SPACING_VALUES = {
    "single": "240",
    "1.1": "264",
    "1.25": "300",
    "1.5": "360",
    "2": "480",
}
LINE_NUMBERING_RESTART_VALUES = {
    "continuous": "continuous",
    "page": "newPage",
    "section": "newSection",
}


def normalize_heading_styles(styles_xml: bytes, heading_color: str) -> bytes:
    root = ET.fromstring(styles_xml)
    changed = False

    for style in root.findall("w:style", NS):
        style_id = style.attrib.get(STYLE_ID_ATTR, "")
        if style_id not in HEADING_STYLE_IDS:
            continue

        rpr = style.find("w:rPr", NS)
        if rpr is None:
            rpr = ET.SubElement(style, RPR_TAG)

        color = rpr.find("w:color", NS)
        if color is None:
            color = ET.SubElement(rpr, COLOR_TAG)

        if color.attrib.get(f"{{{W_NS}}}val") != heading_color:
            color.attrib[f"{{{W_NS}}}val"] = heading_color
            changed = True

        for unwanted_attr in ("themeColor", "themeShade", "themeTint"):
            full_attr = f"{{{W_NS}}}{unwanted_attr}"
            if full_attr in color.attrib:
                del color.attrib[full_attr]
                changed = True

    if not changed:
        return styles_xml
    return serialize_xml(root, styles_xml)


def _ensure_child(parent: ET.Element, tag: str) -> ET.Element:
    child = parent.find(tag)
    if child is None:
        child = ET.SubElement(parent, tag)
    return child


def normalize_line_spacing(styles_xml: bytes, line_spacing_mode: str) -> bytes:
    root = ET.fromstring(styles_xml)
    line_value = LINE_SPACING_VALUES[line_spacing_mode]
    changed = False

    for style in root.findall("w:style", NS):
        style_type = style.attrib.get(STYLE_TYPE_ATTR, "")
        if style_type != "paragraph":
            continue

        ppr = _ensure_child(style, PPR_TAG)
        spacing = _ensure_child(ppr, SPACING_TAG)

        if spacing.attrib.get(LINE_ATTR) != line_value:
            spacing.attrib[LINE_ATTR] = line_value
            changed = True
        if spacing.attrib.get(LINE_RULE_ATTR) != LINE_RULE_AUTO:
            spacing.attrib[LINE_RULE_ATTR] = LINE_RULE_AUTO
            changed = True

    if not changed:
        return styles_xml
    return serialize_xml(root, styles_xml)


def normalize_line_numbering(document_xml: bytes, line_numbering_mode: str) -> bytes:
    root = ET.fromstring(document_xml)
    changed = line_numbering_mode == "section" and _split_heading_sections(root)

    for sect_pr in root.findall(f".//{SECTPR_TAG}"):
        line_numbering = sect_pr.find(LNNUMTYPE_TAG)
        if line_numbering_mode == "none":
            if line_numbering is not None:
                sect_pr.remove(line_numbering)
                changed = True
            continue

        if line_numbering is None:
            line_numbering = _set_child(sect_pr, "lnNumType")
            changed = True

        # Word counts w:start as lines to skip (MS-OI29500 §2.1.215). The default starts at 1.
        if line_numbering.attrib.pop(LINE_NUMBERING_START_ATTR, None) is not None:
            changed = True
        restart_value = LINE_NUMBERING_RESTART_VALUES[line_numbering_mode]
        expected_attrs = {
            LINE_NUMBERING_RESTART_ATTR: restart_value,
            LINE_NUMBERING_COUNTBY_ATTR: "1",
            LINE_NUMBERING_DISTANCE_ATTR: "360",
        }
        for key, value in expected_attrs.items():
            if line_numbering.attrib.get(key) != value:
                line_numbering.attrib[key] = value
                changed = True

    if not changed:
        return document_xml
    return serialize_xml(root, document_xml)


def serialize_xml(root: ET.Element, original: bytes = b"") -> bytes:
    """Keep Word's prefixes and declarations used by mc:Ignorable values.

    ElementTree otherwise invents ns0 prefixes and drops declarations that are
    referenced only in attribute values, which breaks some DOCX consumers.
    """
    namespaces = dict(event for _, event in ET.iterparse(io.BytesIO(original),
                      events=("start-ns",))) if original else {}
    for prefix, uri in namespaces.items():
        if not re.fullmatch(r"ns\d+", prefix):
            ET.register_namespace(prefix, uri)
    for prefix, uri in STANDARD_NAMESPACES.items():
        ET.register_namespace(prefix, uri)
    serialized = ET.tostring(root, encoding="unicode")
    for prefix, uri in namespaces.items():
        if not prefix or re.fullmatch(r"ns\d+", prefix):
            continue
        if f'xmlns:{prefix}=' not in serialized:
            root.set(f"xmlns:{prefix}", uri)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


# WordprocessingML property elements are ordered sequences (ECMA-376).
PROPERTY_ORDER = {
    "sectPr": "headerReference footerReference footnotePr endnotePr type pgSz pgMar paperSrc pgBorders lnNumType pgNumType cols formProt vAlign noEndnote titlePg textDirection bidi rtlGutter docGrid printerSettings sectPrChange".split(),
    "pPr": "pStyle keepNext keepLines pageBreakBefore framePr widowControl numPr suppressLineNumbers pBdr shd tabs suppressAutoHyphens kinsoku wordWrap overflowPunct topLinePunct autoSpaceDE autoSpaceDN bidi adjustRightInd snapToGrid spacing ind contextualSpacing mirrorIndents suppressOverlap jc textDirection textAlignment textboxTightWrap outlineLvl divId cnfStyle rPr sectPr pPrChange".split(),
    "tblPr": "tblStyle tblpPr tblOverlap bidiVisual tblStyleRowBandSize tblStyleColBandSize tblW jc tblCellSpacing tblInd tblBorders shd tblLayout tblCellMar tblLook tblCaption tblDescription tblPrChange".split(),
    "trPr": "cnfStyle divId gridBefore gridAfter wBefore wAfter cantSplit trHeight tblHeader tblCellSpacing jc hidden ins del trPrChange".split(),
}


def _set_child(parent: ET.Element, local_name: str, **attrs: str) -> ET.Element:
    tag = f"{{{W_NS}}}{local_name}"
    child = parent.find(tag)
    if child is None:
        child = ET.Element(tag)
    else:
        parent.remove(child)
    order = PROPERTY_ORDER.get(parent.tag.rsplit("}", 1)[-1], [])
    successors = order[order.index(local_name) + 1:] if local_name in order else []
    index = next((index for index, item in enumerate(parent)
                  if item.tag.rsplit("}", 1)[-1] in successors), len(parent))
    parent.insert(index, child)
    child.attrib.update({f"{{{W_NS}}}{key}": str(value) for key, value in attrs.items()})
    return child


def _paragraph_properties(paragraph: ET.Element) -> ET.Element:
    props = paragraph.find(PPR_TAG)
    if props is None:
        props = ET.Element(PPR_TAG)
        paragraph.insert(0, props)
    return props


def _split_heading_sections(root: ET.Element) -> bool:
    """Word stores each section's properties at its end, but its type controls its start."""
    body = root.find("w:body", NS)
    if body is None:
        return False
    section = body.find(SECTPR_TAG)
    heading_follows = changed = False
    for index, block in reversed(list(enumerate(body))):
        if block.tag not in (f"{{{W_NS}}}p", f"{{{W_NS}}}tbl"):
            continue
        existing = block.find("w:pPr/w:sectPr", NS)
        if existing is not None:
            section = existing
        elif heading_follows and section is not None:
            paragraph = block
            if block.tag == f"{{{W_NS}}}tbl":
                # A table cannot carry the section boundary on its last cell.
                paragraph = ET.Element(f"{{{W_NS}}}p")
                body.insert(index + 1, paragraph)
                props = _paragraph_properties(paragraph)
                _set_child(props, "suppressLineNumbers")
                _set_child(props, "spacing", before="0", after="0", line="1", lineRule="exact")
            previous = _set_child(_paragraph_properties(paragraph), "sectPr")
            previous.attrib.update(section.attrib)
            previous.extend(deepcopy(list(section)))
            _set_child(section, "type", val="continuous")
            page_numbers = section.find("w:pgNumType", NS)
            if page_numbers is not None:
                page_numbers.attrib.pop(f"{{{W_NS}}}start", None)
            for kind in ("footnotePr", "endnotePr"):
                restart = section.find(f"w:{kind}/w:numRestart", NS)
                if restart is not None and restart.get(f"{{{W_NS}}}val") == "eachSect":
                    restart.set(f"{{{W_NS}}}val", "continuous")
            section = previous
            changed = True
        heading_follows = block.find("w:pPr/w:pStyle[@w:val='Heading1']", NS) is not None
    return changed


def _is_list_paragraph(paragraph: ET.Element) -> bool:
    numbering = paragraph.find("w:pPr/w:numPr", NS)
    if numbering is None:
        return False
    number_id = numbering.find("w:numId", NS)
    # numId=0 explicitly cancels numbering inherited from a paragraph style.
    return number_id is None or number_id.get(f"{{{W_NS}}}val") != "0"


def _is_standalone_bold(paragraph: ET.Element) -> bool:
    text_runs = [run for run in paragraph.findall(".//w:r", NS)
                 if "".join(node.text or "" for node in run.findall("w:t", NS)).strip()]
    return bool(text_runs) and all(
        (bold := run.find("w:rPr/w:b", NS)) is not None
        and bold.get(f"{{{W_NS}}}val", "1").lower() not in {"0", "false", "off"}
        for run in text_runs
    )


def _caption_offset(paragraph: ET.Element) -> int | None:
    style = paragraph.find("w:r/w:rPr/w:rStyle", NS)
    return CAPTION_OFFSETS.get(style.get(f"{{{W_NS}}}val", "")) if style is not None else None


def _keep_body_lead_ins(root: ET.Element) -> None:
    """Attach headings and lead-ins without chaining list items or table cells."""
    body = root.find("w:body", NS)
    if body is None:
        return
    children = list(body)
    for index, paragraph in enumerate(children):
        if paragraph.tag != f"{{{W_NS}}}p" or _caption_offset(paragraph) is not None:
            continue
        has_text = any((node.text or "").strip() for node in paragraph.findall(".//w:t", NS))
        has_math = any(node.tag.endswith("}oMath") for node in paragraph.iter())
        if not has_text and not has_math:
            continue  # Do not turn explicit page breaks or spacers into lead-ins.
        following = children[index + 1] if index + 1 < len(children) else None
        if following is not None and following.find("w:pPr/w:pageBreakBefore", NS) is not None:
            following = None  # A lead-in does not reach across a page break.
        style = paragraph.find("w:pPr/w:pStyle", NS)
        is_heading = style is not None and style.get(f"{{{W_NS}}}val") in HEADING_STYLE_IDS
        is_list = _is_list_paragraph(paragraph)
        before_table = following is not None and following.tag == f"{{{W_NS}}}tbl"
        before_list = (following is not None and following.tag == f"{{{W_NS}}}p"
                       and not is_list and _is_list_paragraph(following))
        if is_heading or before_table or before_list or (not is_list and _is_standalone_bold(paragraph)):
            _set_child(_paragraph_properties(paragraph), "keepNext", val="1")


def _is_page_break_only(paragraph: ET.Element) -> bool:
    if paragraph.tag != f"{{{W_NS}}}p":
        return False
    content = [node for run in paragraph.findall("w:r", NS) for node in run if node.tag != f"{{{W_NS}}}rPr"]
    runs_only = all(child.tag in (PPR_TAG, f"{{{W_NS}}}r") for child in paragraph)
    return bool(content) and runs_only and all(
        node.tag == f"{{{W_NS}}}br" and node.get(f"{{{W_NS}}}type") == "page" for node in content
    )


def _breaks_before_paragraphs(root: ET.Element) -> None:
    """Turn a paragraph holding only a page break into `pageBreakBefore` on the next one.

    A standalone break paragraph leaves an empty line at the foot of a page, or a blank
    page when the text before it ends exactly at the page end.
    """
    body = root.find("w:body", NS)
    if body is None:
        return
    children = list(body)
    bookmarks = (f"{{{W_NS}}}bookmarkStart", f"{{{W_NS}}}bookmarkEnd")
    for index, paragraph in enumerate(children):
        if not _is_page_break_only(paragraph):
            continue
        # Pandoc puts a heading's section bookmarks between the break and the heading.
        following = next((node for node in children[index + 1:] if node.tag not in bookmarks), None)
        if following is None or following.tag != f"{{{W_NS}}}p" or _is_page_break_only(following):
            continue
        _set_child(_paragraph_properties(following), "pageBreakBefore")
        body.remove(paragraph)


def _pair_figures(root: ET.Element, width: int, height: int, line_spacing: str) -> dict[ET.Element, int]:
    """Keep each marked pair together and estimate the height left for its image in twips."""
    body = root.find("w:body", NS)
    if body is None:
        return {}
    limits = {}
    children = list(body)
    for index, caption in enumerate(children):
        offset = _caption_offset(caption)
        if offset is None:
            continue
        text = "".join(node.text or "" for node in caption.findall(".//w:t", NS))
        image = children[index + offset] if 0 <= index + offset < len(children) else None
        if image is None or image.tag != f"{{{W_NS}}}p" or (drawing := image.find(".//w:drawing", NS)) is None:
            raise ValueError(f"No DOCX image next to its figure label: {text[:80]}")
        image_props = _paragraph_properties(image)
        caption_props = _paragraph_properties(caption)
        _set_child(caption_props if offset == 1 else image_props, "keepNext", val="1")
        _set_child(caption_props, "keepLines", val="1")
        _set_child(image_props, "jc", val="center")
        _set_child(image_props, "spacing", line="240", lineRule="auto", before="0", after="0")
        # Allow 6 pt per character, at least three 15 pt lines, and 24 pt for paragraph gaps.
        lines = max(3, ceil(len(text) * 120 / width) + len(caption.findall(".//w:br", NS)))
        reserve = 480 + round(lines * 300 * int(LINE_SPACING_VALUES[line_spacing]) / 240)
        limits[drawing] = max(1, height // 4, height - reserve)
        if reserve + limits[drawing] > height:
            warn(f"Figure and long caption may not fit on one DOCX page: {text[:80]}")
    return limits


def _fit_drawings(root: ET.Element, width: int, height: int, line_spacing: str) -> None:
    limits = _pair_figures(root, width, height, line_spacing)
    for drawing in root.iter(f"{{{W_NS}}}drawing"):
        extent = next(drawing.iter(f"{{{WP_NS}}}extent"), None)
        if extent is None:
            continue
        cx, cy = int(extent.get("cx", "0")), int(extent.get("cy", "0"))
        if cx <= 0 or cy <= 0:
            continue
        scale = min(width * EMU_PER_TWIP / cx, limits.get(drawing, height) * EMU_PER_TWIP / cy)
        if scale >= 1:
            continue
        for node in [extent, *drawing.iter(f"{{{A_NS}}}ext")]:
            if node.get("cx") and node.get("cy"):
                node.set("cx", str(round(int(node.get("cx")) * scale)))
                node.set("cy", str(round(int(node.get("cy")) * scale)))


def _number_equations(root: ET.Element, width: int) -> None:
    """Join Pandoc's display and number paragraphs with a centred and a right tab."""
    body = root.find("w:body", NS)
    if body is None:
        return
    children = list(body)
    for index, label in enumerate(children):
        if label.find("w:r/w:rPr/w:rStyle[@w:val='MakedocEquationLabel']", NS) is None:
            continue
        previous = children[index - 1] if index else None
        display = previous.find("m:oMathPara", STANDARD_NAMESPACES) if previous is not None else None
        maths = display.findall("m:oMath", STANDARD_NAMESPACES) if display is not None else []
        if (len(maths) != 1 or not re.fullmatch(r"\(\d+\)", "".join(label.itertext()).strip())
                or label.find("w:bookmarkStart", NS) is None):
            raise ValueError("Cannot pair a numbered equation with its native Word display and bookmark.")
        props = _paragraph_properties(previous)
        tabs = _set_child(props, "tabs")
        for alignment, position in (("center", width // 2), ("right", width)):
            ET.SubElement(tabs, f"{{{W_NS}}}tab",
                          {f"{{{W_NS}}}val": alignment, f"{{{W_NS}}}pos": str(position)})
        _set_child(props, "jc", val="left")
        previous.remove(display)
        for part in (maths[0], *(item for item in label if item.tag != PPR_TAG)):
            if part is maths[0] or part.tag == f"{{{W_NS}}}bookmarkStart":
                ET.SubElement(ET.SubElement(previous, f"{{{W_NS}}}r"), f"{{{W_NS}}}tab")
            previous.append(part)
        body.remove(label)


def _table_rows(table: ET.Element, number: int, width: int, height: int, spacing: str,
                reviews: list[str] | None) -> None:
    """Let unusually tall rows continue. Never treat an estimate as a measured page break."""
    grid = [int(col.get(f"{{{W_NS}}}w", "0")) for col in table.findall("w:tblGrid/w:gridCol", NS)]
    for n, row in enumerate(table.findall("w:tr", NS), 1):
        props = row.find("w:trPr", NS)
        if props is None:
            props = ET.Element(f"{{{W_NS}}}trPr")
            row.insert(0, props)
        header = props.find("w:tblHeader", NS)
        repeat = header is not None and header.get(f"{{{W_NS}}}val", "1") not in {"0", "false", "off"}
        cells = row.findall("w:tc", NS)
        fractions = ([w / sum(grid) for w in grid] if len(grid) == len(cells) and grid and min(grid) > 0
                     else [1 / max(1, len(cells))] * len(cells))
        lines = 0
        for fraction, cell in zip(fractions, cells, strict=True):
            paragraphs = cell.findall("w:p", NS)
            if repeat:
                for p in paragraphs:
                    _set_child(_paragraph_properties(p), "keepNext", val="1")
            # Five points per character, thirteen points per line, plus explicit breaks.
            usable = max(100, width * fraction - 200)
            estimate = sum(max(1, ceil(len("".join(p.itertext())) * 100 / usable))
                           + len(p.findall(".//w:br", NS)) for p in paragraphs)
            lines = max(lines, estimate)
        tall = lines * 260 * int(LINE_SPACING_VALUES[spacing]) / 240 > height
        _set_child(props, "cantSplit", val="0" if tall else "1")
        if tall and reviews is not None:
            reviews.append(f"Check DOCX table {number}, row {n} (including headings). "
                           "It may span pages. Check the repeated heading and the last cell.")


def normalize_document_layout(document_xml: bytes, *, paper_size: str,
                              margins: dict[str, float], margin_unit: str, line_spacing: str = "single",
                              table_reviews: list[str] | None = None) -> bytes:
    root = ET.fromstring(document_xml)
    width, height = PAPER_TWIPS[paper_size]
    factor = 1440 / 2.54 if margin_unit == "cm" else 1440
    for sect_pr in root.findall(f".//{SECTPR_TAG}"):
        page = _set_child(sect_pr, "pgSz", w=width, h=height)
        page.attrib.pop(f"{{{W_NS}}}orient", None)
        page_margins = _set_child(sect_pr, "pgMar", **{
            side: str(round(value * factor)) for side, value in margins.items()
        })
        for name, value in (("header", "720"), ("footer", "720"), ("gutter", "0")):
            page_margins.attrib.setdefault(f"{{{W_NS}}}{name}", value)
    text_width_twips = width - round(margins["left"] * factor) - round(margins["right"] * factor)
    text_height_twips = height - round(margins["top"] * factor) - round(margins["bottom"] * factor)
    _number_equations(root, text_width_twips)
    for paragraph in root.findall(".//w:p", NS):
        # Empty source/page-break paragraphs and image-only paragraphs are
        # layout, not prose. Keep their lines out of manuscript line numbering.
        has_text = bool("".join(node.text or "" for node in paragraph.findall(".//w:t", NS)).strip())
        has_math = any(node.tag.endswith("}oMath") for node in paragraph.iter())
        if not has_text and not has_math:
            _set_child(_paragraph_properties(paragraph), "suppressLineNumbers")
    _breaks_before_paragraphs(root)
    _keep_body_lead_ins(root)
    _fit_drawings(root, text_width_twips, text_height_twips, line_spacing)
    for number, table in enumerate(root.findall(".//w:tbl", NS), 1):
        _table_rows(table, number, text_width_twips, text_height_twips, line_spacing, table_reviews)
        props = table.find("w:tblPr", NS)
        if props is None:
            props = ET.Element(f"{{{W_NS}}}tblPr")
            table.insert(0, props)
        # Let Word fit content within the text area rather than enforce narrow
        # fixed columns. Retain author/Pandoc grid widths as preferred widths.
        _set_child(props, "tblLayout", type="autofit")
    for local, namespace in (("docPr", WP_NS), ("cNvPr", PIC_NS)):
        for image in root.iter(f"{{{namespace}}}{local}"):
            for attr in ("descr", "title", "name"):
                value = image.get(attr, "")
                if re.match(r"^(?:/|[A-Za-z]:[\\/]|\.{1,2}/)", value):
                    if attr == "name":
                        image.set(attr, f"Image {image.get('id', '')}".strip())
                    else:
                        del image.attrib[attr]
                    # Pandoc always puts the source path in pic:cNvPr; only a path in the
                    # outer wp:docPr description means the author gave no alt text.
                    if local == "docPr" and attr == "descr":
                        warn("an image has no alt text; its file path was removed from the DOCX description")
    return serialize_xml(root, document_xml)


def normalize_page_numbers(payloads: dict[str, bytes], mode: str) -> None:
    document = ET.fromstring(payloads["word/document.xml"])
    rel_key = "word/_rels/document.xml.rels"
    original_rels = payloads.get(rel_key, b"")
    rels = ET.fromstring(original_rels) if original_rels else ET.Element(f"{{{REL_NS}}}Relationships")
    footer_type = f"{R_NS}/footer"
    # These are generated submission files: the profile owns the page-number
    # footer references. Existing unrelated package parts remain untouched.
    for section in document.findall(f".//{SECTPR_TAG}"):
        for ref in list(section.findall("w:footerReference", NS)):
            section.remove(ref)
    if mode == "lower_right":
        footer_key = "word/makedoc-page-footer.xml"
        footer_target = "makedoc-page-footer.xml"
        existing = next((rel for rel in rels if rel.get("Target") == footer_target
                         and rel.get("Type") == footer_type), None)
        if existing is None:
            used_ids = {rel.get("Id") for rel in rels}
            number = 1
            while f"rIdMakedocFooter{number}" in used_ids:
                number += 1
            existing = ET.SubElement(rels, f"{{{REL_NS}}}Relationship", {
                "Id": f"rIdMakedocFooter{number}", "Type": footer_type, "Target": footer_target,
            })
        footer = ET.Element(f"{{{W_NS}}}ftr")
        p = ET.SubElement(footer, f"{{{W_NS}}}p")
        ppr = ET.SubElement(p, PPR_TAG)
        _set_child(ppr, "jc", val="right")
        _set_child(ppr, "suppressLineNumbers")
        field = ET.SubElement(p, f"{{{W_NS}}}fldSimple", {f"{{{W_NS}}}instr": " PAGE "})
        run = ET.SubElement(field, f"{{{W_NS}}}r")
        ET.SubElement(run, f"{{{W_NS}}}t").text = "1"
        payloads[footer_key] = serialize_xml(footer)
        for section in document.findall(f".//{SECTPR_TAG}"):
            # Use the same number on first/even pages if that section enables
            # those variants in an upstream reference document.
            for kind in ("default", "first", "even"):
                ref = ET.Element(f"{{{W_NS}}}footerReference", {
                    f"{{{W_NS}}}type": kind, f"{{{R_NS}}}id": existing.get("Id"),
                })
                section.insert(0, ref)
        types_xml = payloads["[Content_Types].xml"]
        types = ET.fromstring(types_xml)
        if not any(part.get("PartName") == "/" + footer_key for part in types):
            ET.SubElement(types, f"{{{CT_NS}}}Override", {
                "PartName": "/" + footer_key,
                "ContentType": "application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml",
            })
        payloads["[Content_Types].xml"] = serialize_xml(types, types_xml)
    payloads[rel_key] = serialize_xml(rels, original_rels)
    payloads["word/document.xml"] = serialize_xml(document, payloads["word/document.xml"])


def strip_build_custom_properties(payloads: dict[str, bytes]) -> None:
    key = "docProps/custom.xml"
    if key not in payloads:
        return
    root = ET.fromstring(payloads[key])
    for prop in list(root):
        if prop.get("name", "").lower() in INTERNAL_CUSTOM_PROPERTIES:
            root.remove(prop)
    payloads[key] = serialize_xml(root, payloads[key])


def document_title(document_xml: bytes) -> str:
    """Read the leading title block without changing rendered document content."""
    body = ET.fromstring(document_xml).find("w:body", NS)
    if body is None:
        return ""
    paragraphs = []
    for child in body:
        if child.tag in {f"{{{W_NS}}}bookmarkStart", f"{{{W_NS}}}bookmarkEnd", f"{{{W_NS}}}proofErr"}:
            continue
        if child.tag != f"{{{W_NS}}}p":
            break
        text = "".join(node.text or "" for node in child.iter()
                       if node.tag in {f"{{{W_NS}}}t", f"{{{STANDARD_NAMESPACES['m']}}}t"}).strip()
        if not text:
            continue
        style = child.find("w:pPr/w:pStyle", NS)
        paragraphs.append((style.get(f"{{{W_NS}}}val", "") if style is not None else "", text))
        if len(paragraphs) == 2:
            break
    if not paragraphs or paragraphs[0][0] not in {"Title", "Heading1"}:
        return ""
    _, title = paragraphs[0]
    if len(paragraphs) > 1 and paragraphs[1][0] == "Subtitle":
        title += " — " + paragraphs[1][1]
    return title


def normalize_core_properties(payloads: dict[str, bytes], author_names: list[str],
                              *, title: str | None = None) -> None:
    """Use the shared property when building, otherwise fill missing fields."""
    key = "docProps/core.xml"
    original = payloads.get(key, b"")
    root = ET.fromstring(original) if original else ET.Element(f"{{{CP_NS}}}coreProperties")
    resolved = title is not None
    if not resolved and "word/document.xml" in payloads:
        title = document_title(payloads["word/document.xml"])
    changed = False
    for name, value in (("title", title), ("creator", "; ".join(author_names))):
        node = root.find(f"{{{DC_NS}}}{name}")
        if value and (node is None or not (node.text or "").strip() or
                      (resolved and name == "title" and node.text != value)):
            if node is None:
                node = ET.SubElement(root, f"{{{DC_NS}}}{name}")
            node.text = value
            changed = True
    if not changed:
        return
    payloads[key] = serialize_xml(root, original)
    if original:
        return
    # A package without a core part also needs the standard OPC registration.
    types_key = "[Content_Types].xml"
    original_types = payloads.get(types_key, b"")
    types = ET.fromstring(original_types) if original_types else ET.Element(f"{{{CT_NS}}}Types")
    if not any(node.get("PartName") == "/" + key for node in types):
        ET.SubElement(types, f"{{{CT_NS}}}Override", PartName="/" + key,
                      ContentType="application/vnd.openxmlformats-package.core-properties+xml")
    payloads[types_key] = serialize_xml(types, original_types)
    rels_key = "_rels/.rels"
    original_rels = payloads.get(rels_key, b"")
    rels = ET.fromstring(original_rels) if original_rels else ET.Element(f"{{{REL_NS}}}Relationships")
    rel_type = "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties"
    if not any(node.get("Type") == rel_type for node in rels):
        used_ids = {node.get("Id") for node in rels}
        rel_id = "rIdMakedocCore"
        while rel_id in used_ids:
            rel_id += "_"
        ET.SubElement(rels, f"{{{REL_NS}}}Relationship", Id=rel_id, Type=rel_type, Target=key)
    payloads[rels_key] = serialize_xml(rels, original_rels)


def rewrite_docx(
    path: Path,
    heading_color: str,
    line_spacing_mode: str,
    line_numbering_mode: str,
    *,
    page_numbers: str = PAGE_NUMBERING_DEFAULT,
    paper_size: str = "a4",
    margin_unit: str = "cm",
    margins: dict[str, float] | None = None,
    author_metadata: str = "",
    title: str | None = None,
    table_reviews: list[str] | None = None,
) -> None:
    if not path.exists():
        raise FileNotFoundError(f"DOCX file not found: {path}")
    if margins is None:
        margins = {side: DEFAULT_MARGINS[side] for side in ("top", "right", "bottom", "left")}
    if any(value <= 0 for value in margins.values()):
        raise ValueError("DOCX margins must be positive.")
    author_names = []
    if author_metadata.strip():
        _, authors, _ = load_author_metadata(Path(author_metadata))
        author_names = [author.name for author in authors]
    with zipfile.ZipFile(path, "r") as src_zip:
        payloads = {member: src_zip.read(member) for member in src_zip.namelist()}
    styles_key = "word/styles.xml"
    if styles_key in payloads:
        payloads[styles_key] = normalize_heading_styles(payloads[styles_key], heading_color)
        payloads[styles_key] = normalize_line_spacing(payloads[styles_key], line_spacing_mode)
    document_key = "word/document.xml"
    if document_key in payloads:
        payloads[document_key] = normalize_document_layout(payloads[document_key],
            paper_size=paper_size, margins=margins, margin_unit=margin_unit,
            line_spacing=line_spacing_mode, table_reviews=table_reviews)
        payloads[document_key] = normalize_line_numbering(payloads[document_key], line_numbering_mode)
        normalize_page_numbers(payloads, page_numbers)
    strip_build_custom_properties(payloads)
    normalize_core_properties(payloads, author_names, title=title)
    with tempfile.NamedTemporaryFile(delete=False, suffix=".docx", dir=path.parent) as temp_file:
        temp_path = Path(temp_file.name)
    try:
        with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED) as out_zip:
            for member, payload in payloads.items():
                out_zip.writestr(member, payload)
        shutil.copymode(path, temp_path)
        temp_path.replace(path)
    finally:
        if temp_path.exists():
            temp_path.unlink()


def normalize_docx(path: Path, profile: Profile, *, title: str | None = None,
                   table_reviews: list[str] | None = None) -> None:
    margins = profile.margins
    rewrite_docx(
        path,
        heading_color="000000",
        line_spacing_mode=profile.line_spacing,
        line_numbering_mode=profile.line_numbering,
        page_numbers=profile.page_numbers,
        paper_size=margins.paper_size,
        margin_unit=margins.unit,
        margins={side: getattr(margins, side) for side in ("top", "right", "bottom", "left")},
        author_metadata=profile.author_metadata,
        title=title,
        table_reviews=table_reviews,
    )
