from pathlib import Path

import pytest

from makedoc.cli import main
from makedoc.profile import load_config, load_profile
from makedoc.validate import validate_config
from support import manuscript, needs_pandoc, nodes, resolve, text


def test_repeated_sources_do_not_silently_drop_a_section(tmp_path: Path, capsys) -> None:
    config = tmp_path / "paper.yaml"
    config.write_text(
        "default_profile: paper\nprofiles:\n  paper:\n"
        "    manuscript_sources: [main.md, results.md]\n"
        "    manuscript_sources: [main.md]\n"
    )
    assert main(["check", "-c", str(config)]) == 1
    message = capsys.readouterr().err
    assert f"{config}:5" in message
    assert "duplicate YAML key 'manuscript_sources'" in message and "line 4" in message


def test_merged_profile_defaults_allow_explicit_overrides(tmp_path: Path) -> None:
    config = tmp_path / "paper.yaml"
    config.write_text(
        "default_profile: review\n"
        "common: &common\n"
        "  manuscript_sources: [main.md]\n  bibliography: refs.yaml\n"
        "  output_dir: out\n  output_stem: paper\n"
        "profiles:\n"
        "  review: &review\n    <<: *common\n    output_stem: review\n"
        "  final:\n    <<: [*review, *common]\n    output_stem: final\n"
    )
    assert load_profile(config).output_stem == "review"
    assert load_profile(config, "final").output_stem == "final"


def test_author_flag_must_be_boolean_before_check_or_build(tmp_path: Path, capsys) -> None:
    manuscript(tmp_path, "# Title", author_metadata="authors.yaml")
    authors = tmp_path / "authors.yaml"
    authors.write_text(
        "affiliations: {lab: University}\nauthors:\n"
        "  - name: Test Author\n    affiliations: [lab]\n"
        '    corresponding: "false"\n    email: private@example.org\n'
    )
    for command in ["check", "build"]:
        assert main([command, "-c", str(tmp_path / "build.yaml")]) == 1
        error = capsys.readouterr().err
        assert "authors.yaml" in error and "authors[1].corresponding" in error
        assert "private@example.org" not in error
    authors.write_text(authors.read_text().replace('"false"', "false\n    corresponding: true"))
    assert "duplicate YAML key 'corresponding'" in validate_config(tmp_path / "build.yaml", [])[0]


@needs_pandoc
def test_corresponding_author_stars_remain_literal_for_multiple_contacts(tmp_path: Path) -> None:
    (tmp_path / "authors.yaml").write_text(
        "affiliations: {lab: University}\nauthors:\n"
        "  - {name: A. First, affiliations: [lab], corresponding: true}\n"
        "  - {name: B. Second, affiliations: [lab], corresponding: true}\n"
        "  - {name: C. Third, affiliations: [lab], corresponding: false, email: private@example.org}\n"
    )
    profile = manuscript(tmp_path, "# Title", author_metadata="authors.yaml")
    blocks = resolve(profile).blocks
    assert text(blocks[1]) == "A. First*1, B. Second*1, C. Third1"
    assert not nodes(blocks[1], "Emph")
    assert "private@example.org" not in text(blocks)


@pytest.mark.parametrize(("margins", "problem"), [
    ({"left": float("nan")}, "finite"),
    ({"right": ".inf"}, "finite"),
    ({"unit": "in", "left": 5, "right": 5}, "left and right"),
    ({"paper_size": "letter", "unit": "in", "top": 5, "bottom": 6}, "top and bottom"),
    ({"left": 10.4999, "right": 10.4999}, "left and right"),
])
def test_invalid_text_area_fails_at_profile_resolution(tmp_path: Path, margins, problem) -> None:
    with pytest.raises(ValueError, match=problem):
        manuscript(tmp_path, "# Title", margins=margins)


@pytest.mark.parametrize(("body", "problem"), [
    ("profiles: [main]", "mapping"),
    ("profiles: {on: {}}", "profile name"),
    ("profiles: {' ': {}}", "profile name"),
    ("profiles: {main: {margins: {1: 3, extra: 4}}}", "unknown keys: 1, extra"),
])
def test_invalid_yaml_shape_is_diagnosed(tmp_path: Path, body: str, problem: str, capsys) -> None:
    config = tmp_path / "build.yaml"
    config.write_text(f"default_profile: main\n{body}\n")
    assert main(["check", "-c", str(config), "--all"]) == 1
    assert problem in capsys.readouterr().err


def test_input_directories_are_not_files(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="YAML file"):
        load_config(tmp_path)
    manuscript(tmp_path, "# Title", csl=".")
    problems = validate_config(tmp_path / "build.yaml", [])
    assert any("csl must be a file" in message for message in problems)
