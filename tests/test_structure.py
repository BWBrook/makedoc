"""What the structure stage (prepare_markdown + filters/structure.lua) guarantees."""

from __future__ import annotations

from pathlib import Path

import pytest

from makedoc.build import BuildError
from makedoc.profile import load_profile
from support import (
    FIGURES_DIR,
    arranged_figures,
    TESTBED_CONFIG,
    identifier,
    is_page_break,
    manuscript,
    nodes,
    needs_pandoc,
    resolve,
    text,
)

pytestmark = needs_pandoc

FIG = FIGURES_DIR / "fig1_dummy.png"
FIGURE_LINE = "![Draft.](missing.png){#fig-x}"


def labels(blocks: list) -> list[str]:
    return [text(strong) for strong in nodes(blocks, "Strong") if text(strong).startswith("Fig. ")]


def kinds(blocks: list) -> list[str]:
    return ["BREAK" if is_page_break(block) else block["t"] for block in blocks]


@pytest.mark.parametrize("source, literal", [
    (f"```markdown\n{FIGURE_LINE}\n```\n", FIGURE_LINE),
    (f"Use `{FIGURE_LINE}` here.\n", FIGURE_LINE),
    (f"Use ``a\n{FIGURE_LINE}\nb`` here.\n", f"a {FIGURE_LINE} b"),
    (f"``\n{FIGURE_LINE}\n``\n", FIGURE_LINE),
], ids=["fenced", "code-span", "multi-line-code-span", "code-span-on-own-lines"])
def test_figure_line_in_code_stays_literal(tmp_path: Path, source: str, literal: str) -> None:
    resolved = resolve(manuscript(tmp_path, "# T\n\n" + source))

    assert nodes(resolved.blocks, "Image") == []
    assert labels(resolved.blocks) == []
    assert [node["c"][1] for node in nodes(resolved.blocks, "Code") + nodes(resolved.blocks, "CodeBlock")] == [literal]


def test_relative_image_in_second_source_resolves_against_its_own_directory(tmp_path: Path) -> None:
    (tmp_path / "second" / "fig.png").parent.mkdir(parents=True)
    (tmp_path / "second" / "fig.png").write_bytes(FIG.read_bytes())

    resolved = resolve(manuscript(tmp_path, {
        "first/main.md": "# T\n\nText.\n",
        "second/figures.md": "![One.](fig.png){#fig-one}\n",
    }))

    assert resolved.images == [(tmp_path / "second" / "fig.png").resolve()]


def test_relative_image_in_second_source_does_not_fall_back_to_the_first_directory(tmp_path: Path) -> None:
    (tmp_path / "first" / "fig.png").parent.mkdir(parents=True)
    (tmp_path / "first" / "fig.png").write_bytes(FIG.read_bytes())
    profile = manuscript(tmp_path, {
        "first/main.md": "# T\n\nText.\n",
        "second/figures.md": "![One.](fig.png){#fig-one}\n",
    })

    with pytest.raises(BuildError, match="Image file not found: fig.png") as caught:
        resolve(profile)
    assert str((tmp_path / "second").resolve()) in str(caught.value)


def test_consecutive_figure_lines_are_each_extracted(tmp_path: Path) -> None:
    resolved = resolve(manuscript(tmp_path, (
        f"# T\n\nText.\n\n![One.]({FIG}){{#fig-one}}\n![Two.]({FIG}){{#fig-two}}\n![Three.]({FIG}){{#fig-three-s1}}\n"
    )))

    figures = arranged_figures(resolved.blocks)
    assert nodes(resolved.blocks, "Figure") == []
    assert [figure.id for figure in figures] == ["fig-one", "fig-two", "fig-three-s1"]
    assert [figure.label for figure in figures] == ["Fig. 1.", "Fig. 2.", "Fig. S1."]
    assert labels(resolved.blocks) == ["Fig. 1.", "Fig. 2.", "Fig. S1."]
    assert [figure.caption for figure in figures] == ["One.", "Two.", "Three."]
    assert [text(figure.image["c"][1]) for figure in figures] == ["One.", "Two.", "Three."]


