"""Audit manuscript citation keys against bibliography keys."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .markdown_scan import scan_markdown_lines
from .yaml_load import load_yaml


# Pandoc's key grammar: a letter, digit or underscore, then alphanumerics with single
# internal punctuation marks; or any key wrapped in braces, as in @{key}.
CITE_PATTERN = re.compile(
    r"(?<![\w/\\])@(?:\{(?P<braced>[^}\s]+)\}|(?P<bare>\w+(?:[:.#$%&\-+?<>~/]\w+)*))"
)


@dataclass(frozen=True)
class CitationHit:
    key: str
    source: Path
    line: int


def load_bibliography_keys(path: Path) -> set[str]:
    data = load_yaml(path)
    if data is None or data == {} or data == {"references": None}:
        return set()
    if not isinstance(data, dict) or not isinstance(data.get("references"), list):
        raise ValueError(f"{path}: expected a CSL YAML 'references' list.")

    entries: dict[str, int] = {}
    for index, ref in enumerate(data["references"], start=1):
        where = f"{path}: bibliography entry {index}"
        if not isinstance(ref, dict):
            raise ValueError(f"{where} must be a mapping.")
        key = ref.get("id")
        if not isinstance(key, str) or not key or key != key.strip():
            raise ValueError(f"{where} needs a non-empty string 'id' without surrounding whitespace.")
        if "citation-key" in ref and ref["citation-key"] != key:
            raise ValueError(f"{where} has citation-key {ref['citation-key']!r} but id {key!r}.")
        if key in entries:
            raise ValueError(f"{path}: duplicate bibliography id {key!r} in entries {entries[key]} and {index}.")
        entries[key] = index
    return set(entries)


def scan_citations(source: Path) -> list[CitationHit]:
    hits: list[CitationHit] = []
    for line in scan_markdown_lines(source):
        for match in CITE_PATTERN.finditer(line.searchable):
            key = match.group("braced") or match.group("bare")
            hits.append(CitationHit(key=key, source=source, line=line.line))
    return hits


@dataclass(frozen=True)
class RefsAudit:
    bibliography_keys: set[str]
    hits: list[CitationHit]

    @property
    def cited(self) -> set[str]:
        return {hit.key for hit in self.hits}

    @property
    def unknown(self) -> list[CitationHit]:
        return [hit for hit in self.hits if hit.key not in self.bibliography_keys]

    @property
    def unused(self) -> list[str]:
        return sorted(self.bibliography_keys - self.cited)


def audit_references(bibliography: Path, sources: list[Path]) -> RefsAudit:
    keys = load_bibliography_keys(bibliography)
    hits: list[CitationHit] = []
    for source in sources:
        hits.extend(scan_citations(source))
    return RefsAudit(bibliography_keys=keys, hits=hits)
