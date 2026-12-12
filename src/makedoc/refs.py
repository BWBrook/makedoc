"""Audit manuscript citation keys against bibliography keys."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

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


def load_bibliography(path: Path) -> dict[str, dict]:
    data = load_yaml(path)
    if data is None or data == {} or data == {"references": None}:
        return {}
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
    return {record["id"]: record for record in data["references"]}


def load_bibliography_keys(path: Path) -> set[str]:
    return set(load_bibliography(path))


def _doi(value: str) -> str:
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "",
                  unquote(value).strip().casefold()).strip()


def citation_evidence(records: dict[str, dict], cited: set[str], nocite: set[str],
                      style_hashes: list[str], suppress: bool) -> dict:
    """Bind the requested keys to CSL records, separately from the formatted bibliography."""
    selected = sorted(set(records) if "*" in nocite else (cited | nocite) & records.keys())
    hashes, groups = {}, {}
    for key in selected:
        record = records[key]
        try:
            raw = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Cannot fingerprint CSL record {key!r}. Check nested keys and aliases.") from exc
        hashes[key] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        doi = _doi(str(record.get("DOI") or record.get("doi") or ""))
        if doi.startswith("10.") and "/" in doi:
            groups.setdefault(doi, []).append(key)
    return {
        "records": hashes, "nocite": sorted(nocite), "style_sha256": style_hashes,
        "suppress_bibliography": suppress,
        "shared_dois": sorted(keys for keys in groups.values() if len(keys) > 1),
    }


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


def audit_references(keys: set[str], sources: list[Path]) -> RefsAudit:
    hits: list[CitationHit] = []
    for source in sources:
        hits.extend(scan_citations(source))
    return RefsAudit(bibliography_keys=keys, hits=hits)
