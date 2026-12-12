"""Offline reading view. User text is escaped and links are internal to this proof."""

from __future__ import annotations

from collections import defaultdict
from html import escape
from pathlib import Path

from .packet import delivery


def e(value: object) -> str:
    return escape(str(value), quote=True)


def link(path: str, label: str, *, button: bool = False) -> str:
    style = ' class="button"' if button else ""
    return f'<a href="{e(path)}"{style}>{e(label)}</a>'


def _member(receipt: dict, name: str, fmt: str) -> dict:
    return next(f for f in receipt["files"] if f["profile"] == name and f["format"] == fmt
                and f["role"] == "document")


def _location(receipt: dict, name: str, doc: dict, item: dict) -> str:
    parts = [e(name)]
    section = doc["sections"].get(item.get("section"))
    if section:
        parts.append(e(section))
    if index := item.get("source"):
        parts.append(e(doc["sources"][index - 1]) + " · block " + e(item["block"]))
    elif origin := item.get("origin"):
        parts.append(e(origin))
    if page := item.get("page"):
        path = _member(receipt, name, "pdf")["path"]
        parts.append(link(f"{path}#page={int(page)}", f"PDF p. {page}"))
    return " · ".join(parts)


def _file(receipt: dict, name: str, fmt: str, doc: dict) -> str:
    f = _member(receipt, name, fmt)
    size = f"{f['size_bytes'] / 1024:,.0f} KB"
    pages = (" · 1 page" if f["pages"] == 1 else f" · {f['pages']} pages") if f["pages"] else ""
    title = f["filename"]
    if receipt["packet"]:
        pages += " · Selected" if f["export"] else " · Reading copy only"
    preview = ""
    if fmt == "docx" and (view := doc.get("previews", {}).get("docx")):
        label = "1 page" if view["pages"] == 1 else f'{view["pages"]} pages'
        preview = link(view["path"], f"LibreOffice preview ({label})")
    return (f'<div>{link(f["path"], title, button=True)}'
            f'<div class="meta">{fmt.upper()} · {size}{pages}</div>{preview}'
            f'<details><summary>SHA-256</summary><span class="hash">{e(f["sha256"])}</span></details></div>')


def _documents(receipt: dict, docs: dict) -> str:
    rows = []
    for name, doc in docs.items():
        facts = doc["measurements"]
        tags = []
        if "abstract_words" in facts:
            tags.append(f'{facts["abstract_words"]} abstract words')
        if limit := doc["settings"]["limits"].get("max_pdf_pages"):
            tags.append(f'{facts["pdf_pages"]} of {limit} PDF pages')
        if "review_lines" in facts:
            tags.append("Visible review copy")
        rows.append(
            f'<div class="row"><div><span class="eyebrow">{e(name)}</span>'
            f'<h3>{e(doc["title"] or "Untitled document")}</h3><small>{" · ".join(tags)}</small></div>'
            f'{_file(receipt, name, "pdf", doc)}{_file(receipt, name, "docx", doc)}</div>'
        )
    note = ""
    if version := receipt.get("docx_renderer"):
        note = (f'<p class="muted">{e(" ".join(version.split()[:2]))} rendered the DOCX previews. '
                'Open the original files in Word to check final line and page breaks.</p>')
    return '<section id="files"><h2>Verified copies</h2>' + note + '<div class="panel">' + "".join(rows) + "</div></section>"


def _delivery(receipt: dict) -> str:
    if not receipt["packet"]:
        return ""
    audience = "Anonymous review" if receipt["anonymous"] else "Author details permitted"
    rows = []
    for file in delivery(receipt):
        rows.append(f'<div class="item flex"><div>{link(file["path"], file["export"], button=True)}'
                    f'<div class="meta">{e(file["profile"])} · {e(file["format"].upper())} · '
                    f'{file["size_bytes"] / 1024:,.0f} KB</div></div>'
                    f'<code>{e(file["sha256"][:12])}</code></div>')
    return (f'<section id="delivery"><span class="eyebrow">{audience}</span>'
            f'<h2>Files for {e(receipt["packet"])}</h2>'
            '<p>Only the files listed here belong in this packet. Open each one and check it before export.</p>'
            '<div class="panel">' + "".join(rows) + "</div>"
            '<details><summary>How to export these copies</summary>'
            '<p>Close any documents you opened. From the folder containing this page, run</p>'
            f'<code>makedoc pack {e(receipt["packet"])} --from . --out ../{e(receipt["packet"])}-files</code>'
            '<p>Choose a new output folder for each export. Check the printed fingerprint against the top of this page. '
            'The export leaves this private proof behind and never submits anything.</p></details></section>')


