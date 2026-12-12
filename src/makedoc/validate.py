"""Validate build profile configuration contract."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .packet import packets
from .prepare import load_author_metadata
from .profile import Profile, load_config, resolve_profile
from .schema import (
    ALLOWED_FIGURE_KEYS,
    ALLOWED_LIMIT_KEYS,
    ALLOWED_MARGIN_KEYS,
    ALLOWED_PROFILE_KEYS,
    ALLOWED_REVIEW_MARKUP_KEYS,
    ALLOWED_TOP_LEVEL_KEYS,
    ALLOWED_TABLE_KEYS,
    FONT_KEYS,
    REMOVED_PROFILE_KEYS,
)


def append_error(errors: list[str], message: str) -> None:
    errors.append(message)


def _unknown_keys(mapping: dict, allowed: set[str]) -> list[str]:
    return sorted(str(key) for key in mapping if key not in allowed)


def validate_schema(config: dict[str, Any], errors: list[str]) -> dict[str, Any]:
    unknown_top = _unknown_keys(config, ALLOWED_TOP_LEVEL_KEYS)
    if unknown_top:
        append_error(errors, f"Unknown top-level config keys: {', '.join(unknown_top)}")

    profiles = config.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        append_error(errors, "Config must include non-empty 'profiles' mapping.")
        return {}
    if "packets" in config:
        try:
            packets(config)
        except ValueError as exc:
            append_error(errors, str(exc))

    default_profile = config.get("default_profile")
    if not isinstance(default_profile, str) or not default_profile.strip():
        append_error(errors, "Config must define non-empty 'default_profile'.")
    elif default_profile not in profiles:
        append_error(errors, f"default_profile '{default_profile}' was not found in profiles.")

    for name, raw_profile in profiles.items():
        if not isinstance(raw_profile, dict):
            append_error(errors, f"Profile '{name}' must be a mapping.")
            continue

        for key, instruction in REMOVED_PROFILE_KEYS.items():
            if key in raw_profile:
                append_error(
                    errors,
                    f"Profile '{name}' uses '{key}', removed in makedoc 2: {instruction} "
                    "(see MIGRATING.md).",
                )
        unknown_profile_keys = _unknown_keys(raw_profile, ALLOWED_PROFILE_KEYS | set(REMOVED_PROFILE_KEYS))
        if unknown_profile_keys:
            append_error(
                errors,
                f"Profile '{name}' has unknown keys: {', '.join(unknown_profile_keys)}",
            )

        for key, allowed in (
            ("figures", ALLOWED_FIGURE_KEYS),
            ("tables", ALLOWED_TABLE_KEYS),
            ("limits", ALLOWED_LIMIT_KEYS),
            ("margins", ALLOWED_MARGIN_KEYS),
            ("fonts", set(FONT_KEYS)),
            ("review_markup", ALLOWED_REVIEW_MARKUP_KEYS),
        ):
            value = raw_profile.get(key)
            if value is None or (key == "review_markup" and isinstance(value, bool)):
                continue
            if not isinstance(value, dict):
                expected = "a boolean or mapping" if key == "review_markup" else "a mapping"
                append_error(errors, f"Profile '{name}' key '{key}' must be {expected}.")
                continue
            unknown = _unknown_keys(value, allowed)
            if unknown:
                append_error(errors, f"Profile '{name}' {key} has unknown keys: {', '.join(unknown)}")

    return profiles


def validate_profiles(
    config: dict[str, Any],
    config_path: Path,
    profile_names: list[str],
    *,
    check_paths: bool = True,
) -> tuple[list[Profile], list[str]]:
    """Validate a single config snapshot and return the same profiles that were checked."""
    errors: list[str] = []
    resolved = []
    if not validate_schema(config, errors):
        return [], errors
    selected = profile_names or [str(config.get("default_profile", "")).strip()]
    for profile_name in dict.fromkeys(selected):
        try:
            profile = resolve_profile(config, profile_name, config_path=config_path)
        except ValueError as exc:
            append_error(errors, f"Profile '{profile_name}' failed resolution: {exc}")
            continue
        resolved.append(profile)
        if not check_paths:
            continue

        path_checks: list[tuple[str, str]] = []
        for item in profile.manuscript_sources:
            path_checks.append(("manuscript_sources", item))
        for item in profile.lint_sources:
            path_checks.append(("lint_sources", item))
        path_checks.extend(
            [
                ("author_metadata", profile.author_metadata),
                ("bibliography", profile.bibliography),
                ("csl", profile.csl),
            ]
        )
        for label, raw_path in path_checks:
            if not raw_path:
                continue
            path = Path(raw_path)
            if not path.exists():
                append_error(
                    errors,
                    f"Profile '{profile.name}' path missing ({label}): {path}",
                )
            elif not path.is_file():
                append_error(errors, f"Profile '{profile.name}' {label} must be a file: {path}")
            elif label == "author_metadata":
                try:
                    load_author_metadata(path)
                except ValueError as exc:
                    append_error(errors, f"Profile '{profile.name}' {path}: {exc}")
    return resolved, errors


def validate_config(config_path: Path, profile_names: list[str], *, check_paths: bool = True) -> list[str]:
    """Return a list of problems with the config; empty means valid."""
    try:
        config = load_config(config_path)
    except ValueError as exc:
        return [str(exc)]
    return validate_profiles(config, config_path, profile_names, check_paths=check_paths)[1]