def test_fixture_figures_are_all_extracted() -> None:
    resolved = resolve(load_profile(TESTBED_CONFIG, "fixture"))

    assert [figure.id for figure in arranged_figures(resolved.blocks)] == [
        "fig-fixture-main", "fig-fixture-richness", "fig-fixture-s1",
    ]
    assert labels(resolved.blocks) == ["Fig. 1.", "Fig. 2.", "Fig. S1."]
    assert resolved.warnings == []


@pytest.mark.parametrize("caption", ["Caption.", ""])
def test_bare_standalone_image_is_a_figure(tmp_path: Path, caption: str) -> None:
    resolved = resolve(manuscript(tmp_path, f"# T\n\nText.\n\n![{caption}]({FIG})\n\nMore text.\n"))

    assert kinds(resolved.blocks)[:3] == ["Header", "Para", "Para"]
    assert text(resolved.blocks[2]) == "More text."
    assert labels(resolved.blocks) == ["Fig. 1."]
    assert resolved.images == [FIG.resolve()]
    assert any("has no #id" in warning for warning in resolved.warnings)


def test_image_sharing_a_paragraph_with_text_is_not_a_figure(tmp_path: Path) -> None:
    resolved = resolve(manuscript(tmp_path, f"# T\n\nSee ![icon]({FIG}){{#fig-icon}} here.\n"))

    assert labels(resolved.blocks) == []
    assert nodes(resolved.blocks[1], "Image")
    assert resolved.images == [FIG.resolve()]


@pytest.mark.parametrize("placement", ["pages", "captions_page"])
def test_refs_anchor_without_references_heading_comes_before_end_figures(tmp_path: Path, placement: str) -> None:
    resolved = resolve(manuscript(
        tmp_path, f"# T\n\nText [@a].\n\n![One.]({FIG}){{#fig-one}}\n", figures={"placement": placement}
    ))

    refs = [i for i, block in enumerate(resolved.blocks) if block["t"] == "Div" and identifier(block) == "refs"]
    assert refs == [2]
    assert labels(resolved.blocks[3:])


@pytest.mark.parametrize("raw_break", ["\\clearpage", "```{=latex}\n\\clearpage\n```"], ids=["bare", "fenced-raw"])
def test_author_page_break_is_completed_for_docx_not_doubled(tmp_path: Path, raw_break: str) -> None:
    resolved = resolve(manuscript(tmp_path, f"# T\n\nAbstract.\n\n{raw_break}\n\n## Introduction\n\nBody.\n"))

    assert kinds(resolved.blocks)[:6] == ["Header", "Para", "BREAK", "BREAK", "Header", "Para"]
    formats = [block["c"][0] for block in resolved.blocks[2:4]]
    assert formats[1] == "openxml" and formats[0] in ("tex", "latex")


def test_source_file_ending_inside_an_open_div_is_reported(tmp_path: Path) -> None:
    profile = manuscript(tmp_path, {"a/one.md": "# T\n\n::: note\nUnclosed.\n", "b/two.md": "More.\n"})

    with pytest.raises(BuildError, match="unclosed block"):
        resolve(profile)


def test_clearpage_in_code_block_does_not_suppress_the_introduction_break(tmp_path: Path) -> None:
    resolved = resolve(manuscript(tmp_path, "# T\n\nAbstract.\n\n```\n\\clearpage\n```\n\n## Introduction\n\nBody.\n"))

    assert kinds(resolved.blocks)[:6] == ["Header", "Para", "CodeBlock", "BREAK", "BREAK", "Header"]
    assert [block["c"][0] for block in resolved.blocks[3:5]] == ["latex", "openxml"]


@pytest.mark.parametrize("new_page", [True, False])
def test_references_page_break_follows_the_setting(tmp_path: Path, new_page: bool) -> None:
    resolved = resolve(manuscript(
        tmp_path, "# T\n\nText.\n\n## References\n", references_new_page=new_page
    ))

    expected = ["Header", "Para", "BREAK", "BREAK", "Header", "Div"] if new_page else ["Header", "Para", "Header", "Div"]
    assert kinds(resolved.blocks) == expected


