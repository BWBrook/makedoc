"""Resolve and stage the selected profiles before publishing any of their outputs."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterable
from contextlib import ExitStack
from dataclasses import dataclass, field
from functools import cache, cached_property
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

import yaml

from .anonymity import check_source_content, check_source_metadata, check_text
from .artwork import check_artwork
from .budgets import section_checks
from .csl import independent_parent
from .docx import normalize_docx
from .evidence import Evidence
from .inventory import Inventory, large_table_cells
from .layout import render_layout
from .lint import check_sources, lint_tables
from .manifest import InputFile, build_provenance, manifest_path, profile_inputs, write_manifest
from .markup import source_differences
from .markdown_scan import scan_markdown_lines
from .outputs import check_destinations, destinations, publish, staging_directory
from .packet import Packet, packets
from .prepare import prepare_markdown, structure_metadata
from .production import Asset, assets, dimensions
from .profile import Profile, load_config
from .references import dependencies, expand, import_labels
from .refs import citation_evidence, load_bibliography
from .report import Finding, Problem, Report, collect_warnings, diagnostic, warn
from .verify import verify_installed, verify_outputs

if TYPE_CHECKING:
    from .proof import Proof

PANDOC_FROM = "markdown+yaml_metadata_block+tex_math_dollars+tex_math_single_backslash"
PDF_ENGINE = "xelatex"
FORMATS = ("pdf", "docx")
FONT_VARIABLES = {"main": "mainfont", "sans": "sansfont", "mono": "monofont", "math": "mathfont"}
FILTERS = Path(__file__).parent / "filters"
STRUCTURE_FILTER = FILTERS / "structure.lua"
UNICODE_FILTER = FILTERS / "unicode_fallback.lua"
FILTER_ERROR_PREFIX = "[makedoc-error] "
MISSING_CHARACTER_RE = re.compile(r"Missing character: There is no (\S+) \((U\+[0-9A-F]+)\)")
OVERFULL_RE = re.compile(r"^Overfull \\[hv]box \(([\d.]+)pt too (?:wide|high)\).*$", re.MULTILINE)
RERUN_RE = re.compile(
    r"\bre-?run\s+(?:to\b|(?:\(?la\)?|xe(?:la)?|pdf(?:la)?)?tex\b)"
    r"|(?:label\(s\)|(?:table|column) widths?) (?:may have|have) changed"
    r"|undefined (?:references|citations)|undefined on input line"
    r"|rerunfilecheck Warning: File .* has changed",
    re.IGNORECASE,
)


class BuildError(Exception):
    """A build failed for a reason the author can act on."""


@dataclass
class BuildResult:
    profile: Profile
    outputs: list[Path]
    manifest: Path
    warnings: list[str] = field(default_factory=list)
    measurements: dict = field(default_factory=dict)


def require_tools(formats: tuple[str, ...]) -> None:
    needed = ["pandoc"] + ([PDF_ENGINE] if "pdf" in formats else [])
    missing = [tool for tool in needed if shutil.which(tool) is None]
    if missing:
        raise BuildError(f"Required tool not found on PATH: {', '.join(missing)}. Run `makedoc doctor`.")


def _pandoc_warnings(stderr: str) -> list[str]:
    warnings: list[str] = []
    for line in stderr.splitlines():
        if line.startswith("[WARNING]"):
            warnings.append(line.removeprefix("[WARNING]").strip())
        elif warnings and line.startswith("  "):
            warnings[-1] += " " + line.strip()
    return list(dict.fromkeys(warnings))


def _run_pandoc(args: list[str], label: str) -> list[str]:
    proc = subprocess.run(["pandoc", *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        reported = [
            line.removeprefix(FILTER_ERROR_PREFIX)
            for line in proc.stderr.splitlines()
            if line.startswith(FILTER_ERROR_PREFIX)
        ]
        if reported:
            raise BuildError("\n".join(reported))
        raise BuildError(f"Pandoc failed while building {label}:\n{proc.stderr.strip()}")
    return _pandoc_warnings(proc.stderr)


def _data_dir(work: Path) -> str:
    """Use Pandoc's bundled defaults throughout a job, including its reference DOCX."""
    directory = work / "pandoc-data"
    directory.mkdir(exist_ok=True)
    return f"--data-dir={directory}"


