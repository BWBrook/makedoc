"""Check painted copies rather than counting image resources in the PDF dictionary."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path

from pypdf.errors import PyPdfError

from .evidence import Evidence

# Decoding a poster-size raster can cost several hundred megabytes per image.
# Leave its colour comparison to the reader, still count each use on the page.
PIXEL_BUDGET = 16_000_000


def _source(path: Path) -> tuple | None:
    if not path.is_absolute() or path.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
        return None
    from PIL import Image

    try:
        with Image.open(path) as img:
            if img.width * img.height > PIXEL_BUDGET:
                return None
            if img.format == "JPEG":
                return img.size, hashlib.sha256(path.read_bytes()).digest(), None
            if img.mode not in ("RGB", "RGBA", "L"):
                return None
            alpha = img.getchannel("A") if img.mode == "RGBA" else None
            mask = hashlib.sha256(alpha.tobytes()).digest() if alpha and alpha.getextrema() != (255, 255) else None
            if "transparency" in img.info:
                return None
            return img.size, hashlib.sha256(img.convert("RGB" if img.mode != "L" else "L").tobytes()).digest(), mask
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _pixels(obj) -> tuple | None:
    width, height = int(obj.get("/Width", 0)), int(obj.get("/Height", 0))
    if (not 0 < width * height <= PIXEL_BUDGET or obj.get("/BitsPerComponent") != 8
            or "/Mask" in obj or "/Decode" in obj):
        return None
    try:
        mask = None
        if "/SMask" in obj:
            data = obj["/SMask"].get_data()
            if data != b"\xff" * (width * height):
                mask = hashlib.sha256(data).digest()
        return (width, height), hashlib.sha256(obj.get_data()).digest(), mask
    except (PyPdfError, ValueError, NotImplementedError):
        return None


def _paints(pdf) -> list[dict]:
    """Follow save, restore and transformation operations for each top-level Do."""
    images, seen = [], {}
    for number, page in enumerate(pdf.pages, 1):
        objects = page["/Resources"].get("/XObject", {})
        stream = page.get_contents()
        if stream is None:
            continue
        stack = []
        matrix = (1.0, 0.0, 0.0, 1.0)
        for args, operator in stream.operations:
            if operator == b"q":
                stack.append(matrix)
            elif operator == b"Q" and stack:
                matrix = stack.pop()
            elif operator == b"cm":
                a, b, c, d = matrix
                x, y, z, w = map(float, args[:4])
                matrix = (a * x + c * y, b * x + d * y, a * z + c * w, b * z + d * w)
            elif operator == b"Do":
                obj = objects[args[0]].get_object()
                if obj.get("/Subtype") == "/Form":
                    images.append({"page": number, "form": True})
                elif obj.get("/Subtype") == "/Image":
                    ref = obj.indirect_reference
                    if ref not in seen:
                        seen[ref] = _pixels(obj)
                    a, b, c, d = matrix
                    points = [math.hypot(a, b) * page.user_unit, math.hypot(c, d) * page.user_unit]
                    if not min(points) > 0:
                        raise ValueError("Invalid PDF drawing dimensions")
                    pixels = [int(obj["/Width"]), int(obj["/Height"])]
                    images.append({"page": number, "signature": seen[ref],
                                   "placed_mm": [round(pt * 25.4 / 72, 2) for pt in points],
                                   "placed_dpi": [round(px * 72 / pt, 1) for px, pt in zip(pixels, points)]})
            elif operator == b"INLINE IMAGE":
                images.append({"page": number, "form": True})
    return images


def pdf_artwork(checks: Evidence, pdf, *, separate_captions: bool) -> None:
    items = [i for i in checks.inventory.planned if i["kind"] == "image"]
    if not items:
        return
    try:
        paints = _paints(pdf)
    except (PyPdfError, LookupError, TypeError, ValueError, AttributeError, NotImplementedError):
        for item in items:
            checks.add("pdf", item, "not_run", "Could not identify PDF image operations.")
        return
    sources = {path: _source(Path(path)) for path in {i["path"] for i in items}}
    raster = [i for i in items if Path(i["path"]).suffix.lower() in {".png", ".jpg", ".jpeg"}]
    direct = all(not p.get("form") for p in paints)
    ordered = len(items) == len(paints) and all(i["context"] != "note" for i in items)
    for index, item in enumerate(items):
        expected = sources[item["path"]]
        number = None
        state, reason = "needs_inspection", "Check the supplied artwork against the rendered page."
        if direct and len(paints) < len(raster) and item in raster:
            state, reason = "contradicted", f"Expected at least {len(raster)} PDF images, found {len(paints)}."
        elif ordered:
            paint = paints[index]
            if expected and expected == paint.get("signature"):
                state, reason = "confirmed", "Printed raster dimensions, colour bytes and transparency match."
                number = paint["page"]
                checks.placements[item["plan"]] = {key: paint[key] for key in ("page", "placed_mm", "placed_dpi")}
            elif expected and paint.get("signature") and paint["signature"] in sources.values():
                state, reason = "contradicted", "A different manuscript image appears at this position."
                number = paint["page"]
            elif paint.get("form") and Path(item["path"]).suffix.lower() == ".pdf":
                number = paint["page"]
        checks.add("pdf", item, state, reason, page=number, code="PDF_IMAGE_CONTENT")
        if number and item.get("id") and not separate_captions:
            caption = next((o for o in checks.observations if o["format"] == "pdf" and o["kind"] == "caption"
                            and o["id"] == item["id"] and o["page"]), None)
            if caption and caption["page"] != number:
                checks.add("pdf", item, "needs_inspection", "The image and caption appear on different pages.",
                           kind="figure_caption", page=number)
