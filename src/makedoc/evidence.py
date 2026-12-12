"""Small, private observations about staged outputs. No manuscript excerpts in diagnostics."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .inventory import Inventory
from .report import Problem

STATES = ("confirmed", "contradicted", "needs_inspection", "not_run")


@dataclass
class Evidence:
    inventory: Inventory
    aux: Path
    observations: list[dict] = field(default_factory=list)
    placements: dict[int, dict] = field(default_factory=dict)
    rendered: dict[str, str] = field(default_factory=dict)

    def add(self, fmt: str, item: dict, state: str, reason: str, *, kind: str = "",
            page: int | None = None, target: str = "", code: str = "CONTENT_MISMATCH") -> None:
        """Only assign a page when the output establishes a specific occurrence."""
        if state not in STATES:
            raise ValueError(f"Unknown evidence state {state!r}")
        detail = {"format": fmt, "kind": kind or item["kind"], "status": state, "reason": reason,
                  "source": item.get("source") or None, "block": item.get("origin_block"),
                  "section": item.get("section", ""), "plan": item.get("plan"), "page": page,
                  "id": target or item.get("id") or ""}
        if state == "contradicted":
            detail["code"] = code
        self.observations.append(detail)

    def record_drawings(self, artwork: list[dict]) -> None:
        for use in artwork:
            if metrics := self.placements.get(use["plan"]):
                use["pdf"] = metrics
            item = self.inventory.planned[use["plan"] - 1]
            reason = ("Embedded bytes and requested description checked." if use["docx"] == "confirmed"
                      else "Check the drawing and its description.")
            self.add("docx", item, use["docx"], reason)

    def summary(self) -> dict:
        result = {}
        for fmt in ("pdf", "docx"):
            counts = Counter(o["status"] for o in self.observations if o["format"] == fmt)
            result[fmt] = {s: counts[s] for s in STATES}
        return result

    def require_preservation(self) -> None:
        failures = [o for o in self.observations if o["status"] == "contradicted"]
        if failures:
            issue = failures[0]
            location = f"#{issue['id']}" if issue["id"] else issue["kind"]
            if issue["block"]:
                location += f" (source {issue['source']}, block {issue['block']})"
            raise Problem(issue["code"], f"{issue['format'].upper()} {location}. {issue['reason']}",
                          format=issue["format"], page=issue["page"],
                          remedy="Inspect the rejected copy with --workdir and compare the source.",
                          measurements={"coverage": self.summary(), "contradictions": failures})
