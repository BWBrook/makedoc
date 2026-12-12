"""Check the intended destination as well as whether the emitted link resolves."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from itertools import groupby
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from .docx import R_NS, STANDARD_NAMESPACES as NS, W_NS
from .evidence import Evidence


def _expected(checks: Evidence):
    for item in checks.inventory.planned:
        if (item["kind"] == "link" and item["target"].startswith("#")
                and item["context"] != "description" and not item["attrs"].get("from")):
            yield item, unquote(item["target"][1:])


def _text(element: ET.Element) -> str:
    return " ".join("".join(el.text or "" for el in element.iter(f"{{{W_NS}}}t")).split())


def _names(identifier: str) -> set[str]:
    # Pandoc versions vary in their handling of punctuation and long identifiers.
    # Accept a generated spelling only when it occurs in this package.
    sha = hashlib.sha1(identifier.encode(), usedforsecurity=False).hexdigest()
    return {identifier, "_" + identifier, sha, "_" + sha[1:]}


def word_links(checks: Evidence, documents: dict[str, ET.Element]) -> None:
    anchors, labels = defaultdict(list), {}
    for part, root in documents.items():
        for p in root.findall(".//w:p", NS):
            for mark in p.findall(".//w:bookmarkStart", NS):
                labels[mark.get(f"{{{W_NS}}}name")] = _text(p)
            for link in p.findall(".//w:hyperlink", NS):
                key = link.get(f"{{{W_NS}}}anchor")
                if key and not link.get(f"{{{R_NS}}}id"):
                    anchors[part != "word/document.xml"].append((_text(link), key))
    for item, identifier in _expected(checks):
        names = _names(identifier).intersection(labels)
        obj = checks.inventory.labels.get(identifier, {})
        label = obj.get("label")
        if obj.get("kind") == "equation":
            label = f"({obj['number']})"
        elif label:
            label += "."
        if not names and label:
            names = {key for key, text in labels.items() if text == label or text.startswith(label + " ")}
        remaining = anchors[item["context"] == "note"]
        text = " ".join(item["text"].split())
        matches = [pair for pair in remaining if pair[0] == text]
        if len(names) != 1 or not text:
            state, reason = "needs_inspection", "Cannot identify a unique Word bookmark from the source."
        elif matches:
            pair = matches[0]
            if pair[1] not in names:
                state, reason = "contradicted", "Link text points to a different bookmark."
            elif label and not (labels[pair[1]] == label or labels[pair[1]].startswith(label + " ")):
                state, reason = "contradicted", "Bookmark is on the wrong numbered object."
            else:
                state, reason = "confirmed", "Link text and destination bookmark match."
            remaining.remove(pair)
        elif not any(key in names for _, key in remaining):
            state, reason = "contradicted", "No Word link reaches the intended bookmark."
        else:
            state, reason = "needs_inspection", "Check the formatted link text in Word."
        checks.add("docx", item, state, reason, target=identifier, code="LINK_DESTINATION")


# The writer assigns dynamic names such as section*.12. Use its final label map
# rather than inferring destinations by counting headings or guessing page numbers.
LABEL = re.compile(r"^\\newlabel\{([^}]+)\}\{\{.*\}\{([^{}]+)\}\{[^{}]*\}\}$")


def pdf_links(checks: Evidence, actual: list[tuple[int, str]], pages: dict[str, int]) -> None:
    pairs = list(_expected(checks))
    if not pairs:
        return
    names = defaultdict(set)
    if checks.aux.is_file():
        for line in checks.aux.read_text(encoding="utf-8", errors="replace").splitlines():
            if match := LABEL.fullmatch(line.strip()):
                names[match[1]].add(match[2])
    known = {name for values in names.values() for name in values}
    links = [(page, name) for page, name in actual if name in known]
    expected = [next(iter(names[key])) if len(names[key]) == 1 else None for _, key in pairs]
    # An annotation spanning lines is emitted as adjacent rectangles. Multiple
    # identical links cannot be distinguished from a wrap by count alone.
    if len(links) > len(expected):
        groups = [next(group) for _, group in groupby(links, key=lambda value: value[1])]
        if len(groups) == len(expected) and len(set(expected)) == len(expected):
            links = groups
    ordered = (len(links) == len(expected) and all(expected)
               and all(i["context"] == "body" for i, _ in pairs))
    seen = {name for _, name in links}
    for n, ((item, identifier), name) in enumerate(zip(pairs, expected, strict=True)):
        page = None
        if name is None:
            state, reason = "needs_inspection", "TeX did not provide a unique destination name."
        elif name not in seen and any(not link for _, link in actual):
            state, reason = "needs_inspection", "PDF contains a direct page destination."
        elif name not in seen:
            state, reason = "contradicted", "No PDF link reaches the intended destination."
        elif ordered and links[n][1] != name:
            state, reason = "contradicted", "PDF link goes to another valid destination."
            page = links[n][0]
        elif ordered:
            state, reason = "confirmed", "PDF link order and named destination match."
            page = pages.get(name)
        else:
            state, reason = "needs_inspection", "Check wrapped, repeated or out-of-order PDF links."
        checks.add("pdf", item, state, reason, target=identifier, page=page, code="LINK_DESTINATION")
