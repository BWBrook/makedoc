"""Shared markdown scanning helpers for lint and citation audit flows."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


QUOTE_RE = re.compile(r"^(?: {0,3}>[ \t]?)*")
FENCE_OPEN_RE = re.compile(r"^\s*(`{3,}(?=[^`]*$)|~{3,})")
HEADING_RE = re.compile(r"^ {0,3}#{1,6}(?:\s|$)")
LIST_RE = re.compile(r"^ *(?:[-+*]|\d+[.)]) +")
INLINE_RE = re.compile(r"<!--|(?<![\\`])`+")


@dataclass(frozen=True)
class MarkdownLine:
    line: int
    raw: str
    searchable: str


def _mask_inline(text: str, start: int, end: int, protected_until: int) -> tuple[str, int]:
    """Blank code and comments in one line, retaining offsets across line breaks."""
    cursor = max(start, protected_until)
    out = [" " * (min(cursor, end) - start)]
    while opener := INLINE_RE.search(text, cursor, end):
        out.append(text[cursor:opener.start()])
        if opener[0] == "<!--":
            close = text.find("-->", opener.end())
            protected_until = len(text) if close == -1 else close + 3
        else:
            # A code span ends at the same length run, never across a blank line.
            closing = re.compile(r"(?<!`)" + opener[0] + r"(?!`)|\n[ \t]*\n")
            match = closing.search(text, opener.end())
            if not match or match[0] != opener[0]:
                out.append(opener[0])
                cursor = opener.end()
                continue
            protected_until = match.end()
        out.append(" " * (min(protected_until, end) - opener.start()))
        cursor = protected_until
    out.append(text[cursor:end])
    return "".join(out), protected_until


def scan_lines(lines: list[str]) -> list[tuple[bool, str]]:
    """Classify each line as (visible, searchable).

    Code and comments are blanked out so matches in prose can index the original line.
    """
    scanned: list[tuple[bool, str]] = []
    lines = [line.rstrip("\n") for line in lines]
    text = "\n".join(lines)
    position = protected_until = quote_depth = list_indent = 0
    fence = ""
    block_start = True
    for line in lines:
        start, end = position, position + len(line)
        position = end + 1
        prefix = QUOTE_RE.match(line)[0]
        body = line[len(prefix):].expandtabs(4)
        depth = prefix.count(">")
        if depth != quote_depth:
            quote_depth, list_indent, block_start = depth, 0, True

        if fence:
            stripped = body.strip()
            if stripped.startswith(fence) and set(stripped) == {fence[0]}:
                fence = ""
                block_start = True
            scanned.append((False, " " * len(line)))
            continue
        if start >= protected_until and body.strip():
            indent = len(body) - len(body.lstrip())
            if indent < list_indent:
                list_indent = 0
            if block_start and indent >= list_indent + 4:
                scanned.append((False, " " * len(line)))
                continue
            if marker := LIST_RE.match(body):
                list_indent = marker.end()
                body = body[list_indent:]
            if opener := FENCE_OPEN_RE.match(body):
                fence = opener[1]
                scanned.append((False, " " * len(line)))
                continue
        block_start = not body.strip() or bool(HEADING_RE.match(body))
        searchable, protected_until = _mask_inline(text, start, end, protected_until)
        scanned.append((not line.strip() or bool(searchable.strip()), searchable))

    return scanned


def _iter_visible_lines(lines: list[str]) -> list[MarkdownLine]:
    return [
        MarkdownLine(line=number, raw=raw.rstrip("\n"), searchable=searchable)
        for number, (raw, (visible, searchable)) in enumerate(zip(lines, scan_lines(lines), strict=True), start=1)
        if visible
    ]


def scan_markdown_lines(source: Path) -> list[MarkdownLine]:
    with source.open("r", encoding="utf-8") as handle:
        return _iter_visible_lines(handle.readlines())