def test_explicit_refs_anchor_is_kept_and_not_duplicated(tmp_path: Path) -> None:
    resolved = resolve(manuscript(
        tmp_path, '# T\n\n## References\n\nIntro to the list.\n\n<div id="refs"></div>\n\nAfter.\n',
        references_new_page=False,
    ))

    assert kinds(resolved.blocks) == ["Header", "Header", "Para", "Div", "Para"]
    assert identifier(resolved.blocks[3]) == "refs"


def test_yaml_metadata_title_survives_and_makedoc_settings_do_not(tmp_path: Path) -> None:
    resolved = resolve(manuscript(tmp_path, {
        "a.md": "---\ntitle: The Real Title\n---\n\n# Heading\n\nText.\n",
        "b.md": "More text.\n",
    }))

    assert text(resolved.meta["title"]) == "The Real Title"
    assert "makedoc" not in resolved.meta
    assert nodes(resolved.blocks, "RawBlock") == []


def test_review_markup_in_figure_caption_is_expanded(tmp_path: Path) -> None:
    resolved = resolve(manuscript(
        tmp_path,
        f"# T\n\n![Caption {{++ added ++}} and {{-- cut --}}.]({FIG}){{#fig-a}}\n",
        review_markup={"enabled": True},
    ))

    [figure] = arranged_figures(resolved.blocks)
    assert figure.caption == "Caption [+ added +] and [- cut -]."
    assert [text(strong) for strong in nodes(figure.caption_para["c"][1:], "Strong")] == ["[+ added +]", "[- cut -]"]
    assert resolved.images == [FIG.resolve()]


def test_inline_placement_without_placeholder_warns_and_appends(tmp_path: Path) -> None:
    resolved = resolve(manuscript(
        tmp_path,
        f"# T\n\n![One.]({FIG}){{#fig-one}}\n\nText.\n\n## References\n",
        figures={"placement": "inline"},
    ))

    assert any('no <div id="figures"></div> placeholder found' in warning for warning in resolved.warnings)
    assert kinds(resolved.blocks)[-6:] == ["Div", "RawBlock", "Para", "RawBlock", "Para", "RawBlock"]
    assert identifier(resolved.blocks[-6]) == "refs"
    [figure] = arranged_figures(resolved.blocks)
    assert (figure.start, figure.position) == (len(resolved.blocks) - 5, "top")
    assert (figure.id, figure.label, figure.caption) == ("fig-one", "Fig. 1.", "One.")


@pytest.mark.parametrize("position", ["top", "bottom"])
def test_in_place_figures_stay_where_written(tmp_path: Path, position: str) -> None:
    resolved = resolve(manuscript(tmp_path, (
        f"# T\n\nBefore.\n\n![One.]({FIG}){{#fig-one width=50%}}\n\nMiddle.\n\n"
        f"![Supplement.]({FIG}){{#fig-extra-s1}}\n\n![Two.]({FIG})\n\n![]({FIG})\n\nAfter.\n\n## References\n"
    ), figures={"placement": "in_place", "caption_position": position}))
    blocks = resolved.blocks
    figures = arranged_figures(blocks)
    para = {text(block): i for i, block in enumerate(blocks) if block["t"] == "Para" and text(block)}

    assert [(figure.id, figure.label, figure.caption) for figure in figures] == [
        ("fig-one", "Fig. 1.", "One."), ("fig-extra-s1", "Fig. S1.", "Supplement."), ("", "Fig. 2.", "Two."),
    ]
    assert labels(blocks) == ["Fig. 1.", "Fig. S1.", "Fig. 2."]
    assert {figure.position for figure in figures} == {position}
    caption_offset = 1 if position == "top" else 3
    assert [blocks.index(figure.caption_para) - figure.start for figure in figures] == [caption_offset] * 3
    assert para["Before."] + 1 == figures[0].start
    assert figures[0].start + 5 == para["Middle."] == figures[1].start - 1
    assert figures[2].start == figures[1].start + 5
    bare = blocks[figures[2].start + 5]
    assert bare["t"] == "Para" and [node["t"] for node in bare["c"]] == ["Image"]
    assert bare["c"][0]["c"][1] == []
    assert figures[2].start + 6 == para["After."]
    assert figures[0].image["c"][0] == ["", [], [["width", "50%"]]]
    assert "Supplementary Information" not in [text(h["c"][2]) for h in nodes(blocks, "Header")]
    assert not any(is_page_break(block) for block in blocks[: para["After."]])
    assert resolved.warnings == []


