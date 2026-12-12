"""Identify source content that can survive in just one format or a review copy."""

from __future__ import annotations

import re

from .inventory import Inventory
from .profile import Profile
from .report import Finding

WORD_BREAK = re.compile(
    r"""<w:p>\s*<w:r>\s*<w:br\s+w:type=(["'])page\1\s*/>\s*</w:r>\s*</w:p>"""
)


def raw_role(item: dict) -> str:
    """Match only the whole instruction. A page break cannot hide an extra paragraph."""
    fmt, text = item["format"].lower(), item["text"].strip()
    if fmt in {"latex", "tex"} and re.fullmatch(r"\\(?:clearpage|newpage|pagebreak)(?:\{\})?", text):
        return "page_break"
    if fmt == "openxml" and WORD_BREAK.fullmatch(text):
        return "page_break"
    if fmt == "html" and re.fullmatch(r"(?:<!--(?:(?!-->).)*-->\s*)+", text, re.DOTALL):
        return "comment"
    return "body"


def source_differences(profile: Profile, inventory: Inventory, formats: tuple[str, ...],
                       *, clean: bool = False) -> list[Finding]:
    findings = []
    if clean or not profile.review_markup.enabled:
        for item in inventory.reviews:
            findings.append(Finding(
                "REVIEW_VISIBLE", "Possible review markup in manuscript text.", "resolve", profile.name,
                source=profile.manuscript_sources[item["source"] - 1], line=item["line"],
                remedy="Resolve the edit in Markdown or put a literal example in code.",
            ))
    for item in inventory.raw:
        if raw_role(item) != "body":
            continue
        fmt = item["format"].lower()
        destination = {"tex": "pdf", "latex": "pdf", "openxml": "docx"}.get(fmt)
        omitted = [target for target in formats if target != destination]
        if not omitted:
            continue
        target = " and ".join(t.upper() for t in omitted)
        findings.append(Finding(
            "RAW_BODY", f"Raw {fmt} content in block {item['block']} has no shared representation in {target}.",
            "resolve", profile.name, source=profile.manuscript_sources[item["source"] - 1],
            format=omitted[0] if len(omitted) == 1 else None,
            remedy="Use shared Markdown or maths, or move PDF preamble settings into header-includes.",
        ))
    return findings
