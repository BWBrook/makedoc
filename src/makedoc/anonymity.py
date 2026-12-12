"""Checks for obvious identity clues in anonymous copies. Never quote the value found."""

from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image

from .inventory import Inventory
from .report import Problem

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
CONTACT = re.compile(
    r"[\w.+-]@[\w.-]+\.\w+|\b(?:\d{4}-){3}\d{3}[\dX]\b|\b(?:orcid\.org/|mailto:|file:/)"
    r"|(?:^|[\s=('\"\[])(?:[A-Z]:[/\\]|[/\\](?:Users|home|private|tmp|var|Volumes|mnt|root)[/\\]|~[/\\]|\\\\)"
    r"|\b(?:corresponding author|correspondence to|prepared by|author(?:s)?\s*:)\s*\S", re.I,
)


def sensitive(text: str) -> bool:
    return bool(CONTACT.search(unquote(text)))


def _reject(where: str, concern: str, **details) -> None:
    raise Problem("ANONYMOUS_CONTENT", f"Anonymous submission: check {where} for {concern}.",
                  remedy="Review the source or supplied file privately and rebuild.", **details)


def check_text(where: str, *values: str, **details) -> None:
    if any(sensitive(value) for value in values):
        _reject(where, "contact details or a local file path", **details)


def _check_field(location: str, name: str, value: str) -> None:
    key = re.sub(r"[^a-z]", "", name.lower())
    # PDF Creator normally names the producing application. XMP dc:creator names people.
    if location == "PDF information" and key == "creator" and value.strip() == "LaTeX via pandoc":
        return
    identity = key in IDENTITY_FIELDS or AUTHOR_FIELD.fullmatch(key)
    if value.strip() and (identity or sensitive(value)):
        # A custom property name is itself an arbitrary string.
        label = f" {name!r}" if (identity or key in {"title", "subject", "keywords", "description"}) and (
            re.fullmatch(r"/?[A-Za-z_-]{1,50}", name)) else ""
        raise Problem("ANONYMOUS_METADATA",
                      f"Anonymous submission: check {location} field{label} for identifying information.")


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


def check_source_content(inventory: Inventory) -> None:
    for item in inventory.items:
        location = f"source {item['source']}, block {item['block']}"
        check_text(location, item["text"], item.get("alt", ""), item.get("target", ""))
    check_text("the title", inventory.title)


def _link(where: str, target: str) -> None:
    check_text(where, target)
    try:
        link = urlsplit(unquote(target))
    except ValueError:
        _reject(where, "an unreadable external link")
    if link.scheme.lower() not in {"http", "https"} or not link.hostname or link.username is not None:
        _reject(where, "an external link other than a public web address")


def check_pdf_metadata(pdf) -> None:
    for key, value in (pdf.metadata or {}).items():
        _check_field("PDF information", key, str(value))
    root = pdf.root_object
    if "/Metadata" in root:
        _check_xml_metadata("PDF XMP", ET.fromstring(root["/Metadata"].get_data()))
    if "/Names" in root and "/EmbeddedFiles" in root["/Names"]:
        _reject("PDF attachments", "embedded files")
    for number, page in enumerate(pdf.pages, 1):
        location = f"PDF page {number}"
        for ref in page.annotations or ():
            note = ref.get_object()
            if note.get("/Subtype") != "/Link":
                _reject(location, "a comment or embedded annotation", format="pdf", page=number)
            check_text(location, str(note.get("/Contents", "")), str(note.get("/T", "")))
            if "/A" in note:
                action = note["/A"]
                if action.get("/S") == "/URI":
                    _link(location, str(action.get("/URI", "")))
                elif action.get("/S") != "/GoTo":
                    _reject(location, "an external file or action", format="pdf", page=number)
        # Inspect metadata attached to a placed drawing, including nested forms.
        stack, seen = [page], set()
        while stack:
            obj = stack.pop()
            if id(obj) in seen:
                continue
            seen.add(id(obj))
            if "/Metadata" in obj:
                _check_xml_metadata(location + " XMP", ET.fromstring(obj["/Metadata"].get_data()))
            if "/Resources" in obj and "/XObject" in obj["/Resources"]:
                stack.extend(ref.get_object() for ref in obj["/Resources"]["/XObject"].values())