def _pages(docs: dict) -> str:
    rows = []
    for name, doc in docs.items():
        for fmt, preview in doc.get("previews", {}).items():
            if not preview.get("thumbnails"):
                continue
            title = "PDF" if fmt == "pdf" else "DOCX · LibreOffice"
            pages = []
            for page, path in enumerate(preview["thumbnails"], 1):
                label = f"{name} {title}, page {page}"
                pages.append(f'<a href="{e(preview["path"])}#page={page}">'
                             f'<img src="{e(path)}" loading="lazy" alt="{e(label)}">Page {page}</a>')
            count = "1 page" if len(pages) == 1 else f"{len(pages)} pages"
            rows.append(f'<details class="card"><summary>{e(name)} · {title} <small>{count}</small>'
                        f'</summary><div class="pages">{"".join(pages)}</div></details>')
    return '<section id="pages"><h2>Page previews</h2>' + "".join(rows) + "</section>" if rows else ""


def _references(receipt: dict, docs: dict) -> str:
    rows = []
    for name, doc in docs.items():
        seen = set()
        for ref in doc["measurements"].get("references", []):
            target, key = ref["profile"], ref["id"]
            if (target, key) in seen:
                continue
            seen.add((target, key))
            destinations = [f for f in receipt["files"] if f["profile"] == target and f["role"] == "document"
                            and (not receipt["packet"] or f["export"])]
            label = docs.get(target, {}).get("labels", {}).get(key, {}).get("label", ref["text"])
            links = " · ".join(link(f["path"], f["export"] or f["filename"]) for f in destinations)
            rows.append(f'<div class="item">{e(name)} · {e(label)} <small>#{e(key)}</small> → {e(target)}'
                        f'<div class="meta">{links or "Target indexed only. Include this profile to read its files."}</div></div>')
    if not rows:
        return ""
    return ('<section><h2>References between documents</h2><div class="panel">'
            + "".join(rows) + "</div></section>")


def _attention(receipt: dict, docs: dict) -> str:
    groups = defaultdict(list)
    for name, doc in docs.items():
        for obs in doc["observations"]:
            if obs["status"] not in ("needs_inspection", "not_run"):
                continue
            groups[name, obs["source"], obs["block"], obs["section"], obs["kind"], obs["id"]].append(obs)
        for note in doc["measurements"].get("table_reviews", []):
            groups[name, None, None, "", "table break", note].append({"reason": note, "format": "docx"})
        for keys in doc["measurements"]["citations"]["shared_dois"]:
            groups[name, None, None, "", "shared DOI", ""].append(
                {"reason": "Check the records " + ", ".join(keys), "format": "source"})
    rows = []
    for (name, source, block, _, kind, identifier), observations in groups.items():
        obs = observations[0]
        item = next((i for i in docs[name]["items"] if i["source"] == source and i["block"] == block
                     and i["kind"] == kind), {})
        excerpt = e(item.get("text") or obs.get("excerpt", ""))
        location = _location(receipt, name, docs[name], obs)
        heading = e({"math": "Equation", "paragraph": "Passage"}.get(kind, kind.replace("_", " ").capitalize()))
        if obs.get("origin"):
            heading = "Author block"
        if identifier and len(identifier) < 70:
            heading += " · " + e(identifier)
        reasons = dict.fromkeys(e(o["format"].upper() + " · " + o["reason"]) for o in observations)
        rows.append(f'<div class="item"><div class="meta">{location}</div><h3>{heading}</h3>'
                    f'<p>{excerpt}</p><div class="muted">{"<br>".join(reasons)}</div></div>')
    heading = '<section id="inspect"><h2>For your inspection</h2>'
    if not rows:
        return heading + '<p>No additional machine flags. Read the complete copies before sharing.</p></section>'
    return heading + '<div class="panel">' + "".join(rows) + '</div></section>'


def _picture(image: dict, caption: str = "") -> str:
    if not image.get("thumbnail"):
        return '<p class="muted">Open the document to inspect this artwork.</p>'
    path = e(image["thumbnail"])
    alt = e(image.get("alt") or image.get("text") or "Artwork preview")
    return (f'<figure><a href="{path}"><img loading="lazy" src="{path}" alt="{alt}"></a>'
            f'<figcaption>{e(caption)}</figcaption></figure>')


def _size(placed: dict) -> str:
    if not placed.get("placed_mm"):
        return ""
    size = " × ".join(f"{round(x, 1):g}" for x in placed["placed_mm"]) + " mm"
    if dpi := placed.get("placed_dpi") or placed.get("preview_dpi"):
        size += " · " + " × ".join(str(round(x)) for x in dpi) + " dpi"
        if "preview_dpi" in placed:
            size += " preview"
    return size


