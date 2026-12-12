"""Command reports and warnings raised while preparing or post-processing a build.

Each build collects its own warnings through a context variable, so builds running in
different threads do not see each other's.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, field
from pathlib import Path

_collector: ContextVar[list[str] | None] = ContextVar("makedoc_warnings", default=None)


def warn(message: str) -> None:
    collected = _collector.get()
    if collected is None:
        print(f"warning: {message}", file=sys.stderr)
    else:
        collected.append(message)


@contextmanager
def collect_warnings() -> Iterator[list[str]]:
    collected: list[str] = []
    token = _collector.set(collected)
    try:
        yield collected
    finally:
        _collector.reset(token)


class Problem(ValueError):
    """An actionable failure with a stable identifier and machine-readable context."""

    def __init__(self, code: str, message: str, *, remedy: str = "", **details):
        super().__init__(message)
        self.code = code
        self.remedy = remedy
        self.details = details


@dataclass
class Finding:
    code: str
    message: str
    phase: str
    profile: str | None = None
    severity: str = "error"
    source: str | None = None
    line: int | None = None
    format: str | None = None
    page: int | None = None
    remedy: str = ""

    def __str__(self) -> str:
        location = f"{self.source}: " if self.source else ""
        if self.source and self.line:
            location = f"{self.source}:{self.line}: "
        return location + self.message + (" " + self.remedy if self.remedy else "")


def diagnostic(message: str, phase: str, profile: str | None, severity: str = "error") -> Finding:
    """Translate legacy tool diagnostics at the adapter boundary."""
    fmt = next((f for f in ("pdf", "docx") if message.startswith(f + ": ")), None)
    for pattern, code in (
        ("Path collision", "PATH_COLLISION"),
        ("Input changed", "INPUT_CHANGED"), ("Image file not found", "IMAGE_MISSING"),
        ("PNG", "IMAGE_PNG"), ("PDF image", "IMAGE_PDF"), ("figure target", "FIGURE_TARGET"),
        ("link target", "LINK_TARGET"),
        ("numbered target", "REFERENCE_TARGET"), ("ambiguous target", "REFERENCE_AMBIGUOUS"),
        ("First mention of", "FIRST_MENTION"), ("Uncited #", "FIRST_MENTION"), ("table link", "TABLE_NUMBER"),
        ("figure link", "FIGURE_NUMBER"), ("figures are labelled", "FIGURE_NUMBER"),
        ("Overfull", "TEX_OVERFLOW"), ("Pandoc failed", "PANDOC_FAILED"),
        ("Verification failed", "OUTPUT_INVALID"), ("bibliography", "BIBLIOGRAPHY"),
        ("CSL", "CSL_STYLE"), ("glyph", "FONT_GLYPH"), ("Required tool", "TOOL_MISSING"),
    ):
        if pattern in message:
            break
    else:
        code = phase.upper() + ("_WARNING" if severity == "warning" else "_ERROR")
    return Finding(code, message, phase, profile, severity, format=fmt)


@dataclass
class Report:
    operation: str
    profiles: list[str] = field(default_factory=list)
    phase: str = "config"
    profile: str | None = None
    findings: list[Finding] = field(default_factory=list)
    measurements: dict[str, dict] = field(default_factory=dict)
    installed: list[str] = field(default_factory=list)
    results: dict[str, str] = field(default_factory=dict)
    not_run: list[str] = field(default_factory=list)
    anonymous: bool = False
    proof: dict | None = None

    def select(self, names: list[str]) -> None:
        self.profiles = names
        self.results = dict.fromkeys(names, "not_run")

    def add(self, finding: Finding) -> None:
        if finding not in self.findings:
            self.findings.append(finding)
        if finding.severity == "error" and finding.profile:
            self.results[finding.profile] = "failed"

    def failure(self, exc: Exception) -> None:
        if self.profile and self.results.get(self.profile) == "failed":
            return
        cause = exc
        while cause is not None and not isinstance(cause, Problem):
            cause = cause.__cause__
        if isinstance(cause, Problem):
            details = dict(cause.details)
            if self.profile and (values := details.pop("measurements", None)):
                self.measurements.setdefault(self.profile, {}).update(values)
            self.add(Finding(cause.code, str(cause), self.phase, self.profile, remedy=cause.remedy, **details))
        else:
            self.add(diagnostic(str(exc), self.phase, self.profile))

    def payload(self, status: int) -> dict:
        def name(value: str | None) -> str | None:
            if not self.anonymous or value is None:
                return value
            from .anonymity import sensitive
            if re.fullmatch(r"[\w.-]+", value) and not sensitive(value):
                return value
            return f"profile-{self.profiles.index(value) + 1}" if value in self.profiles else "imported profile"

        findings = []
        for item in sorted(self.findings, key=lambda f: (f.profile or "", f.source or "", f.line or 0, f.code)):
            record = asdict(item)
            if self.anonymous:
                record["source"] = None
                record["profile"] = name(item.profile)
                if item.code not in ("PDF_PAGE_LIMIT", "ANONYMOUS_METADATA", "ANONYMOUS_CONTENT",
                                     "REVIEW_VISIBLE", "PREVIEW_TOOL", "PACKET_CONFIG", "PACKET_SELECTION",
                                     "PROOF_TEMPORARY"):
                    record["message"] = {
                        "PACKET_REFERENCE": "Add the document containing the referenced object to the packet files.",
                        "DIRECTORY_OCCUPIED": "Choose a fresh destination for the proof.",
                        "IMPORT_TARGET": "Check the target ID and profile in the imported document.",
                        "ARTWORK_MISSING": "Check the original and delivery files for each selected figure.",
                        "IMAGE_MISSING": "Check the figure source paths privately with check --resolved.",
                        "PATH_COLLISION": "Keep inputs, build outputs and proof directories separate.",
                        "PROOF_PATH": "Use the original proof directory without links or missing files.",
                        "PROOF_INVALID": "Select the original proof directory containing its complete receipt.",
                        "PROOF_SCHEMA": "Select a passed proof with a compatible schema.",
                        "PROOF_FILES": "Keep only the original set of files in the comparison proof.",
                        "PROOF_CHANGED": "The comparison proof changed. Use the intact reviewed snapshot.",
                    }.get(item.code, "Check the indicated item in the private build.")
                    record["remedy"] = ""
            findings.append(record)
        proof = dict(self.proof) if self.proof and not status else None
        if proof and self.anonymous:
            proof.pop("path", None)
        measurements = self.measurements
        if self.anonymous:
            measurements = {name(p): {k: v for k, v in record.items()
                                       if k in ("coverage", "pdf_pages", "abstract_words")}
                            for p, record in measurements.items()}
        return {
            "schema": 1, "operation": self.operation, "status": "failed" if status else "ok",
            **({"proof": proof} if proof else {}),
            "profiles": [name(p) for p in self.profiles],
            "results": {name(p): v for p, v in self.results.items()}, "findings": findings,
            "measurements": measurements, "not_run": self.not_run,
            "installed": [Path(p).name for p in self.installed] if self.anonymous else self.installed,
        }
