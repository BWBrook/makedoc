"""Resolve manuscript build profile values from YAML configuration."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from math import isfinite
from pathlib import Path
from typing import Any

from .schema import (
    DEFAULT_FIGURE_SETTINGS,
    DEFAULT_MARGINS,
    DEFAULT_REVIEW_MARKUP,
    FIGURE_CAPTION_POSITION_CHOICES,
    FIGURE_PLACEMENT_CHOICES,
    FONT_KEYS,
    LEGENDS_ONLY,
    LINE_NUMBERING_CHOICES,
    LINE_SPACING_CHOICES,
    MARGIN_PAPER_SIZE_CHOICES,
    MARGIN_UNIT_CHOICES,
    PAGE_NUMBERING_CHOICES,
    PAGE_NUMBERING_DEFAULT,
    PAPER_CM,
    PAPER_TWIPS,
    TABLE_PLACEMENT_CHOICES,
)
from .yaml_load import load_yaml


@dataclass(frozen=True)
class Margins:
    unit: str
    paper_size: str
    top: float
    right: float
    bottom: float
    left: float

    def to_dict(self) -> dict[str, float | str]:
        return {
            "unit": self.unit,
            "paper_size": self.paper_size,
            "top": self.top,
            "right": self.right,
            "bottom": self.bottom,
            "left": self.left,
        }


@dataclass(frozen=True)
class Figures:
    placement: str
    caption_position: str
    placeholder_id: str

    @property
    def legends_only(self) -> bool:
        return self.placement in LEGENDS_ONLY

    def to_dict(self) -> dict[str, str]:
        return {
            "placement": self.placement,
            "caption_position": self.caption_position,
            "placeholder_id": self.placeholder_id,
        }


@dataclass(frozen=True)
class Tables:
    placement: str = "in_place"


@dataclass(frozen=True)
class ReviewMarkup:
    enabled: bool

    def to_dict(self) -> dict[str, bool]:
        return {
            "enabled": self.enabled,
        }


@dataclass(frozen=True)
class Limits:
    max_pdf_pages: int | None = None
    max_abstract_words: int | None = None
    required_sections: tuple[str, ...] = ()
    require_figure_alt: bool = False

    @property
    def inspect_source(self) -> bool:
        return bool(self.max_abstract_words or self.required_sections or self.require_figure_alt)


def _resolve_limits(raw: dict[str, Any]) -> Limits:
    limits = raw.get("limits", {})
    if not isinstance(limits, dict):
        raise ValueError("limits must be a mapping.")
    for name in ("max_pdf_pages", "max_abstract_words"):
        if name in limits and (type(limits[name]) is not int or limits[name] < 1):
            raise ValueError(f"limits.{name} must be a positive integer.")
    sections = limits.get("required_sections", [])
    if (not isinstance(sections, list)
            or not all(isinstance(s, str) and re.fullmatch(r"[^\s#]+", s) for s in sections)
            or len(set(sections)) != len(sections)):
        raise ValueError("limits.required_sections must be a list of unique heading IDs without #.")
    if "require_figure_alt" in limits and type(limits["require_figure_alt"]) is not bool:
        raise ValueError("limits.require_figure_alt must be true or false.")
    return Limits(max_pdf_pages=limits.get("max_pdf_pages"), max_abstract_words=limits.get("max_abstract_words"),
                  required_sections=tuple(sections), require_figure_alt=limits.get("require_figure_alt", False))


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    manuscript_sources: list[str]
    lint_sources: list[str]
    author_metadata: str
    bibliography: str
    csl: str
    journal: str
    csl_search_dirs: list[str]
    resource_paths: list[str]
    output_dir: str
    output_stem: str
    pdf_out: str
    docx_out: str
    page_numbers: str
    line_spacing: str
    line_numbering: str
    references_new_page: bool
    margins: Margins
    figures: Figures
    review_markup: ReviewMarkup
    fonts: dict[str, str]
    limits: Limits = Limits()
    imports: dict[str, str] = field(default_factory=dict)
    tables: Tables = Tables()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "manuscript_sources": self.manuscript_sources,
            "lint_sources": self.lint_sources,
            "author_metadata": self.author_metadata,
            "bibliography": self.bibliography,
            "csl": self.csl,
            "journal": self.journal,
            "csl_search_dirs": self.csl_search_dirs,
            "resource_paths": self.resource_paths,
            "output_dir": self.output_dir,
            "output_stem": self.output_stem,
            "pdf_out": self.pdf_out,
            "docx_out": self.docx_out,
            "page_numbers": self.page_numbers,
            "line_spacing": self.line_spacing,
            "line_numbering": self.line_numbering,
            "references_new_page": self.references_new_page,
            "margins": self.margins.to_dict(),
            "figures": self.figures.to_dict(),
            "tables": asdict(self.tables),
            "review_markup": self.review_markup.to_dict(),
            "fonts": dict(self.fonts),
            "limits": {k: v for k, v in asdict(self.limits).items() if v is not None and v is not False and v != ()},
            "imports": dict(self.imports),
        }


def load_config(path: Path, *, origins: bool = False) -> dict[str, Any]:
    if not path.exists():
        raise ValueError(f"Config file not found: {path}")
    data = load_yaml(path, origins=origins)
    if not isinstance(data, dict):
        raise ValueError("Config root must be a mapping.")
    profiles = data.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("Config must include a non-empty 'profiles' mapping.")
    for name in profiles:
        if not isinstance(name, str) or not name.strip() or name != name.strip():
            raise ValueError(
                f"Invalid profile name {name!r} in {path}. Use a non-empty string "
                "without surrounding whitespace and quote numeric or boolean names."
            )
    return data


def expect_str(mapping: dict[str, Any], key: str, *, required: bool = True, default: str = "") -> str:
    value = mapping.get(key)
    if value is None or value == "":
        if required:
            raise ValueError(f"Profile key '{key}' must be a non-empty string.")
        return default
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Profile key '{key}' must be a string, not {value!r}.")
    return value.strip()


def expect_str_or_number(mapping: dict[str, Any], key: str, *, required: bool = True, default: str | float | int = "") -> str:
    value = mapping.get(key, default)
    if value is None:
        value = default
    if value == "" and not required:
        return ""
    if isinstance(value, bool):
        raise ValueError(f"Profile key '{key}' must be a non-empty string/number.")
    if isinstance(value, (int, float)):
        value_text = str(value)
    elif isinstance(value, str):
        value_text = value.strip()
    else:
        raise ValueError(f"Profile key '{key}' must be a non-empty string/number.")
    if not value_text:
        if required:
            raise ValueError(f"Profile key '{key}' must be a non-empty string/number.")
        return ""
    return value_text


def expect_list_of_str(
    mapping: dict[str, Any], key: str, *, required: bool = True, default: list[str] | None = None
) -> list[str]:
    value = mapping.get(key, default if default is not None else [])
    if value is None:
        value = []
    if not isinstance(value, list):
        raise ValueError(f"Profile key '{key}' must be a list of strings.")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"Profile key '{key}' contains an invalid empty/non-string item.")
        out.append(item.strip())
    if required and not out:
        raise ValueError(f"Profile key '{key}' must contain at least one path.")
    return out


def dedupe_keep_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out


def resolve_relative_path(raw_path: str, *, config_dir: Path) -> str:
    candidate = Path(raw_path).expanduser()
    if candidate.is_absolute():
        return str(candidate.resolve())
    return str((config_dir / candidate).resolve())


def resolve_relative_path_list(raw_paths: list[str], *, config_dir: Path) -> list[str]:
    return [resolve_relative_path(item, config_dir=config_dir) for item in raw_paths]


def resolve_optional_relative_path(raw_path: str, *, config_dir: Path) -> str:
    if not raw_path.strip():
        return ""
    return resolve_relative_path(raw_path, config_dir=config_dir)


def normalize_page_numbers(raw_value: str) -> str:
    value = raw_value.strip().lower().replace("-", "_")
    if value in {"right", "lr", "lower_right"}:
        return "lower_right"
    if value in {"off", "0", "false", "no", "none"}:
        return "none"
    if value == "lowerright":
        return "lower_right"
    return value


def normalize_line_numbering(raw_value: str) -> str:
    value = raw_value.strip().lower().replace("-", "_")
    if value in {"page", "by_page"}:
        return "page"
    if value in {"section", "by_section"}:
        return "section"
    if value in {"continuous", "cont"}:
        return "continuous"
    return value


def normalize_margin_unit(raw_value: str) -> str:
    value = raw_value.strip().lower().replace("_", "").replace("-", "")
    if value in {"cm", "centimeter", "centimetre", "metric"}:
        return "cm"
    if value in {"inch", "in", "inches", "imperial"}:
        return "in"
    return value


def normalize_paper_size(raw_value: str) -> str:
    value = raw_value.strip().lower().replace("_", "").replace("-", "")
    if value in {"a4paper", "a4"}:
        return "a4"
    if value in {"letter", "letterpaper", "usletter"}:
        return "letter"
    return value


def normalize_figure_placement(raw_value: str) -> str:
    value = raw_value.strip().lower().replace("-", "_")
    if value in {"page", "pages", "end", "endpages", "end_page", "end_of_doc", "append"}:
        return "pages"
    if value in {
        "captions",
        "caption",
        "captionspage",
        "caption_page",
        "captions_page",
        "figure_captions",
        "figurecaptions",
        "figcaps",
    }:
        return "captions_page"
    if value in {"inline", "in", "embed", "inlinefigures", "inline_figures"}:
        return "inline"
    return value


def normalize_caption_position(raw_value: str) -> str:
    value = raw_value.strip().lower().replace("-", "_")
    if value in {"top", "caption_top", "above"}:
        return "top"
    if value in {"bottom", "caption_bottom", "below"}:
        return "bottom"
    return value


def expect_positive_number(mapping: dict[str, Any], key: str, default: float, *, required: bool = True) -> float:
    value = mapping.get(key, default)
    if value is None:
        if required:
            raise ValueError(f"Profile key '{key}' must be a positive number.")
        return float(default)

    if isinstance(value, bool):
        raise ValueError(f"Profile key '{key}' must be a positive number.")

    if isinstance(value, str) and not value.strip() and not required:
        return float(default)
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Profile key '{key}' must be a finite positive number.") from exc
    if not isfinite(number) or number <= 0:
        raise ValueError(f"Profile key '{key}' must be a finite positive number.")
    return number


def expect_bool(mapping: dict[str, Any], key: str, *, default: bool = False) -> bool:
    value = mapping.get(key)
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raise ValueError(f"Profile key '{key}' must be true or false, not {value!r}.")


def _select_profile(
    config: dict[str, Any], profile_name: str | None
) -> tuple[str, dict[str, Any]]:
    profiles = config.get("profiles")
    if not isinstance(profiles, dict) or not profiles:
        raise ValueError("Config must define a non-empty 'profiles' mapping.")

    selected_name = profile_name if profile_name is not None else config.get("default_profile")
    if not isinstance(selected_name, str) or not selected_name.strip():
        raise ValueError("The selected profile name must be a non-empty string.")

    raw_profile = profiles.get(selected_name)
    if not isinstance(raw_profile, dict):
        available = ", ".join(sorted(profiles.keys()))
        raise ValueError(f"Unknown profile '{selected_name}'. Available profiles: {available}")
    return selected_name, raw_profile


def _resolve_profile_values(raw_profile: dict[str, Any], *, config_dir: Path) -> dict[str, Any]:
    manuscript_sources = resolve_relative_path_list(
        expect_list_of_str(raw_profile, "manuscript_sources"),
        config_dir=config_dir,
    )
    lint_sources = resolve_relative_path_list(
        expect_list_of_str(
            raw_profile,
            "lint_sources",
            required=False,
            default=manuscript_sources,
        ),
        config_dir=config_dir,
    )
    bibliography = resolve_relative_path(expect_str(raw_profile, "bibliography"), config_dir=config_dir)
    csl = resolve_optional_relative_path(
        expect_str(raw_profile, "csl", required=False), config_dir=config_dir
    )
    author_metadata = resolve_optional_relative_path(
        expect_str(raw_profile, "author_metadata", required=False),
        config_dir=config_dir,
    )
    output_dir = resolve_relative_path(expect_str(raw_profile, "output_dir"), config_dir=config_dir)
    output_stem = expect_str(raw_profile, "output_stem")

    resource_paths = dedupe_keep_order([str(Path(source).parent) for source in manuscript_sources])
    return {
        "manuscript_sources": manuscript_sources,
        "lint_sources": lint_sources,
        "author_metadata": author_metadata,
        "bibliography": bibliography,
        "csl": csl,
        "journal": expect_str(raw_profile, "journal", required=False),
        "description": expect_str(raw_profile, "description", required=False),
        "output_dir": output_dir,
        "output_stem": output_stem,
        "pdf_out": str(Path(output_dir) / f"{output_stem}.pdf"),
        "docx_out": str(Path(output_dir) / f"{output_stem}.docx"),
        "resource_paths": resource_paths,
        "csl_search_dirs": _resolve_csl_search_dirs(raw_profile, csl, config_dir=config_dir),
    }


def _resolve_csl_search_dirs(
    raw_profile: dict[str, Any], csl: str, *, config_dir: Path
) -> list[str]:
    csl_search_dirs = expect_list_of_str(raw_profile, "csl_search_dirs", required=False, default=[])
    csl_search_dirs = resolve_relative_path_list(csl_search_dirs, config_dir=config_dir)
    if csl_search_dirs:
        return csl_search_dirs

    derived_dirs: list[str] = []
    csl_parent = str(Path(csl).parent) if csl else ""
    if csl_parent not in ("", "."):
        derived_dirs.append(csl_parent)
    config_csl_dir = (config_dir / "csl").resolve()
    if config_csl_dir.exists():
        derived_dirs.append(str(config_csl_dir))
    return dedupe_keep_order(derived_dirs)


def _resolve_layout_settings(raw_profile: dict[str, Any]) -> tuple[str, str, str, bool]:
    page_numbers = normalize_page_numbers(
        expect_str(raw_profile, "page_numbers", required=False, default=PAGE_NUMBERING_DEFAULT)
    )
    if page_numbers not in PAGE_NUMBERING_CHOICES:
        raise ValueError(f"Profile key 'page_numbers' resolved to unsupported value: {page_numbers}")

    line_spacing = expect_str_or_number(
        raw_profile, "line_spacing", required=False, default="single"
    ).lower()
    if line_spacing not in LINE_SPACING_CHOICES:
        allowed = ", ".join(LINE_SPACING_CHOICES)
        raise ValueError(f"Profile key 'line_spacing' must be one of: {allowed}.")

    line_numbering = normalize_line_numbering(
        expect_str(raw_profile, "line_numbering", required=False, default="continuous")
    )
    if line_numbering not in LINE_NUMBERING_CHOICES:
        raise ValueError(
            f"Profile key 'line_numbering' resolved to unsupported value: {line_numbering}"
        )

    references_new_page = expect_bool(raw_profile, "references_new_page", default=True
    )
    return page_numbers, line_spacing, line_numbering, references_new_page


def _resolve_figures(raw_profile: dict[str, Any]) -> Figures:
    figures_raw = raw_profile.get("figures", {})
    if figures_raw is None:
        figures_raw = {}
    if not isinstance(figures_raw, dict):
        raise ValueError("Profile key 'figures' must be a mapping when present.")

    placement = normalize_figure_placement(
        expect_str(
            figures_raw, "placement", required=False, default=DEFAULT_FIGURE_SETTINGS["placement"]
        )
    )
    if placement not in FIGURE_PLACEMENT_CHOICES:
        allowed = ", ".join(FIGURE_PLACEMENT_CHOICES)
        raise ValueError(f"Profile key 'figures.placement' must be one of: {allowed}.")

    caption_position = normalize_caption_position(
        expect_str(
            figures_raw,
            "caption_position",
            required=False,
            default=DEFAULT_FIGURE_SETTINGS["caption_position"],
        )
    )
    if caption_position not in FIGURE_CAPTION_POSITION_CHOICES:
        allowed = ", ".join(FIGURE_CAPTION_POSITION_CHOICES)
        raise ValueError(f"Profile key 'figures.caption_position' must be one of: {allowed}.")

    placeholder_id = expect_str(
        figures_raw,
        "placeholder_id",
        required=False,
        default=DEFAULT_FIGURE_SETTINGS["placeholder_id"],
    )
    if not placeholder_id:
        raise ValueError("Profile key 'figures.placeholder_id' must be a non-empty string.")
    return Figures(placement=placement, caption_position=caption_position, placeholder_id=placeholder_id)


def _resolve_review_markup(raw_profile: dict[str, Any]) -> ReviewMarkup:
    review_markup_raw = raw_profile.get("review_markup", {})
    if review_markup_raw is None:
        review_markup_raw = {}
    if isinstance(review_markup_raw, bool):
        enabled = review_markup_raw
    elif isinstance(review_markup_raw, dict):
        enabled = expect_bool(review_markup_raw,
            "enabled", default=DEFAULT_REVIEW_MARKUP["enabled"],
        )
    else:
        raise ValueError("Profile key 'review_markup' must be a boolean or mapping when present.")
    return ReviewMarkup(enabled=enabled)


def _resolve_fonts(raw_profile: dict[str, Any]) -> dict[str, str]:
    fonts_raw = raw_profile.get("fonts")
    if fonts_raw is None:
        return {}
    if not isinstance(fonts_raw, dict):
        raise ValueError("Profile key 'fonts' must be a mapping when present.")
    fonts: dict[str, str] = {}
    for key in FONT_KEYS:
        value = expect_str(fonts_raw, key, required=False)
        if value:
            fonts[key] = value
    return fonts


def _resolve_margins(raw_profile: dict[str, Any]) -> Margins:
    margins_raw = raw_profile.get("margins", {})
    if margins_raw is None:
        margins_raw = {}
    if not isinstance(margins_raw, dict):
        raise ValueError("Profile key 'margins' must be a mapping when present.")

    unit = normalize_margin_unit(
        expect_str(margins_raw, "unit", required=False, default=DEFAULT_MARGINS["unit"])
    )
    paper_size = normalize_paper_size(
        expect_str(margins_raw, "paper_size", required=False, default=DEFAULT_MARGINS["paper_size"])
    )
    values = {
        "top": expect_positive_number(
            margins_raw, "top", default=DEFAULT_MARGINS["top"], required=False
        ),
        "right": expect_positive_number(
            margins_raw, "right", default=DEFAULT_MARGINS["right"], required=False
        ),
        "bottom": expect_positive_number(
            margins_raw, "bottom", default=DEFAULT_MARGINS["bottom"], required=False
        ),
        "left": expect_positive_number(
            margins_raw, "left", default=DEFAULT_MARGINS["left"], required=False
        ),
    }
    if unit not in MARGIN_UNIT_CHOICES:
        allowed = ", ".join(MARGIN_UNIT_CHOICES)
        raise ValueError(f"Profile key 'margins.unit' must be one of: {allowed}.")
    if paper_size not in MARGIN_PAPER_SIZE_CHOICES:
        allowed = ", ".join(MARGIN_PAPER_SIZE_CHOICES)
        raise ValueError(f"Profile key 'margins.paper_size' must be one of: {allowed}.")
    cm = 2.54 if unit == "in" else 1.0
    twips = 1440 if unit == "in" else 1440 / 2.54
    for axis, (first, second) in enumerate((("left", "right"), ("top", "bottom"))):
        a, b = values[first], values[second]
        if (a + b) * cm >= PAPER_CM[paper_size][axis] or (
            round(a * twips) + round(b * twips) >= PAPER_TWIPS[paper_size][axis]
        ):
            raise ValueError(
                f"The {first} and {second} margins ({a:g} and {b:g} {unit}) "
                f"leave no text area on {paper_size} paper."
            )
    return Margins(unit=unit, paper_size=paper_size, **values)


def resolve_profile(
    config: dict[str, Any],
    profile_name: str | None,
    *,
    config_path: Path | None = None,
) -> Profile:
    config_dir = (
        config_path.expanduser().resolve().parent
        if config_path is not None
        else Path.cwd().resolve()
    )
    selected_name, raw_profile = _select_profile(config, profile_name)
    imports = raw_profile.get("imports", {})
    if not isinstance(imports, dict):
        raise ValueError("imports must map aliases to profile names.")
    for alias, target in imports.items():
        if not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", alias):
            raise ValueError(f"Invalid import alias {alias!r}. Use a short name such as supplement.")
        if not isinstance(target, str) or target not in config["profiles"] or target == selected_name:
            raise ValueError(f"Import {alias!r} must name another profile, found {target!r}.")

    values = _resolve_profile_values(raw_profile, config_dir=config_dir)
    manuscript_sources = values["manuscript_sources"]
    lint_sources = values["lint_sources"]
    author_metadata = values["author_metadata"]
    bibliography = values["bibliography"]
    csl = values["csl"]
    journal = values["journal"]
    description = values["description"]
    csl_search_dirs = values["csl_search_dirs"]
    resource_paths = values["resource_paths"]
    output_dir = values["output_dir"]
    output_stem = values["output_stem"]
    pdf_out = values["pdf_out"]
    docx_out = values["docx_out"]

    (
        page_numbers,
        line_spacing,
        line_numbering,
        references_new_page,
    ) = _resolve_layout_settings(raw_profile)

    figures = _resolve_figures(raw_profile)
    if figures.legends_only:
        from .packet import packets

        choices = [p for p in packets(config).values() if selected_name in p.profiles]
        if not choices or any(selected_name not in p.figures_from for p in choices):
            raise ValueError(f"Legends-only profile {selected_name!r} needs a packet and must be listed "
                             "in figures_from for every packet using it.")

    review_markup = _resolve_review_markup(raw_profile)
    tables = raw_profile.get("tables", {})
    if not isinstance(tables, dict) or tables.get("placement", "in_place") not in TABLE_PLACEMENT_CHOICES:
        raise ValueError("tables.placement must be in_place or at_call.")

    margins = _resolve_margins(raw_profile)

    return Profile(
        name=selected_name,
        description=description,
        manuscript_sources=manuscript_sources,
        lint_sources=lint_sources,
        author_metadata=author_metadata,
        bibliography=bibliography,
        csl=csl,
        journal=journal,
        csl_search_dirs=csl_search_dirs,
        resource_paths=resource_paths,
        output_dir=output_dir,
        output_stem=output_stem,
        pdf_out=pdf_out,
        docx_out=docx_out,
        page_numbers=page_numbers,
        line_spacing=line_spacing,
        line_numbering=line_numbering,
        references_new_page=references_new_page,
        margins=margins,
        figures=figures,
        tables=Tables(tables.get("placement", "in_place")),
        review_markup=review_markup,
        fonts=_resolve_fonts(raw_profile),
        limits=_resolve_limits(raw_profile),
        imports=imports,
    )


def load_profile(config_path: Path, profile_name: str | None = None) -> Profile:
    return resolve_profile(load_config(config_path), profile_name, config_path=config_path)


def profile_names(config: dict[str, Any]) -> list[str]:
    profiles = config.get("profiles")
    return list(profiles) if isinstance(profiles, dict) else []
