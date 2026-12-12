from __future__ import annotations

import json
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


from makedoc.build import PANDOC_FROM
from makedoc.lint import lint_source
from makedoc.prepare import apply_review_markup
from makedoc.refs import audit_references, load_bibliography_keys, scan_citations
from support import needs_pandoc, nodes


class MarkdownScanningTests(unittest.TestCase):
    def write_source(self, content: str) -> Path:
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        path = Path(temp_dir.name) / "source.md"
        path.write_text(textwrap.dedent(content).lstrip(), encoding="utf-8")
        return path

    def test_lint_ignores_placeholders_and_manual_cites_inside_fenced_blocks(self) -> None:
        source = self.write_source(
            """
            # Demo

            ```python
            placeholder = "[REF]"
            example = "(Smith 2020)"
            ```

            ```{=openxml}
            <w:t>@literalCodeExample</w:t>
            ```
            """
        )

        errors = lint_source(source)

        self.assertEqual(errors, [])

    def test_reference_audit_ignores_citations_inside_fences_and_inline_code(self) -> None:
        source = self.write_source(
            """
            # Demo

            Use `[@literalExample2026]` syntax in documentation.

            Narrative cite: @realKey2026.

            ~~~markdown
            [@fencedOut2026]
            ~~~
            """
        )

        hits = scan_citations(source)

        self.assertEqual([(hit.key, hit.line) for hit in hits], [("realKey2026", 5)])

    def test_lint_accepts_escaped_pipe_table_cells(self) -> None:
        source = self.write_source(
            r"""
            # Demo

            | Column A | Column B |
            | --- | --- |
            | alpha \| beta | value |
            | gamma | another value |
            """
        )

        errors = lint_source(source)

        self.assertEqual(errors, [])

    def test_lint_allows_parenthesized_pandoc_citations_with_acronyms(self) -> None:
        source = self.write_source(
            """
            # Demo

            Fixed-bin distributions (FD [@brown2015FilterDarklyPopulation; @surovell2007NoteUseTemporal])
            and kernel density estimates (KDE [@bronkramsey2017MethodsSummarizingRadiocarbon])
            are alternatives.
            """
        )

        errors = lint_source(source)

        self.assertEqual(errors, [])

    def test_lint_still_flags_mixed_manual_author_year_citations(self) -> None:
        source = self.write_source(
            """
            # Demo

            This still needs conversion (Smith 2020; @doe2021ConvertedAlready).
            """
        )

        errors = lint_source(source)

        self.assertEqual(len(errors), 1)
        self.assertIn("Possible manual author-year citation", errors[0].message)


def test_lint_citations_and_review_share_literal_boundaries(tmp_path: Path) -> None:
    literal = "[REF] (Smith 2020) [@hidden] {++literal++}"
    lines = [
        "Code samples:",
        "",
        f"    {literal}",
        "",
        "> ```markdown",
        f"> {literal}",
        "> ```",
        "",
        "Use ``a `delimiter`",
        f"{literal}`` and [@visible].",
        f"Before <!-- `{literal} --> {{++new `fn()`++}} after.",
        "A comment <!-- starts",
        f"{literal}",
        "--> and ends. {--old--}",
    ]
    source = tmp_path / "main.md"
    source.write_text("\n".join(lines))
    assert lint_source(source) == []
    assert [(hit.key, hit.line) for hit in scan_citations(source)] == [("visible", 10)]
    expected = lines.copy()
    expected[10] = f"Before <!-- `{literal} --> **[+ new `fn()` +]** after."
    expected[13] = "--> and ends. **[- old -]**"
    assert apply_review_markup(lines, enabled=True) == expected


def test_prose_continuations_do_not_become_indented_code(tmp_path: Path) -> None:
    source = tmp_path / "main.md"
    source.write_text(
        "# Title\n    indented [@code].\n\n"
        "Paragraph\n    continues [@first].\n\n"
        "- List item\n\n    still prose [@second].\n\n      literal [@hidden]\n\n"
        "```literal [@hidden]``` then [@third].\n"
    )
    assert [hit.key for hit in scan_citations(source)] == ["first", "second", "third"]


@needs_pandoc
def test_citation_audit_matches_parsed_unicode_keys(tmp_path: Path) -> None:
    source = tmp_path / "main.md"
    source.write_text(
        "Result (GLM [@García2020]).\n\n"
        "See @Łukasz2020 and [@Ångström.2; @王2021].\n\n"
        "Write \\@literal or `[@code]`.\n"
    )
    refs = tmp_path / "refs.yaml"
    refs.write_text("references: [{id: García2020}, {id: Ångström.2}, {id: 王2021}]\n")
    document = json.loads(subprocess.check_output(["pandoc", "-f", PANDOC_FROM, "-t", "json", source]))
    parsed = [item["citationId"] for cite in nodes(document, "Cite") for item in cite["c"][0]]
    audit = audit_references(load_bibliography_keys(refs), [source])
    assert [hit.key for hit in audit.hits] == parsed
    assert [(hit.key, hit.line) for hit in audit.unknown] == [("Łukasz2020", 3)]
    assert lint_source(source) == []


if __name__ == "__main__":
    unittest.main()
