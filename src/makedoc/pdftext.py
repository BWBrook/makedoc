"""Conservative checks over visible PDF text. Failed extraction is not evidence of loss."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from .content import fragments, in_order, normal, passages
from .evidence import Evidence
from .inventory import GAP, digest
from .profile import Profile


@dataclass
class Page:
    text: str
    joined: str


def _clean(value: str) -> str:
    return re.sub(r"\s+([.,;:?!])", r"\1", normal(value))


def _page(lines: list[str]) -> Page:
    text = "\n".join(lines)
    # Only offer the joined version as an alternative, and only between letters.
    joined = re.sub(r"(?<=[^\W\d_])-\n(?=[^\W\d_])", "", text)
    return Page(_clean(text), _clean(joined))


def _lines(page: ET.Element, profile: Profile | None) -> list[str]:
    """Regroup positioned words across table columns. Keep numbers inside the margins."""
    height = float(page.attrib["height"])
    left, bottom = 0.0, 0.0
    if profile:
        margins = profile.margins
        unit = 72 if margins.unit == "in" else 72 / 2.54
        if profile.line_numbering != "none":
            left = margins.left * unit
        if profile.page_numbers != "none":
            bottom = margins.bottom * unit
    words = []
    for word in page.iterfind(".//{*}word"):
        x0, x1, y0, y1 = (float(word.attrib[k]) for k in ("xMin", "xMax", "yMin", "yMax"))
        text = word.text or ""
        if text.isdigit() and ((x1 < left - 1 and y1 - y0 < 9) or y0 > height - bottom + 3):
            continue
        words.append(((y0 + y1) / 2, x0, text))
    rows = []
    centre = None
    for y, x, text in sorted(words):
        if centre is None or y - centre > 4:
            rows.append([])
            centre = y
        rows[-1].append((x, text))
    return [" ".join(word for _, word in sorted(row)) for row in rows]


def extract_pages(path: Path, pdf, profile: Profile | None) -> tuple[list[Page], bool]:
    """Poppler supplies word coordinates. Basic text is still useful without Poppler."""
    if tool := shutil.which("pdftotext"):
        try:
            result = subprocess.run([tool, "-bbox-layout", "-enc", "UTF-8", str(path), "-"],
                                    capture_output=True, check=True)
            root = ET.fromstring(result.stdout)
            pages = [_page(_lines(p, profile)) for p in root.iterfind(".//{*}page")]
            if len(pages) == len(pdf.pages):
                return pages, True
        except (subprocess.CalledProcessError, OSError, ValueError, KeyError, ET.ParseError):
            pass
    try:
        return [_page((p.extract_text() or "").splitlines()) for p in pdf.pages], False
    except (ValueError, TypeError, LookupError, AttributeError, NotImplementedError):
        return [], False


# Number signs and decimal points are significant. A contradictory number must
# have one and only one match in otherwise identical, distinctive surroundings.
NUMBER = re.compile(r"(?<![\w.])(?:[+−-] *)?\d+(?:[.,]\d+)*(?!\w|\.\d)")


def _changed_number(value: str, pages: list[Page], *, table: bool = False) -> int | None:
    if GAP in value or not NUMBER.search(value):
        return None
    pieces = NUMBER.split(value)
    if not table and len(re.findall(r"[^\W\d_]+", " ".join(pieces))) < 3:
        return None
    if table and not any(c.isalpha() for c in pieces[0]):
        return None
    if len(pieces) > 40:
        return None
    pattern = re.compile(r"(?<!\w)" + ("(" + NUMBER.pattern + ")").join(map(re.escape, pieces)) + r"(?!\w)")
    matches = [(n, m) for n, page in enumerate(pages, 1) for m in pattern.finditer(page.text)]
    if len(matches) != 1:
        return None
    n, match = matches[0]

    def signed(numbers):
        return [s.replace("−", "-").replace(" ", "") for s in numbers]

    return n if signed(NUMBER.findall(value)) != signed(match.groups()) else None


def _literal(value: str, pages: list[Page]) -> tuple[int, int, int] | None:
    """An occurrence must be unique across the file, including recurring headings."""
    if len(value) < 3 or not any(c.isalpha() for c in value):
        return None
    location = None
    for n, page in enumerate(pages, 1):
        index = page.text.find(value)
        if index < 0:
            continue
        if location or page.text.find(value, index + 1) >= 0:
            return None
        location = n, index, index + len(value)
    return location


def _prose(checks: Evidence, pages: list[Page], positioned: bool) -> None:
    expected = [(i, _clean(text), kind) for i, text, kind in passages(checks.inventory)]
    positions = [_literal(text, pages) if GAP not in text else None for _, text, _ in expected]
    for index, (item, value, kind) in enumerate(expected):
        if item.get("context") == "note":
            kind = "note"
        state, reason = "needs_inspection", "The PDF text does not locate this passage uniquely."
        number = None
        if not pages or not any(p.text for p in pages):
            state, reason = "not_run", "PDF text extraction unavailable."
        elif positions[index]:
            state, reason = "confirmed", "Distinct literal text on a single PDF page."
            number = positions[index][0]
        elif GAP in value:
            parts = fragments(value)
            hits = [n for n, page in enumerate(pages, 1) if in_order(parts, page.joined)]
            if len(hits) == 1 and len(longest := max(parts, key=len)) >= 10 and _literal(longest, pages):
                state, reason = "confirmed", "Located literal PDF text around formatted material."
                number = hits[0]
        elif len(value) >= 10 and sum(page.joined.count(value) for page in pages) == 1:
            state, reason = "confirmed", "Distinct PDF text after joining a word split across lines."
            number = next(n for n, p in enumerate(pages, 1) if value in p.joined)
        elif positioned and (changed := _changed_number(value, pages)):
            state, reason = "contradicted", "A signed value differs in otherwise identical PDF text."
            number = changed
        elif (positioned and 0 < index < len(expected) - 1 and kind == "paragraph" and len(value) >= 20
              and not any(value in page.text for page in pages)):
            # Require two independently located neighbours and an empty gap. A
            # changed layout or a paragraph split over pages is inconclusive.
            before, after = positions[index - 1], positions[index + 1]
            if (before and after and before[0] == after[0] and before[2] <= after[1]
                    and not pages[before[0] - 1].text[before[2]:after[1]].strip()):
                state, reason = "contradicted", "No text between the preceding and following PDF passages."
                number = before[0]
        checks.add("pdf", item, state, reason, page=number, kind=kind)


def _table(checks: Evidence, item: dict, pages: list[Page], positioned: bool) -> None:
    if not pages or not any(p.text for p in pages):
        checks.add("pdf", item, "not_run", "PDF text extraction unavailable.")
        return
    rows = [_clean(" ".join(row)) for row in item["rows"][item["headers"]:]]
    matched = []
    for n, row in enumerate(rows, item["headers"] + 1):
        position = _literal(row, pages) if GAP not in row else None
        if position:
            matched.append(position[0])
        elif positioned and (page := _changed_number(row, pages, table=True)):
            checks.add("pdf", item, "contradicted", f"A signed value differs in PDF table row {n}.",
                       page=page, code="TABLE_CONTENT")
            return
    if rows and len(rows) == len(matched) and not item["merged"]:
        checks.add("pdf", item, "confirmed", "Located the distinct text of each PDF data row.",
                   page=matched[0] if len(set(matched)) == 1 else None)
    else:
        checks.add("pdf", item, "needs_inspection", "Check wrapped cells, signs, units and row boundaries.")
    if matched and item.get("id"):
        caption = next((o["page"] for o in checks.observations if o["kind"] == "caption" and o["format"] == "pdf"
                        and o["id"] == item["id"]), None)
        if caption and caption < matched[0] and len(matched) == len(rows):
            checks.add("pdf", item, "needs_inspection", "Check the caption before the first data row.",
                       kind="table_caption", page=caption)
    if len(set(matched)) > 1:
        checks.add("pdf", item, "needs_inspection", "Table spans pages. Check repeated headings and the break.",
                   kind="table_break", page=min(matched))


def pdf_content(checks: Evidence, path: Path, pdf, profile: Profile | None) -> list[Page]:
    title = checks.inventory.title
    if title:
        same = normal(str((pdf.metadata or {}).get("/Title", ""))) == normal(title)
        checks.add("pdf", {"kind": "title"}, "confirmed" if same else "needs_inspection",
                   "Title property matches." if same else "Check PDF title metadata and any preamble overrides.")
    pages, positioned = extract_pages(path, pdf, profile)
    if pages:
        checks.rendered["pdf"] = digest("\f".join(p.text for p in pages))
    _prose(checks, pages, positioned)
    for item in checks.inventory.planned:
        if item["kind"] == "math" and item["context"] != "description":
            checks.add("pdf", item, "needs_inspection", "Compare the rendered expression with the source maths.")
        elif item["kind"] == "table":
            _table(checks, item, pages, positioned)
    return pages
