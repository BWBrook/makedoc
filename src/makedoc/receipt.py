"""A private, versioned proof. Checksums bind the copies to a trusted local receipt."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .manifest import sha256_file
from .packet import delivery
from .report import Problem
from .schema import LEGENDS_ONLY

SCHEMA = 1
MEMBER = re.compile(r"files/[0-9]+-[A-Za-z0-9_-]+\.(?:pdf|docx|png|jpe?g|tiff?|eps)")
SUPPORT = re.compile(r"index\.html|details\.json|(?:media|previews)/[A-Za-z0-9_-]+\.(?:png|jpg|pdf)")
HEX = re.compile("[a-f0-9]{64}")


def fingerprint(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest()


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")


def record(root: Path, path: Path) -> dict:
    return {"path": path.relative_to(root).as_posix(), "size_bytes": path.stat().st_size,
            "sha256": sha256_file(path)}


def copy_member(root: Path, relative: str, source: Path, expected: str) -> dict:
    if not MEMBER.fullmatch(relative):
        raise Problem("PROOF_PATH", "Invalid proof member path.")
    path = root / relative
    path.parent.mkdir(mode=0o700, exist_ok=True)
    with source.open("rb") as src, path.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    result = record(root, path)
    if result["sha256"] != expected:
        raise Problem("PROOF_CHANGED", "A copy differs from its verified input. No proof installed.")
    return result


def seal(root: Path, receipt: dict) -> str:
    """Bind even the private index and previews. The digest field excludes itself."""
    files = {r["path"] for r in receipt["files"]}
    support = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.relative_to(root).as_posix() not in files:
            support.append(record(root, path))
    receipt["support"] = support
    receipt["receipt_sha256"] = fingerprint(receipt)
    write_json(root / "receipt.json", receipt)
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            path.chmod(0o400)
    return receipt["receipt_sha256"]


def _unique(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise Problem("PROOF_INVALID", "The proof contains a repeated JSON field.")
        result[key] = value
    return result


def _json(path: Path) -> dict:
    try:
        value = json.loads(path.read_bytes(), object_pairs_hook=_unique)
    except (OSError, ValueError, RecursionError) as exc:
        raise Problem("PROOF_INVALID", f"Cannot read a unique, complete {path.name} from this proof.") from exc
    if not isinstance(value, dict):
        raise Problem("PROOF_INVALID", f"Expected a mapping in {path.name}.")
    return value


def _validate_checks(receipt: dict, details: dict) -> None:
    """A digest alone cannot say whether the requested verification ran."""
    try:
        if (not HEX.fullmatch(receipt["config_sha256"]) or not re.fullmatch("[a-f0-9]{32}", receipt["run_id"])
                or datetime.fromisoformat(receipt["created_at_utc"]).tzinfo is None):
            raise ValueError
        build = receipt["build"]
        git = build["manuscript_git"]
        if git is not None and (not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", git["sha"])
                                or type(git["dirty"]) is not bool):
            raise ValueError
        if not build["makedoc_version"] or not isinstance(build["tool_versions"], dict):
            raise ValueError
        if not isinstance(receipt["findings"], list) or any(
                f["severity"] not in ("warning", "inspection") for f in receipt["findings"]):
            raise ValueError
        for name in receipt["profiles"]:
            hashes = receipt["inputs"][name]
            if hashes[0] != receipt["config_sha256"] or not all(HEX.fullmatch(h) for h in hashes):
                raise ValueError
            doc = details["profiles"][name]
            if receipt["packet"]:
                for link in doc["measurements"].get("references", []):
                    target = details["profiles"][link["profile"]]["labels"][link["id"]]
                    if target[link["form"]] != link["text"] or target.get("ambiguous"):
                        raise ValueError
            art = [f for f in receipt["files"] if f["profile"] == name and f["role"] == "artwork"]
            expected = doc["measurements"].get("delivery", [])
            if len(art) != len(expected):
                raise ValueError
            if doc["settings"]["figures"]["placement"] in LEGENDS_ONLY:
                figures = {k for k, label in doc["labels"].items() if label["kind"] == "figure"}
                if not art or {f["id"] for f in art} != figures:
                    raise ValueError
            for member, info in zip(art, expected, strict=True):
                if (any(member[k] != v for k, v in info.items()) or member["sha256"] not in hashes
                        or doc["labels"][member["id"]]["number"] != member["number"]):
                    raise ValueError
                original, = [i["delivery"] for i in doc["items"] if i["kind"] == "image" and i["id"] == member["id"]]
                if any(original[k] != v for k, v in info.items()):
                    raise ValueError
            coverage = receipt["coverage"][name]
            if coverage != doc["measurements"]["coverage"] or set(coverage) != {"pdf", "docx"}:
                raise ValueError
            if receipt["packet"] and doc["measurements"].get("review_lines"):
                raise ValueError
            for fmt, counts in coverage.items():
                if counts["contradicted"] or set(counts) != {"confirmed", "contradicted", "not_run", "needs_inspection"}:
                    raise ValueError
                if not all(type(n) is int and n >= 0 for n in counts.values()):
                    raise ValueError
                actual = dict.fromkeys(counts, 0)
                for obs in doc["observations"]:
                    if obs["format"] == fmt:
                        actual[obs["status"]] += 1
                if counts != actual:
                    raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        raise Problem("PROOF_INVALID", "Incomplete or inconsistent build identity or machine checks.") from exc


def _tree(root: Path) -> set[str]:
    """Check the whole tree before opening any receipt-supplied path."""
    if root.is_symlink() or not root.is_dir():
        raise Problem("PROOF_PATH", "Select an intact proof directory. Links are not accepted.")
    found = set()
    for path in root.rglob("*"):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            raise Problem("PROOF_PATH", "A link is present inside the proof.")
        if path.is_dir() and relative in {"files", "media", "previews"}:
            continue
        if not path.is_file() or path.stat().st_nlink != 1:
            raise Problem("PROOF_PATH", "A proof member is not an independent regular file.")
        found.add(relative)
    return found


def _validate_records(root: Path, receipt: dict, found: set[str]) -> None:
    expected = {"receipt.json"}
    folded = set()
    for field, pattern in (("files", MEMBER), ("support", SUPPORT)):
        items = receipt.get(field)
        if not isinstance(items, list) or not items:
            raise Problem("PROOF_INVALID", "The proof has an incomplete file list.")
        for item in items:
            relative = item.get("path") if isinstance(item, dict) else None
            if (not isinstance(relative, str) or not pattern.fullmatch(relative)
                    or relative.casefold() in folded or relative not in found):
                raise Problem("PROOF_PATH", "A proof file is absent, repeated or has an unsafe name.")
            expected.add(relative)
            folded.add(relative.casefold())
            path = root / relative
            if (not isinstance(item.get("sha256"), str) or not HEX.fullmatch(item["sha256"])
                    or type(item.get("size_bytes")) is not int or item["size_bytes"] != path.stat().st_size
                    or item["sha256"] != sha256_file(path)):
                raise Problem("PROOF_CHANGED", f"The reviewed bytes have changed in {relative}. Use an intact proof.")
    extra = found - expected
    if extra and all(Path(p).name == ".DS_Store" or Path(p).name.startswith(("~$", ".~lock.")) for p in extra):
        raise Problem("PROOF_TEMPORARY", "The proof contains extra Finder or office files. "
                      "Close the documents and move any remaining extra files outside the proof. "
                      "Keep the reviewed files unchanged.")
    if extra or not {"index.html", "details.json"} <= expected:
        raise Problem("PROOF_FILES", "The proof has missing or undeclared files. Use the original directory.")


@dataclass(frozen=True)
class Snapshot:
    root: Path
    receipt: dict
    details: dict

    def recheck(self) -> None:
        load_snapshot(self.root, expected=self.receipt["receipt_sha256"])


def load_snapshot(root: Path, *, expected: str | None = None) -> Snapshot:
    root = root.absolute()
    found = _tree(root)
    if "receipt.json" not in found:
        raise Problem("PROOF_INVALID", "No receipt.json. Select a makedoc proof directory.")
    receipt = _json(root / "receipt.json")
    if (receipt.get("kind") != "makedoc-proof" or type(receipt.get("schema")) is not int
            or receipt["schema"] != SCHEMA or receipt.get("verification") != "passed"):
        raise Problem("PROOF_SCHEMA", "Select a passed proof with a compatible schema.")
    actual = receipt.pop("receipt_sha256", None)
    if not actual or actual != fingerprint(receipt) or (expected is not None and expected != actual):
        raise Problem("PROOF_CHANGED", "The proof receipt has changed. Use the intact reviewed snapshot.")
    receipt["receipt_sha256"] = actual
    _validate_records(root, receipt, found)
    details = _json(root / "details.json")
    names = receipt.get("profiles")
    if (not isinstance(names, list) or not names or not all(isinstance(n, str) and n for n in names)
            or len(set(names)) != len(names) or not isinstance(details.get("profiles"), dict)
            or list(details["profiles"]) != names or receipt.get("fingerprint") != fingerprint(receipt["files"])):
        raise Problem("PROOF_INVALID", "The proof profile list or file fingerprint is inconsistent.")
    delivery(receipt)
    _validate_checks(receipt, details)
    return Snapshot(root, receipt, details)
