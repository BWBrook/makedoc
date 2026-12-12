"""Checks on the actual submission files before they replace a previous build."""

from __future__ import annotations

import json
import math
import posixpath
import re
from collections import Counter
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from .content import word_content
from .docx import EMU_PER_TWIP, R_NS, STANDARD_NAMESPACES as NS, W_NS
from .evidence import Evidence
from .links import pdf_links, word_links
from .manifest import sha256_file
from .pdftext import pdf_content
from .profile import Profile
from .report import Problem
from .schema import PAPER_CM

IDENTITY_FIELDS = {
    "affiliation", "affiliations", "institution", "institutions", "organization",
    "organisation", "company", "manager", "creator", "lastmodifiedby", "contributor",
    "email", "orcid", "corresponding", "correspondence", "owner",
}
AUTHOR_FIELD = re.compile(
    r"(?:short|running|pdf|docx|corresponding|contact|lead|first|last|submitting|co)?authors?"
    r"(?:meta(?:data)?|names?|list|short|running|notes?|affiliations?|institutions?|address(?:es)?"
    r"|emails?|orcid|details?|info(?:rmation)?|contact|ids?)?"
)
CONTACT = re.compile(r"[\w.+-]+@[\w.-]+\.\w+|\b(?:\d{4}-){3}\d{3}[\dX]\b|[/\\](?:Users|home)[/\\]", re.I)


def _check_field(location: str, name: str, value: str) -> None:
    key = re.sub(r"[^a-z]", "", name.lower())
    # PDF Creator normally names the producing application. XMP dc:creator names people.
    if location == "PDF information" and key == "creator" and value.strip() == "LaTeX via pandoc":
        return
    if value.strip() and (key in IDENTITY_FIELDS or AUTHOR_FIELD.fullmatch(key) or CONTACT.search(value)):
        raise ValueError(f"Anonymous submission: check {location} field {name!r} for identifying information.")


def check_source_metadata(metadata: dict) -> None:
    def visit(names: tuple[str, ...], node: object) -> None:
        if isinstance(node, str):
            for name in reversed(names):
                _check_field("source metadata", name, node)
        elif isinstance(node, list):
            for item in node:
                visit(names, item)
        elif isinstance(node, dict):
            if node.get("t") == "MetaMap":
                for key, child in node["c"].items():
                    visit((*names, key), child)
            elif node.get("t") == "Image":
                # The structure filter has expanded the destination to a local path.
                attrs, caption, (_, title) = node["c"]
                visit(names, ["image", attrs, caption, title])
            else:
                visit(names, node.get("c"))

    for name, value in metadata.items():
        if name != "references":  # the authors of cited works
            visit((name,), value)


def _check_xml_metadata(location: str, root: ET.Element) -> None:
    for element in root.iter():
        name = element.get("name") or element.tag.rsplit("}", 1)[-1]
        if element is not root:
            _check_field(location, name, "".join(element.itertext()))
        for field, value in element.attrib.items():
            _check_field(location, field.rsplit("}", 1)[-1], value)


def _page_geometry(page, number: int, paper: str) -> None:
    # A landscape sheet and a rotated portrait sheet use the same stock.
    expected = sorted(cm * 72 / 2.54 for cm in PAPER_CM[paper])
    if page.rotation % 90:
        raise ValueError(f"PDF page {number} has invalid rotation {page.rotation}.")
    for name, box in (("MediaBox", page.mediabox), ("CropBox", page.cropbox)):
        dimensions = sorted(float(side) * float(page.user_unit) for side in (box.width, box.height))
        if not all(math.isclose(actual, target, abs_tol=1) for actual, target in zip(dimensions, expected)):
            raise Problem(
                "PDF_PAPER_SIZE",
                f"PDF page {number} {name} measures {dimensions[0]:.1f} × {dimensions[1]:.1f} pt. "
                f"Expected {paper.upper()}. Check margins.paper_size and any custom geometry.",
                format="pdf", page=number,
            )


