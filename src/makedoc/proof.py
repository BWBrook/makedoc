"""Create a private proof from the verified staged outputs, never from a build directory."""

from __future__ import annotations

import json
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

from .inventory import digest
from .markup import raw_role
from .outputs import fresh_directory
from .packet import delivery
from .preview import Gallery, page_previews, require_previews
from .receipt import SCHEMA, Snapshot, copy_member, fingerprint, load_snapshot, seal, write_json
from .report import Problem, Report

if TYPE_CHECKING:
    from .build import _Job
    from .packet import Packet

SETTINGS = ("page_numbers", "line_spacing", "line_numbering", "references_new_page",
            "figures", "tables", "margins", "fonts", "review_markup", "limits")


def _short(value: str, length: int = 140) -> str:
    value = " ".join(value.split())
    return value if len(value) <= length else value[:length - 1].rstrip() + "…"


def _context(value: str, limit: int = 512) -> str:
    """Bound the private comparison index while retaining the end of a long passage."""
    value = " ".join(value.split())
    return value if len(value) <= limit * 2 else value[:limit] + " … " + value[-limit:]


def _file_name(index: int, stem: str, fmt: str) -> str:
    slug = re.sub("[^A-Za-z0-9_-]+", "-", stem).strip("-_")[:70] or "document"
    return f"files/{index:03d}-{slug}.{fmt}"


def _index(job: _Job, manifest: dict, gallery: Gallery) -> dict:
    profile, inv = job.profile, job.inventory
    sources = [Path(path).name for path in profile.manuscript_sources]
    inputs = {i.path: i.record["sha256"] for i in job.inputs}
    measurements = manifest["measurements"]
    observations = manifest["verification"]["observations"]
    assets = {asset.id: asset for asset in job.artwork}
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
    bindings, captions = defaultdict(list), defaultdict(list)
    for item in inv.items:
        if item["kind"] == "claim" and item["text"]:
            bindings[item["block"]].append(item)
        if item["kind"] == "paragraph" and item["context"] == "caption":
            captions[item["block"]].append(item["text"])
    for item in inv.items:
        kind = item["kind"]
        if kind == "paragraph" and item["context"] in ("cell", "caption", "description"):
            continue
        if kind == "raw" and raw_role(item) == "comment":
            continue
        if kind == "heading":
            sections[item["id"]] = item["text"]
        pages = locations.get((item["source"], item["block"]), set())
        text = item.get("excerpt", item["text"])
        entry = {
            "kind": kind, "id": item.get("id", ""), "section": item["section"],
            "source": item["source"], "block": item["block"],
            "page": next(iter(pages)) if len(pages) == 1 else None,
            "text": _short(text), "text_sha256": digest(text),
        }
        if kind in ("paragraph", "heading", "image", "math") and len(text) > 140:
            entry["comparison_text"] = _context(text)
        if kind == "link":
            entry.update(target=item["target"], via=item["attrs"].get("from", ""), classes=item["classes"])
        if kind == "heading":
            entry["level"] = item["level"]
        if kind == "claim":
            entry["keys"] = item["keys"]
        if kind == "paragraph" and item["block"] in bindings:
            # Suppress a duplicate excerpt only for unambiguous replacements
            # that leave the *entire* rest of the paragraph identical.
            masked = text
            for span in bindings[item["block"]]:
                if masked.count(span["text"]) == 1:
                    masked = masked.replace(span["text"], "\0" + ".".join(span["keys"]) + "\0")
            entry["masked"] = digest(masked)
        if kind == "table":
            caption = " ".join(captions[item["block"]])
            excerpt = " · ".join(" | ".join(row) for row in item["rows"][:4]).replace("\ufffc", "…")
            entry.update(rows=len(item["rows"]), text_sha256=fingerprint(item["rows"]),
                         text=_short(excerpt), caption=_short(caption), caption_sha256=digest(caption))
            if entry["id"]:
                entry["row_index"] = [{"sha256": fingerprint(row),
                                       "text": _context(" | ".join(row).replace("\ufffc", "…"), 160)}
                                      for row in item["rows"]]
        if kind == "image":
            path = Path(item["path"])
            entry.update(alt=item["alt"], width=item["width"], artwork_sha256=inputs.get(path),
                         thumbnail=gallery.picture(path, inputs.get(path)),
                         label=inv.labels.get(item["id"], {}).get("label", ""))
            if asset := assets.get(item["id"]):
                detail = asset.observation()
                detail["thumbnail"] = gallery.picture(asset.file.path, detail["sha256"])
                entry["delivery"] = detail
        if kind == "raw":
            entry.update(format=item["format"], text="")
        items.append(entry)
    # Use the same representation as the JSON saved in a previous proof.
    settings = json.loads(json.dumps(profile.to_dict()))
    return {
        "title": inv.title, "sources": sources, "sections": sections,
        "source_sha256": [inputs[Path(path)] for path in profile.manuscript_sources],
        "items": items, "labels": inv.labels, "measurements": measurements,
        "cited_titles": {key: _short(str(job.library[key].get("title") or ""))
                         for key in measurements["citations"]["records"]},
        "observations": observations,
        "author_sha256": inputs.get(Path(profile.author_metadata)) if profile.author_metadata else None,
        "settings": {k: settings[k] for k in SETTINGS},
        "rendered": manifest["verification"].get("rendered", {}),
    }