REVIEW_TAGS = {
    "comment", "commentReference", "commentRangeStart", "commentRangeEnd", "ins", "del", "delText",
    "moveFrom", "moveTo", "moveFromRangeStart", "moveToRangeStart", "trackRevisions", "person",
    "pPrChange", "rPrChange", "sectPrChange", "tblPrChange", "trPrChange", "tcPrChange",
}


def _part(name: str) -> str:
    if re.fullmatch(r"(?i)(?:word/(?:document|(?:header|footer)\d*|footnotes|endnotes|comments|"
                    r"makedoc-page-footer)|docProps/(?:core|app|custom))\.xml", name):
        return "DOCX " + name
    if name.endswith(".rels"):
        return "DOCX relationships"
    return "a DOCX package part"


def check_image_metadata(source: Path | BytesIO) -> None:
    location = "delivery artwork metadata" if isinstance(source, Path) else "DOCX artwork metadata"
    try:
        with Image.open(source, formats=("PNG", "TIFF", "JPEG", "GIF", "WEBP")) as image:
            exif = image.getexif()
            if any(exif.get(key) for key in (315, 33432, 34853, 40093, 42032, 42033)):
                _reject(location, "an author, copyright, GPS or owner field")
            for key, value in {**exif, **image.info}.items():
                if isinstance(value, bytes) and key in ("xmp", "XML:com.adobe.xmp", "comment"):
                    value = value.decode("utf-8", "replace")
                if isinstance(value, str):
                    if "xmp" in str(key).lower():
                        _check_xml_metadata(location, ET.fromstring(value))
                    else:
                        _check_field(location, str(key), value)
    except (OSError, Image.DecompressionBombError, ET.ParseError) as exc:
        raise Problem("ANONYMOUS_CONTENT", f"Cannot inspect {location}. "
                      "Use inspectable PNG, JPEG or TIFF artwork for blind review.") from exc


def check_package(archive: ZipFile) -> None:
    """Scan all parts, including ones the document no longer references."""
    names = archive.namelist()
    if len({n.casefold() for n in names}) != len(names):
        _reject("the DOCX package", "duplicate parts")
    for name in names:
        part = name.lower()
        where = _part(name)
        check_text("a DOCX part name", name)
        if part.endswith("/"):
            continue
        if "embeddings/" in part or "vbaproject" in part or "activex/" in part:
            _reject(where, "an embedded object")
        if part.startswith("word/media/") or PurePosixPath(part).suffix in {".png", ".jpg", ".jpeg", ".tif", ".tiff"}:
            check_image_metadata(BytesIO(archive.read(name)))
            continue
        if not part.endswith((".xml", ".rels", ".vml")):
            _reject(where, "an unrecognised attachment")
        root = ET.fromstring(archive.read(name))
        if part.startswith("docprops/") or part.startswith("customxml/"):
            _check_xml_metadata(where, root)
        if part.endswith(".rels"):
            for rel in root:
                target = rel.get("Target", "")
                check_text(where, target)
                if rel.get("TargetMode", "").lower() == "external":
                    if not rel.get("Type", "").endswith("/hyperlink"):
                        _reject(where, "an externally linked resource")
                    _link(where, target)
        for node in root.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag in REVIEW_TAGS or tag in {"altChunk", "object", "oleObject"}:
                _reject(where, "review markup or embedded content")
            if tag in {"hdr", "ftr"}:
                words = "".join(el.text or "" for el in node.iter() if el.tag.endswith("}t"))
                if re.sub(r"(?i)\b(?:page|of)\b|[\s\d/\-–]+", "", words):
                    _reject(where, "unexpected text in the header or footer")
            if tag == "p":
                check_text(where, "".join(node.itertext()))
            if node.text:
                check_text(where, node.text)
            for key, value in node.attrib.items():
                field = key.rsplit("}", 1)[-1]
                if field in {"author", "initials", "userId"} and value:
                    _reject(where, "reviewer details")
                check_text(where, value)
