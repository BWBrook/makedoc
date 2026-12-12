"""Record what a build used and produced."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .profile import Profile, profile_names, resolve_profile


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_record(path: Path, *, destination: Path | None = None) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"Expected a file: {path}")
    return {
        "path": str(destination or path),
        "exists": True,
        "size_bytes": path.stat().st_size,
        "sha256": sha256_file(path),
    }


@dataclass(frozen=True)
class InputFile:
    path: Path
    record: dict[str, Any]
    changed_ns: int

    @classmethod
    def capture(cls, path: Path) -> InputFile:
        changed = path.stat().st_ctime_ns
        return cls(path, file_record(path), changed)

    def verify(self) -> None:
        if (not self.path.is_file() or self.path.stat().st_ctime_ns != self.changed_ns
                or sha256_file(self.path) != self.record["sha256"]):
            raise ValueError(f"Input changed during build: {self.path}. Rebuild from the saved sources.")


def profile_inputs(profile: Profile) -> list[Path]:
    return [Path(value) for value in (
        *profile.manuscript_sources, profile.author_metadata, profile.bibliography, profile.csl
    ) if value]


def _first_line(command: list[str], cwd: Path | None = None) -> str:
    try:
        proc = subprocess.run(command, check=False, capture_output=True, text=True, cwd=cwd)
    except OSError:
        return ""
    if proc.returncode != 0:
        return ""
    lines = (proc.stdout or proc.stderr).splitlines()
    return lines[0].strip() if lines else ""


def _installed_commit() -> str | None:
    """The git commit makedoc was installed from, when the installer recorded one (PEP 610)."""
    try:
        record = importlib.metadata.distribution("makedoc").read_text("direct_url.json")
        return json.loads(record or "{}").get("vcs_info", {}).get("commit_id")
    except (importlib.metadata.PackageNotFoundError, ValueError, AttributeError):
        return None


def _build_products(config_path: Path, config: dict, selected: list[Profile]) -> set[Path]:
    """Every file a build of any profile in this config writes."""
    products: set[Path] = set()
    known = {profile.name: profile for profile in selected}
    for name in profile_names(config):
        try:
            profile = known.get(name) or resolve_profile(config, name, config_path=config_path)
        except ValueError:
            continue
        products.update((Path(profile.pdf_out), Path(profile.docx_out), manifest_path(profile)))
    return products


def manuscript_git(config_path: Path, config: dict, selected: list[Profile]) -> dict[str, Any] | None:
    """The manuscript repository's commit, and whether anything but build products has changed."""
    repo = config_path.resolve().parent
    sha = _first_line(["git", "rev-parse", "HEAD"], cwd=repo)
    top = _first_line(["git", "rev-parse", "--show-toplevel"], cwd=repo)
    if not sha or not top:
        return None
    proc = subprocess.run(["git", "status", "--porcelain", "-z", "--untracked-files=all"],
                          check=False, capture_output=True, text=True, cwd=repo)
    if proc.returncode:
        raise ValueError(f"Could not determine manuscript Git status: {proc.stderr.strip()}")
    products = _build_products(config_path, config, selected)
    entries = iter(proc.stdout.split("\0"))
    dirty = False
    for entry in entries:
        if not entry:
            continue
        if entry[0] in "RC":
            next(entries, None)  # The path it was renamed or copied from.
        if (Path(top) / entry[3:]).resolve() not in products:
            dirty = True
    return {"sha": sha, "dirty": dirty}


def manifest_path(profile: Profile) -> Path:
    return Path(profile.output_dir) / f"{profile.output_stem}_build_manifest.json"


def build_provenance(config_path: Path, config: dict, profiles: list[Profile]) -> dict[str, Any]:
    """All profiles in the command use the same repository state and toolchain."""
    return {
        "makedoc_version": __version__,
        "makedoc_commit": _installed_commit(),
        "manuscript_git": manuscript_git(config_path, config, profiles),
        "pandoc_data": "isolated",
        "tool_versions": {
            "pandoc": _first_line(["pandoc", "--version"]),
            "xelatex": _first_line(["xelatex", "--version"]),
            "pdftoppm": _first_line(["pdftoppm", "-v"]),
            "python": sys.version.split()[0],
        },
    }


def write_manifest(
    target: Path,
    profile: Profile,
    provenance: dict[str, Any],
    inputs: list[InputFile],
    outputs: dict[Path, Path],
    warnings: list[str],
    verification: dict | None = None,
    measurements: dict | None = None,
) -> None:
    manifest = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **provenance,
        "profile": profile.to_dict(),
        "inputs": [item.record for item in inputs],
        "outputs": [file_record(staged, destination=dest) for dest, staged in outputs.items()],
        "warnings": warnings,
    }
    if verification is not None:
        manifest["verification"] = verification
    if measurements:
        manifest["measurements"] = measurements
    target.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
