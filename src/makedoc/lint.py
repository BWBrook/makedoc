"""Lint markdown manuscript sources for unresolved citations and table issues."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .markdown_scan import QUOTE_RE, MarkdownLine, scan_markdown_lines
from .profile import Profile
from .refs import audit_references
from .report import Finding


PLACEHOLDER_RE = re.compile(r"\[REF\]")
MANUAL_CITE_RE = re.compile(r"\(([A-Z][^)]*(?:19|20)\d{2}[a-z]?[^)]*)\)")
BRACKETED_PANDOC_CITE_RE = re.compile(r"\[[^\]]*@[-\w:.]+[^\]]*\]")
NARRATIVE_PANDOC_CITE_RE = re.compile(r"@[-\w:.]+")
YEAR_RE = re.compile(r"(?:19|20)\d{2}[a-z]?")
TABLE_CELL_DELIM_RE = re.compile(r"\s*:?-+:?\s*")
TABLE_TOKEN_RE = re.compile(r"\\\(.*?\\\)|\\\[.*?\\\]|\\.|\$(?!\s)(?:\\.|[^$\\])*(?<!\s)\$(?!\d)|\|")


@dataclass(frozen=True)
class LintError:
    source: Path
    line: int
    message: str
    code: str = "TABLE_CELLS"

    def finding(self, profile: str) -> Finding:
        return Finding(self.code, self.message, "source", profile, source=str(self.source), line=self.line)


def _separator_width(line: str) -> int:
    if "|" not in line and "+" not in line:
        return 0
    body = QUOTE_RE.sub("", line, count=1).strip().removeprefix("|").removesuffix("|")
    parts = re.split(r"[|+]", body)
    return len(parts) if all(TABLE_CELL_DELIM_RE.fullmatch(part) for part in parts) else 0


def _table_cells(line: MarkdownLine) -> list[str]:
    """Split at unescaped pipes outside code, comments and inline math."""
    start = QUOTE_RE.match(line.raw).end()
    cells = []
    for match in TABLE_TOKEN_RE.finditer(line.searchable):
        if match[0] == "|":
            cells.append(line.raw[start:match.start()].strip())
            start = match.end()
    if not cells:
        return []
    if not cells[0]:
        cells.pop(0)
    if last := line.raw[start:].strip():
        cells.append(last)
    return cells


def _table_errors(source: Path, lines: list[MarkdownLine], *, loss_only: bool) -> list[LintError]:
    errors = []
    idx = 0
    while idx + 1 < len(lines):
        header, separator = lines[idx], lines[idx + 1]
        idx += 1
        if header.line + 1 != separator.line or "|" not in header.searchable:
            continue
        width = _separator_width(separator.raw)
        if not width:
            continue
        # Pandoc silently discards cells beyond the width set by the separator.
        row = header
        while cells := _table_cells(row):
            if len(cells) > width or (not loss_only and len(cells) < width):
                kind = "header" if row is header else "row"
                errors.append(LintError(
                    source, row.line, f"Malformed markdown table {kind}: expected {width} cells, "
                    f"found {len(cells)} (separator on line {separator.line}).",
                ))
            if not loss_only and "$" in cells:
                errors.append(LintError(source, row.line, "Suspicious table cell containing lone '$' token."))
            idx += 1
            if idx == len(lines) or lines[idx].line != lines[idx - 1].line + 1:
                break
            row = lines[idx]
    return errors


def lint_tables(sources: list[Path]) -> list[LintError]:
    return [
        error
        for source in sources
        for error in _table_errors(source, scan_markdown_lines(source), loss_only=True)
    ]


def has_manual_citation(text: str) -> bool:
    """Detect parenthetical author-year cites without flagging Pandoc citekeys."""
    for match in MANUAL_CITE_RE.finditer(text):
        candidate = match.group(1)
        candidate = BRACKETED_PANDOC_CITE_RE.sub("", candidate)
        candidate = NARRATIVE_PANDOC_CITE_RE.sub("", candidate)
        if YEAR_RE.search(candidate):
            return True
    return False


def lint_source(source: Path) -> list[LintError]:
    errors: list[LintError] = []
    if not source.exists():
        errors.append(LintError(source=source, line=1, message="Source file not found.", code="SOURCE_MISSING"))
        return errors

    lines = scan_markdown_lines(source)

    for line in lines:
        if PLACEHOLDER_RE.search(line.searchable):
            errors.append(
                LintError(source, line.line, "Unresolved placeholder [REF] found.", "PLACEHOLDER")
            )
        if has_manual_citation(line.searchable):
            errors.append(
                LintError(
                    source=source,
                    line=line.line,
                    message="Possible manual author-year citation found; convert to Pandoc citekeys.",
                    code="MANUAL_CITATION",
                )
            )

    errors.extend(_table_errors(source, lines, loss_only=False))
    return errors


def lint_sources(sources: list[Path]) -> list[LintError]:
    errors: list[LintError] = []
    for source in sources:
        errors.extend(lint_source(source))
    return errors


def check_sources(profile: Profile, bibliography_keys: set[str],
                  parsed_keys: set[str] | None = None) -> tuple[list[Finding], str]:
    """Use Pandoc's actual citations when available and the scanner for source locations."""
    sources = [Path(item) for item in profile.manuscript_sources]
    linted = [Path(item) for item in profile.lint_sources]
    errors = lint_sources(linted)
    errors.extend(lint_tables([item for item in sources if item not in linted]))
    messages = [e.finding(profile.name) for e in errors]
    audit = audit_references(bibliography_keys, sources)
    cited = parsed_keys if parsed_keys is not None else audit.cited
    unknown = cited - audit.bibliography_keys
    located = set()
    for hit in audit.unknown:
        if hit.key in unknown:
            messages.append(Finding("CITATION_UNKNOWN", f"citation key '{hit.key}' is not in the bibliography",
                                    "source", profile.name, source=str(hit.source), line=hit.line))
            located.add(hit.key)
    for key in sorted(unknown - located):
        messages.append(Finding("CITATION_UNKNOWN", f"Pandoc citation key '{key}' is not in the bibliography",
                                "source", profile.name))
    summary = (
        f"[{profile.name}] {len(errors)} lint error(s); {len(cited)} keys cited, "
        f"{len(unknown)} unknown, {len(audit.bibliography_keys - cited)} unused in bibliography"
    )
    return messages, summary
