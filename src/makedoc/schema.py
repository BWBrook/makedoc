"""Shared schema constants for makedoc profile configuration."""

from __future__ import annotations

from pathlib import Path


DEFAULT_CONFIG = Path("settings/build.yaml")

PAGE_NUMBERING_DEFAULT = "lower_right"
PAGE_NUMBERING_CHOICES = ("lower_right", "none")
LINE_SPACING_CHOICES = ("single", "1.1", "1.25", "1.5", "2")
LINE_NUMBERING_CHOICES = ("continuous", "page", "section", "none")
LEGENDS_ONLY = ("legends_end", "legends_at_call")
TABLE_PLACEMENT_CHOICES = ("in_place", "at_call")
FIGURE_PLACEMENT_CHOICES = ("pages", "captions_page", "inline", "in_place", *LEGENDS_ONLY)
FIGURE_CAPTION_POSITION_CHOICES = ("top", "bottom")
MARGIN_UNIT_CHOICES = ("cm", "in")
PAPER_CM = {"a4": (21.0, 29.7), "letter": (21.59, 27.94)}
MARGIN_PAPER_SIZE_CHOICES = tuple(PAPER_CM)
PAPER_TWIPS = {
    size: (round(width * 1440 / 2.54), round(height * 1440 / 2.54))
    for size, (width, height) in PAPER_CM.items()
}

DEFAULT_FIGURE_SETTINGS = {
    "placement": "pages",
    "caption_position": "top",
    "placeholder_id": "figures",
}
DEFAULT_MARGINS = {
    "unit": "cm",
    "paper_size": "a4",
    "top": 1.5,
    "right": 1.5,
    "bottom": 1.5,
    "left": 1.5,
}
DEFAULT_REVIEW_MARKUP = {
    "enabled": False,
}

# `common` holds YAML anchors shared between profiles; makedoc itself ignores it.
ALLOWED_TOP_LEVEL_KEYS = {"default_profile", "profiles", "common", "packets"}
ALLOWED_PACKET_KEYS = {"anonymous", "files", "figures_from"}
ALLOWED_PROFILE_KEYS = {
    "description",
    "manuscript_sources",
    "lint_sources",
    "author_metadata",
    "bibliography",
    "csl",
    "journal",
    "csl_search_dirs",
    "output_dir",
    "output_stem",
    "page_numbers",
    "line_spacing",
    "line_numbering",
    "references_new_page",
    "figures",
    "tables",
    "margins",
    "review_markup",
    "fonts",
    "limits",
    "imports",
}
ALLOWED_LIMIT_KEYS = {"max_pdf_pages", "max_abstract_words", "required_sections", "require_figure_alt"}
ALLOWED_FIGURE_KEYS = {"placement", "caption_position", "placeholder_id"}
ALLOWED_TABLE_KEYS = {"placement"}
ALLOWED_MARGIN_KEYS = {"unit", "paper_size", "top", "right", "bottom", "left"}
ALLOWED_REVIEW_MARKUP_KEYS = {"enabled"}
FONT_KEYS = ("main", "sans", "mono", "math")

# Keys that existed in makedoc v1. Each maps to the instruction shown when a config still uses it.
REMOVED_PROFILE_KEYS = {
    "golden_contract": "fixture contracts are internal to makedoc's own tests; delete this key",
    "edgecases": "edge-case fixtures are internal to makedoc's own tests; delete this key",
}
