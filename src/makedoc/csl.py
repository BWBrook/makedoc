"""Search and source CSL files by journal name."""

from __future__ import annotations

import json
import re
import shlex
import sys
import tempfile
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any


ZOTERO_STYLE_INDEX_URL = "https://www.zotero.org/styles-files/styles.json"
REQUEST_HEADERS = {"User-Agent": "makedoc"}
EXACT_TITLE = 115


@dataclass(frozen=True)
class Candidate:
    score: int
    name: str
    title: str
    href: str
    source: str
    path: Path | None = None


def normalize(text: str) -> str:
    cleaned = text.casefold().replace("&", "and")
    cleaned = re.sub(r"[\W_]+", "-", cleaned).strip("-")
    return cleaned


def score_candidate(journal: str, *, name: str, title: str) -> int:
    query_norm = normalize(journal)
    if not query_norm:
        return 0

    name_norm = normalize(name)
    title_norm = normalize(title)
    query_tokens = {token for token in query_norm.split("-") if token}
    name_tokens = {token for token in name_norm.split("-") if token}
    title_tokens = {token for token in title_norm.split("-") if token}

    if query_norm == name_norm:
        return 120
    if query_norm == title_norm:
        return EXACT_TITLE
    if query_norm in name_norm:
        return 100
    if query_norm in title_norm:
        return 95

    overlap = max(len(query_tokens & name_tokens), len(query_tokens & title_tokens))
    if overlap:
        return min(94, 70 + overlap * 8)
    return 0


def _read_style(source: Path | bytes) -> ET.Element:
    try:
        root = ET.parse(source).getroot() if isinstance(source, Path) else ET.fromstring(source)
    except (ET.ParseError, LookupError) as exc:
        raise ValueError(f"Invalid CSL XML: {exc}") from exc
    if root.tag not in ("style", "{http://purl.org/net/xbiblio/csl}style"):
        raise ValueError("Expected a CSL style document.")
    return root


def _style_id(root: ET.Element, fallback: str) -> str:
    identifier = (root.findtext("{*}info/{*}id") or "").strip()
    return identifier.rstrip("/").rsplit("/", 1)[-1] or fallback


def independent_parent(path: Path) -> str | None:
    """Return a dependent style's parent reference exactly as passed to citeproc."""
    link = _read_style(path).find('{*}info/{*}link[@rel="independent-parent"]')
    return link.get("href") if link is not None else None


def find_local_candidates(journal: str, search_dirs: list[str]) -> list[Candidate]:
    candidates: list[Candidate] = []
    seen: set[Path] = set()

    for raw_dir in search_dirs:
        path = Path(raw_dir)
        if not path.exists():
            continue
        for csl_file in path.rglob("*.csl"):
            resolved = csl_file.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            try:
                style = _read_style(csl_file)
            except (ValueError, OSError) as exc:
                print(f"Skipping {csl_file}: {exc}", file=sys.stderr)
                continue
            name = _style_id(style, csl_file.stem)
            title = (style.findtext("{*}info/{*}title") or "").strip() or csl_file.stem
            score = score_candidate(journal, name=name, title=title)
            if score <= 0:
                continue
            candidates.append(
                Candidate(
                    score=score,
                    name=name,
                    title=title,
                    href="",
                    source="local",
                    path=csl_file,
                )
            )

    candidates.sort(key=lambda item: (-item.score, item.name, item.path))
    return candidates


def fetch_remote_index(cache_file: Path, ttl_hours: float) -> list[dict[str, Any]]:
    if cache_file.exists():
        age_seconds = time.time() - cache_file.stat().st_mtime
        if age_seconds <= max(ttl_hours, 0.0) * 3600:
            with cache_file.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if isinstance(payload, list):
                return payload

    request = urllib.request.Request(ZOTERO_STYLE_INDEX_URL, headers=REQUEST_HEADERS)
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.load(response)
    if not isinstance(payload, list):
        raise ValueError("Unexpected Zotero style index payload format.")

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    with cache_file.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    return payload