@dataclass
class Proof:
    target: Path
    previous: Snapshot | None = None
    render_docx: bool = False
    thumbnails: bool = False
    packet: Packet | None = None
    expected: str | None = None

    def prepare(self, protected: list[Path]) -> None:
        require_previews(self.render_docx, self.thumbnails)
        if self.previous:
            prior = self.previous.root.resolve()
            for path in protected:
                resolved = path.resolve()
                if resolved == prior or prior in resolved.parents:
                    raise Problem("PATH_COLLISION", "Keep build inputs and outputs outside the comparison proof.")
            protected = [*protected, prior]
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
            for asset in job.artwork:
                info = asset.observation()
                relative = f"files/{len(files) + 1:03d}-{asset.filename}"
                member = copy_member(root, relative, asset.file.path, info["sha256"])
                member.update(info, profile=name, role="artwork", export=None)
                files.append(member)
        if self.packet:
            self.packet.assign(files)
        receipt = {
            "kind": "makedoc-proof", "schema": SCHEMA, "verification": "passed",
            "run_id": uuid.uuid4().hex, "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "packet": self.packet.name if self.packet else None, "anonymous": report.anonymous,
            "selection": self.packet.definition() if self.packet else None, "profiles": list(documents),
            "config_sha256": jobs[0].inputs[0].record["sha256"], "inputs": input_sets,
            "build": provenance, "files": files, "fingerprint": fingerprint(files),
            "coverage": {n: report.measurements[n]["coverage"] for n in documents},
            "findings": [{"code": f.code, "profile": f.profile, "severity": f.severity} for f in report.findings],
        }
        page_previews(root, receipt, documents, render_docx=self.render_docx, thumbnails=self.thumbnails)
        details = {"profiles": documents, "changes": [], "against": None}
        if self.previous:
            from .compare import compare

            earlier = self.previous.receipt
            details["against"] = {k: earlier[k] for k in ("created_at_utc", "fingerprint", "run_id", "receipt_sha256")}
            receipt["against"] = details["against"]
            try:
                details["changes"] = compare(root, self.previous, receipt, details)
            except (KeyError, IndexError, TypeError, AttributeError) as exc:
                raise Problem("PROOF_INVALID", "The previous proof has an incompatible observation index.") from exc
        write_json(root / "details.json", details)
        (root / "index.html").write_text(render(receipt, details), encoding="utf-8")
        self.expected = seal(root, receipt)
        report.proof = {"path": str(self.target), "fingerprint": receipt["fingerprint"],
                        "receipt_sha256": self.expected, "run_id": receipt["run_id"]}
        if self.packet:
            report.proof.update(packet=self.packet.name, anonymous=self.packet.anonymous,
                                delivery=[f["export"] for f in delivery(receipt)])
        if self.previous:
            report.proof["changes"] = len(details["changes"])
