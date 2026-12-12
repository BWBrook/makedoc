"""Section budgets over the parsed content before it is moved for layout."""

from __future__ import annotations

import re

from .inventory import Inventory
from .profile import Profile
from .report import Finding

# Count a decimal as one value, and allow internal apostrophes and hyphens.
WORD = re.compile(r"\d+(?:[.,]\d+)+|[^\W_]+(?:[’'‐‑-][^\W_]+)*", re.UNICODE)


def section_checks(profile: Profile, inventory: Inventory, measurements: dict) -> list[Finding]:
    limits = profile.limits
    items = inventory.items
    headings = {}
    for index, item in enumerate(items):
        if item["kind"] == "heading":
            headings.setdefault(item["id"], []).append(index)
    required = list(limits.required_sections)
    if limits.max_abstract_words and "abstract" not in required:
        required.append("abstract")
    if "abstract" not in required and len(headings.get("abstract", ())) == 1:
        required.append("abstract")
    findings = []
    if limits.require_figure_alt:
        for n, item in enumerate((i for i in items if i["kind"] == "image"), 1):
            if not item["alt"].strip():
                label = f"#{item['id']}" if item["id"] else f"Image {n}"
                findings.append(Finding("FIGURE_ALT_MISSING", f"{label} needs an explicit description.",
                                        "resolve", profile.name, source=profile.manuscript_sources[item["source"] - 1],
                                        remedy='Add fig-alt="..." to the image attributes.'))
    for section in required:
        positions = headings.get(section, [])
        if len(positions) != 1:
            findings.append(Finding("SECTION_COUNT", f"Expected one section #{section}, found {len(positions)}.",
                                    "resolve", profile.name, remedy="Give the section a unique heading ID."))
            continue
        index = positions[0]
        heading = items[index]
        source = profile.manuscript_sources[heading["source"] - 1]
        count = 0
        for item in items[index + 1:]:
            if item["kind"] == "heading" and item["level"] <= heading["level"]:
                break
            if item["kind"] == "paragraph" and item["context"] == "body":
                count += len(WORD.findall(item["prose"]))
        if section == "abstract":
            measurements["abstract_words"] = count
            if limits.max_abstract_words and count > limits.max_abstract_words:
                findings.append(Finding("ABSTRACT_WORD_LIMIT",
                                        f"The abstract has {count} words, maximum {limits.max_abstract_words}.",
                                        "resolve", profile.name, source=source,
                                        remedy=f"Cut at least {count - limits.max_abstract_words} words from #abstract."))
        if not count and (section in limits.required_sections or section == "abstract" and limits.max_abstract_words):
            findings.append(Finding("SECTION_EMPTY", f"Required section #{section} has no prose.",
                                    "resolve", profile.name, source=source))
    return findings
