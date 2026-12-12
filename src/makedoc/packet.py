"""Explicit audience and file selection, shared by proof creation and offline handover."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .manifest import sha256_file
from .outputs import fresh_directory, publish, staging_directory
from .production import figure_name
from .report import Problem, Report
from .schema import ALLOWED_PACKET_KEYS

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")
PORTABLE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,179}")
RESERVED = re.compile(r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9]", re.IGNORECASE)


def check_filename(value: str, fmt: str) -> None:
    if (not isinstance(value, str) or not PORTABLE.fullmatch(value)
            or ".." in value or RESERVED.fullmatch(value.split(".")[0])
            or not value.lower().endswith("." + fmt)):
        raise Problem("PACKET_CONFIG", "Use a portable filename matching the selected format. "
                      "Start with a letter or digit and use only ASCII letters, digits, dots, hyphens or underscores.")


@dataclass(frozen=True)
class File:
    profile: str
    format: str
    export: str


@dataclass(frozen=True)
class Packet:
    name: str
    anonymous: bool
    files: tuple[File, ...]
    figures_from: tuple[str, ...] = ()

    @property
    def profiles(self) -> list[str]:
        return list(dict.fromkeys(f.profile for f in self.files))

    def definition(self) -> dict:
        return {"anonymous": self.anonymous, "figures_from": list(self.figures_from),
                "files": [{"profile": f.profile, "format": f.format, "as": f.export} for f in self.files]}

    def check_names(self, artwork: list[str]) -> None:
        names = [n.casefold() for n in [*(f.export for f in self.files), *artwork]]
        if len(names) != len(set(names)):
            raise Problem("PACKET_CONFIG", "A production figure name conflicts with another delivery file.")

    def check_references(self, profile: str, references: list[dict]) -> None:
        if profile in self.profiles:
            for link in references:
                if link["profile"] not in self.profiles:
                    raise Problem("PACKET_REFERENCE", f"Packet {self.name} omits the referenced profile "
                                  f"{link['profile']} for #{link['id']}. Include its document in files.")

    def assign(self, members: list[dict]) -> None:
        available = {(f["profile"], f["format"]): f for f in members if f["role"] == "document"}
        for file in self.files:
            member = available.get((file.profile, file.format))
            if not member:
                raise Problem("PACKET_SELECTION", "The packet requires a missing verified document.")
            member["export"] = file.export
        for profile in self.figures_from:
            art = [f for f in members if f["role"] == "artwork" and f["profile"] == profile]
            if not art:
                raise Problem("PACKET_SELECTION", "Missing production artwork in the selected packet.")
            for item in art:
                item["export"] = figure_name(item["number"], item["format"])
        self.check_names([f["export"] for f in members if f["role"] == "artwork" and f["export"]])


def parse_packet(name: str, raw: dict, profiles) -> Packet:
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise Problem("PACKET_CONFIG", "Use a short packet name with ASCII letters, digits, hyphens or underscores.")
    if not isinstance(raw, dict) or set(raw) - ALLOWED_PACKET_KEYS:
        raise Problem("PACKET_CONFIG", "Check the packet mapping for unsupported settings.")
    if type(raw.get("anonymous")) is not bool:
        raise Problem("PACKET_CONFIG", "Declare the packet audience with anonymous: true or anonymous: false.")
    if not isinstance(raw.get("files"), list) or not raw["files"]:
        raise Problem("PACKET_CONFIG", "List at least one document in the packet's files.")
    files, names, roles = [], set(), set()
    for i, item in enumerate(raw["files"], 1):
        if not isinstance(item, dict) or set(item) != {"profile", "format", "as"}:
            raise Problem("PACKET_CONFIG", f"Packet file {i} needs exactly profile, format and as.")
        profile, fmt, export = item["profile"], item["format"], item["as"]
        if not isinstance(profile, str) or profile not in profiles:
            raise Problem("PACKET_CONFIG", f"Packet file {i} needs a declared profile.")
        if fmt not in ("pdf", "docx"):
            raise Problem("PACKET_CONFIG", f"Set the format of packet file {i} to pdf or docx.")
        check_filename(export, fmt)
        if (profile, fmt) in roles or export.casefold() in names:
            raise Problem("PACKET_CONFIG", f"Packet file {i} repeats a profile and format or a filename.")
        names.add(export.casefold())
        roles.add((profile, fmt))
        files.append(File(profile, fmt, export))
    if raw["anonymous"]:
        from .anonymity import check_text
        check_text("the packet and delivery names", name, *names)
    sources = raw.get("figures_from", [])
    if (not isinstance(sources, list) or any(not isinstance(p, str) or p not in {f.profile for f in files}
                                             for p in sources) or len(sources) != len(set(sources))):
        raise Problem("PACKET_CONFIG", "figures_from must list unique document profiles selected by this packet.")
    return Packet(name, raw["anonymous"], tuple(files), tuple(sources))


def packets(config: dict) -> dict[str, Packet]:
    raw = config.get("packets", {})
    if not isinstance(raw, dict):
        raise Problem("PACKET_CONFIG", "Use a mapping of packet names to settings.")
    result = {}
    for name, settings in raw.items():
        packet = parse_packet(name, settings, config["profiles"])
        if any(name.casefold() == key.casefold() for key in result):
            raise Problem("PACKET_CONFIG", "Choose distinct packet names, ignoring case.")
        result[name] = packet
    return result


def select_packet(config: dict, name: str, anonymous: bool) -> Packet:
    selected = packets(config).get(name)
    if not selected:
        raise Problem("PACKET_SELECTION", "Unknown packet. List available packets with makedoc profiles.")
    if anonymous and not selected.anonymous:
        raise Problem("PACKET_SELECTION", "This packet permits author details. Select an anonymous packet.")
    return selected


def delivery(receipt: dict) -> list[dict]:
    """Require a complete pair for every selected profile and recompute the delivery map."""
    profiles = receipt["profiles"]
    if type(receipt.get("anonymous")) is not bool or "packet" not in receipt:
        raise Problem("PROOF_INVALID", "No identity policy in the proof.")
    roles, artwork = set(), set()
    for item in receipt["files"]:
        name, fmt = item.get("profile"), item.get("format")
        filename = item.get("filename")
        if item.get("role") == "artwork":
            key = item.get("id")
            if (name not in profiles or not isinstance(key, str) or not key or (name, key) in artwork
                    or filename != figure_name(item.get("number"), fmt)
                    or not item["path"].endswith("-" + filename) or "export" not in item):
                raise Problem("PROOF_INVALID", "Inconsistent production artwork mapping.")
            artwork.add((name, key))
            continue
        if (item.get("role") != "document" or name not in profiles or fmt not in ("pdf", "docx")
                or not isinstance(filename, str) or not filename.endswith("." + fmt)
                or "/" in filename or "\\" in filename or not item["path"].endswith("." + fmt)
                or (name, fmt) in roles or "export" not in item):
            raise Problem("PROOF_INVALID", "Inconsistent document role, format or name in the proof.")
        roles.add((name, fmt))
    if len(roles) != 2 * len(profiles):
        raise Problem("PROOF_INVALID", "The proof must include both formats for every verified document.")
    if receipt["packet"] is None:
        if receipt.get("selection") is not None or any(f["export"] is not None for f in receipt["files"]):
            raise Problem("PROOF_INVALID", "Unexpected delivery names in an ordinary proof.")
        return []
    selected = parse_packet(receipt["packet"], receipt.get("selection"), profiles)
    if {name for name, _ in artwork} != set(selected.figures_from):
        raise Problem("PROOF_INVALID", "Unexpected or missing production artwork.")
    if selected.anonymous != receipt["anonymous"] or selected.profiles != profiles:
        raise Problem("PROOF_INVALID", "Packet membership or audience differs from the verified selection.")
    expected = [dict(f, export=None) for f in receipt["files"]]
    selected.assign(expected)
    if receipt["files"] != expected:
        raise Problem("PROOF_INVALID", "Packet filenames or roles have changed.")
    by_export = {f["export"]: f for f in expected if f["export"]}
    ordered = [by_export[f.export] for f in selected.files]
    for profile in selected.figures_from:
        ordered.extend(f for f in expected if f["profile"] == profile and f["role"] == "artwork")
    return ordered


def _copy(root: Path, target: Path, item: dict) -> None:
    source = root / item["path"]
    if source.is_symlink() or not source.is_file() or source.stat().st_nlink != 1:
        raise Problem("PROOF_PATH", "A delivery member is no longer an independent file.")
    with source.open("rb") as src, (target / item["export"]).open("xb") as dst:
        shutil.copyfileobj(src, dst)


def _verify_handoff(root: Path, files: list[dict]) -> None:
    if (root.is_symlink() or not root.is_dir()
            or {p.name for p in root.iterdir()} != {f["export"] for f in files}):
        raise Problem("PACK_FILES", "The handover directory differs from the selected packet.")
    for item in files:
        path = root / item["export"]
        if (path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1
                or path.stat().st_size != item["size_bytes"] or sha256_file(path) != item["sha256"]):
            raise Problem("PACK_CHANGED", "An exported copy differs from the reviewed proof.")


def pack(name: str, source: Path, target: Path, report: Report) -> None:
    """Never consult the project, the build directory, or any rendering tool."""
    from .receipt import fingerprint, load_snapshot

    report.phase = "receipt"
    snapshot = load_snapshot(source)
    receipt = snapshot.receipt
    if receipt["packet"] != name:
        raise Problem("PACKET_SELECTION", "Select an intact proof made with verify --packet for this exact name.")
    report.select(receipt["profiles"])
    files = delivery(receipt)
    target = fresh_directory(target, [snapshot.root])
    git = receipt["build"]["manuscript_git"]
    info = {"packet": name, "anonymous": receipt["anonymous"], "fingerprint": receipt["fingerprint"],
            "receipt_sha256": receipt["receipt_sha256"], "created_at_utc": receipt["created_at_utc"],
            "run_id": receipt["run_id"], "manuscript_git": git, "input_sha256": fingerprint(receipt["inputs"]),
            "delivery": [{"name": item["export"], "sha256": item["sha256"], "profile": item["profile"],
                          "format": item["format"], "role": item["role"]} for item in files]}

    def verify(directory: Path) -> None:
        _verify_handoff(directory, files)
        snapshot.recheck()

    report.phase = "copy"
    with staging_directory(target, verify) as pending:
        for item in files:
            _copy(snapshot.root, pending.source, item)
        report.phase = "publish"
        publish({}, snapshot.recheck, directory=pending)
    report.proof = info
    report.installed = [str(target / item["export"]) for item in files]
    report.results = dict.fromkeys(report.profiles, "ok")
