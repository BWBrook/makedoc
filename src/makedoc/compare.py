"""Compare explicit proof snapshots without treating container timestamps as edits."""

from __future__ import annotations

import shutil
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from .manifest import sha256_file
from .receipt import Snapshot
from .report import Problem


def _copy_old(root: Path, previous: Snapshot, item: dict) -> str | None:
    """Previous JSON is untrusted. Resolve previews only via the checked support list."""
    name = item.get("thumbnail")
    if not name:
        return None
    source = next((r for r in previous.receipt["support"] if r["path"] == name), None)
    if not source or not name.startswith("media/") or not name.endswith(".png"):
        raise Problem("PROOF_PATH", "Invalid artwork preview in the comparison proof.")
    relative = f"media/before-{source['sha256']}.png"
    target = root / relative
    target.parent.mkdir(mode=0o700, exist_ok=True)
    if not target.exists():
        shutil.copyfile(previous.root / name, target)
    if sha256_file(target) != source["sha256"]:
        raise Problem("PROOF_CHANGED", "The earlier artwork changed during comparison.")
    return relative


def _unique(items: list[dict]) -> dict:
    counts = Counter((i["kind"], i["id"]) for i in items if i["id"])
    return {(i["kind"], i["id"]): i for i in items if i["id"] and counts[i["kind"], i["id"]] == 1}


def _claims(items: list[dict]) -> dict:
    values = defaultdict(list)
    for item in items:
        if item["kind"] == "claim":
            values[tuple(sorted(item["keys"]))].append(item)
    return values


