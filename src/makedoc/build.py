"""Resolve and stage the selected profiles before publishing any of their outputs."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

import yaml

from .csl import independent_parent
from .docx import normalize_docx
from .layout import render_layout
from .lint import check_sources, lint_tables
from .manifest import InputFile, manifest_path, manuscript_git, profile_inputs, write_manifest
from .outputs import check_destinations, destinations, publish
from .prepare import prepare_markdown, structure_metadata
from .profile import Profile
from .refs import load_bibliography_keys
from .report import collect_warnings, warn
from .verify import check_source_metadata, verify_installed, verify_outputs

PANDOC_FROM = "markdown+yaml_metadata_block+tex_math_dollars+tex_math_single_backslash"
PDF_ENGINE = "xelatex"
PDF_PASSES = 2  # the second pass settles line numbers and page references
FORMATS = ("pdf", "docx")
FONT_VARIABLES = {"main": "mainfont", "sans": "sansfont", "mono": "monofont", "math": "mathfont"}
FILTERS = Path(__file__).parent / "filters"
STRUCTURE_FILTER = FILTERS / "structure.lua"
UNICODE_FILTER = FILTERS / "unicode_fallback.lua"
FILTER_ERROR_PREFIX = "[makedoc-error] "
MISSING_CHARACTER_RE = re.compile(r"Missing character: There is no (\S+) \((U\+[0-9A-F]+)\)")
OVERFULL_RE = re.compile(r"^Overfull \\[hv]box \(([\d.]+)pt too (?:wide|high)\).*$", re.MULTILINE)


class BuildError(Exception):
    """A build failed for a reason the author can act on."""


@dataclass
class BuildResult:
    profile: Profile
    outputs: list[Path]
    manifest: Path
    warnings: list[str] = field(default_factory=list)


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


def _resolve(profile: Profile, work: Path) -> tuple[Path, list[str]]:
    """Parse the sources once and arrange them for the profile; both formats build from this."""
    prepared = work / "prepared.md"
    prepared.write_text(prepare_markdown(profile), encoding="utf-8")
    settings = work / "structure.yaml"
    settings.write_text(yaml.safe_dump(structure_metadata(profile), allow_unicode=True), encoding="utf-8")
    resolved = work / "resolved.json"
    warnings = _run_pandoc(
        [
            str(prepared),
            "--from", PANDOC_FROM,
            "--to", "json",
            f"--metadata-file={settings}",
            f"--lua-filter={STRUCTURE_FILTER}",
            "-o", str(resolved),
        ],
        "the document structure",
    )
    return resolved, warnings


def document_images(resolved: Path) -> list[Path]:
    """Local image files used by the resolved document, in order of first use."""
    found: list[Path] = []

    def visit(node: object) -> None:
        if isinstance(node, dict):
            if node.get("t") == "Image":
                path = Path(node["c"][2][0])
                if path.is_absolute() and path not in found:
                    found.append(path)
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(json.loads(resolved.read_text(encoding="utf-8")))
    return found


def _common_args(profile: Profile, resolved: Path) -> list[str]:
    args = [
        str(resolved),
        "--from", "json",
        "--citeproc",
        "--bibliography", profile.bibliography,
    ]
    if profile.csl:
        args += ["--csl", profile.csl]
    return args


def invisible_pngs(paths: list[Path]) -> list[Path]:
    """PNG files that xelatex embeds fully transparent: 16 bits per channel with alpha."""
    found = []
    for path in paths:
        if path.suffix.lower() != ".png" or not path.is_file():
            continue
        header = path.read_bytes()[:26]
        if header[:8] == b"\x89PNG\r\n\x1a\n" and header[24] == 16 and header[25] in (4, 6):
            found.append(path)
    return found


def _overflow_warnings(log: str) -> list[str]:
    return list(dict.fromkeys(
        f"{match[0].strip()} (see latex/input.log with --workdir)"
        for match in OVERFULL_RE.finditer(log) if float(match[1]) > 1
    ))


def _build_pdf(profile: Profile, resolved: Path, work: Path) -> tuple[Path, list[str]]:
    bad = invisible_pngs(document_images(resolved))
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
    args = _common_args(profile, resolved) + [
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

    warnings: list[str] = []
    for _ in range(PDF_PASSES):
        warnings = _run_pandoc(args, "PDF")
    log = (latex_dir / "input.log").read_text(encoding="utf-8", errors="replace")
    warnings.extend(_overflow_warnings(log))

    missing = sorted({m.group(1) + " " + m.group(2) for w in warnings if (m := MISSING_CHARACTER_RE.search(w))})
    if missing:
        raise BuildError(
            "The PDF font has no glyph for these characters, so they would be absent from the PDF: "
            + ", ".join(missing)
            + ". In body text, write them as TeX math (for example $\\le$) or set `fonts.main` "
            "to a font that has them. In a code span, set `fonts.mono` or remove them."
        )
    return staged, warnings


def _with_raster_images(resolved: Path, work: Path) -> Path:
    """Word cannot display PDF images, so give the DOCX a 300 dpi PNG of each one."""
    document = json.loads(resolved.read_text(encoding="utf-8"))
    converted: dict[str, str] = {}

    def visit(node: object) -> None:
        if isinstance(node, dict):
            if node.get("t") == "Image" and node["c"][2][0].lower().endswith(".pdf"):
                source = node["c"][2][0]
                if source not in converted:
                    converted[source] = _rasterize(Path(source), work / "raster" / str(len(converted)))
                node["c"][2][0] = converted[source]
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(document)
    if not converted:
        return resolved
    target = work / "resolved_docx.json"
    target.write_text(json.dumps(document), encoding="utf-8")
    return target


def _rasterize(source: Path, stem: Path) -> str:
    if not shutil.which("pdftoppm"):
        warn(f"pdftoppm (Poppler) is not installed, so {source.name} stays a PDF image, which Word "
             "cannot display. Install Poppler or supply a PNG.")
        return str(source)
    stem.parent.mkdir(exist_ok=True)
    proc = subprocess.run(
        ["pdftoppm", "-png", "-r", "300", "-singlefile", str(source), str(stem)],
        capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        raise BuildError(f"Could not convert {source} to PNG for the DOCX:\n{proc.stderr.strip()}")
    return f"{stem}.png"


def _build_docx(profile: Profile, resolved: Path, work: Path) -> tuple[Path, list[str]]:
    staged = work / "out.docx"
    resolved = _with_raster_images(resolved, work)
    warnings = _run_pandoc(_common_args(profile, resolved) + ["-o", str(staged)], "DOCX")
    normalize_docx(staged, profile)
    return staged, warnings


@dataclass
class _Job:
    profile: Profile
    work: Path
    keep: Path | None
    inputs: list[InputFile]
    warnings: list[str]
    tex_files: set[Path] = field(default_factory=set)


def _style_inputs(style: Path, inputs: list[InputFile], strict: bool) -> list[str]:
    seen = {style.resolve()}
    while parent := independent_parent(style):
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
        inputs.append(InputFile.capture(style))
    return []


def _parsed_citations(document: dict) -> set[str]:
    keys = set()

    def visit(node: object) -> None:
        if isinstance(node, dict):
            if node.get("t") == "Cite":
                keys.update(item["citationId"] for item in node["c"][0])
            for value in node.values():
                visit(value)
        elif isinstance(node, list):
            for child in node:
                visit(child)

    visit(document)
    return keys - {"*"}


def _prepare(profile: Profile, config: InputFile, work: Path, keep: Path | None, *,
             strict: bool, verify: bool, anonymous: bool) -> _Job:
    work.mkdir()
    if anonymous and profile.author_metadata:
        raise BuildError("Anonymous submission: remove author_metadata from this profile.")
    paths = profile_inputs(profile)
    if verify:
        paths.extend(Path(path) for path in profile.lint_sources)
    inputs = [config, *(InputFile.capture(path) for path in dict.fromkeys(paths))]
    style_warnings = _style_inputs(Path(profile.csl), inputs, strict) if profile.csl else []
    if not verify:
        load_bibliography_keys(Path(profile.bibliography))
        problems = lint_tables([Path(path) for path in profile.manuscript_sources])
        if problems:
            raise BuildError("\n".join(f"{e.source}:{e.line}: {e.message}" for e in problems))
    resolved, warnings = _resolve(profile, work)
    warnings.extend(style_warnings)
    if verify:
        document = json.loads(resolved.read_bytes())
        if anonymous:
            check_source_metadata(document["meta"])
        errors, _ = check_sources(profile, _parsed_citations(document))
        if errors:
            raise BuildError("\n".join(errors))
    inputs.extend(InputFile.capture(path) for path in document_images(resolved))
    return _Job(profile, work, keep, inputs, warnings)


def _record_tex_inputs(job: _Job, started: int) -> None:
    recorder = job.work / "latex/input.fls"
    if not recorder.is_file():
        return
    trees = subprocess.run(["kpsewhich", "--expand-path=$TEXMF"], capture_output=True, text=True)
    texmf = [Path(root).resolve() for root in trees.stdout.strip().split(os.pathsep) if root]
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
        if any(resolved.is_relative_to(root) for root in texmf):
            continue
        item = InputFile.capture(path)
        if item.changed_ns >= started:
            raise BuildError(f"TeX input changed during build: {path}. Rebuild from the saved sources.")
        job.inputs.append(item)
        known.add(path)


def _render(job: _Job, formats: tuple[str, ...], started: int) -> dict[Path, Path]:
    outputs = {}
    resolved = job.work / "resolved.json"
    with collect_warnings() as warnings:
        for fmt in formats:
            if fmt == "pdf":
                if job.keep:
                    (job.keep / "latex").mkdir(parents=True, exist_ok=True)
                staged, messages = _build_pdf(job.profile, resolved, job.work)
                _record_tex_inputs(job, started)
            else:
                staged, messages = _build_docx(job.profile, resolved, job.work)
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
    config: InputFile,
    formats: tuple[str, ...] = FORMATS,
    workdir: Path | None = None,
    *,
    strict: bool = False,
    verify: bool = False,
    anonymous: bool = False,
) -> list[BuildResult]:
    """Render privately, then install the selected outputs and their receipts as one set."""
    if anonymous and not verify:
        raise BuildError("Use verify --anonymous to check the submission metadata.")
    if verify:
        formats, strict = FORMATS, True
    require_tools(formats)
    started = time.time_ns()
    targets = destinations(profiles, formats)
    git = manuscript_git(config.path)
    results = []
    outputs = {}
    manifests = {}
    jobs = []
    profile = profiles[0]
    with tempfile.TemporaryDirectory(prefix="makedoc-") as temp:
        try:
            check_destinations([config.path], targets)
            for index, profile in enumerate(profiles):
                keep = workdir
                if keep and len(profiles) > 1:
                    if Path(profile.name).name != profile.name or profile.name == "..":
                        raise BuildError(f"Unsafe work directory name for profile {profile.name!r}.")
                    keep = keep / profile.name
                jobs.append(_prepare(profile, config, Path(temp) / str(index), keep,
                                     strict=strict, verify=verify, anonymous=anonymous))
            check_destinations(_protected(jobs), targets)
            failed = True
            try:
                for job in jobs:
                    profile = job.profile
                    staged = _render(job, formats, started)
                    if strict and job.warnings:
                        details = "\n".join(f"warning [{profile.name}]: {w}" for w in job.warnings)
                        raise BuildError(f"{len(job.warnings)} warning(s) with --strict\n{details}")
                    target = manifest_path(profile)
                    manifest = job.work / "manifest.json"
                    verification = verify_outputs(staged, anonymous) if verify else None
                    write_manifest(manifest, profile, git, job.inputs, staged, job.warnings, verification)
                    outputs.update(staged)
                    manifests[target] = manifest
                    results.append(BuildResult(profile, list(staged), target, job.warnings))
                failed = False
            finally:
                _keep_work(jobs, targets, failed=failed)

            def check_inputs() -> None:
                check_destinations(_protected(jobs), targets)
                for job in jobs:
                    for item in job.inputs:
                        item.verify()

            def check_outputs() -> None:
                verify_installed(manifests, outputs)

            publish({**outputs, **manifests}, check_inputs, check_outputs if verify else None)
        except (ValueError, OSError, BuildError) as exc:
            raise BuildError(f"[{profile.name}] {exc}") from exc
    return results


def build_profile(
    profile: Profile,
    config_path: Path,
    formats: tuple[str, ...] = FORMATS,
    workdir: Path | None = None,
) -> BuildResult:
    return build_profiles([profile], InputFile.capture(config_path.resolve()), formats, workdir)[0]
