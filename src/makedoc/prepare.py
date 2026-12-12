"""Turn a profile's Markdown sources into the single document handed to Pandoc.

Text-level work is kept to what must happen before parsing: joining the source files,
marking where each one came from, and expanding review markup (its tokens collide with
Pandoc's own syntax, so they cannot be handled after parsing). Everything structural
(authors, figures, bibliography anchor, page breaks, image paths) is done on the parsed
document by filters/structure.lua, configured by `structure_metadata`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .markdown_scan import scan_lines
from .profile import Profile
from .yaml_load import load_yaml

REVIEW_SUBSTITUTION_RE = re.compile(r"\{~~(?P<old>.*?)~>(?P<new>.*?)~~\}")
REVIEW_ADDITION_RE = re.compile(r"\{\+\+(?P<text>.*?)\+\+\}")
REVIEW_DELETION_RE = re.compile(r"\{--(?P<text>.*?)--\}")
REVIEW_NOTE_RE = re.compile(r"\{>>(?P<text>.*?)<<\}")
REVIEW_START = re.compile(r"\{(?:\+\+|--|~~|>>)|\[Reviewer note:|\*\*\[[+-] .+? [+-]\]\*\*")
SOURCE_MARKER_FORMAT = "makedoc-source"


@dataclass(frozen=True)
class AuthorRecord:
    name: str
    affiliations: list[str]
    corresponding: bool
    email: str
    orcid: str


def _as_nonempty_str(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Author metadata '{label}' must be a non-empty string.")
    return value.strip()


def load_author_metadata(path: Path) -> tuple[str, list[AuthorRecord], dict[str, str]]:
    if not path.exists():
        raise ValueError(f"Author metadata file not found: {path}")

    payload = load_yaml(path)

    if not isinstance(payload, dict):
        raise ValueError("Author metadata root must be a mapping.")

    title_note = str(payload.get("title_note", "") or "").strip()

    affiliations_raw = payload.get("affiliations")
    if not isinstance(affiliations_raw, dict) or not affiliations_raw:
        raise ValueError("Author metadata key 'affiliations' must be a non-empty mapping.")
    affiliations: dict[str, str] = {}
    for aff_id, aff_text in affiliations_raw.items():
        aff_key = _as_nonempty_str(aff_id, label="affiliations key")
        affiliations[aff_key] = _as_nonempty_str(
            aff_text, label=f"affiliations.{aff_key}"
        )

    authors_raw = payload.get("authors")
    if not isinstance(authors_raw, list) or not authors_raw:
        raise ValueError("Author metadata key 'authors' must be a non-empty list.")

    authors: list[AuthorRecord] = []
    for index, item in enumerate(authors_raw, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Author metadata authors[{index}] must be a mapping.")

        name = _as_nonempty_str(item.get("name"), label=f"authors[{index}].name")
        aff_ids_raw = item.get("affiliations")
        if not isinstance(aff_ids_raw, list) or not aff_ids_raw:
            raise ValueError(
                f"Author metadata authors[{index}].affiliations must be a non-empty list."
            )

        aff_ids: list[str] = []
        for aff_id in aff_ids_raw:
            aff_key = _as_nonempty_str(
                aff_id, label=f"authors[{index}].affiliations item"
            )
            if aff_key not in affiliations:
                raise ValueError(
                    f"Author metadata authors[{index}] references unknown affiliation ID '{aff_key}'."
                )
            aff_ids.append(aff_key)

        corresponding = item.get("corresponding", False)
        if not isinstance(corresponding, bool):
            raise ValueError(
                f"Author metadata authors[{index}].corresponding must be true or false "
                "without quotes."
            )
        email = str(item.get("email", "") or "").strip()
        orcid = str(item.get("orcid", "") or "").strip()

        authors.append(
            AuthorRecord(
                name=name,
                affiliations=aff_ids,
                corresponding=corresponding,
                email=email,
                orcid=orcid,
            )
        )

    return title_note, authors, affiliations


def author_block_markdown(author_metadata_path: str) -> str:
    """The author line, affiliations and corresponding-author line as Markdown."""
    title_note, authors, affiliations = load_author_metadata(Path(author_metadata_path))

    ordered_affiliations: list[str] = []
    for author in authors:
        for aff_id in author.affiliations:
            if aff_id not in ordered_affiliations:
                ordered_affiliations.append(aff_id)

    if not ordered_affiliations:
        raise ValueError(
            "Author metadata includes no referenced affiliations. Check authors.affiliations."
        )

    aff_number = {aff_id: idx for idx, aff_id in enumerate(ordered_affiliations, start=1)}

    author_fragments: list[str] = []
    corresponding_contacts: list[str] = []
    for author in authors:
        superscripts = ",".join(str(aff_number[aff_id]) for aff_id in author.affiliations)
        display_name = author.name + r"\*" if author.corresponding else author.name
        author_text = f"{display_name}^{superscripts}^"
        if author.orcid:
            author_text = f"{author_text} (ORCID: {author.orcid})"
        author_fragments.append(author_text)

        if author.corresponding:
            if author.email:
                corresponding_contacts.append(f"{author.name} ({author.email})")
            else:
                corresponding_contacts.append(author.name)

    lines: list[str] = [", ".join(author_fragments), ""]

    if title_note:
        lines.append(f"*{title_note}*")
        lines.append("")

    for aff_id in ordered_affiliations:
        lines.append(f"{aff_number[aff_id]}. {affiliations[aff_id]}")

    if corresponding_contacts:
        lines.append("")
        label = "**Corresponding author:**" if len(corresponding_contacts) == 1 else "**Corresponding authors:**"
        lines.append(f"{label} {'; '.join(corresponding_contacts)}")

    return "\n".join(lines) + "\n"


def _review_markup_text(text: str, searchable: str) -> str:
    edits = []
    for pattern, template in (
        (REVIEW_SUBSTITUTION_RE, "**[- {} -]** **[+ {} +]**"),
        (REVIEW_ADDITION_RE, "**[+ {} +]**"),
        (REVIEW_DELETION_RE, "**[- {} -]**"),
        (REVIEW_NOTE_RE, "**[Reviewer note: {}]**"),
    ):
        for match in pattern.finditer(searchable):
            parts = [text[start:end].strip() for start, end in match.regs[1:]]
            edits.append((match.start(), match.end(), template.format(*parts)))

    out = []
    cursor = 0
    for start, end, replacement in sorted(edits):
        if start >= cursor:
            out.extend((text[cursor:start], replacement))
            cursor = end
    out.append(text[cursor:])
    return "".join(out)


def apply_review_markup(lines: list[str], enabled: bool = False) -> list[str]:
    if not enabled:
        return lines

    return [
        _review_markup_text(line, searchable) if visible else line
        for line, (visible, searchable) in zip(lines, scan_lines(lines), strict=True)
    ]


def source_marker(value: str) -> str:
    return f"```{{={SOURCE_MARKER_FORMAT}}}\n{value}\n```"


def prepare_markdown(profile: Profile, *, traces: list[dict] | None = None) -> str:
    chunks: list[str] = []
    for index, raw in enumerate(profile.manuscript_sources, 1):
        path = Path(raw)
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        # Capture before the enabled review filter expands or obscures the tokens.
        if traces is not None and REVIEW_START.search(text):
            for number, (visible, searchable) in enumerate(scan_lines(lines), 1):
                if visible and REVIEW_START.search(searchable):
                    traces.append({"source": index, "line": number})
        lines = apply_review_markup(lines, profile.review_markup.enabled)
        chunks.append(source_marker(f"{index} {path.resolve()}") + "\n\n" + "\n".join(lines).rstrip())
    chunks.append(source_marker("end"))
    return "\n\n".join(chunks) + "\n"


def structure_metadata(profile: Profile) -> dict[str, Any]:
    settings: dict[str, Any] = {
        "source_count": len(profile.manuscript_sources),
        "placement": profile.figures.placement,
        "table_placement": profile.tables.placement,
        "caption_position": profile.figures.caption_position,
        "placeholder_id": profile.figures.placeholder_id,
        "references_new_page": profile.references_new_page,
    }
    if profile.author_metadata:
        settings["author_block"] = author_block_markdown(profile.author_metadata)
    return {"makedoc": settings}
