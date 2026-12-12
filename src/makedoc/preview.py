"""Offline artwork previews. Never embed a manuscript's active SVG or HTML."""

from __future__ import annotations

import shutil
import subprocess
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps


def pdf_page(source: Path, number: int, width: int) -> bytes:
    tool = shutil.which("pdftoppm")
    if not tool:
        raise ValueError("Install Poppler (pdftoppm) to render PDF previews.")
    page = str(number)
    result = subprocess.run([tool, "-f", page, "-l", page, "-scale-to", str(width), "-singlefile",
                             "-png", str(source)], capture_output=True, check=False)
    if result.returncode or not result.stdout.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"Could not preview PDF page {number}. Check the supplied PDF.")
    return result.stdout


class Gallery:
    """Convert each distinct file once per proof. Deliveries never use these pixels."""

    def __init__(self, root: Path):
        self.root = root
        self.cache: dict[str, str | None] = {}

    def picture(self, path: Path, digest: str | None) -> str | None:
        if not digest:
            return None
        if digest not in self.cache:
            self.cache[digest] = self._render(path, digest)
        return self.cache[digest]

    def _render(self, path: Path, digest: str) -> str | None:
        # EPS may invoke an external interpreter. Restrict optional previews to
        # ordinary rasters and the same single-page PDF converter used for Word.
        try:
            source = BytesIO(pdf_page(path, 1, 960)) if path.suffix.lower() == ".pdf" else path
            with Image.open(source, formats=("PNG", "JPEG", "TIFF", "WEBP", "GIF")) as image:
                if image.width * image.height > 64_000_000:
                    return None
                image.thumbnail((960, 780), Image.Resampling.LANCZOS)
                visible = ImageOps.exif_transpose(image).convert("RGBA")
                visible.info.clear()
        except (OSError, ValueError, Image.DecompressionBombError):
            return None
        relative = f"media/{digest}.png"
        target = self.root / relative
        target.parent.mkdir(mode=0o700, exist_ok=True)
        visible.save(target, format="PNG")
        return relative