def _pdf(path: Path, anonymous: bool, profile: Profile | None = None, *, pages_only: bool = False,
         evidence: Evidence | None = None) -> dict[str, int]:
    from pypdf import PdfReader

    with path.open("rb") as stream:
        pdf = PdfReader(stream, strict=True)
        if not len(pdf.pages):
            raise ValueError("PDF has no pages.")
        if profile:
            limit = profile.limits.max_pdf_pages
            if limit and len(pdf.pages) > limit:
                raise Problem(
                    "PDF_PAGE_LIMIT", f"PDF has {len(pdf.pages)} pages, maximum {limit}. "
                    f"Inspect page {limit + 1} in the draft with --workdir. Previous files retained.",
                    format="pdf", page=limit + 1, measurements={"pdf_pages": len(pdf.pages)},
                    remedy=f"Inspect page {limit + 1} in the draft with --workdir.",
                )
            for number, page in enumerate(pdf.pages, 1):
                _page_geometry(page, number, profile.margins.paper_size)
        if pages_only:
            return {"pages": len(pdf.pages)}
        if anonymous:
            for key, value in (pdf.metadata or {}).items():
                _check_field("PDF information", key, str(value))
            if "/Metadata" in pdf.root_object:
                _check_xml_metadata("PDF XMP", ET.fromstring(pdf.root_object["/Metadata"].get_data()))

        names = pdf.named_destinations
        page_refs = {page.indirect_reference for page in pdf.pages}
        links = []
        for number, page in enumerate(pdf.pages, 1):
            for ref in page.annotations or ():
                link = ref.get_object()
                if link.get("/Subtype") != "/Link":
                    continue
                if "/Dest" in link:
                    dest = link["/Dest"]
                elif "/A" in link and link["/A"].get("/S") == "/GoTo":
                    dest = link["/A"].get("/D")
                else:
                    continue
                if isinstance(dest, list):
                    valid = bool(dest) and dest[0] in page_refs
                else:
                    target = names.get(str(dest)) or names.get(str(dest).removeprefix("/"))
                    index = pdf.get_destination_page_number(target) if target is not None else None
                    valid = index is not None and 0 <= index < len(pdf.pages)
                if not valid:
                    raise ValueError(f"PDF page {number}: unresolved internal link to {dest!r}.")
                links.append((number, "" if isinstance(dest, list) else str(dest).removeprefix("/")))
        if evidence:
            from .pdfart import pdf_artwork

            pdf_content(evidence, path, pdf, profile)
            pdf_artwork(evidence, pdf, separate_captions=bool(profile and profile.figures.placement == "captions_page"))
            pdf_links(evidence, links, {key: index + 1 for key, target in names.items()
                                        if (index := pdf.get_destination_page_number(target)) is not None})
        return {"pages": len(pdf.pages), "internal_links": len(links)}


def _check_drawings(document: ET.Element) -> int:
    section = document.find("w:body/w:sectPr", NS)
    if section is None:
        raise ValueError("DOCX has no final section.")
    size = section.find("w:pgSz", NS)
    margins = section.find("w:pgMar", NS)
    if size is None or margins is None:
        raise ValueError("DOCX page dimensions are missing.")

    def dimension(key: str, start: str, end: str) -> int:
        return EMU_PER_TWIP * (int(size.attrib[f"{{{W_NS}}}{key}"])
                               - int(margins.attrib[f"{{{W_NS}}}{start}"])
                               - int(margins.attrib[f"{{{W_NS}}}{end}"]))

    width = dimension("w", "left", "right")
    height = dimension("h", "top", "bottom")
    drawings = document.findall(".//w:drawing", NS)
    for number, drawing in enumerate(drawings, 1):
        extent = drawing.find(".//wp:extent", NS)
        if extent is None or not (0 < int(extent.get("cx", "0")) <= width
                                  and 0 < int(extent.get("cy", "0")) <= height):
            raise ValueError(f"DOCX drawing {number} has invalid dimensions or exceeds the text area.")
    return len(drawings)


