"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import shlex
import shutil
import subprocess
import sys
from functools import cache
from importlib import resources
from pathlib import Path
from types import SimpleNamespace

import yaml

from . import __version__, csl
from .build import FORMATS, PDF_ENGINE, BuildError, build_profiles, check_resolved
from .lint import check_sources
from .manifest import InputFile, profile_inputs
from .outputs import check_destinations, destinations
from .packet import pack, packets, select_packet
from .profile import Profile, load_config, load_profile, profile_names, resolve_profile
from .refs import load_bibliography_keys
from .report import Finding, Problem, Report
from .validate import validate_profiles

DEFAULT_CONFIG = "settings/build.yaml"
REQUIRED_TEX_PACKAGES = (
    "fontspec", "unicode-math", "geometry", "lineno", "etoolbox", "needspace", "newunicodechar",
)
INSTALL_HINTS = {
    "darwin": "brew install pandoc texlive poppler",
    "linux": (
        "sudo apt-get install pandoc texlive-xetex texlive-latex-extra "
        "texlive-fonts-recommended lmodern poppler-utils"
    ),
}


def _add_selection(parser: argparse.ArgumentParser, *, packet: bool = False) -> None:
    parser.add_argument(
        "-c", "--config", default=DEFAULT_CONFIG,
        help=f"build profile YAML (default: {DEFAULT_CONFIG})",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "-p", "--profile", action="append", default=[],
        help="profile to act on; repeatable (default: the config's default_profile)",
    )
    group.add_argument("--all", action="store_true", help="act on every profile in the config")
    if packet:
        group.add_argument("--packet", metavar="NAME", help="verify the declared files and audience in a new proof")


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="makedoc", description=__doc__.strip() and
                                  "Build journal-ready PDF and DOCX manuscripts from Markdown.")
    top.add_argument("--version", action="version", version=f"makedoc {__version__}")
    sub = top.add_subparsers(dest="command", required=True, metavar="command")

    build = sub.add_parser("build", help="build PDF and DOCX for the selected profiles")
    verify = sub.add_parser("verify", help="check sources, build strictly and verify both submission files")
    for action in (build, verify):
        _add_selection(action, packet=action is verify)
        action.add_argument("--json", action="store_true", help="write a single JSON command report")
        action.add_argument(
            "--workdir", help="keep intermediate files (prepared.md, layout.tex, LaTeX logs) here"
        )
        action.set_defaults(func=cmd_build)
    build.add_argument("--pdf", action="store_true", help="build only the PDF")
    build.add_argument("--docx", action="store_true", help="build only the DOCX")
    build.add_argument("--strict", action="store_true", help="treat warnings as errors")
    build.set_defaults(anonymous=False)
    verify.set_defaults(pdf=True, docx=True, strict=True)
    verify.add_argument("--proof", metavar="DIR", help="write a private offline proof in a new directory")
    verify.add_argument("--against", metavar="DIR", help="compare a new proof with this intact previous proof")
    verify.add_argument("--render-docx", action="store_true", help="include a LibreOffice PDF preview in --proof")
    verify.add_argument("--thumbnails", action="store_true", help="include page thumbnails in --proof")
    verify.add_argument(
        "--anonymous", action="store_true",
        help="check profiles, sources, PDF and Word files for common identity clues",
    )

    handoff = sub.add_parser("pack", help="copy one named packet from an intact private proof without rebuilding")
    handoff.add_argument("packet_name", metavar="NAME", help="name used with verify --packet")
    handoff.add_argument("--from", dest="source", metavar="PROOF", required=True, help="private proof directory")
    handoff.add_argument("--out", metavar="DIR", required=True, help="new directory for the selected files")
    handoff.add_argument("--json", action="store_true", help="write one JSON report including the selected hashes")
    handoff.set_defaults(func=cmd_pack)

    check = sub.add_parser(
        "check", help="validate the config, lint the sources and audit citations (no build)"
    )
    _add_selection(check)
    check.add_argument("--resolved", action="store_true",
                       help="parse with Pandoc and check manuscript structure and figures without writing outputs")
    check.add_argument("--json", action="store_true", help="write a single JSON command report")
    check.set_defaults(func=cmd_check)

    profiles = sub.add_parser("profiles", help="list the profiles in a config")
    profiles.add_argument("-c", "--config", default=DEFAULT_CONFIG)
    profiles.set_defaults(func=cmd_profiles)

    show = sub.add_parser("show", help="print a profile with every path and default resolved")
    _add_selection(show)
    show.add_argument("--origins", action="store_true", help="explain defaults, YAML merges and overrides")
    show.set_defaults(func=cmd_show)

    init = sub.add_parser("init", help="write a starter manuscript layout into a directory")
    init.add_argument("directory", nargs="?", default=".", help="target directory (default: .)")
    init.set_defaults(func=cmd_init)

    doctor = sub.add_parser("doctor", help="check that Pandoc, xelatex and LaTeX packages are present")
    _add_selection(doctor)
    doctor.add_argument("--render-docx", action="store_true", help="require an optional LibreOffice preview renderer")
    doctor.set_defaults(func=cmd_doctor)

    csl_parser = sub.add_parser("csl", help="find or download a citation style by journal name")
    csl_sub = csl_parser.add_subparsers(dest="csl_command", required=True, metavar="action")
    for name, func, text in (
        ("search", cmd_csl_search, "list matching styles, local and from the Zotero repository"),
        ("fetch", cmd_csl_fetch, "resolve an exact journal match or a chosen style ID"),
    ):
        action = csl_sub.add_parser(name, help=text)
        action.add_argument("journal", help="journal name, for example 'Ecology Letters'")
        action.add_argument(
            "-c", "--config", default=DEFAULT_CONFIG,
            help="if this config exists, also search its default profile's csl_search_dirs",
        )
        action.add_argument(
            "--dir", action="append", default=[], dest="search_dir",
            help="directory to search for local *.csl files; repeatable (default: ./csl)",
        )
        if name == "fetch":
            action.add_argument("--style-id", help="choose an exact style ID from csl search")
            action.add_argument("--dest", default="csl", help="download directory (default: ./csl)")
            action.add_argument(
                "--force", action="store_true",
                help="download from the repository even if a local copy exists, replacing the destination",
            )
        action.set_defaults(func=func)
    return top


