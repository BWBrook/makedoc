# makedoc

Manuscripts stay in their own repositories. Use the synthetic `testbed/`
fixture for regression work. Word review and reconciliation belong to
[the review workflow](docs/docx_review_boundary.md).

Keep source-level preparation in `prepare.py`. Structural changes belong in
`filters/structure.lua` on the Pandoc document. Use `markdown_scan.py` for
checks that need source line numbers. PDF and DOCX share `resolved.json`.
Fail or identify any content the build cannot preserve.

Manuscripts pin releases. Reserve breaking changes for major versions.
Record changes in `CHANGELOG.md`, document required user action with before
and after examples in `MIGRATING.md`, and keep [the reference](README.md)
and [agent primer](docs/makedoc_primer_for_agents.md) aligned.

Run `uv run pytest -q`. Update fixtures or tests with build behaviour changes.
After edits to preparation, layout, build, DOCX handling or Lua filters, run
`uv run makedoc build -c testbed/settings/build.yaml --all --strict` and
inspect the PDF and DOCX pages. Releases align `pyproject.toml`, the dated
changelog and the `vX.Y.Z` tag.
