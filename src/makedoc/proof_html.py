"""Offline reading view. User text is escaped and links are internal to this proof."""

from __future__ import annotations

from collections import defaultdict
from html import escape
from pathlib import Path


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
    if page := item.get("page"):
        path = _member(receipt, name, "pdf")["path"]
        parts.append(link(f"{path}#page={int(page)}", f"PDF p. {page}"))
    return " · ".join(parts)


def _file(receipt: dict, name: str, fmt: str) -> str:
    f = _member(receipt, name, fmt)
    size = f"{f['size_bytes'] / 1024:,.0f} KB"
    pages = (" · 1 page" if f["pages"] == 1 else f" · {f['pages']} pages") if f["pages"] else ""
    title = f["export"] or f["filename"]
    return (f'<div>{link(f["path"], title, button=True)}'
            f'<div class="meta">{fmt.upper()} · {size}{pages}</div>'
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
            f'{_file(receipt, name, "pdf")}{_file(receipt, name, "docx")}</div>'
        )
    return '<section id="files"><h2>Verified copies</h2><div class="panel">' + "".join(rows) + "</div></section>"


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
        excerpt = e(item.get("text", ""))
        location = _location(receipt, name, docs[name], obs)
        heading = e(kind.replace("_", " ").capitalize())
        if identifier and len(identifier) < 70:
            heading += " · " + e(identifier)
        reasons = dict.fromkeys(e(o["format"].upper() + " · " + o["reason"]) for o in observations)
        rows.append(f'<div class="item"><div class="meta">{location}</div><h3>{heading}</h3>'
                    f'<p>{excerpt}</p><div class="muted">{"<br>".join(reasons)}</div></div>')
    heading = '<section id="inspect"><h2>For your inspection</h2>'
    if not rows:
        return heading + '<p>No additional machine flags. Read the complete copies before sharing.</p></section>'
    return heading + '<div class="panel">' + "".join(rows) + '</div></section>'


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
    blind = ("<p>Check acknowledgements, self-references, figures and repository links for identity clues. "
             "Machine checks cannot certify anonymity.</p>" if receipt["anonymous"] else "")
    return f"""<!doctype html>
<html lang="en-AU"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{e(title)} · Private proof</title><style>{css}</style></head>
<body><nav><a class="wordmark" href="#top">makedoc<span>Private proof</span></a>
<div class="flex"><a href="#files">Files</a><a href="#inspect">Inspect</a><a href="#evidence">Checks</a></div></nav>
<main id="top"><header><div class="flex"><span class="eyebrow">{e(byline)}</span><span class="tag">Machine checks passed</span></div>
<h1>{e(title)}</h1><div class="flex"><p>Full reading · {profiles} · {count} verified files</p>
<span class="num">{e(receipt["fingerprint"][:12])}</span></div></header>
<aside class="notice"><h3>Read these copies before sharing</h3><p>Review each document in full. Check the figures, captions, equations and page breaks. Keep this folder private.</p>{blind}</aside>
{_documents(receipt, docs)}{_attention(receipt, docs)}{_claims(receipt, docs)}{_evidence(receipt, docs)}
</main><footer class="flex">Private working copy · {e(date)} UTC<a href="#top">Back to top ↑</a></footer></body></html>"""
