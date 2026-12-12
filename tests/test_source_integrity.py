from __future__ import annotations

from pathlib import Path

import pytest

from makedoc.lint import lint_source, lint_tables
from makedoc.refs import load_bibliography_keys


@pytest.mark.parametrize("separator", ["|---|---|", "-|-", "|:-|-:|", "---+---"])
def test_table_width_comes_from_the_separator(tmp_path: Path, separator: str) -> None:
    source = tmp_path / "field.md"
    source.write_text(f"| Place | Site | Count |\n{separator}\n| Hobart | Mary | 2149 |\n")

    errors = lint_tables([source])
    assert lint_source(source) == errors
    assert [(error.source, error.line) for error in errors] == [(source, 1), (source, 3)]
    assert "table header" in errors[0].message
    assert "table row" in errors[1].message
    assert all("expected 2 cells, found 3 (separator on line 2)" in error.message for error in errors)


def test_build_preflight_only_flags_cells_pandoc_would_drop(tmp_path: Path) -> None:
    source = tmp_path / "table.md"
    source.write_text(
        "[REF]\n\n"
        "Place | Count\n---|---\n| Hobart |\n\n"
        "> | Place |\n> |---|\n> | Perth | 193 |\n"
    )
    assert [e.line for e in lint_tables([source])] == [9]
    assert [e.line for e in lint_source(source)] == [1, 5, 9]


def test_table_pipes_in_literals_and_math_do_not_create_cells(tmp_path: Path) -> None:
    source = tmp_path / "table.md"
    source.write_text(
        "Expression | Result\n---|---\n"
        "`x | y` | `a | b`\n"
        "| x \\| y | $P(A|B)$ |\n"
        "| x <!-- | --> | \\(x|y\\) |\n"
        "| x | y | `a|b`\n"
    )
    assert [e.line for e in lint_source(source)] == [6]
    assert [e.line for e in lint_tables([source])] == [6]


@pytest.mark.parametrize("titles", [("North", "South"), ("South", "North")])
def test_duplicate_csl_ids_name_both_records(tmp_path: Path, titles: tuple[str, str]) -> None:
    path = tmp_path / "refs.yaml"
    path.write_text(
        "references:\n"
        f"  - {{id: field, citation-key: field, title: {titles[0]}}}\n"
        "  - {id: unrelated}\n"
        f"  - {{id: field, citation-key: field, title: {titles[1]}}}\n"
    )
    with pytest.raises(ValueError, match="refs.yaml: duplicate bibliography id 'field' in entries 1 and 3"):
        load_bibliography_keys(path)


@pytest.mark.parametrize(("entry", "problem"), [
    ("{id: north, citation-key: south}", "citation-key 'south' but id 'north'"),
    ("{citation-key: north}", "non-empty string 'id'"),
    ("{id: ' '}", "non-empty string 'id'"),
    ("{id: 123}", "non-empty string 'id'"),
    ("north", "must be a mapping"),
])
def test_invalid_bibliography_entry_names_the_record(tmp_path: Path, entry: str, problem: str) -> None:
    path = tmp_path / "refs.yaml"
    path.write_text(f"references:\n  - {{id: first}}\n  - {entry}\n")
    with pytest.raises(ValueError, match=f"refs.yaml: bibliography entry 2 .*{problem}"):
        load_bibliography_keys(path)


def test_csl_id_without_redundant_citation_key_is_valid(tmp_path: Path) -> None:
    path = tmp_path / "refs.yaml"
    path.write_text("references: [{id: García2020}, {id: north, citation-key: north}]\n")
    assert load_bibliography_keys(path) == {"García2020", "north"}