def test_in_place_uncaptioned_image_does_not_leave_a_gap_in_figure_numbers(tmp_path: Path) -> None:
    resolved = resolve(manuscript(tmp_path, (
        f"# T\n\n![One.]({FIG}){{#fig-one}}\n\n![]({FIG})\n\n![Two.]({FIG}){{#fig-two}}\n"
    ), figures={"placement": "in_place"}))

    assert [figure.label for figure in arranged_figures(resolved.blocks)] == ["Fig. 1.", "Fig. 2."]


@pytest.mark.parametrize("opener", ["<!-- unfinished", "```text\nCode sample"])
def test_swallowed_source_boundaries_name_the_source(tmp_path: Path, opener: str) -> None:
    profile = manuscript(tmp_path, {
        "first.md": f"# Title\n\n{opener}\n",
        "second.md": "## Methods\n\nEssential measurements.\n\n<!-- note -->\n\nEnd.\n",
    })
    with pytest.raises(BuildError, match="first.md.*unclosed block"):
        resolve(profile)


@pytest.mark.parametrize("identifier", ["authors", "figures"])
def test_nonempty_placeholder_cannot_erase_prose(tmp_path: Path, identifier: str) -> None:
    profile = manuscript(
        tmp_path, f"# Title\n\n::: {{#{identifier}}}\nSix sites excluded.\n:::\n\n![Survey.]({FIG}){{#fig-s}}\n",
        figures={"placement": "inline"}, author_metadata=str(TESTBED_CONFIG.parent.parent / "manuscript/authors.yaml"),
    )
    with pytest.raises(BuildError, match=identifier + '.*contains content'):
        resolve(profile)


def test_markdown_hard_break_between_images_keeps_both_captions(tmp_path: Path) -> None:
    profile = manuscript(tmp_path, f"![First.]({FIG}){{#fig-x}}  \n![Second.]({FIG}){{#fig-y}}\n")
    figures = arranged_figures(resolve(profile).blocks)
    assert [(f.id, f.label, f.caption) for f in figures] == [
        ("fig-x", "Fig. 1.", "First."), ("fig-y", "Fig. 2.", "Second."),
    ]


@pytest.mark.parametrize("placement", ["in_place", "pages", "captions_page"])
def test_figure_links_use_the_arranged_number_without_rewriting_text(tmp_path: Path, placement: str) -> None:
    resolved = resolve(manuscript(tmp_path, (
        "# Survey\n\n[Fig. 1](#fig-map), [**2**](#fig-count), [S3](#fig-other-s2), "
        "[Figure S2](#fig-other-s2), [survey map](#fig-map), [1](#fig-missing).\n\n"
        f"![Counts.]({FIG}){{#fig-count}}\n\n![Area.]({FIG}){{#fig-map}}\n\n"
        f"![Other.]({FIG}){{#fig-other-s2}}\n"
    ), figures={"placement": placement}))
    assert resolved.warnings == [
        'figure link #fig-map reads "Fig. 1", expected Fig. 2.',
        'figure link #fig-count reads "2", expected Fig. 1.',
        'figure link #fig-other-s2 reads "S3", expected Fig. S2.',
        'missing figure target #fig-missing for link "1"',
    ]
    assert text(nodes(resolved.blocks, "Link")[0]["c"][1]) == "Fig. 1"


def test_figure_targets_and_supplement_numbers_must_be_distinct(tmp_path: Path) -> None:
    result = resolve(manuscript(tmp_path, (
        f"![One.]({FIG}){{#fig-a}}\n\n![Two.]({FIG}){{#fig-a}}\n\n"
        f"![Other.]({FIG}){{#fig-b-s1}}\n\n![Another.]({FIG}){{#fig-c-s1}}"
    )))
    assert "multiple figures have the same target #fig-a" in result.warnings
    assert "multiple figures are labelled Fig. S1." in result.warnings