def _selected_profiles(args: argparse.Namespace, config_path: Path) -> tuple[dict, list[Profile]]:
    config = load_config(config_path, origins=getattr(args, "origins", False))
    names = profile_names(config) if args.all else list(dict.fromkeys(args.profile))
    if getattr(args, "packet", None) is not None:
        args.selection = select_packet(config, args.packet, args.anonymous)
        args.anonymous = args.report.anonymous = args.selection.anonymous
        names = args.selection.profiles
        if not args.proof:
            raise Problem("PACKET_SELECTION", "--packet requires --proof with a new destination.")
    if args.command == "show":
        return config, [resolve_profile(config, name, config_path=config_path) for name in names or [None]]
    args.report.select(names or [str(config.get("default_profile", ""))])
    profiles, problems = validate_profiles(config, config_path, names)
    for problem in problems:
        args.report.add(Finding("CONFIG_ERROR", problem, "config"))
        if not getattr(args, "json", False) and not args.report.anonymous:
            print(f"config: {problem}", file=sys.stderr)
    if problems and args.report.anonymous and not args.json:
        print("config: Check profile settings and file paths privately with makedoc check.", file=sys.stderr)
    return config, [] if problems else profiles


def cmd_build(args: argparse.Namespace) -> int:
    config_file = InputFile.capture(Path(args.config).absolute())
    config, profiles = _selected_profiles(args, config_file.path)
    if not profiles:
        return 1
    formats = tuple(fmt for fmt in FORMATS if getattr(args, fmt)) or FORMATS
    workdir = Path(args.workdir) if args.workdir else None
    verifying = args.command == "verify"
    proof = None
    if verifying and not args.proof:
        for option in ("against", "render_docx", "thumbnails"):
            if getattr(args, option):
                raise ValueError(f"--{option.replace('_', '-')} requires --proof with a new destination.")
    if verifying and args.proof:
        from .proof import Proof
        from .receipt import load_snapshot

        proof = Proof(Path(args.proof), previous=load_snapshot(Path(args.against)) if args.against else None,
                      render_docx=args.render_docx, thumbnails=args.thumbnails, packet=getattr(args, "selection", None))
    for result in build_profiles(profiles, config_file, config, formats, workdir, strict=args.strict,
                                 verify=verifying, anonymous=args.anonymous, report=args.report, proof=proof):
        if args.json:
            continue
        profile = result.profile
        for warning in result.warnings:
            print(f"warning [{profile.name}]: {warning}", file=sys.stderr)
        for output in result.outputs:
            print(f"[{profile.name}] wrote {output.name if args.anonymous else output}")
        _print_budget(profile.name, result.measurements)
        for keys in result.measurements.get("citations", {}).get("shared_dois", []):
            if args.anonymous:
                print(f"[{profile.name}] Check for a shared DOI in the private bibliography.")
            else:
                print(f"[{profile.name}] Check for a shared DOI in " + ", ".join(keys))
        for review in result.measurements.get("table_reviews", []):
            print(f"[{profile.name}] {review}")
        if limit := profile.limits.max_pdf_pages:
            count = result.measurements["pdf_pages"]
            status = str(count) if count is not None else "not measured (DOCX only)"
            print(f"[{profile.name}] PDF pages: {status}, maximum {limit}")
        if verifying:
            for fmt, counts in result.measurements["coverage"].items():
                print(f"[{profile.name}] {fmt.upper()} observations  {counts['confirmed']} confirmed, "
                      f"{counts['needs_inspection']} to inspect, {counts['not_run']} not run")
            extra = " and common identity clues" if args.anonymous else ""
            print(f"[{profile.name}] verified sources, PDF, DOCX, links, SHA-256{extra}")
    if proof and not args.json:
        print(f"Private proof  {Path(args.proof) / 'index.html'}")
        print(f"File fingerprint  {args.report.proof['fingerprint']}")
        if proof.packet:
            print(f"Packet {proof.packet.name}  " + ", ".join(args.report.proof["delivery"]))
            print("Read these copies before sharing. Inspect identity clues yourself." if proof.packet.anonymous
                  else "Read these copies before sharing.")
            destination = Path("handoff") / proof.target.name
            if proof.target in (destination.absolute(), destination.parent.absolute()):
                destination = Path(f"{proof.packet.name}-files")
            print("After reading, export to a new folder with")
            print(shlex.join(["makedoc", "pack", proof.packet.name, "--from", args.proof,
                              "--out", str(destination)]))
        if proof.previous:
            print(f"Comparison  {args.report.proof['changes']} differences against "
                  f"{proof.previous.receipt['fingerprint'][:12]}")
    return 0


