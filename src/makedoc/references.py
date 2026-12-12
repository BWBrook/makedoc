"""Local label indexes are complete before any cross-document references resolve."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from .inventory import Inventory
from .profile import Profile
from .report import Problem
from .validate import validate_profiles


def expand(selected: list[Profile], config: dict, path: Path) -> list[Profile]:
    """Keep the requested order, then append each dependency once, including cycles."""
    ordered = list(selected)
    seen = {p.name for p in ordered}
    for profile in ordered:
        for name in profile.imports.values():
            if name not in seen:
                profiles, problems = validate_profiles(config, path, [name])
                if problems:
                    raise ValueError("\n".join(problems))
                seen.add(name)
                ordered.extend(profiles)
    return ordered


def dependencies(profile: Profile, profiles: dict[str, Profile]) -> Iterator[str]:
    seen = {profile.name}
    todo = [profile]
    for parent in todo:
        for name in parent.imports.values():
            if name not in seen:
                seen.add(name)
                if name not in profiles:
                    raise Problem("IMPORT_BLOCKED", f"Cannot use the index for profile {name}. Fix that profile first.")
                todo.append(profiles[name])
                yield name


def import_labels(profile: Profile, indexes: dict[str, Inventory]) -> dict[str, dict]:
    """Validate declared imports and keep a record of what each reader will see."""
    labels: dict[str, dict] = {}
    for link in indexes[profile.name].imports:
        alias, identifier = link["alias"], link["id"]
        if alias not in profile.imports:
            raise Problem("IMPORT_UNKNOWN", f"Undeclared profile import {alias!r} for #{identifier}. "
                          "Add the alias to this profile's imports.")
        target = profile.imports[alias]
        obj = indexes[target].labels.get(identifier)
        if not obj or not obj["label"] or obj["ambiguous"]:
            why = "missing" if not obj else "unnumbered" if not obj["label"] else "ambiguous"
            raise Problem("IMPORT_TARGET", f"Target #{identifier} is {why} in profile {target}.")
        labels.setdefault(alias, {})[link["target"]] = obj
        link.update(profile=target, text=obj[link["form"]])
    return labels