def _first_difference(a, b) -> int:
    return next((n for n, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


def _focus(before: str, after: str) -> tuple[str, str]:
    """Show the first actual difference, keeping the visible proof brief."""
    offset = _first_difference(before, after)
    start = max(0, min(offset - 55, max(len(before), len(after)) - 136))
    if start and (space := before.find(" ", start - 1, start + 18)) >= 0:
        start = space + 1

    def excerpt(text):
        end = start + 136
        if end < len(text) and (space := text.rfind(" ", end - 18, end + 1)) >= 0:
            end = space
        return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")

    left, right = excerpt(before), excerpt(after)
    if left == right:
        return "", "Check the originals. The change falls outside the displayed text."
    return left, right


def _table_edit(a: dict, b: dict) -> tuple[str, str, str]:
    left, right = a.get("row_index"), b.get("row_index")
    if not left or not right:
        return "", *_focus(a["text"], b["text"])
    earlier, now = [r["sha256"] for r in left], [r["sha256"] for r in right]
    pos = _first_difference(earlier, now)
    # Compare positions, without assuming similar rows describe the same observation.
    tail = _first_difference(earlier[pos:][::-1], now[pos:][::-1])
    before = left[pos]["text"] if pos < len(left) - tail else ""
    after = right[pos]["text"] if pos < len(right) - tail else ""
    label = f" · first difference at row {pos + 1} (including headings)"
    if len(left) != len(right):
        label += f" · {len(left)} → {len(right)} rows"
    return label, *_focus(before, after)


def _bound_edits(old: dict, new: dict, add) -> set[tuple]:
    before, after = _claims(old["items"]), _claims(new["items"])
    replaced = set()
    for key in sorted(before.keys() | after.keys()):
        left, right = before[key], after[key]
        a, b = [i["text_sha256"] for i in left], [i["text_sha256"] for i in right]
        if a == b:
            continue
        label = " · ".join(key)
        values = lambda group: ", ".join(i["text"] or "mention" for i in group)
        pos = _first_difference(a, b)
        add("claim", label + " changed", values(left), values(right), right[pos] if pos < len(right) else None,
            claim=next((k for k in key if k.startswith("C")), None))
        if len(left) == len(right) == 1 and left[0]["text"] and right[0]["text"]:
            replaced.add((left[0]["block"], right[0]["block"]))
    return replaced


def _passages(old: dict, new: dict, add, bound: set[tuple]) -> None:
    """Only pair a single close edit inside the same section. Do not force ambiguous pairs."""
    def grouped(doc):
        result = defaultdict(list)
        for i in doc["items"]:
            if i["kind"] in {"paragraph", "code", "raw"}:
                result[i["section"], i["kind"]].append(i)
        return result

    def label(item):
        return item["text"] or f"{item.get('format', '')} block {item['block']}"

    previous, current = grouped(old), grouped(new)
    for section, kind in sorted(previous.keys() | current.keys()):
        a, b = previous[section, kind], current[section, kind]
        matcher = SequenceMatcher(None, [i["text_sha256"] for i in a], [i["text_sha256"] for i in b], autojunk=False)
        for op, start, end, left, right in matcher.get_opcodes():
            if op == "equal":
                continue
            if op == "replace" and end == start + 1 and right == left + 1:
                i, j = a[start], b[left]
                if ((i["block"], j["block"]) in bound and i.get("masked")
                        and i["masked"] == j.get("masked")):
                    continue
                if kind != "raw" and SequenceMatcher(None, i["text"], j["text"]).ratio() >= 0.55:
                    excerpts = _focus(i.get("comparison_text", label(i)), j.get("comparison_text", label(j)))
                    add("passage", "Passage changed", *excerpts, j)
                    continue
            for i in a[start:end]:
                add("unmatched", f"Earlier {kind} without a match", label(i), "")
            for j in b[left:right]:
                add("unmatched", f"New {kind} without a match", "", label(j), j)


def _objects(root: Path, previous: Snapshot, old: dict, new: dict, add) -> None:
    before, after = _unique(old["items"]), _unique(new["items"])
    common = before.keys() & after.keys()
    for kind in ("heading", "image", "table", "math"):
        def order(doc):
            return [i["id"] for i in doc["items"] if i["kind"] == kind and (kind, i["id"]) in common]
        if order(old) != order(new):
            add("order", f"{kind.capitalize()} order changed", " · ".join(order(old)), " · ".join(order(new)))
    for kind, identifier in sorted(before.keys() | after.keys()):
        key = kind, identifier
        if key not in common:
            add("object", ("Added " if key in after else "Removed ") + f"{kind} #{identifier}",
                before.get(key, {}).get("text", ""), after.get(key, {}).get("text", ""), after.get(key))
            continue
        a, b = before[key], after[key]
        if a["text_sha256"] != b["text_sha256"]:
            what = {"image": "Caption", "math": "Equation", "table": "Table cells"}.get(kind, kind.capitalize())
            if kind == "table":
                where, left, right = _table_edit(a, b)
            else:
                where = ""
                left, right = _focus(a.get("comparison_text", a["text"]), b.get("comparison_text", b["text"]))
            add("object", f"{what} changed · #{identifier}{where}", left, right, b)
        if kind == "heading" and a["level"] != b["level"]:
            add("heading", f"Heading level changed · #{identifier}", a["level"], b["level"], b)
        if kind == "table" and a.get("caption_sha256") != b.get("caption_sha256"):
            add("object", f"Table caption changed · #{identifier}", a.get("caption", ""), b.get("caption", ""), b)
        if a["section"] != b["section"]:
            add("move", f"Moved #{identifier}", a["section"], b["section"], b)
        if kind == "image":
            if a["artwork_sha256"] != b["artwork_sha256"]:
                add("artwork", f"Artwork file changed · #{identifier}", a["label"], b["label"], b,
                    images=[_copy_old(root, previous, a), b.get("thumbnail")])
            if a["alt"] != b["alt"]:
                add("description", f"Description changed · #{identifier}", a["alt"], b["alt"], b)
            if a["width"] != b["width"]:
                add("layout", f"Placed width changed · #{identifier}", a["width"], b["width"], b)
            left, right = a.get("delivery"), b.get("delivery")
            if left and right and left["sha256"] != right["sha256"]:
                add("artwork", f"Production file changed · #{identifier}", left["filename"], right["filename"], b,
                    images=[_copy_old(root, previous, left), right.get("thumbnail")])
    for key in sorted(old["labels"].keys() & new["labels"].keys()):
        a, b = old["labels"][key], new["labels"][key]
        if a["label"] != b["label"]:
            item = next((i for i in new["items"] if i["id"] == key), None)
            add("number", f"Renumbered #{key}", a["label"], b["label"], item)

    def unkeyed(doc, indexed):
        return Counter((i["kind"], i["text_sha256"], i.get("artwork_sha256"), i.get("alt"), i.get("width"),
                        i.get("caption_sha256"))
                       for i in doc["items"] if i["kind"] in ("image", "table", "math", "heading")
                       and (i["kind"], i["id"]) not in indexed)
    a, b = unkeyed(old, before), unkeyed(new, after)
    if a != b:
        add("unmatched", "Objects without unique IDs", f"{sum((a-b).values())} unmatched earlier",
            f"{sum((b-a).values())} unmatched now")


def _references(old: dict, new: dict, add) -> None:
    a, b = old["measurements"]["citations"], new["measurements"]["citations"]
    for key in sorted(a["records"].keys() | b["records"].keys()):
        if key not in a["records"] or key not in b["records"]:
            add("citation", ("Selected " if key in b["records"] else "Removed ") + f"@{key}")
        elif a["records"][key] != b["records"][key]:
            item = next((i for i in new["items"] if i["kind"] == "citation" and i["text"] == key), None)
            left, right = old.get("cited_titles", {}).get(key), new.get("cited_titles", {}).get(key)
            if not left or not right or left == right:
                left, right = a["records"][key][:12], b["records"][key][:12]
            add("record", f"Cited record changed · @{key}", left, right, item)
    if a["style_sha256"] != b["style_sha256"] or a["suppress_bibliography"] != b["suppress_bibliography"]:
        add("style", "Citation style, parent or bibliography visibility changed")
    if a["nocite"] != b["nocite"]:
        add("citation", "Explicit bibliography selection changed", ", ".join(a["nocite"]), ", ".join(b["nocite"]))
    def links(doc):
        return Counter((i["target"], i["via"], tuple(i["classes"])) for i in doc["items"] if i["kind"] == "link")
    prior, current = links(old), links(new)
    for key in sorted(prior.keys() | current.keys()):
        if prior[key] != current[key]:
            target = key[0] if key[0].startswith("#") else "external link"
            add("link", f"References to {target}", prior[key], current[key])
    if prior == current:
        def sequence(doc):
            return [(i["target"], i["via"], i["classes"]) for i in doc["items"] if i["kind"] == "link"]
        if sequence(old) != sequence(new):
            add("link", "Link order changed")
    def imports(doc):
        return {(i["profile"], i["id"]): i["text"] for i in doc["measurements"].get("references", [])}
    before, after = imports(old), imports(new)
    for profile, key in sorted(before.keys() & after.keys()):
        if before[profile, key] != after[profile, key]:
            add("number", f"Imported label from {profile} · #{key}", before[profile, key], after[profile, key])


def compare(root: Path, previous: Snapshot, receipt: dict, details: dict) -> list[dict]:
    """Match by profile and file role. Omitted profiles and unpaired blocks stay visible."""
    changes = []
    name = ""

    def add(kind, summary, before="", after="", at=None, **extras):
        location = {k: at[k] for k in ("source", "section", "block", "page")} if at else None
        changes.append({"kind": kind, "profile": name, "summary": summary, "before": str(before),
                        "after": str(after), "location": location, **extras})

    earlier, now = previous.receipt, receipt
    if earlier["build"]["tool_versions"] != now["build"]["tool_versions"] or any(
            earlier["build"].get(k) != now["build"].get(k) for k in ("makedoc_version", "makedoc_commit")):
        add("toolchain", "Build tools changed")
    if earlier["packet"] != now["packet"] or earlier["anonymous"] != now["anonymous"]:
        add("membership", "Delivery list or identity policy changed")
    if earlier.get("docx_renderer") and now.get("docx_renderer") and earlier["docx_renderer"] != now["docx_renderer"]:
        add("toolchain", "DOCX preview renderer changed", earlier["docx_renderer"], now["docx_renderer"])
    def roles(proof, profile):
        return {(f["role"], f.get("id", ""), f["format"]): (f["filename"], f["export"])
                for f in proof["files"] if f["profile"] == profile}
    for name in dict.fromkeys([*now["profiles"], *earlier["profiles"]]):
        old, new = previous.details["profiles"].get(name), details["profiles"].get(name)
        if old is None or new is None:
            add("membership", "Added profile" if old is None else "Profile omitted from this proof")
            continue
        start = len(changes)
        left, right = roles(earlier, name), roles(now, name)
        for key in sorted(left.keys() | right.keys()):
            if left.get(key) != right.get(key):
                def label(pair):
                    return " → ".join(x for x in pair if x)
                add("membership", "File selection changed · " + " ".join(filter(None, key)),
                    label(left.get(key, ())), label(right.get(key, ())))
        if old["title"] != new["title"]:
            add("title", "File title changed", old["title"], new["title"])
        if old["author_sha256"] != new["author_sha256"]:
            add("metadata", "Author metadata changed")
        bound = _bound_edits(old, new, add)
        _objects(root, previous, old, new, add)
        _references(old, new, add)
        _passages(old, new, add, bound)
        if old["settings"] != new["settings"]:
            keys = sorted(k for k in set(old["settings"]) | set(new["settings"])
                          if old["settings"].get(k) != new["settings"].get(k))
            add("layout", "Profile settings changed · " + ", ".join(keys))
        a, b = [doc.get("previews", {}).get("docx", {}).get("pages") for doc in (old, new)]
        if a and b and a != b:
            add("layout", "LibreOffice preview pages", a, b)
        for key, label in (("pdf_pages", "PDF pages"), ("abstract_words", "Abstract words")):
            a, b = old["measurements"].get(key), new["measurements"].get(key)
            if a != b:
                add("layout" if key == "pdf_pages" else "count", label,
                    a if a is not None else "—", b if b is not None else "—")
        if len(changes) == start:
            if old["rendered"] and new["rendered"] and old["rendered"] != new["rendered"]:
                add("layout", "Extracted text or pagination changed without an identified edit")
            elif old.get("source_sha256") and old.get("source_sha256") != new.get("source_sha256"):
                add("source", "Source bytes changed outside the matched passages")
    return changes