def _print_budget(name: str, measurements: dict) -> None:
    if "abstract_words" in measurements:
        print(f"[{name}] Abstract: {measurements['abstract_words']} words by makedoc's count "
              "(excludes headings, notes, code, maths, captions, tables and citations).")


def cmd_check(args: argparse.Namespace) -> int:
    path = Path(args.config).absolute()
    config_file = InputFile.capture(path) if args.resolved else None
    config, profiles = _selected_profiles(args, path)
    if not profiles:
        return 1
    check_destinations([path, *(p for profile in profiles for p in profile_inputs(profile)),
                        *(Path(p) for profile in profiles for p in profile.lint_sources)],
                       destinations(profiles, FORMATS))
    report = args.report
    if config_file:
        check_resolved(profiles, config_file, config, report)
        if not args.json:
            for item in report.findings:
                print(f"[{item.profile}] {item.code}  {item}", file=sys.stderr)
            for name, values in report.measurements.items():
                _print_budget(name, values)
                if "figures" not in values:
                    continue
                print(f"[{name}] Figures: {values['figures']}, local images: {values['local_images']}, "
                      f"citation keys: {values['citation_keys']}. PDF pages not measured.")
        return int(any(f.severity == "error" for f in report.findings))
    report.phase = "source"
    bibliography = cache(load_bibliography_keys)
    for profile in profiles:
        report.profile = profile.name
        try:
            messages, summary = check_sources(profile, bibliography(Path(profile.bibliography)))
        except (ValueError, OSError) as exc:
            report.failure(exc)
            if not args.json:
                print(f"error: [{profile.name}] {exc}", file=sys.stderr)
            continue
        for message in messages:
            report.add(message)
            if not args.json:
                print(message, file=sys.stderr)
        if not messages:
            report.results[profile.name] = "ok"
        if not args.json:
            print(summary)
    return int(bool(report.findings))


def cmd_pack(args: argparse.Namespace) -> int:
    pack(args.packet_name, Path(args.source), Path(args.out), args.report)
    if not args.json:
        info = args.report.proof
        git = info["manuscript_git"]
        revision = (git["sha"] + (" (local changes)" if git["dirty"] else "")) if git else "No Git revision"
        print(f"Packet {info['packet']}  {info['created_at_utc']}")
        print(f"Source  {revision}")
        print(f"Inputs  {info['input_sha256']}")
        print(f"File fingerprint  {info['fingerprint']}")
        for item, path in zip(info["delivery"], args.report.installed, strict=True):
            print(f"{item['sha256']}  {path}")
        print("Copied the selected proof. Review and submission remain with you.")
    return 0