def first_mentions(tmp_path, body, *, tables=True, figures=True):
    import yaml

    source = f"""# A survey

{body}

::: {{#tbl-total .numbered}}

| Sites | Days |
|-------|------|
| 22    | 37   |

: Follow-up at [](#fig-late){{.xref}}.

:::

![Label referencing [](#fig-early){{.xref}}.]({FIG}){{#fig-late}}

![First panel.]({FIG}){{#fig-early}}
"""
    manuscript(tmp_path, source,
               tables={"placement": "at_call" if tables else "in_place"})
    path = tmp_path / "build.yaml"
    config = yaml.safe_load(path.read_text())
    if figures:
        config["profiles"]["p"]["figures"] = {"placement": "legends_at_call"}
        config["packets"] = {"send": {"anonymous": False, "figures_from": ["p"],
                                      "files": [{"profile": "p", "format": "docx", "as": "report.docx"}]}}
    path.write_text(yaml.safe_dump(config))
    return resolve(load_profile(path))


def test_at_call_ties_order_and_caption_exclusions(tmp_path):
    # The moved table points to #fig-late before any eligible mention of that figure.
    proof = first_mentions(tmp_path, """See [](#tbl-total){.xref} and **[](#fig-early){.xref}**.

A second paragraph calls [](#fig-late){.xref} after [](#fig-early){.xref}.

End of text.""")
    assert not nodes(proof.blocks, "Image")
    paragraphs = [text(b) for b in proof.blocks if b["t"] == "Para"]
    assert paragraphs == [
        "See Table 1 and Fig. 1.",
        "Table 1. Follow-up at Fig. 2.",
        "Fig. 1. First panel.",
        "A second paragraph calls Fig. 2 after Fig. 1.",
        "Fig. 2. Label referencing Fig. 1.",
        "End of text.",
    ]
    assert len(nodes(proof.blocks, "Table")) == 1
    assert not proof.warnings


@pytest.mark.parametrize("fragment", [
    "- See [](#fig-early){.xref}.", "> See [](#fig-early){.xref}.",
    "## Heading [](#fig-early){.xref}", "A note.^[See [](#fig-early){.xref}.]",
    "::: {.aside}\nSee [](#fig-early){.xref}.\n:::",
])
def test_reject_first_mention_outside_top_level_paragraph(tmp_path, fragment):
    with pytest.raises(BuildError, match="First mention of #fig-early"):
        first_mentions(tmp_path, fragment + "\n\nSee [](#fig-early){.xref}, [](#fig-late){.xref}, [](#tbl-total){.xref}.")


@pytest.mark.parametrize("fragment", [
    "No mention.", "`[](#fig-late){.xref}`", "## References\n\nSee [](#fig-late){.xref}.",
    "::: {#refs}\nSee [](#fig-late){.xref}.\n:::",
    "| Site |\n|------|\n| [](#fig-late){.xref} |",
    "See [](#fig-late){.xref from=other}.",
])
def test_ineligible_mentions_cannot_determine_order(tmp_path, fragment):
    with pytest.raises(BuildError, match="Uncited #fig-late"):
        first_mentions(tmp_path, "Use [](#fig-early){.xref} and [](#tbl-total){.xref}.\n\n" + fragment)


def test_table_order_can_change_without_moving_figures(tmp_path):
    result = first_mentions(tmp_path, "Use [](#tbl-total){.xref}.\n\nAfter the call.", figures=False)
    assert [f.id for f in arranged_figures(result.blocks)] == ["fig-late", "fig-early"]
    assert text(result.blocks).index("Table 1. Follow-up") < text(result.blocks).index("After the call.")
    assert len(nodes(result.blocks, "Image")) == 2


def test_first_mention_includes_hand_links_and_checks_stale_table_numbers(tmp_path):
    result = first_mentions(tmp_path, "See [Table 3](#tbl-total), [these sites](#fig-early) and Fig. [](#fig-late){.number}.")
    assert any("expected Table 1" in warning for warning in result.warnings)
    assert "See Table 3, these sites and Fig. 2." in text(result.blocks)


def test_numbered_table_must_have_an_eligible_mention(tmp_path):
    with pytest.raises(BuildError, match="Uncited #tbl-total"):
        first_mentions(tmp_path, "Panels [](#fig-early){.number} and [](#fig-late){.number}.")
