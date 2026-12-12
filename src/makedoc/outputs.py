"""Check a build's destinations and install a complete set, manifests last."""

from __future__ import annotations

import fcntl
import os
import shutil
import sys
import tempfile
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .manifest import manifest_path
from .profile import Profile
from .report import Problem


def fresh_directory(path: Path, protected: Iterable[Path] = ()) -> Path:
    """Resolve parents first. Never follow a symlink in the final component."""
    if path.name in ("", ".", "..") or path.is_symlink() or path.exists():
        raise Problem("DIRECTORY_OCCUPIED", f"Choose a new directory. The destination is occupied: {path}")
    target = path.parent.resolve() / path.name
    for other in protected:
        resolved = other.resolve()
        if target == resolved or target in resolved.parents or resolved in target.parents:
            raise Problem("PATH_COLLISION", f"Directory overlaps an input or another destination: {target}")
    return target


def _rename_new(source: Path, target: Path) -> None:
    """A check followed by ordinary rename can overwrite a concurrent empty directory."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    src, dest = os.fsencode(source), os.fsencode(target)
    if sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        status = libc.renamex_np(src, dest, 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        status = libc.renameat2(-100, src, -100, dest, 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise OSError("This host lacks exclusive directory rename. Use macOS or Linux with renameat2.")
    if status:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(target))


@dataclass(frozen=True)
class NewDirectory:
    source: Path
    target: Path
    verify: Callable[[Path], None]

    def install(self) -> None:
        self.verify(self.source)
        original = self.source.stat()
        try:
            _rename_new(self.source, self.target)
            self.verify(self.target)
        except BaseException:
            if (not self.source.exists() and self.target.exists()
                    and os.path.samestat(original, self.target.lstat())):
                _rename_new(self.target, self.source)
            raise


@contextmanager
def staging_directory(target: Path, verify: Callable[[Path], None]) -> Iterator[NewDirectory]:
    target = fresh_directory(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".makedoc-", dir=target.parent) as scratch:
        source = Path(scratch) / "new"
        source.mkdir(mode=0o700)
        yield NewDirectory(source, target, verify)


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
            check_outputs: Callable[[], None] | None = None, *, directory: NewDirectory | None = None) -> None:
    """Lock each physical output directory once, in a consistent order across writers."""
    directories = {}
    parents = {p.parent for p in files}
    if directory:
        parents.add(directory.target.parent)
    for parent in parents:
        parent.mkdir(parents=True, exist_ok=True)
        stat = parent.stat()
        directories[stat.st_dev, stat.st_ino] = parent
    with ExitStack() as locks:
        for key in sorted(directories):
            fd = os.open(directories[key], os.O_RDONLY)
            locks.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX)
        _replace(files, check_inputs, check_outputs, directory)


def _replace(files: dict[Path, Path], check_inputs: Callable[[], None],
             check_outputs: Callable[[], None] | None, directory: NewDirectory | None = None) -> None:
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
        if directory:
            directory.install()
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