def cmd_profiles(args: argparse.Namespace) -> int:
    config = load_config(Path(args.config))
    default = config.get("default_profile")
    for name, raw in (config.get("profiles") or {}).items():
        marker = "*" if name == default else " "
        description = raw.get("description", "") if isinstance(raw, dict) else ""
        print(f"{marker} {name}  {description}".rstrip())
    for name, packet in packets(config).items():
        audience = "anonymous" if packet.anonymous else "author details permitted"
        art = ["figures from " + p for p in packet.figures_from]
        print(f"Packet {name} ({audience})  " + ", ".join([*(file.export for file in packet.files), *art]))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    config, profiles = _selected_profiles(args, Path(args.config))
    data = {profile.name: profile.to_dict() for profile in profiles}
    if args.origins:
        for name, values in data.items():
            raw = config["profiles"][name]
            origins = {}
            for key, value in values.items():
                fallback = "derived" if key in ("name", "pdf_out", "docx_out", "resource_paths") else "default"
                origins[key] = raw.origins.get(key, fallback)
                if isinstance(value, dict):
                    nested = getattr(raw.get(key), "origins", {})
                    for part in value:
                        source = nested.get(part, "default")
                        if source == "profile" and origins[key] in ("merge", "override"):
                            source = origins[key]
                        if key == "review_markup" and isinstance(raw.get(key), bool):
                            source = origins[key]
                        origins[f"{key}.{part}"] = source
            values["_origins"] = origins
    print(yaml.safe_dump(data, sort_keys=False).strip())
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.directory)
    template = resources.files("makedoc") / "template"
    written = []
    with resources.as_file(template) as source_root:
        files = [path for path in sorted(source_root.rglob("*")) if path.is_file() and not path.name.startswith(".")]
        clashes = []
        for path in files:
            relative = path.relative_to(source_root)
            candidate = target / relative
            folders = (target / part for part in reversed(relative.parents))
            if any(folder.is_symlink() or (folder.exists() and not folder.is_dir()) for folder in folders):
                clashes.append(path)
            elif candidate.exists() or candidate.is_symlink():
                clashes.append(path)
        if clashes:
            names = ", ".join(str(path.relative_to(source_root)) for path in clashes)
            print(f"error: refusing to overwrite existing files in {target}: {names}", file=sys.stderr)
            return 1
        for path in files:
            destination = target / path.relative_to(source_root)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with path.open("rb") as src, destination.open("xb") as dst:
                shutil.copyfileobj(src, dst)
            written.append(destination)
    ignore = target / ".gitignore"
    if not ignore.exists() and not ignore.is_symlink():
        with ignore.open("x", encoding="utf-8") as handle:
            handle.write("# Private makedoc output\n/build/\n/proofs/\n/handoff/\n")
        written.append(ignore)
    else:
        print("Kept the existing .gitignore. Keep build/, proofs/ and handoff/ private.")
    for path in written:
        print(f"wrote {path}")
    if target != Path("."):
        print(f"cd {shlex.quote(str(target))}")
    print("makedoc check --all --resolved")
    print("makedoc verify --packet review --proof proofs/r1")
    print("Open proofs/r1/index.html to read the copies and check the delivery list.")
    return 0


def _kpsewhich(name: str) -> bool:
    try:
        proc = subprocess.run(["kpsewhich", name], capture_output=True, text=True, check=False)
    except OSError:
        return False
    return bool(proc.stdout.strip())


def _check_fonts(profiles: list[Profile]) -> list[str]:
    fonts = {font for p in profiles for font in p.fonts.values()}
    if not fonts:
        return []
    if not shutil.which("fc-list"):
        print("unchecked fonts (install fontconfig to check declared font families)")
        return []
    families = subprocess.run(["fc-list", "--format=%{family}\n%{fullname}\n%{postscriptname}\n"],
                              capture_output=True, text=True, check=False)
    available = {f.strip().casefold() for line in families.stdout.splitlines() for f in line.split(",")}
    missing = []
    for font in sorted(fonts):
        if font.casefold() in available:
            print(f"ok       font {font}")
        else:
            print(f"MISSING  font {font} in fontconfig. Check the family name with fc-list.")
            missing.append(font)
    return missing