def _resolve(profile: Profile, work: Path) -> tuple[Path, list[str]]:
    _, _, warnings = _parse(profile, work)
    return work / "resolved.json", warnings


def _parse(profile: Profile, work: Path, *, inspect: bool = False,
           preflight: bool = False) -> tuple[dict, Inventory, list[str]]:
    """Parse the sources once and arrange them for the profile; both formats build from this."""
    prepared = work / "prepared.md"
    traces = []
    prepared.write_text(prepare_markdown(profile, traces=traces), encoding="utf-8")
    settings = work / "structure.yaml"
    metadata = structure_metadata(profile)
    metadata["makedoc"]["inspect"] = inspect
    metadata["makedoc"]["preflight"] = preflight
    settings.write_text(yaml.safe_dump(metadata, allow_unicode=True), encoding="utf-8")
    resolved = work / "resolved.json"
    warnings = _run_pandoc(
        [
            str(prepared),
            _data_dir(work),
            "--from", PANDOC_FROM,
            "--to", "json",
            f"--metadata-file={settings}",
            f"--lua-filter={STRUCTURE_FILTER}",
            "-o", str(resolved),
        ],
        "the document structure",
    )
    document = json.loads(resolved.read_bytes())
    inventory = Inventory.take(document)
    inventory.reviews = traces
    resolved.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
    return document, inventory, warnings


def _image_pages(path: Path) -> int:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        with path.open("rb") as stream:
            source = PdfReader(stream, strict=True)
            if source.is_encrypted:
                raise ValueError("encrypted PDF")
            pages = len(source.pages)
            if pages == 1:
                box = source.pages[0].mediabox
                if not (box.width > 0 and box.height > 0):
                    raise ValueError("invalid page dimensions")
            return pages
    except (PyPdfError, OSError, ValueError, LookupError, AttributeError, TypeError) as exc:
        raise ValueError(f"Unreadable PDF image {path}. Export one unlocked page.") from exc


def document_resources(data: dict, *, wildcard: bool = False) -> tuple[dict[Path, list[list[str]]], set[str]]:
    """Index citations and local image targets, including repeated uses and metadata."""
    images: dict[Path, list[list[str]]] = {}
    citations = set()

    def visit(node: object) -> None:
        if isinstance(node, dict):
            if node.get("t") == "Image":
                target = node["c"][2]
                path = Path(target[0])
                if path.is_absolute():
                    images.setdefault(path, []).append(target)
            elif node.get("t") == "Cite":
                citations.update(item["citationId"] for item in node["c"][0])
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(data)
    return images, citations if wildcard else citations - {"*"}


def _common_args(profile: Profile, resolved: Path) -> list[str]:
    args = [
        str(resolved),
        _data_dir(resolved.parent),
        "--from", "json",
        "--citeproc",
        "--bibliography", profile.bibliography,
    ]
    if profile.csl:
        args += ["--csl", profile.csl]
    return args