def _figures(receipt: dict, docs: dict) -> str:
    rows = []
    for name, doc in docs.items():
        for item in doc["items"]:
            if item["kind"] != "image":
                continue
            measurements = [v for v in doc["measurements"].get("artwork", []) if v["id"] == item["id"]]
            sizes = []
            if len(measurements) == 1:
                use = measurements[0]
                for fmt, data in (("PDF", use.get("pdf", {})), ("Word", use)):
                    if value := _size(data):
                        sizes.append(f'<div class="meta">{fmt} · {e(value)}</div>')
            label = item["label"] or "Unnumbered graphic"
            description = e(item["alt"]) or "No separate description supplied."
            picture = _picture(item, item["text"])
            if asset := item.get("delivery"):
                member = next(f for f in receipt["files"] if f["role"] == "artwork"
                              and f["profile"] == name and f["id"] == item["id"])
                dimensions = " × ".join(str(x) for x in asset.get("pixels") or asset["page_pt"])
                dimensions += " px" if "pixels" in asset else " pt"
                if value := asset.get("dpi"):
                    dimensions += " · " + " × ".join(f"{x:g}" for x in value) + " dpi"
                supplied = (_picture(asset, "Supplied artwork") if asset["thumbnail"]
                            else '<p class="muted">Open the supplied artwork separately.</p>')
                picture = ('<div class="pair">' + _picture(item, "Manuscript source") + supplied + "</div>"
                           f'<p>{link(member["path"], asset["filename"])} · {e(dimensions)}</p>'
                           f'<p>{e(item["text"])}</p><p class="attention">Compare the data, labels and units '
                           'in the two originals before sharing.</p>')
            style = "panel production" if item.get("delivery") else "panel"
            rows.append(
                f'<div class="{style}"><div class="meta">{_location(receipt, name, doc, item)}</div>'
                f'<h3>{e(label)} &nbsp; <small>{e(item["id"])}</small></h3>'
                f'{picture}<p><strong>Alternative text</strong> &nbsp; {description}</p>'
                f'{"".join(sizes)}</div>'
            )
    if not rows:
        return ""
    return ('<section id="art"><h2>Artwork and descriptions</h2><div class="grid">'
            + "".join(rows) + "</div></section>")


def _claims(receipt: dict, docs: dict) -> str:
    claims = defaultdict(list)
    for name, doc in docs.items():
        for item in doc["items"]:
            if item["kind"] == "claim":
                for key in item["keys"]:
                    if key.startswith("C"):
                        claims[key].append((name, doc, item))
    if not claims:
        return ""
    rows = []
    for key, uses in sorted(claims.items()):
        entries = []
        for name, doc, item in uses:
            bindings = " · ".join(e(k) for k in item["keys"] if k.startswith("V"))
            value = e(item["text"]) or "Mention only"
            entries.append(f'<div class="item"><b>{value}</b> &nbsp; {bindings}'
                           f'<div class="meta">{_location(receipt, name, doc, item)}</div></div>')
        rows.append(f'<details class="card" id="claim-{e(key)}"><summary>{e(key)}'
                    f'<small>{len(uses)} occurrences</small></summary>{"".join(entries)}</details>')
    return ('<section id="claims"><h2>Claims in context</h2><p class="muted">Follow a value into the other '
            'documents. Check rounding, units and meaning with the analysis.</p>' + "".join(rows) + '</section>')


def _changes(receipt: dict, details: dict) -> str:
    earlier = details["against"]
    if not earlier:
        return ""
    docs = details["profiles"]
    claims = {key for doc in docs.values() for item in doc["items"] if item["kind"] == "claim"
              for key in item["keys"] if key.startswith("C")}
    groups = defaultdict(list)
    for entry in details["changes"]:
        key = (entry["kind"], entry["summary"], entry["before"], entry["after"],
               entry.get("claim"), tuple(entry.get("images", [])))
        groups[key].append(entry)
    priority = ("membership", "claim", "artwork", "record", "object", "number", "title", "passage")
    main, extra = [], []
    for key in sorted(groups, key=lambda k: priority.index(k[0]) if k[0] in priority else len(priority)):
        kind, summary, before, after, claim, images = key
        locations = []
        for change in groups[key]:
            name, at = change["profile"], change["location"]
            if name:
                locations.append(_location(receipt, name, docs[name], at) if at else e(name))
        content = ""
        if images:
            content = '<div class="pair">' + "".join(
                _picture({"thumbnail": path, "alt": summary + " · " + label}, label)
                for path, label in zip(images, ("Earlier · " + (before or "Graphic"), "Now · " + (after or "Graphic")))
            ) + "</div>"
        elif before or after:
            if len(before) + len(after) < 85 and before and after:
                style = "value" if kind == "claim" else ""
                content = f'<div class="{style}"><del>{e(before)}</del> → <ins>{e(after)}</ins></div>'
            else:
                content = '<div class="pair">' + "".join(
                    f'<div><small>{label}</small><p>{e(value)}</p></div>'
                    for label, value in (("Earlier", before), ("Now", after)) if value
                ) + "</div>"
        if claim in claims:
            content += link("#claim-" + claim, f"Check all occurrences of {claim}")
        row = (f'<div class="item"><h3>{e(summary)}</h3>{content}'
               f'<div class="meta">{"<br>".join(locations)}</div></div>')
        (main if kind in priority and len(main) < 8 else extra).append(row)
    description = (f'Compared with {e(earlier["created_at_utc"][:10])} · '
                   f'<code>{e(earlier["fingerprint"][:12])}</code>')
    body = '<div class="panel">' + "".join(main) + "</div>" if main else ""
    if extra:
        body += (f'<details class="card"{" open" if not main else ""}><summary>'
                 f'Other differences and unmatched items ({len(extra)})</summary>' + "".join(extra) + "</details>")
    if not groups:
        body = '<p>No differences detected in the tracked content, settings or file selection.</p>'
    return ('<section id="changes"><h2>What changed</h2><p class="muted">' + description +
            '. Shared edits are grouped. Timestamps and file packaging are ignored.</p>' + body + '</section>')


