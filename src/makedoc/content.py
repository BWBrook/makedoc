"""Match visible literals in a writer plan to independent observations of the files."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict, deque
from xml.etree import ElementTree as ET

from .docx import STANDARD_NAMESPACES as NS, W_NS
from .evidence import Evidence
from .inventory import GAP, Inventory, digest

# Deliberately avoid NFKC, case folding, punctuation removal and numeric coercion.
# In particular a sign, exponent or changed digit must survive normalisation.
GLYPHS = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl",
                       "’": "'", "‘": "'", "“": '"', "”": '"', "‑": "-", "\u00ad": ""})


def normal(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).translate(GLYPHS).split())


def fragments(value: str) -> list[str]:
    return [part.strip() for part in value.split(GAP) if any(c.isalnum() for c in part)]


def in_order(parts: list[str], actual: str) -> bool:
    start = 0
    for part in parts:
        found = actual.find(part, start)
        if found < 0:
            return False
        start = found + len(part)
    return bool(parts)


def passages(inventory: Inventory):
    for item in inventory.planned:
        if item["kind"] not in ("heading", "paragraph", "code") or item.get("context") in ("cell", "description"):
            continue
        value = normal(item["surface"])
        if not fragments(value):
            continue
        obj = inventory.labels.get(item["id"], {})
        role = obj.get("kind")
        if role == "equation":
            continue  # Equation labels are checked with the native equation and its bookmark.
        kind = "caption" if role in ("figure", "table") or item.get("context") == "caption" else item["kind"]
        yield item, value, kind


def word_text(p: ET.Element) -> str:
    """Read printed text in run order. OMML and field instructions are separate."""
    return normal("".join(node.text or "" if node.tag == f"{{{W_NS}}}t" else " "
                          for node in p.iter() if node.tag in WORD_TEXT))


WORD_TEXT = {f"{{{W_NS}}}{key}" for key in ("t", "tab", "br", "cr")}


def _word_tables(checks: Evidence, tables: list[ET.Element]) -> None:
    planned = [i for i in checks.inventory.planned if i["kind"] == "table"]
    for n, item in enumerate(planned, 1):
        state, reason = "confirmed", f"Table {n} retains the native cells, in order."
        if len(tables) < len(planned):
            state, reason = "contradicted", f"Expected {len(planned)} native tables, found {len(tables)}."
        elif len(tables) != len(planned) or item["merged"]:
            state, reason = "needs_inspection", f"Inspect the boundaries and merged cells of table {n}."
        else:
            rows = tables[n - 1].findall("w:tr", NS)
            if len(rows) != len(item["rows"]):
                state, reason = "contradicted", f"Table {n} row count changed."
            for row, (expected, actual) in enumerate(zip(item["rows"], rows), 1):
                if state == "contradicted":
                    break
                cells = actual.findall("w:tc", NS)
                if len(cells) != len(expected):
                    state, reason = "contradicted", f"Table {n}, row {row} changed column count."
                    break
                for column, (value, cell) in enumerate(zip(expected, cells, strict=True), 1):
                    wanted = normal(value)
                    text = normal(" ".join(word_text(p) for p in cell.findall("w:p", NS)))
                    if GAP in wanted:
                        if not in_order(fragments(wanted), text):
                            state, reason = "needs_inspection", f"Check formatted values in table {n}, row {row}."
                    elif wanted != text:
                        state = "contradicted"
                        reason = f"Table {n}, row {row}, column {column} differs from the planned value."
                        break
        checks.add("docx", item, state, reason, code="TABLE_CONTENT")


def _word_passages(checks: Evidence, paragraphs: list[str], notes: bool) -> None:
    positions = defaultdict(deque)
    for index, paragraph in enumerate(paragraphs):
        positions[paragraph].append(index)
    used = set()
    last = -1
    for item, value, kind in passages(checks.inventory):
        if (item.get("context") == "note") != notes:
            continue
        if notes:
            kind = "note"
        sequence = positions.get(value)
        while sequence and sequence[0] in used:
            sequence.popleft()
        match = None
        if sequence:
            match = sequence.popleft()
            if kind == "paragraph" and (not any(ch.isalpha() for ch in value) or len(value) < 4):
                state, reason = "needs_inspection", "A short value is insufficient to identify the passage."
            else:
                state, reason = "confirmed", "Matched the visible text in a distinct Word paragraph."
        elif kind == "code":
            if value in " ".join(paragraphs):
                state, reason = "needs_inspection", "Code spans several Word paragraphs. Inspect whitespace."
            else:
                state, reason = "needs_inspection", "Compare the code block with Word’s syntax formatting."
        elif GAP in value:
            parts = fragments(value)
            match = next((n for n, text in enumerate(paragraphs)
                          if n not in used and in_order(parts, text)), None)
            if match is not None and len(max(parts, key=len)) >= 8:
                state, reason = "confirmed", "Matched literal text around formatted content in Word."
            elif match is None and any(len(part) >= 30 and not any(part in p for p in paragraphs) for part in parts):
                state, reason = "contradicted", "A distinct passage next to formatted material is absent."
            else:
                state, reason = "needs_inspection", "Inspect the formatted passage and its context."
        else:
            state, reason = "contradicted", "Expected visible text is missing or changed in Word."
        if match is not None:
            used.add(match)
            if match < last and state == "confirmed":
                state, reason = "needs_inspection", "The passage appears outside the expected reading order."
            last = max(last, match)
        checks.add("docx", item, state, reason, kind=kind)


def word_content(checks: Evidence, documents: dict[str, ET.Element], title: str) -> None:
    inventory = checks.inventory
    if inventory.title:
        same = normal(title) == normal(inventory.title)
        checks.add("docx", {"kind": "title"}, "confirmed" if same else "contradicted",
                   "Title property matches." if same else "The title property changed.", code="TITLE_MISMATCH")
    paragraphs = {False: [], True: []}
    tables, native = [], 0
    for part, root in documents.items():
        notes = part != "word/document.xml"
        cells = set(root.findall(".//w:tc//w:p", NS))
        paragraphs[notes].extend(word_text(p) for p in root.findall(".//w:p", NS) if p not in cells)
        tables.extend(root.findall(".//w:tbl", NS))
        native += len(root.findall(".//m:oMath", NS))
    for notes, lines in paragraphs.items():
        _word_passages(checks, lines, notes)
    checks.rendered["docx"] = digest("\n".join([*paragraphs[False], *paragraphs[True], *map(word_text, tables)]))
    _word_tables(checks, tables)
    maths = [i for i in inventory.planned if i["kind"] == "math" and i["context"] != "description"]
    for item in maths:
        if not native:
            checks.add("docx", item, "contradicted", "No native Word equation remains.", code="MATH_LOST")
        elif native < len(maths):
            checks.add("docx", item, "contradicted", "Fewer native Word expressions than planned.", code="MATH_LOST")
        elif native > len(maths):
            checks.add("docx", item, "needs_inspection", "Native equation count differs. Inspect the expressions.")
        else:
            checks.add("docx", item, "confirmed", "Native Word expression count matches.", kind="native_math")
            checks.add("docx", item, "needs_inspection", "Compare signs, scripts and symbols with the source.")
