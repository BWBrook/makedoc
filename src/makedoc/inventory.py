"""Private observations from the structure filter. Never expose these to a writer."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Inventory:
    figures: list[dict]

    @classmethod
    def take(cls, document: dict) -> Inventory:
        field = document["meta"].pop("makedoc-inventory", None)
        if not field or field.get("t") != "MetaString":
            raise ValueError("No document inventory from the structure filter.")
        data = json.loads(field["c"])
        if data.get("schema") != 1:
            raise ValueError("Unexpected document inventory version.")
        return cls(data["figures"])

    def image_ids(self, source: Path) -> str:
        return ", ".join("#" + fig["id"] for fig in self.figures if fig["path"] == str(source) and fig["id"])