def cmd_doctor(args: argparse.Namespace) -> int:
    missing: list[str] = []
    for tool in ("pandoc", PDF_ENGINE):
        path = shutil.which(tool)
        if path:
            first = subprocess.run([tool, "--version"], capture_output=True, text=True, check=False)
            print(f"ok       {tool}: {(first.stdout.splitlines() or [''])[0]}")
        else:
            print(f"MISSING  {tool}")
            missing.append(tool)
    for package in REQUIRED_TEX_PACKAGES:
        if _kpsewhich(f"{package}.sty"):
            print(f"ok       LaTeX package {package}")
        else:
            print(f"MISSING  LaTeX package {package}")
            missing.append(package)
    need_converter = False
    if args.profile or args.all:
        path = Path(args.config).absolute()
        config_file = InputFile.capture(path)
        config, profiles = _selected_profiles(args, path)
        if not profiles:
            return 1
        if not missing:
            report = Report("check")
            report.select([p.name for p in profiles])
            check_resolved(profiles, config_file, config, report)
            for item in report.findings:
                print(f"[{item.profile}] {item.code}  {item}", file=sys.stderr)
            if report.findings:
                return 1
            need_converter = any(data["pdf_images"] for data in report.measurements.values())
        missing.extend(_check_fonts(profiles))
    if shutil.which("pdftoppm"):
        print("ok       pdftoppm (Poppler)")
    elif need_converter:
        print("MISSING  pdftoppm for the selected PDF images")
        missing.append("pdftoppm")
    else:
        print("optional pdftoppm (Poppler): needed only to show PDF figures in the DOCX")
    if shutil.which("soffice") or shutil.which("libreoffice"):
        print("ok       LibreOffice (optional DOCX preview)")
    elif args.render_docx:
        print("MISSING  LibreOffice. Install it and put soffice on PATH.")
        missing.append("LibreOffice")
    else:
        print("optional LibreOffice for DOCX previews")
    if missing:
        platform = "darwin" if sys.platform == "darwin" else "linux"
        print(f"\nInstall hint: {INSTALL_HINTS[platform]}")
        return 1
    print("\nAll required tools are present.")
    return 0


def _csl_args(args: argparse.Namespace, **extra: object) -> SimpleNamespace:
    cache = Path.home() / ".cache" / "makedoc" / "zotero_styles.json"
    search_dirs = list(args.search_dir) or ["csl"]
    if Path(args.config).is_file():
        search_dirs += load_profile(Path(args.config)).csl_search_dirs
    return SimpleNamespace(
        journal=args.journal,
        search_dir=list(dict.fromkeys(search_dirs)),
        max_results=8,
        cache_file=str(cache),
        cache_ttl_hours=24.0,
        **extra,
    )


def cmd_csl_search(args: argparse.Namespace) -> int:
    return csl.cmd_search(_csl_args(args))


def cmd_csl_fetch(args: argparse.Namespace) -> int:
    return csl.cmd_source(
        _csl_args(args, dest_dir=args.dest, style_id=args.style_id, force=args.force)
    )


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    # A malformed packet configuration might include private values even before
    # the audience can be read. Suppress them until the selection has resolved.
    private = getattr(args, "anonymous", False) or getattr(args, "packet", None) is not None
    args.report = report = Report(args.command, anonymous=private)
    machine = getattr(args, "json", False)
    try:
        status = args.func(args)
    except (BuildError, OSError, ValueError, yaml.YAMLError) as exc:
        report.failure(exc)
        if not machine:
            if report.anonymous:
                for item in report.payload(1)["findings"]:
                    label = item["profile"] or item["phase"]
                    line = f" line {item['line']}" if item["line"] else ""
                    print(f"error [{label}{line}] {item['code']}: {item['message']} {item['remedy']}".strip(),
                          file=sys.stderr)
            else:
                print(f"error: {exc}", file=sys.stderr)
        status = 1
    if machine:
        if args.command == "check":
            if report.phase != "resolve":
                report.not_run.append("resolve")
            report.not_run.extend(["render", "publish"])
        elif args.command == "pack":
            phases = ["receipt", "copy", "publish"]
            if status:
                report.not_run.extend(phases[phases.index(report.phase) + 1:])
        elif status:
            phases = ["config", "resolve", "render", *(["proof"] if getattr(args, "proof", None) else []), "publish"]
            report.not_run.extend(phases[phases.index(report.phase) + 1:])
        print(json.dumps(report.payload(status), ensure_ascii=False))
    return status