def _docx(path: Path, anonymous: bool, evidence: Evidence | None = None) -> dict[str, int]:
    with ZipFile(path) as archive:
        if damaged := archive.testzip():
            raise ValueError(f"Damaged DOCX part: {damaged}.")
        if anonymous:
            for name in archive.namelist():
                if name.startswith("docProps/") and name.endswith(".xml"):
                    _check_xml_metadata(f"DOCX {name}", ET.fromstring(archive.read(name)))

        bookmarks: Counter[str] = Counter()
        anchors = []
        document = None
        stories = {}
        for part in archive.namelist():
            if not part.startswith("word/") or not part.endswith(".xml"):
                continue
            root = ET.fromstring(archive.read(part))
            if part in ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml"):
                stories[part] = root
            if part == "word/document.xml":
                document = root
            bookmarks.update(el.attrib[f"{{{W_NS}}}name"] for el in root.findall(".//w:bookmarkStart", NS))
            anchors.extend(el.attrib[f"{{{W_NS}}}anchor"] for el in root.findall(".//w:hyperlink", NS)
                           if f"{{{W_NS}}}anchor" in el.attrib and f"{{{R_NS}}}id" not in el.attrib)
            embedded = {el.attrib[f"{{{R_NS}}}embed"] for el in root.iter() if f"{{{R_NS}}}embed" in el.attrib}
            if embedded:
                folder, filename = posixpath.split(part)
                rels = ET.fromstring(archive.read(f"{folder}/_rels/{filename}.rels"))
                targets = {rel.get("Id"): rel.attrib["Target"] for rel in rels}
                for key in embedded:
                    target = posixpath.normpath(posixpath.join(folder, unquote(targets[key]))).lstrip("/")
                    if not archive.getinfo(target).file_size:
                        raise ValueError(f"Empty embedded DOCX file: {target}.")
        if document is None:
            raise ValueError("DOCX has no word/document.xml.")
        for anchor in anchors:
            if bookmarks[anchor] != 1:
                raise ValueError(f"DOCX internal link to {anchor!r} has {bookmarks[anchor]} matching bookmarks.")
        if evidence:
            word_links(evidence, stories)
            title = ET.fromstring(archive.read("docProps/core.xml")).findtext("{*}title") or ""
            word_content(evidence, stories, title)
        return {"drawings": _check_drawings(document), "internal_links": len(anchors)}


def verify_outputs(outputs: dict[Path, Path], anonymous: bool, profile: Profile | None = None,
                   *, pages_only: bool = False, evidence: Evidence | None = None) -> dict:
    from pypdf.errors import PyPdfError

    results = {"anonymous": anonymous}
    for target, staged in outputs.items():
        fmt = target.suffix[1:]
        try:
            if fmt == "pdf":
                results[fmt] = _pdf(staged, anonymous, profile, pages_only=pages_only, evidence=evidence)
            elif not pages_only:
                results[fmt] = _docx(staged, anonymous, evidence)
        except (BadZipFile, ET.ParseError, PyPdfError, LookupError, TypeError, AttributeError, ValueError) as exc:
            raise ValueError(f"Verification failed for {target.name}: {exc}") from exc
    if evidence:
        evidence.require_preservation()
        results["observations"] = evidence.observations
        results["rendered"] = evidence.rendered
    return results


def verify_installed(manifests: dict[Path, Path], outputs: dict[Path, Path]) -> None:
    """Check the installed bytes against the staged receipts while rollback is possible."""
    expected = {}
    for target, staged in manifests.items():
        if target.read_bytes() != staged.read_bytes():
            raise ValueError(f"Installed manifest differs from the verified build: {target}")
        for record in json.loads(staged.read_bytes())["outputs"]:
            expected[Path(record["path"])] = record["sha256"]
    if expected.keys() != outputs.keys():
        raise ValueError("Installed output list differs from the manifests.")
    for target, digest in expected.items():
        if sha256_file(target) != digest:
            raise ValueError(f"Installed output SHA-256 differs from the manifest: {target}")
