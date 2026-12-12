"""Check a build's destinations and install a complete set, manifests last."""

from __future__ import annotations

import fcntl
import os
import shutil
import sys
import tempfile
import unicodedata
from collections.abc import Callable, Iterable
from contextlib import ExitStack
from pathlib import Path

from .manifest import manifest_path
from .profile import Profile


def _identities(path: Path) -> Iterable[str | tuple[int, int]]:
    name = os.path.normcase(str(path.resolve()))
    yield unicodedata.normalize("NFC", name).casefold() if sys.platform == "darwin" else name
    if path.exists():
        stat = path.stat()
        yield stat.st_dev, stat.st_ino


def destinations(profiles: list[Profile], formats: tuple[str, ...]) -> list[tuple[Path, str]]:
    paths = []
    for profile in profiles:
        for fmt in formats:
            paths.append((Path(getattr(profile, f"{fmt}_out")), f"{profile.name} {fmt}"))
        paths.append((manifest_path(profile), f"{profile.name} manifest"))
    return paths


def check_destinations(inputs: Iterable[Path], targets: Iterable[tuple[Path, str]]) -> None:
    owners = {}
    for path in inputs:
        for key in _identities(path):
            owners[key] = f"input {path}"
    for path, label in targets:
        for key in _identities(path):
            if key in owners:
                raise ValueError(f"Path collision: {label} ({path}) conflicts with {owners[key]}.")
            owners[key] = f"{label} ({path})"
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"Refusing to replace {label} at {path}: expected a regular file.")


def publish(files: dict[Path, Path], check_inputs: Callable[[], None],
            check_outputs: Callable[[], None] | None = None) -> None:
    """Lock each physical output directory once, in a consistent order across writers."""
    directories = {}
    for parent in {p.parent for p in files}:
        parent.mkdir(parents=True, exist_ok=True)
        stat = parent.stat()
        directories[stat.st_dev, stat.st_ino] = parent
    with ExitStack() as locks:
        for key in sorted(directories):
            fd = os.open(directories[key], os.O_RDONLY)
            locks.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX)
        _replace(files, check_inputs, check_outputs)


def _replace(files: dict[Path, Path], check_inputs: Callable[[], None],
             check_outputs: Callable[[], None] | None) -> None:
    """Prepare sibling copies before replacing any destination. Undo a failed replacement."""
    scratch: dict[Path, Path] = {}
    replaced: list[Path] = []
    recovery = set()
    try:
        for target, source in files.items():
            if target.parent not in scratch:
                scratch[target.parent] = Path(tempfile.mkdtemp(prefix=".makedoc-", dir=target.parent))
            folder = scratch[target.parent]
            shutil.copy2(source, folder / target.name)
            if target.exists():
                backup = folder / "previous"
                backup.mkdir(exist_ok=True)
                shutil.copy2(target, backup / target.name)
        check_inputs()
        for target in files:
            os.replace(scratch[target.parent] / target.name, target)
            replaced.append(target)
        if check_outputs:
            check_outputs()
    except BaseException:
        for target in reversed(replaced):
            backup = scratch[target.parent] / "previous" / target.name
            try:
                if backup.exists():
                    os.replace(backup, target)
                else:
                    target.unlink(missing_ok=True)
            except OSError:
                recovery.add(scratch[target.parent])
        if recovery:
            raise OSError("Rollback failed. Recover previous files from: " + ", ".join(map(str, recovery)))
        raise
    finally:
        for folder in set(scratch.values()) - recovery:
            shutil.rmtree(folder, ignore_errors=True)