def invisible_pngs(paths: Iterable[Path]) -> list[Path]:
    """PNG files that xelatex embeds fully transparent: 16 bits per channel with alpha."""
    found = []
    for path in paths:
        if path.suffix.lower() != ".png" or not path.is_file():
            continue
        with path.open("rb") as stream:
            header = stream.read(26)
        if len(header) < 26 or header[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
            raise BuildError(f"Invalid or truncated PNG header: {path}. Re-export the image.")
        if header[24] == 16 and header[25] in (4, 6):
            found.append(path)
    return found


def _overflow_warnings(log: str) -> list[str]:
    return list(dict.fromkeys(
        f"{match[0].strip()} (see latex/input.log with --workdir)"
        for match in OVERFULL_RE.finditer(log) if float(match[1]) > 1
    ))


def _render_pdf(args: list[str], latex_dir: Path, *, pagewise: bool) -> list[str]:
    """Pandoc already runs XeLaTeX repeatedly. Make at most one more Pandoc call."""
    log_path = latex_dir / "input.log"
    aux = latex_dir / "input.aux"
    warnings = _run_pandoc(args, "PDF")
    log = log_path.read_text(encoding="utf-8", errors="replace")
    # A resolved page reference can shorten the text and shift lineno's per-page
    # offsets without a log warning. Include pagewise numbering enabled in raw TeX.
    if (pagewise or not aux.is_file() or b"\\@LN{" in aux.read_bytes()
            or RERUN_RE.search(log) or any(RERUN_RE.search(w) for w in warnings)):
        warnings = [w for w in warnings if not RERUN_RE.search(w)]
        warnings.extend(_run_pandoc(args, "PDF"))
        log = log_path.read_text(encoding="utf-8", errors="replace")
        if (signal := RERUN_RE.search(log)) and not any(RERUN_RE.search(w) for w in warnings):
            line = log[log.rfind("\n", 0, signal.start()) + 1:].splitlines()[0]
            warnings.append(f"TeX did not settle: {line} (see latex/input.log with --workdir)")
    warnings.extend(_overflow_warnings(log))
    return list(dict.fromkeys(warnings))


def _build_pdf(profile: Profile, images: list[Path], work: Path) -> tuple[Path, list[str]]:
    bad = invisible_pngs(images)
    if bad:
        raise BuildError(
            "These PNG files are 16-bit with an alpha channel, which xelatex renders invisible "
            "in the PDF: " + ", ".join(str(path) for path in bad)
            + ". Re-save them as 8-bit, for example `magick in.png -depth 8 out.png`."
        )
    layout = work / "layout.tex"
    layout.write_text(render_layout(profile), encoding="utf-8")
    latex_dir = work / "latex"
    latex_dir.mkdir(exist_ok=True)
    staged = work / "out.pdf"
    args = _common_args(profile, work / "resolved.json") + [
        # Not --include-in-header: that would discard the manuscript's own header-includes.
        "--metadata", f"makedoc-layout={layout}",
        f"--lua-filter={UNICODE_FILTER}",
        f"--pdf-engine={PDF_ENGINE}",
        "--pdf-engine-opt=-recorder",
        f"--pdf-engine-opt=-output-directory={latex_dir}",
        "-o", str(staged),
    ]
    for key, variable in FONT_VARIABLES.items():
        if key in profile.fonts:
            args += ["-V", f"{variable}={profile.fonts[key]}"]

    warnings = _render_pdf(args, latex_dir, pagewise=profile.line_numbering == "page")
    if any(r"Overfull \vbox" in warning for warning in warnings):
        candidates = large_table_cells(json.loads((work / "resolved.json").read_bytes()))
        if candidates:
            warnings.append("Check for clipping at " + " and ".join(candidates[:3]) +
                            ". Count header rows too. Split a tall row across several rows in the source.")

    missing = sorted({m.group(1) + " " + m.group(2) for w in warnings if (m := MISSING_CHARACTER_RE.search(w))})
    if missing:
        raise BuildError(
            "The PDF font has no glyph for these characters, so they would be absent from the PDF: "
            + ", ".join(missing)
            + ". In body text, write them as TeX math (for example $\\le$) or set `fonts.main` "
            "to a font that has them. In a code span, set `fonts.mono` or remove them."
        )
    return staged, warnings


def _plan_rasters(document: dict, images: dict[Path, list[list[str]]], work: Path) -> dict[Path, Path]:
    """Write the Word variant now so the batch need not retain every parsed manuscript."""
    rasters = {}
    for source, references in images.items():
        if source.suffix.lower() != ".pdf":
            continue
        stem = work / "raster" / str(len(rasters))
        rasters[source] = stem
        for reference in references:
            reference[0] = f"{stem}.png"
    if rasters:
        (work / "resolved_docx.json").write_text(json.dumps(document), encoding="utf-8")
    return rasters


def _rasterize(source: Path, stem: Path) -> None:
    stem.parent.mkdir(exist_ok=True)
    proc = subprocess.run(
        ["pdftoppm", "-png", "-r", "300", "-singlefile", str(source), str(stem)],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise BuildError(f"Could not convert {source} to PNG for the DOCX:\n{proc.stderr.strip()}")


def _build_docx(profile: Profile, rasters: dict[Path, Path], work: Path) -> tuple[Path, list[str]]:
    staged = work / "out.docx"
    resolved = work / "resolved.json"
    if rasters and shutil.which("pdftoppm"):
        for source, stem in rasters.items():
            _rasterize(source, stem)
        resolved = work / "resolved_docx.json"
    else:
        for source in rasters:
            warn(f"pdftoppm (Poppler) is not installed, so {source.name} stays a PDF image, which Word "
                 "cannot display. Install Poppler or supply a PNG.")
    args = _common_args(profile, resolved)
    warnings = _run_pandoc([*args, f"--lua-filter={FILTERS / 'docx.lua'}", "-o", str(staged)], "DOCX")
    return staged, warnings


@dataclass
class _Job:
    profile: Profile
    work: Path
    keep: Path | None
    inputs: list[InputFile]
    warnings: list[str]
    images: list[Path]
    rasters: dict[Path, Path]
    inventory: Inventory
    library: dict[str, dict] = field(default_factory=dict)
    artwork: list[Asset] = field(default_factory=list)
    table_reviews: list[str] = field(default_factory=list)
    tex_files: set[Path] = field(default_factory=set)


class _BuildInputs:
    """Share the first observation of each input only within this build."""

    def __init__(self, config: InputFile, targets: list[tuple[Path, str]]):
        self.started = time.time_ns()
        self.config = config
        self.files = {config.path: config}
        self.bibliography = cache(load_bibliography)
        self.art_dimensions = cache(dimensions)
        self.parent = cache(independent_parent)
        # A previous output can itself be corrupt. Diagnose the collision first.
        @cache
        def image_pages(path: Path) -> int:
            check_destinations([path], targets)
            return _image_pages(path)

        self.image_pages = image_pages

    def capture(self, path: Path) -> InputFile:
        if path not in self.files:
            self.files[path] = InputFile.capture(path)
        return self.files[path]

    @cached_property
    def texmf(self) -> list[Path]:
        trees = subprocess.run(["kpsewhich", "--expand-path=$TEXMF"], capture_output=True, text=True)
        return [Path(root).resolve() for root in trees.stdout.strip().split(os.pathsep) if root]


def _style_inputs(style: Path, inputs: list[InputFile], batch: _BuildInputs, strict: bool) -> list[str]:
    seen = {style.resolve()}
    while parent := batch.parent(style):
        # Pandoc resolves a relative independent-parent href from its working directory.
        url = urlsplit(parent)
        if url.scheme not in ("", "file") or url.netloc:
            message = f"CSL {style} depends on {parent}. Pin its independent-parent to a local file."
            if strict:
                raise BuildError(message)
            return [message]
        style = Path(unquote(url.path)).absolute()
        if style.resolve() in seen:
            raise BuildError(f"Circular CSL independent-parent at {style}.")
        if not style.is_file():
            raise BuildError(f"Missing local CSL independent-parent: {style}.")
        seen.add(style.resolve())
        inputs.append(batch.capture(style))
    return []


def _structure_finding(message: str, profile: Profile) -> Finding:
    finding = diagnostic(message, "resolve", profile.name)
    if finding.code in ("FIGURE_TARGET", "FIGURE_NUMBER", "LINK_TARGET"):
        target = re.search(r"#[^\s]+", message)
        if target:
            token = f"({target[0]})"
            hits = [(source, line.line) for source in profile.manuscript_sources
                    for line in scan_markdown_lines(Path(source)) if token in line.searchable]
            if len(hits) == 1:
                finding.source, finding.line = hits[0]
    return finding


def _prepare(profile: Profile, batch: _BuildInputs, work: Path, keep: Path | None, *,
             docx: bool, strict: bool, verify: bool, anonymous: bool, report: Report,
             formats: tuple[str, ...] = FORMATS, packet: bool = False, supply: bool = False) -> _Job:
    work.mkdir()
    if anonymous and profile.author_metadata:
        raise Problem("ANONYMOUS_METADATA", "Anonymous submission: remove author_metadata from this profile.")
    if anonymous:
        check_text("the profile and output names", profile.name, profile.output_stem)
    paths = profile_inputs(profile)
    if verify:
        paths.extend(Path(path) for path in profile.lint_sources)
    inputs = [batch.config, *(batch.capture(path) for path in dict.fromkeys(paths))]
    style_start = len(inputs)
    style_warnings = _style_inputs(Path(profile.csl), inputs, batch, strict) if profile.csl else []
    library = batch.bibliography(Path(profile.bibliography))
    if not verify:
        problems = lint_tables([Path(path) for path in profile.manuscript_sources])
        if problems:
            for problem in problems:
                report.add(problem.finding(profile.name))
            raise BuildError("\n".join(f"{e.source}:{e.line}: {e.message}" for e in problems))
    preflight = report.operation == "check"
    document, inventory, warnings = _parse(profile, work, inspect=verify or profile.limits.inspect_source,
                                            preflight=preflight)
    images, citations = document_resources(document)
    warnings.extend(style_warnings)
    errors = []
    if verify or profile.limits.inspect_source:
        inventory.check_arrangement(document)
        errors = section_checks(profile, inventory, report.measurements.setdefault(profile.name, {}))
    if verify:
        if anonymous:
            check_source_metadata(document["meta"])
            check_source_content(inventory)
        errors.extend(check_sources(profile, set(library), citations)[0])
        meta = document["meta"]
        nocite = document_resources(meta.get("nocite", {}), wildcard=True)[1]
        styles = [batch.files[Path(profile.csl)], *inputs[style_start:]] if profile.csl else []
        evidence = citation_evidence(library, citations, nocite, [i.record["sha256"] for i in styles],
                                     meta.get("suppress-bibliography", {}).get("c") is True)
        report.measurements[profile.name]["citations"] = evidence
        for group in evidence["shared_dois"]:
            report.add(Finding("CITATION_SHARED_DOI", "Selected records share a DOI. Check " + ", ".join(group),
                               "resolve", profile.name, severity="inspection"))
    for finding in source_differences(profile, inventory, formats, clean=anonymous or packet):
        if strict:
            errors.append(finding)
        else:
            finding.severity = "warning"
            report.add(finding)
            warnings.append(str(finding))
    if inventory.reviews:
        report.measurements.setdefault(profile.name, {})["review_lines"] = inventory.reviews
    for problem in errors:
        report.add(problem)
    if errors and not preflight:
        raise BuildError("\n".join(map(str, errors)))
    if preflight:
        report.measurements[profile.name].update({
            "figures": len(inventory.figures), "citation_keys": len(citations),
            "local_images": len(images), "pdf_pages": None,
            "pdf_images": sum(p.suffix.lower() == ".pdf" for p in images),
        })
        for warning in warnings:
            report.add(_structure_finding(warning, profile))
    # Even when a figure is delivered separately, its manuscript illustration
    # remains a checked input and supplies the left-hand image in the proof.
    image_inputs = images.keys()
    if profile.figures.legends_only:
        previews = []
        for figure in inventory.figures:
            preview = Path(figure["path"])
            if not preview.is_absolute():
                raise Problem("ARTWORK_MISSING", f"Use a local illustration for #{figure['id']}.")
            previews.append(preview)
        image_inputs = dict.fromkeys([*images, *previews]).keys()
        if preflight:
            report.measurements[profile.name]["local_images"] = len(image_inputs)
    for path in image_inputs:
        try:
            if not path.is_file():
                raise ValueError(f"Image file not found: {path}")
            inputs.append(batch.capture(path))
            if path.suffix.lower() == ".pdf":
                count = batch.image_pages(path)
                if count != 1:
                    raise ValueError(f"PDF image {path} has {count} pages. Split it into named panels "
                                     "or export a single page for embedding.")
            elif preflight and invisible_pngs([path]):
                raise ValueError(f"PNG image {path} has 16-bit alpha. Re-export in 8-bit colour.")
        except (BuildError, ValueError, OSError) as exc:
            ids = inventory.image_ids(path)
            message = f"{ids}: {exc}" if ids else str(exc)
            if not preflight:
                raise BuildError(message) from exc
            finding = diagnostic(message, "resolve", profile.name)
            finding.source = str(path)
            report.add(finding)
    artwork = assets(inventory, batch, anonymous) if supply or profile.figures.legends_only else []
    if artwork:
        inputs.extend(a.file for a in artwork if a.file not in inputs)
        report.measurements.setdefault(profile.name, {})["delivery"] = [a.observation() for a in artwork]
    rasters = _plan_rasters(document, images, work) if docx and not inventory.imports else {}
    return _Job(profile, work, keep, inputs, warnings, list(images), rasters, inventory,
                library=library, artwork=artwork)


def _linked_document(job: _Job, labels: dict, docx: bool) -> None:
    resolved = job.work / "resolved.json"
    source = job.work / "imports.json"
    document = json.loads(resolved.read_bytes())
    document["meta"]["makedoc-imports"] = {"t": "MetaString", "c": json.dumps(labels)}
    source.write_text(json.dumps(document), encoding="utf-8")
    job.warnings.extend(_run_pandoc([
        str(source), _data_dir(job.work), "--from", "json", "--to", "json",
        f"--lua-filter={FILTERS / 'imports.lua'}", "-o", str(resolved),
    ], "cross-document references"))
    document = json.loads(resolved.read_bytes())
    if job.inventory.planned:
        job.inventory.observe_plan(document)
    if docx:
        job.rasters = _plan_rasters(document, document_resources(document)[0], job.work)


def _connect(jobs: list[_Job], report: Report, *, docx: bool = False,
             selections: tuple[Packet, ...] = ()) -> None:
    profiles = {job.profile.name: job.profile for job in jobs}
    indexes = {job.profile.name: job.inventory for job in jobs}
    snapshots = {job.profile.name: list(job.inputs) for job in jobs}
    for job in jobs:
        if not (job.profile.imports or job.inventory.imports):
            continue
        report.profile = name = job.profile.name
        try:
            inputs = {entry.path: entry for entry in job.inputs}
            for other in dependencies(job.profile, profiles):
                inputs.update({entry.path: entry for entry in snapshots[other]})
            job.inputs = list(inputs.values())
            labels = import_labels(job.profile, indexes)
            if labels:
                report.measurements.setdefault(name, {})["references"] = job.inventory.imports
                for packet in selections:
                    packet.check_references(name, job.inventory.imports)
                if report.operation != "check" and name in report.profiles:
                    _linked_document(job, labels, docx)
        except Problem as exc:
            if report.operation != "check":
                raise
            report.add(Finding(exc.code, str(exc), "resolve", name))
    report.profile = None


def check_resolved(profiles: list[Profile], config_file: InputFile, config: dict, report: Report) -> None:
    """Run the build's reader and checks without starting either writer."""
    report.phase = "resolve"
    require_tools(())
    targets = destinations(profiles, FORMATS)
    batch = _BuildInputs(config_file, targets)
    selections = tuple(packets(config).values())
    supply = {n for packet in selections for n in packet.figures_from}
    jobs = []
    with tempfile.TemporaryDirectory(prefix="makedoc-check-") as temp:
        for index, profile in enumerate(expand(profiles, config, config_file.path)):
            report.profile = profile.name
            try:
                job = _prepare(profile, batch, Path(temp) / str(index), None, docx=False, strict=True,
                               verify=True, anonymous=False, report=report, supply=profile.name in supply)
                jobs.append(job)
                if report.results.get(profile.name) != "failed":
                    report.results[profile.name] = "ok" if profile.name in report.profiles else "indexed"
            except (BuildError, OSError, ValueError) as exc:
                report.failure(exc)
        _connect(jobs, report, selections=selections)
    check_destinations(_protected(jobs), targets)
    for entry in batch.files.values():
        entry.verify()


def _record_tex_inputs(job: _Job, batch: _BuildInputs) -> None:
    recorder = job.work / "latex/input.fls"
    if not recorder.is_file():
        return
    work = job.work.resolve()
    known = {p.path for p in job.inputs}
    base = Path.cwd()
    for line in dict.fromkeys(recorder.read_text(encoding="utf-8", errors="replace").splitlines()):
        if line.startswith("PWD "):
            base = Path(line[4:])
        if not line.startswith("INPUT "):
            continue
        path = base / line[6:]
        if path in known or not path.is_file():
            continue
        resolved = path.resolve()
        if resolved.is_relative_to(work):
            continue
        job.tex_files.add(path)
        if any(resolved.is_relative_to(root) for root in batch.texmf):
            continue
        item = batch.capture(path)
        if item.changed_ns >= batch.started:
            raise BuildError(f"TeX input changed during build: {path}. Rebuild from the saved sources.")
        job.inputs.append(item)
        known.add(path)


def _render(job: _Job, formats: tuple[str, ...], batch: _BuildInputs) -> dict[Path, Path]:
    outputs = {}
    with collect_warnings() as warnings:
        for fmt in formats:
            if fmt == "pdf":
                if job.keep:
                    (job.keep / "latex").mkdir(parents=True, exist_ok=True)
                staged, messages = _build_pdf(job.profile, job.images, job.work)
                _record_tex_inputs(job, batch)
            else:
                staged, messages = _build_docx(job.profile, job.rasters, job.work)
                normalize_docx(staged, job.profile, title=job.inventory.title, table_reviews=job.table_reviews)
            outputs[Path(getattr(job.profile, f"{fmt}_out"))] = staged
            job.warnings.extend(f"{fmt}: {message}" for message in messages)
        job.warnings.extend(warnings)
    return outputs


def _protected(jobs: list[_Job]) -> set[Path]:
    paths = {item.path for job in jobs for item in job.inputs}
    paths.update(path for job in jobs for path in job.tex_files)
    paths.update(Path(p) for job in jobs for p in job.profile.lint_sources)
    return paths


def _keep_work(jobs: list[_Job], targets: list[tuple[Path, str]], *, failed: bool) -> None:
    files = []
    for job in jobs:
        if job.keep:
            for source in job.work.rglob("*"):
                if not source.is_file() or source.name == "manifest.json":
                    continue
                if not failed and source.name in ("out.pdf", "out.docx"):
                    continue
                files.append((job.keep / source.relative_to(job.work), source))
    if files:
        check_destinations(_protected(jobs), targets + [(p, "retained work") for p, _ in files])
        for path, source in files:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, path)


def build_profiles(
    profiles: list[Profile],
    config_file: InputFile,
    config: dict,
    formats: tuple[str, ...] = FORMATS,
    workdir: Path | None = None,
    *,
    strict: bool = False,
    verify: bool = False,
    anonymous: bool = False,
    report: Report | None = None,
    proof: Proof | None = None,
) -> list[BuildResult]:
    """Render privately, then install the selected outputs and their receipts as one set."""
    report = report or Report("verify" if verify else "build", anonymous=anonymous)
    report.select([p.name for p in profiles])
    report.phase = "resolve"
    if anonymous and not verify:
        raise BuildError("Use verify --anonymous to check the submission metadata.")
    if proof and not verify:
        raise BuildError("A proof requires verify.")
    if proof and proof.packet and (proof.packet.profiles != report.profiles
                                   or proof.packet.anonymous != anonymous or report.anonymous != anonymous):
        raise Problem("PACKET_SELECTION", "Verify the exact packet selection and identity policy.")
    if verify:
        formats, strict = FORMATS, True
    require_tools(formats)
    targets = destinations(profiles, formats)
    if proof:
        proof.prepare([config_file.path, *(p for p, _ in targets), *([workdir] if workdir else [])])
    batch = _BuildInputs(config_file, targets)
    provenance = build_provenance(config_file.path, config, profiles)
    results = []
    outputs = {}
    manifests = {}
    jobs = []
    profile = profiles[0]
    with tempfile.TemporaryDirectory(prefix="makedoc-") as temp, ExitStack() as pending:
        try:
            check_destinations([config_file.path], targets)
            for index, profile in enumerate(expand(profiles, config, config_file.path)):
                report.profile = profile.name
                selected = index < len(profiles)
                keep = workdir if selected else None
                if keep and len(profiles) > 1:
                    if Path(profile.name).name != profile.name or profile.name == "..":
                        raise BuildError(f"Unsafe work directory name for profile {profile.name!r}.")
                    keep = keep / profile.name
                job = _prepare(profile, batch, Path(temp) / str(index), keep,
                               docx=selected and "docx" in formats, strict=strict, verify=verify,
                               anonymous=anonymous, report=report, formats=formats, packet=bool(proof and proof.packet),
                               supply=bool(proof and proof.packet and profile.name in proof.packet.figures_from))
                if not selected and strict and job.warnings:
                    raise BuildError("\n".join(job.warnings))
                jobs.append(job)
            _connect(jobs, report, docx="docx" in formats,
                     selections=(proof.packet,) if proof and proof.packet else ())
            check_destinations(_protected(jobs), targets)
            if proof:
                proof.prepare(list(_protected(jobs)))
            jobs = jobs[:len(profiles)]
            if proof and proof.packet:
                proof.packet.check_names([asset.filename for job in jobs for asset in job.artwork])
            failed = True
            try:
                for job in jobs:
                    profile = job.profile
                    report.profile, report.phase = profile.name, "render"
                    staged = _render(job, formats, batch)
                    for warning in job.warnings:
                        if any(f.profile == profile.name and str(f) == warning for f in report.findings):
                            continue
                        report.add(diagnostic(warning, "render", profile.name, "error" if strict else "warning"))
                    if strict and job.warnings:
                        details = "\n".join(f"warning [{profile.name}]: {w}" for w in job.warnings)
                        raise BuildError(f"{len(job.warnings)} warning(s) with --strict\n{details}")
                    target = manifest_path(profile)
                    manifest = job.work / "manifest.json"
                    checks = None
                    measurements = report.measurements.setdefault(profile.name, {})
                    if job.table_reviews:
                        measurements["table_reviews"] = job.table_reviews
                    evidence = Evidence(job.inventory, job.work / "latex/input.aux") if verify else None
                    if verify or (profile.limits.max_pdf_pages and "pdf" in formats):
                        checks = verify_outputs(staged, anonymous, profile, pages_only=not verify, evidence=evidence)
                        measurements["pdf_pages"] = checks["pdf"]["pages"]
                    elif profile.limits.max_pdf_pages:
                        measurements["pdf_pages"] = None
                    if verify or profile.limits.require_figure_alt:
                        artwork = check_artwork(staged.get(Path(profile.docx_out)), job.inventory,
                                                {i.path: i.record["sha256"] for i in job.inputs}, job.rasters,
                                                required=profile.limits.require_figure_alt)
                        if artwork:
                            measurements["artwork"] = artwork
                    if evidence:
                        evidence.record_drawings(artwork)
                        measurements["coverage"] = evidence.summary()
                    write_manifest(manifest, profile, provenance, job.inputs, staged, job.warnings,
                                   checks if verify else None, measurements)
                    outputs.update(staged)
                    manifests[target] = manifest
                    results.append(BuildResult(profile, list(staged), target, job.warnings, measurements))
                    report.results[profile.name] = "staged"
                directory = None
                if proof:
                    report.phase, report.profile = "proof", None
                    directory = pending.enter_context(staging_directory(proof.target, proof.verify))
                    proof.write(directory.source, jobs, outputs, provenance, report)
                failed = False
            finally:
                _keep_work(jobs, targets, failed=failed)

            def check_inputs() -> None:
                check_destinations(_protected(jobs), targets)
                if proof and proof.previous:
                    proof.previous.recheck()
                for item in batch.files.values():
                    item.verify()

            def check_outputs() -> None:
                verify_installed(manifests, outputs)

            report.profile, report.phase = None, "publish"
            publish({**outputs, **manifests}, check_inputs, check_outputs if verify else None, directory=directory)
            report.installed = [str(p) for p in (*outputs, *manifests)]
            if directory:
                report.installed.append(str(directory.target))
            report.results = dict.fromkeys(report.profiles, "ok")
        except (ValueError, OSError, BuildError) as exc:
            raise BuildError(f"[{report.profile or profile.name}] {exc}") from exc
    return results


def build_profile(
    profile: Profile,
    config_path: Path,
    formats: tuple[str, ...] = FORMATS,
    workdir: Path | None = None,
) -> BuildResult:
    config_file = InputFile.capture(config_path.absolute())
    return build_profiles([profile], config_file, load_config(config_file.path), formats, workdir)[0]
