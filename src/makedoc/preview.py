"""Offline artwork previews. Never embed a manuscript's active SVG or HTML."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps

from .report import Problem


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


def require_previews(render_docx: bool, thumbnails: bool) -> str | None:
    office = (shutil.which("soffice") or shutil.which("libreoffice")) if render_docx else None
    if render_docx and not office:
        raise Problem("PREVIEW_TOOL", "LibreOffice is required for --render-docx.",
                      remedy="Install LibreOffice and put soffice on PATH or omit --render-docx.")
    if thumbnails and not shutil.which("pdftoppm"):
        raise Problem("PREVIEW_TOOL", "Poppler is required for --thumbnails.",
                      remedy="Install Poppler with pdftoppm on PATH or omit --thumbnails.")
    return office


def _run(command: list[str], label: str, timeout: int = 120) -> str:
    try:
        proc = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Problem("PREVIEW_TOOL", f"Could not finish the {label}. Check the renderer and retry.") from exc
    if proc.returncode:
        raise Problem("PREVIEW_FAILED", f"{label} failed. Check the local renderer and retry.")
    return proc.stdout.strip()


def _office(root: Path, tool: str, members: list[dict]) -> str:
    """One isolated Office profile per batch. Only the preview PDFs enter the proof."""
    with tempfile.TemporaryDirectory(prefix="makedoc-office-") as temp:
        work = Path(temp).resolve()
        command = [tool, "-env:UserInstallation=" + (work / "office").as_uri(), "--headless"]
        version = _run([*command, "--version"], "LibreOffice version check", 30)
        if not version.startswith("LibreOffice "):
            raise Problem("PREVIEW_TOOL", "Could not identify LibreOffice. Check soffice on PATH.")
        copies = [root / f["path"] for f in members if f["format"] == "docx"]
        _run([*command, "--norestore", "--convert-to", "pdf", "--outdir", str(work),
              *map(str, copies)], "LibreOffice conversion", max(120, 30 * len(copies)))
        for copy in copies:
            path = work / copy.with_suffix(".pdf").name
            if not path.is_file() or path.is_symlink():
                raise Problem("PREVIEW_FAILED", f"LibreOffice produced no preview of {copy.name}. Check the file.")
            shutil.copyfile(path, root / "previews" / path.name)
    return version.splitlines()[0]


def _thumbnails(source: Path, pages: int) -> list[str]:
    """Ask Poppler for all pages in one call, then check the complete sequence."""
    prefix = source.parents[1] / "previews" / source.stem
    _run(["pdftoppm", "-scale-to", "520", "-png", str(source), str(prefix)], "page thumbnail conversion")
    names = []
    for n in range(1, pages + 1):
        image = prefix.with_name(f"{prefix.name}-{n:0{len(str(pages))}d}.png")
        if not image.is_file() or not image.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
            raise Problem("PREVIEW_FAILED", f"Missing thumbnail for page {n} of {source.name}. Check Poppler.")
        names.append("previews/" + image.name)
    return names


def page_previews(root: Path, receipt: dict, documents: dict, *, render_docx: bool, thumbnails: bool) -> None:
    """Optionally expose separate local impressions. Originals remain the only file members."""
    if not render_docx and not thumbnails:
        return
    tool = require_previews(render_docx, thumbnails)
    (root / "previews").mkdir(mode=0o700)
    members = [f for f in receipt["files"] if f["role"] == "document"]
    if tool:
        receipt["docx_renderer"] = _office(root, tool, members)
    for item in members:
        fmt = item["format"]
        path = root / item["path"]
        pages = item["pages"]
        if fmt == "docx":
            if not tool:
                continue
            path = root / "previews" / path.with_suffix(".pdf").name
            from .verify import verify_outputs
            pages = verify_outputs({path: path}, False, pages_only=True)["pdf"]["pages"]
        entry = {"path": path.relative_to(root).as_posix(), "pages": pages}
        if thumbnails:
            entry["thumbnails"] = _thumbnails(path, pages)
        documents[item["profile"]].setdefault("previews", {})[fmt] = entry