def find_remote_candidates(
    journal: str, cache_file: Path, ttl_hours: float
) -> tuple[list[Candidate], str | None]:
    try:
        payload = fetch_remote_index(cache_file=cache_file, ttl_hours=ttl_hours)
    except (ValueError, OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
        return [], str(exc)

    candidates: list[Candidate] = []
    for style in payload:
        if not isinstance(style, dict):
            continue
        name = style.get("name")
        title = style.get("title")
        href = style.get("href")
        if not all(isinstance(field, str) and field for field in (name, title, href)):
            continue
        if Path(name).name != name or name in {".", ".."}:
            continue
        score = score_candidate(journal, name=name, title=title)
        if score <= 0:
            continue
        candidates.append(
            Candidate(
                score=score,
                name=name,
                title=title,
                href=href,
                source="remote",
                path=None,
            )
        )

    candidates.sort(key=lambda item: (-item.score, item.name))
    return candidates, None


def print_candidate_list(header: str, candidates: list[Candidate], max_results: int) -> None:
    print(header)
    if not candidates:
        print("  (none)")
        return
    for idx, cand in enumerate(candidates[: max(max_results, 1)], start=1):
        if cand.source == "local" and cand.path is not None:
            print(f"  {idx}. {cand.title} [{cand.name}] -> {cand.path} (score={cand.score})")
            continue
        print(f"  {idx}. {cand.title} [{cand.name}] -> {cand.href} (score={cand.score})")


def choose_best(local: list[Candidate], remote: list[Candidate], style_id: str | None) -> Candidate:
    candidates = local + remote
    if style_id is not None:
        matches = [c for c in candidates if c.name == style_id]
        if not matches:
            raise ValueError(f"No CSL style with ID {style_id!r}.")
    else:
        best = max((c.score for c in candidates), default=0)
        if best < EXACT_TITLE:
            raise ValueError("No exact CSL match.")
        matches = [c for c in candidates if c.score == best]

    preferred = [c for c in matches if c.source == "local"] or matches
    if len(preferred) > 1:
        ids = sorted({c.name for c in preferred})
        if len(ids) == 1:
            raise ValueError(f"Multiple copies of CSL ID {ids[0]!r}. Narrow the search with --dir.")
        raise ValueError(f"Ambiguous CSL match: {', '.join(ids)}.")
    return preferred[0]


def download_csl(url: str) -> bytes:
    request = urllib.request.Request(url, headers=REQUEST_HEADERS)
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def cmd_search(args: Any) -> int:
    local = find_local_candidates(args.journal, args.search_dir)
    remote, remote_err = find_remote_candidates(
        args.journal,
        cache_file=Path(args.cache_file),
        ttl_hours=args.cache_ttl_hours,
    )

    print(f"Journal query: {args.journal}")
    print_candidate_list("Local matches:", local, args.max_results)
    print_candidate_list("Remote matches:", remote, args.max_results)
    if local or remote:
        print(f"Choose a bracketed ID with makedoc csl fetch {shlex.quote(args.journal)} --style-id ID")

    if remote_err:
        print(f"\nRemote index warning: {remote_err}")

    return 0 if (local or remote) else 1


def cmd_source(args: Any) -> int:
    query = args.style_id if args.style_id is not None else args.journal
    local = [] if args.force else find_local_candidates(query, args.search_dir)
    remote, remote_err = find_remote_candidates(query, Path(args.cache_file), args.cache_ttl_hours)
    if remote_err:
        print(f"Remote index warning: {remote_err}", file=sys.stderr)
    try:
        selected = choose_best(local, remote, args.style_id)
    except ValueError as exc:
        print(
            f"{exc} Run makedoc csl search {shlex.quote(args.journal)} "
            "and pass --style-id ID to fetch.",
            file=sys.stderr,
        )
        return 1

    if selected.path is not None:
        path = selected.path
        print(f"Resolved local CSL: {path}")
    else:
        path = Path(args.dest_dir) / f"{selected.name}.csl"
        if path.exists() and not args.force:
            if _style_id(_read_style(path), path.stem) != selected.name:
                raise ValueError(f"{path} contains a different style. Use --force to replace it.")
            print(f"Destination exists, reusing: {path}")
        else:
            try:
                payload = download_csl(selected.href)
                received = _style_id(_read_style(payload), "")
                if not received:
                    raise ValueError(f"Missing CSL style ID for {selected.name!r}.")
                if received != selected.name:
                    raise ValueError(f"Expected style ID {selected.name!r}, received {received!r}.")
            except (ValueError, OSError) as exc:
                raise ValueError(f"Failed to download CSL style {selected.href}: {exc}") from exc
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                staged = Path(tmp) / path.name
                staged.write_bytes(payload)
                staged.replace(path)
            print(f"Downloaded CSL to: {path}")

    print(f"Style: {selected.title} [{selected.name}]")
    parent = independent_parent(path)
    if parent:
        print(
            f"Warning: this style depends on {parent}. Pin the parent locally "
            "and update the independent-parent link for reproducible builds.",
            file=sys.stderr,
        )
    return 0
