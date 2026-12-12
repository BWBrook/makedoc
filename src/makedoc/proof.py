"""Create a private proof from the verified staged outputs, never from a build directory."""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from .inventory import digest
from .markup import raw_role
from .outputs import fresh_directory
from .preview import Gallery
from .receipt import SCHEMA, copy_member, fingerprint, load_snapshot, seal, write_json
from .report import Report

if TYPE_CHECKING:
    from .build import _Job

SETTINGS = ("page_numbers", "line_spacing", "line_numbering", "references_new_page",
            "figures", "margins", "fonts", "review_markup", "limits")


def _short(value: str, length: int = 140) -> str:
    value = " ".join(value.split())
    return value if len(value) <= length else value[:length - 1].rstrip() + "…"


def _file_name(index: int, stem: str, fmt: str) -> str:
    slug = re.sub("[^A-Za-z0-9_-]+", "-", stem).strip("-_")[:70] or "document"
    return f"files/{index:03d}-{slug}.{fmt}"


def _index(job: _Job, manifest: dict, gallery: Gallery) -> dict:
    profile, inv = job.profile, job.inventory
    sources = [Path(path).name for path in profile.manuscript_sources]
    inputs = {i.path: i.record["sha256"] for i in job.inputs}
    measurements = manifest["measurements"]
    observations = manifest["verification"]["observations"]
    locations, sections, items = {}, {}, []
    for detail in observations:
        if detail["status"] in ("needs_inspection", "not_run") and detail.get("plan"):
            planned = inv.planned[detail["plan"] - 1]
            if planned["kind"] != "raw":
                detail["excerpt"] = _short(planned["text"], 100)
            if not planned.get("source") and profile.author_metadata and planned["kind"] == "paragraph":
                detail["origin"] = Path(profile.author_metadata).name
        if detail["format"] == "pdf" and detail["page"] and detail["kind"] != "link":
            locations.setdefault((detail["source"], detail["block"]), set()).add(detail["page"])
    for item in inv.items:
        kind = item["kind"]
        if kind == "paragraph" and item["context"] in ("cell", "caption", "description"):
            continue
        if kind == "raw" and raw_role(item) == "comment":
            continue
        if kind == "heading":
            sections[item["id"]] = item["text"]
        pages = locations.get((item["source"], item["block"]), set())
        text = item["text"]
        entry = {
            "kind": kind, "id": item.get("id", ""), "section": item["section"],
            "source": item["source"], "block": item["block"],
            "page": next(iter(pages)) if len(pages) == 1 else None,
            "text": _short(text), "text_sha256": digest(text),
        }
        if kind == "link":
            entry.update(target=item["target"], via=item["attrs"].get("from", ""), classes=item["classes"])
        if kind == "heading":
            entry["level"] = item["level"]
        if kind == "claim":
            entry["keys"] = item["keys"]
        if kind == "table":
            entry.update(rows=len(item["rows"]), text_sha256=fingerprint(item["rows"]))
        if kind == "image":
            path = Path(item["path"])
            entry.update(alt=item["alt"], width=item["width"], artwork_sha256=inputs.get(path),
                         thumbnail=gallery.picture(path, inputs.get(path)),
                         label=inv.labels.get(item["id"], {}).get("label", ""))
        if kind == "raw":
            entry.update(format=item["format"], text="")
        items.append(entry)
    settings = profile.to_dict()
    return {
        "title": inv.title, "sources": sources, "sections": sections,
        "items": items, "labels": inv.labels, "measurements": measurements,
        "observations": observations,
        "author_sha256": inputs.get(Path(profile.author_metadata)) if profile.author_metadata else None,
        "settings": {k: settings[k] for k in SETTINGS},
        "rendered": manifest["verification"].get("rendered", {}),
    }


@dataclass
class Proof:
    target: Path
    expected: str | None = None

    def prepare(self, protected: list[Path]) -> None:
        self.target = fresh_directory(self.target, protected)

    def verify(self, root: Path) -> None:
        load_snapshot(root, expected=self.expected)

    def write(self, root: Path, jobs: list[_Job], outputs: dict[Path, Path],
              provenance: dict, report: Report) -> None:
        from .proof_html import render

        files, documents, input_sets = [], {}, {}
        gallery = Gallery(root)
        for job in jobs:
            manifest = json.loads((job.work / "manifest.json").read_bytes())
            name = job.profile.name
            documents[name] = _index(job, manifest, gallery)
            input_sets[name] = [file.record["sha256"] for file in job.inputs]
            for item in manifest["outputs"]:
                path = Path(item["path"])
                fmt = path.suffix[1:]
                relative = _file_name(len(files) + 1, path.stem, fmt)
                member = copy_member(root, relative, outputs[path], item["sha256"])
                member.update(profile=name, role="document", format=fmt, filename=path.name, export=None,
                              pages=manifest["measurements"].get("pdf_pages") if fmt == "pdf" else None)
                files.append(member)
        receipt = {
            "kind": "makedoc-proof", "schema": SCHEMA, "verification": "passed",
            "run_id": uuid.uuid4().hex, "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "packet": None, "anonymous": report.anonymous, "profiles": list(documents),
            "config_sha256": jobs[0].inputs[0].record["sha256"], "inputs": input_sets,
            "build": provenance, "files": files, "fingerprint": fingerprint(files),
            "coverage": {n: report.measurements[n]["coverage"] for n in documents},
            "findings": [{"code": f.code, "profile": f.profile, "severity": f.severity} for f in report.findings],
        }
        details = {"profiles": documents, "changes": [], "against": None}
        write_json(root / "details.json", details)
        (root / "index.html").write_text(render(receipt, details), encoding="utf-8")
        self.expected = seal(root, receipt)
        report.proof = {"path": str(self.target), "fingerprint": receipt["fingerprint"],
                        "receipt_sha256": self.expected, "run_id": receipt["run_id"]}
