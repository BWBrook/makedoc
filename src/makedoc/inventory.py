"""Private observations of the parsed and arranged document.

The Lua filter decides structure. This reader only observes the two snapshots. In
particular, the expected occurrences do not come from the arranged document.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

from .report import Problem
from .schema import LEGENDS_ONLY

CLAIM = re.compile(r"[CV]\d+$")
GAP = "\ufffc"  # A writer-specific inline (citation, note marker, maths or raw content).


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def inline_text(node: object, *, prose: bool = False, unlabelled: bool = False,
                surface: bool = False, targets: bool = False) -> str:
    """Visible text or the subset counted in a word budget. Never stringify attributes."""
    if isinstance(node, list):
        return "".join(inline_text(n, prose=prose, unlabelled=unlabelled, surface=surface,
                                   targets=targets) for n in node)
    if not isinstance(node, dict):
        return ""
    kind, c = node.get("t"), node.get("c")
    if kind == "Str":
        return c
    if kind in ("Space", "SoftBreak", "LineBreak"):
        return " "
    if surface:
        if kind in ("Cite", "Note", "Math", "RawInline", "Image"):
            return GAP
        if kind == "Quoted":
            return GAP + inline_text(c[1], surface=True) + GAP
    if kind in ("Image", "Note", "RawInline"):
        return " " if prose else ""
    if kind in ("Math", "Code", "Cite") and prose:
        return " "
    if kind in ("Math", "Code"):
        return c[1]
    if targets and kind == "Link" and {"xref", "number"}.intersection(c[0][1]):
        return "[" + c[2][0] + "]"
    if unlabelled and kind == "Link" and {"xref", "number"}.intersection(c[0][1]):
        return ""
    if unlabelled and kind == "Span" and dict(c[0][2]).get("custom-style") in (
            "MakedocTableLabel", "MakedocEquationLabel"):
        return ""
    if kind in ("Link", "Span", "Quoted", "Cite"):
        c = c[1]
    return inline_text(c, prose=prose, unlabelled=unlabelled, surface=surface, targets=targets)


def table_rows(table: list):
    """Yield native rows, including heading, intermediate heading and footer rows."""
    yield from table[3][1]
    for body in table[4]:
        yield from body[2]
        yield from body[3]
    yield from table[5][1]


def large_table_cells(document: dict) -> list[str]:
    """Offer places to inspect after a real TeX overflow. Size alone proves no loss."""
    hints = []
    tables = [block["c"] for block in document["blocks"] if block.get("t") == "Table"]
    for index, table in enumerate(tables, 1):
        for number, (_, cells) in enumerate(table_rows(table), 1):
            for column, cell in enumerate(cells, 1):
                if len(inline_text(cell[4])) > 800:
                    hints.append(f"table {index}, row {number}, column {column}")
    return hints


def _observations(blocks: list, ordinals: list[int]) -> list[dict]:
    items = []
    section = ""
    pos = {}

    def add(kind: str, text: str = "", **extra):
        items.append({**pos, "section": section, "kind": kind, "text": text, **extra})

    def visit(node, *, owner="", context="body"):
        nonlocal section
        if isinstance(node, list):
            for element in node:
                visit(element, owner=owner, context=context)
            return
        if not isinstance(node, dict):
            return
        kind, c = node.get("t"), node.get("c")
        if kind == "Header":
            section = c[1][0]
            add("heading", inline_text(c[2]), id=section, level=c[0],
                unlabelled=inline_text(c[2], unlabelled=True), surface=inline_text(c[2], surface=True))
            visit(c[2])
            return
        if kind in ("Para", "Plain"):
            text = inline_text(c).strip()
            if text:
                attr = next((n["c"][0] for n in c if n["t"] == "Span"
                             and dict(n["c"][0][2]).get("custom-style", "").startswith("Makedoc")), None)
                if attr:
                    owner = attr[0]
                add("paragraph", text, context=context, id=attr[0] if attr else "",
                    surface=inline_text(c, surface=True).strip(), prose=inline_text(c, prose=True).strip(),
                    unlabelled=inline_text(c, unlabelled=True).strip())
                if pos["source"] and context not in ("cell", "caption"):
                    items[-1]["excerpt"] = inline_text(c, targets=True).strip()
        elif kind == "Note":
            add("note")
            visit(c, context="note")
            return
        elif kind == "Div":
            visit(c[1], owner=c[0][0] or owner, context=context)
            return
        elif kind == "Figure":
            # The reader repeats the Markdown caption as the image's alt inlines.
            # Count the visible caption once, even when it contains a citation.
            visit(c[2], owner=c[0][0], context="figure")
            return
        elif kind == "Table":
            rows = [[" ".join(inline_text(block, surface=True) for block in cell[4]) for cell in cells]
                    for _, cells in table_rows(c)]
            merged = any(cell[2:4] != [1, 1] for _, cells in table_rows(c) for cell in cells)
            add("table", id=c[0][0] or owner, rows=rows, merged=merged, headers=len(c[3][1]))
            visit(c[1], context="caption")
            visit(c[3:], context="cell")
            return
        elif kind == "Image":
            attr, caption, (path, _) = c
            attrs = dict(attr[2])
            add("image", inline_text(caption), id=attr[0] or owner, path=path,
                unlabelled=inline_text(caption, unlabelled=True),
                alt=attrs.get("fig-alt", ""), width=attrs.get("width", ""), context=context)
            visit(caption, context="description")
            return
        elif kind == "Link":
            add("link", inline_text(c[1]), target=c[2][0], classes=c[0][1], attrs=dict(c[0][2]), context=context)
        elif kind == "Math":
            add("math", c[1], display=c[0]["t"] == "DisplayMath", id=owner, context=context)
        elif kind == "CodeBlock":
            add("code", c[1], id=c[0][0], surface=c[1], context=context)
        elif kind in ("RawBlock", "RawInline"):
            add("raw", c[1], format=c[0])
        elif kind == "Cite":
            for citation in c[0]:
                add("citation", citation["citationId"])
        elif kind == "Span":
            keys = [name for name in c[0][1] if CLAIM.fullmatch(name)]
            if keys:
                add("claim", inline_text(c[1]), keys=keys)
        if isinstance(c, list):
            visit(c, owner=owner, context=context)

    table_label = ""
    for number, (block, ordinal) in enumerate(zip(blocks, ordinals, strict=True), 1):
        pos = {"source": ordinal, "block": number}
        visit(block, owner=table_label if block.get("t") == "Table" else "")
        # A moved native table follows its generated caption. Associate cells
        # with that label even when two tables have identical data.
        table_label = ""
        if not ordinal and block.get("t") == "Para":
            for inline in block["c"][:1]:
                if inline["t"] == "Span" and dict(inline["c"][0][2]).get("custom-style") == "MakedocTableLabel":
                    table_label = inline["c"][0][0]
    return items


@dataclass
class Inventory:
    figures: list[dict]
    items: list[dict] = field(default_factory=list)
    planned: list[dict] = field(default_factory=list)
    labels: dict[str, dict] = field(default_factory=dict)
    imports: list[dict] = field(default_factory=list)
    title: str = ""
    raw: list[dict] = field(default_factory=list)
    reviews: list[dict] = field(default_factory=list)

    @classmethod
    def take(cls, document: dict) -> Inventory:
        record = document["meta"].pop("makedoc-inventory", None)
        if not record or record.get("t") != "MetaMap":
            raise ValueError("No document inventory from the structure filter.")
        data = json.loads(record["c"]["index"]["c"])
        if data.get("schema") != 1:
            raise ValueError("Unexpected document inventory version.")
        result = cls(data["figures"], labels=data.get("labels") or {}, imports=data["imports"],
                     title=data.get("title", ""), raw=data.get("raw", []))
        if "sources" in data:
            result.items = _observations(record["c"]["before"]["c"], data["sources"])
            figures = {(f["path"], f["id"]) for f in result.figures}
            for item in result.items:
                item["action"] = "printed"
                if item["kind"] == "image" and (item["path"], item["id"]) in figures:
                    item["arranged"] = True
                    if data["placement"] in LEGENDS_ONLY:
                        item["action"] = "external"
                    elif data["placement"] != "in_place":
                        item["action"] = "moved"
                if item["kind"] == "raw":
                    item["action"] = "format-specific"
        return result

    def image_ids(self, source: Path) -> str:
        return ", ".join("#" + fig["id"] for fig in self.figures if fig["path"] == str(source) and fig["id"])

    def observe_plan(self, document: dict) -> None:
        blocks = document["blocks"]
        previous = {(item["block"], item["kind"]): item for item in self.planned
                    if item["kind"] in ("paragraph", "heading") and item.get("source")}
        self.planned = _observations(blocks, [0] * len(blocks))
        # Keep a source ordinal for a passage even when layout moves it. Imported
        # labels are filled in a second pass, without changing the containing block.
        def identity(item):
            if item["kind"] == "image":
                return "image", item["path"], item["unlabelled"], item["alt"], item["width"]
            if item["kind"] == "table":
                return "table", item["id"]
            return item["kind"], item.get("target", item.get("path", item.get("unlabelled", item["text"])))

        originals = defaultdict(deque)
        figures = {f["id"]: f for f in self.figures if f["id"]}
        captions = {}
        for src in self.items:
            originals[identity(src)].append(src)
            if src["kind"] == "image" and (figure := figures.get(src["id"])):
                captions[(figure["label"] + " " + src["text"]).strip()] = src
        for index, item in enumerate(self.planned, 1):
            item["plan"] = index
            matches = originals[identity(item)]
            source = matches.popleft() if matches else previous.get((item["block"], item["kind"]))
            if item["kind"] == "paragraph" and item["text"] in captions:
                source = captions[item["text"]]
                item["id"] = source["id"]
            if item["kind"] in ("image", "table") and source:
                item["id"] = source["id"]
            if item["kind"] == "paragraph" and item.get("id") in figures and not source:
                source = next((i for i in self.items if i["kind"] == "image" and i["id"] == item["id"]), None)
            if source:
                item.update(source=source["source"], origin_block=source.get("origin_block", source["block"]))

    def check_arrangement(self, document: dict) -> None:
        """Require every original occurrence even when a deletion leaves no dangling link."""
        self.observe_plan(document)

        def tokens(items):
            for item in items:
                kind = item["kind"]
                if kind == "image":
                    if item.get("action") == "external":
                        continue
                    yield kind, json.dumps([item["path"], item["alt"]], ensure_ascii=False)
                elif kind == "link":
                    yield kind, item["target"]
                elif kind in ("citation", "heading", "math", "code", "note", "table", "paragraph"):
                    yield kind, item.get("unlabelled", item["text"])

        expected, actual = Counter(tokens(self.items)), Counter(tokens(self.planned))
        missing = expected - actual
        if missing:
            kind, value = next(iter(missing))
            raise Problem("ARRANGEMENT_LOSS", f"Missing {kind} after arrangement: {value[:100]}")
        external = [item for item in self.items if item.get("action") == "external"]
        if external:
            if any(k == "image" for k, _ in actual - expected):
                raise Problem("ARRANGEMENT_LOSS", "Unexpected embedded image in the legends-only document.")
            for item in external:
                matches = [p for p in self.planned if p["kind"] == "paragraph" and p["id"] == item["id"]]
                if len(matches) != 1 or not matches[0]["unlabelled"].endswith(item["unlabelled"]):
                    raise Problem("ARRANGEMENT_LOSS", f"Missing or repeated legend for #{item['id']}.")
        # The image alt alone cannot satisfy a visible caption.
        visible = [item["unlabelled"] for item in self.planned if item["kind"] == "paragraph"]
        captions = Counter(item["unlabelled"] for item in self.items if item.get("arranged") and item["unlabelled"])
        for caption, count in captions.items():
            if sum(text.endswith(caption) for text in visible) < count:
                raise Problem("ARRANGEMENT_LOSS", f"Missing visible caption after arrangement: {caption[:100]}")
