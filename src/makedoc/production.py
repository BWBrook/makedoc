"""Bind each separately supplied production file to its numbered manuscript object."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .inventory import Inventory
from .manifest import InputFile
from .report import Problem

if TYPE_CHECKING:
    from .build import _BuildInputs

RASTER = {"tif": "TIFF", "tiff": "TIFF", "png": "PNG", "jpg": "JPEG", "jpeg": "JPEG"}
EXTENSIONS = {*RASTER, "pdf", "eps"}


def figure_name(number: str, fmt: str) -> str:
    if (not isinstance(number, str) or not re.fullmatch(r"S?[0-9]+", number)
            or not isinstance(fmt, str) or fmt not in EXTENSIONS):
        raise Problem("ARTWORK_LABEL", "Invalid production figure number or format.")
    return f"Fig{number}.{fmt}"


@dataclass(frozen=True)
class Asset:
    id: str
    number: str
    file: InputFile
    format: str
    dimensions: dict

    @property
    def filename(self) -> str:
        return figure_name(self.number, self.format)

    def observation(self) -> dict:
        return {"id": self.id, "number": self.number, "filename": self.filename, "format": self.format,
                "sha256": self.file.record["sha256"], "size_bytes": self.file.record["size_bytes"],
                **self.dimensions}


def dimensions(path: Path, fmt: str) -> dict:
    """Validate the claimed format without opening an external interpreter."""
    from PIL import Image
    from .artwork import dimensions as image_dimensions

    if fmt == "pdf":
        # One-page and encryption checks have already run on this captured input.
        size = image_dimensions(path)
        if not all(math.isfinite(x) and x > 0 for x in size["page_pt"]):
            raise ValueError("Invalid artwork crop box.")
        return size
    if fmt == "eps":
        with path.open("rb") as stream:
            header = stream.read(65536)
        if not re.match(rb"^%!PS-Adobe-\d+\.\d+ EPSF-\d+\.\d+", header):
            raise ValueError("Expecting an EPS header.")
        box = re.search(rb"(?m)^%%BoundingBox:\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s*$", header)
        if not box:
            raise ValueError("Supply EPS with a numeric bounding box in its header.")
        x1, y1, x2, y2 = map(int, box.groups())
        if x2 <= x1 or y2 <= y1:
            raise ValueError("Invalid EPS bounding box.")
        return {"page_pt": [x2 - x1, y2 - y1]}
    try:
        with Image.open(path, formats=[RASTER[fmt]]) as image:
            if image.format != RASTER[fmt] or getattr(image, "n_frames", 1) != 1:
                raise ValueError("Expected a single image of the stated type.")
            if min(image.size) <= 0:
                raise ValueError("Invalid raster dimensions.")
            image.load()
            info = {"pixels": list(image.size), "colour": image.mode}
            dpi = image.info.get("dpi")
            if isinstance(dpi, tuple) and len(dpi) == 2 and all(math.isfinite(x) and x > 0 for x in dpi):
                info["dpi"] = [round(float(x), 2) for x in dpi]
            return info
    except (OSError, TypeError, Image.DecompressionBombError) as exc:
        raise ValueError("Unreadable image or file type does not match its extension.") from exc


def assets(inventory: Inventory, batch: _BuildInputs, anonymous: bool) -> list[Asset]:
    """Resolve only explicit deliveries. Never substitute a generated Word raster."""
    if not inventory.figures:
        raise Problem("ARTWORK_MISSING", "figures_from requires at least one numbered figure.")
    result, seen = [], set()
    for figure in inventory.figures:
        key = figure["id"]
        label = inventory.labels.get(key, {})
        if not key or not label.get("number") or label.get("ambiguous"):
            raise Problem("ARTWORK_LABEL", "Each production figure needs a unique ID and number.")
        if not figure.get("delivery"):
            raise Problem("ARTWORK_MISSING", f'Add delivery="..." to #{key} for its separate artwork.')
        path = Path(figure["delivery"])
        fmt = path.suffix.lower()[1:]
        if fmt not in EXTENSIONS:
            raise Problem("ARTWORK_FORMAT", f"Unsupported delivery for #{key}. Use TIFF, PNG, JPEG, PDF or EPS.")
        if not path.is_file():
            raise Problem("ARTWORK_MISSING", f"Missing delivery file for #{key}: {path}")
        stat = path.stat()
        identity = stat.st_dev, stat.st_ino
        if identity in seen:
            raise Problem("ARTWORK_DUPLICATE", f"Another figure already uses the delivery file for #{key}.")
        seen.add(identity)
        captured = batch.capture(path)
        try:
            if fmt == "pdf" and batch.image_pages(path) != 1:
                raise ValueError("Use a single-page PDF.")
            info = batch.art_dimensions(path, fmt)
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as exc:
            raise Problem("ARTWORK_FORMAT", f"Check the delivery for #{key}. {exc}") from exc
        if anonymous:
            from .anonymity import check_image_metadata
            if fmt not in RASTER:
                raise Problem("ANONYMOUS_CONTENT", "Cannot inspect all identifying metadata in separate PDF or "
                              "EPS artwork for anonymous delivery. Supply an inspectable raster.")
            check_image_metadata(path)
        result.append(Asset(key, label["number"], captured, fmt, info))
    return result
