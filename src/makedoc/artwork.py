"""Compare each requested use with its drawing in the finished Word package."""

from __future__ import annotations

import hashlib
import posixpath
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .docx import R_NS, STANDARD_NAMESPACES as NS
from .inventory import Inventory
from .manifest import sha256_file
from .report import Problem


def dimensions(path: Path) -> dict:
    """A PDF page has a physical size. Pixels in the Word preview are separate."""
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        with path.open("rb") as stream:
            page = PdfReader(stream).pages[0]
            sides = [round(float(x) * float(page.user_unit), 2)
                     for x in (page.cropbox.width, page.cropbox.height)]
            return {"page_pt": sides[::-1] if page.rotation % 180 else sides}
    from PIL import Image

    try:
        with Image.open(path) as image:
            return {"pixels": list(image.size)}
    except (OSError, ValueError, Image.DecompressionBombError):
        return {}


def _drawings(package: ZipFile, part: str) -> list[dict]:
    if part not in package.namelist():
        return []
    root = ET.fromstring(package.read(part))
    drawings = root.findall(".//w:drawing", NS)
    if not drawings:
        return []
    folder, filename = posixpath.split(part)
    rels = ET.fromstring(package.read(f"{folder}/_rels/{filename}.rels"))
    targets = {rel.get("Id"): rel.get("Target", "") for rel in rels
               if rel.get("Type", "").endswith("/image") and rel.get("TargetMode") != "External"}
    seen, records = {}, []
    for drawing in drawings:
        blip = drawing.find(".//a:blip", NS)
        props = drawing.find(".//wp:docPr", NS)
        extent = drawing.find(".//wp:extent", NS)
        if blip is None or extent is None or props is None:
            raise Problem("DRAWING_INVALID", f"Check drawing {len(records) + 1} in {part}.", format="docx")
        rel = blip.get(f"{{{R_NS}}}embed")
        if rel not in targets:
            raise Problem("DRAWING_INVALID", f"Missing local image relationship in {part}.", format="docx")
        name = posixpath.normpath(posixpath.join(folder, unquote(targets[rel]))).lstrip("/")
        if name not in seen:
            seen[name] = hashlib.sha256(package.read(name)).hexdigest()
        records.append({"sha256": seen[name], "alt": props.get("descr", ""),
                        "inches": [int(extent.get(k, "0")) / 914400 for k in ("cx", "cy")]})
    return records


def check_artwork(docx: Path | None, inventory: Inventory, hashes: dict[Path, str],
                  rasters: dict[Path, Path], *, required: bool) -> list[dict]:
    """Bind the ordered uses in each story to actual bytes, then check descriptions."""
    uses = [i for i in inventory.planned if i["kind"] == "image"]
    if not uses:
        return []
    observed = {}
    if docx:
        with ZipFile(docx) as archive:
            observed[False] = _drawings(archive, "word/document.xml")
            observed[True] = _drawings(archive, "word/footnotes.xml") + _drawings(archive, "word/endnotes.xml")
    results, sizes, previews = [], {}, {}
    def key(item):
        return item["path"], item["alt"], item["width"]

    ids = {}
    for source in inventory.items:
        if source["kind"] == "image":
            ids.setdefault(key(source), []).append(source["id"])
    for note in (False, True):
        planned = [i for i in uses if (i["context"] == "note") == note]
        actual = observed.get(note, [])
        if docx and len(actual) < len(planned):
            where = "notes" if note else "body"
            raise Problem("DRAWING_LOST", f"Expected {len(planned)} drawings in the DOCX {where}, "
                          f"found {len(actual)}.", format="docx")
        for number, item in enumerate(planned, 1):
            path = Path(item["path"])
            # Arranging a caption puts its anchor on the label, not on the image.
            matches = ids.get(key(item), [])
            identifier = item["id"] or (matches[0] if len(matches) == 1 else "")
            label = f"#{identifier}" if identifier else f"Image {number}"
            media = path
            if path in rasters and rasters[path].with_suffix(".png").exists():
                media = rasters[path].with_suffix(".png")
                if media not in previews:
                    previews[media] = sha256_file(media)
            expected = previews.get(media) or hashes.get(path)
            if expected and path not in sizes:
                sizes[path] = dimensions(path)
            record = {"id": identifier, "use": number, "plan": item["plan"], "story": "notes" if note else "body",
                      "source_sha256": hashes.get(path), "requested_width": item["width"],
                      "description": bool(item["alt"].strip()), **sizes.get(path, {})}
            results.append(record)
            if not docx:
                record["docx"] = "not_run"
                continue
            if not expected or len(actual) != len(planned) or path.suffix.lower() in {".svg", ".eps"}:
                if required or item["alt"]:
                    raise Problem("DRAWING_AMBIGUOUS", f"{label} cannot be uniquely matched in Word. "
                                  "Use a local PNG or a single-page PDF.", format="docx")
                record["docx"] = "needs_inspection"
                continue
            drawing = actual[number - 1]
            if drawing["sha256"] != expected:
                raise Problem("DRAWING_CHANGED", f"{label} has different embedded bytes in Word.", format="docx")
            if item["alt"].strip() and drawing["alt"] != item["alt"]:
                raise Problem("DRAWING_DESCRIPTION", f"Word description differs from fig-alt for {label}.",
                              format="docx")
            inches = drawing["inches"]
            if min(inches) <= 0:
                raise Problem("DRAWING_INVALID", f"Invalid Word dimensions for {label}.", format="docx")
            record.update(docx="confirmed", placed_mm=[round(x * 25.4, 2) for x in inches],
                          embedded_sha256=expected)
            if media != path:
                if media not in sizes:
                    sizes[media] = dimensions(media)
                record["preview_pixels"] = sizes[media].get("pixels")
            if pixels := record.get("preview_pixels") or record.get("pixels"):
                field = "preview_dpi" if media != path else "placed_dpi"
                record[field] = [round(px / side, 1) for px, side in zip(pixels, inches, strict=True)]
    return results