def _evidence(receipt: dict, docs: dict) -> str:
    rows = []
    for name, doc in docs.items():
        rows.append(f'<h3>{e(name)}</h3>')
        for fmt, counts in doc["measurements"]["coverage"].items():
            rows.append(f'<p>{e(fmt.upper())} · {counts["confirmed"]} confirmed · '
                        f'{counts["needs_inspection"]} to inspect · {counts["not_run"]} not run</p>')
    version = receipt["build"]["makedoc_version"]
    tools = " · ".join(e(v) for v in receipt["build"]["tool_versions"].values() if v)
    return ('<section id="evidence"><details class="card"><summary>Checks and build identity</summary>'
            + "".join(rows) + f'<p class="muted">makedoc {e(version)} · {tools}</p>'
            '<p>Matched text, graphics and links establish specific observations. Check meaning, '
            'pagination and appearance in the target readers.</p>'
            f'<p>File fingerprint <code>{e(receipt["fingerprint"])}</code></p>'
            + link("receipt.json", "Private receipt") + " · " + link("details.json", "Observation index")
            + '</details></section>')


def render(receipt: dict, details: dict) -> str:
    docs = details["profiles"]
    first = next(iter(docs.values()))
    title = first["title"] or "Manuscript proof"
    date = receipt["created_at_utc"][:10]
    css = Path(__file__).with_name("proof.css").read_text(encoding="utf-8")
    count = len(receipt["files"])
    profiles = "1 profile" if len(docs) == 1 else f"{len(docs)} profiles"
    git = receipt["build"]["manuscript_git"] or {}
    revision = git.get("sha", "")[:10] + (" (local changes)" if git.get("dirty") else "")
    byline = f"{date} · {revision}" if revision else date
    art, claims = _figures(receipt, docs), _claims(receipt, docs)
    changes = _changes(receipt, details)
    pages = _pages(docs)
    reading = "Revision review" if changes else "Full reading"
    comparison = link("#changes", "Changes") if changes else ""
    packet = link("#delivery", "Packet") if receipt["packet"] else ""
    nav = link("#art", "Artwork") if art else ""
    if pages:
        nav = link("#pages", "Pages") + nav
    if claims:
        nav += link("#claims", "Claims")
    blind = ("<p>Check acknowledgements, self-references, figures and repository links for identity clues. "
             "Machine checks cannot certify anonymity.</p>" if receipt["anonymous"] else "")
    return f"""<!doctype html>
<html lang="en-AU"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{e(title)} · Private proof</title><style>{css}</style></head>
<body><nav><a class="wordmark" href="#top">makedoc<span>Private proof</span></a>
<div class="flex">{packet}{comparison}<a href="#files">Files</a><a href="#inspect">Inspect</a>{nav}<a href="#evidence">Checks</a></div></nav>
<main id="top"><header><div class="flex"><span class="eyebrow">{e(byline)}</span><span class="tag">Machine checks passed</span></div>
<h1>{e(title)}</h1><div class="flex"><p>{reading} · {profiles} · {count} verified files</p>
<span class="num">{e(receipt["fingerprint"][:12])}</span></div></header>
<aside class="notice"><h3>Read these copies before sharing</h3><p>Review each document in full. Check the figures, captions, equations and page breaks. Keep this folder private.</p>{blind}</aside>
{_delivery(receipt)}{changes}{_documents(receipt, docs)}{_references(receipt, docs)}
{_attention(receipt, docs)}{pages}{art}{claims}{_evidence(receipt, docs)}
</main><footer class="flex">Private working copy · {e(date)} UTC<a href="#top">Back to top ↑</a></footer></body></html>"""
