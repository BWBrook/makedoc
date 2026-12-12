# Changelog

## 3.0.0 (2026-12-12)

Build and verify related manuscripts together, review the changes in a private proof, then export the files you inspected. See [MIGRATING.md](MIGRATING.md) before moving an existing pin. [The quick start](README.md#quick-start) covers a first manuscript and a revision.

This major release isolates Pandoc templates, rejects multipage image files and changes inferred document titles. Journal production layouts are experimental. The author still checks the pages, identity clues and journal requirements before submission.

### Starting and checking a paper

- Start new projects with an authored and a blind profile, working reviewer and editor packets, and private output folders in a new `.gitignore`. Refuse to initialise through linked destinations.
- Add `check --resolved` to report parsed link, citation and image problems together before rendering. Add `show --origins` and profile-aware `doctor` with font, conversion and optional preview checks.
- Add `--json` to check, build, verify and pack. Report stable findings, source locations, per-profile results, measurements, unrun phases and installed paths. Preserve text output and exit status by default.
- Add `max_abstract_words` and `required_sections` under `limits`. Count prose and lists in the identified section before layout and report measurements during resolved checks and verification.
- Add a profile PDF page limit enforced before installing any outputs. Verify the paper dimensions of each page. DOCX-only builds report the limit as unmeasured.
- Reject unreadable, encrypted or multipage local PDF images before writing either format. Name the affected profile and figure where known. Reserve `makedoc-inventory` for private filter observations.
- Use isolated Pandoc defaults for both ordinary and verified builds. Record this policy and the Poppler converter version in build receipts. See [migration notes](MIGRATING.md).
- Use the same plain title property for PDF and DOCX, preserving Unicode independently of PDF font substitutions. An ordinary second-level heading no longer becomes a subtitle.
- Warn on visible review tokens with expansion off and on raw body content absent from a requested format. Resolved and strict builds reject these differences. A deliberately enabled review build records the affected lines.
- Fingerprint selected CSL records, style and local parents in resolved checks and verification. Honour `nocite` selections and flag shared DOI values for inspection.

### Automatic references and layout

- Generate local figure references from empty `.xref` and `.number` links. Preserve manual references and the citation namespace. Reject missing, ambiguous or unnumbered automatic targets.
- Resolve `imports` across related profiles, including reciprocal references. Keep external labels as plain text and record the dependency hashes. Reserve the `makedoc-imports` metadata key.
- Support explicitly numbered native tables with linked references and a shared caption in both formats. Reject nested, ambiguous or incomplete numbered wrappers.
- Support linked equations with an independent counter, right-aligned PDF tags and editable Word maths. Reject ambiguous displays and manual tags inside numbered wrappers.
- Carry `fig-alt` through to Word, including unnumbered and repeated graphics. Check embedded bytes, descriptions and placed resolution per use. Add `limits.require_figure_alt` and Pillow for image measurements.
- Keep Word heading rows with their table, permit unusually tall rows to continue and flag them for inspection. TeX vertical overflow now identifies large cells worth checking.

### Verification and private proofs

- In verification, capture a private source inventory before arranging the document. Check occurrences of paragraphs, figures, visible captions, links, citations, equations, headings, notes, code blocks and tables before rendering.
- Verify local link destinations against the planned identifiers, Word bookmarks and TeX label map. Reject links swapped between otherwise valid targets.
- Check actual Word paragraphs, headings, notes, captions, native table cells, maths and title properties during verification. Stop before publication on a contradicted passage.
- Compare distinct PDF passages, signed values and native table rows with the planned text. Report uncertain matches and page breaks separately from contradictions.
- Check painted PDF image uses and match comparable raster pixels. Record placed size, effective resolution and page. Summarise verification evidence per format.
- Add `verify --proof DIR`. Install a fresh private offline report, a versioned receipt, inspection details and read-only copies of the verified documents under the batch rollback guard.
- Show per-use artwork, alt text and measured placement in an offline proof. Give uncertain passages a short excerpt or origin.
- Compare an intact previous proof with `verify --proof DIR --against PREVIOUS`. Show changed values, artwork, labels, cited works, text, membership and layout separately.
- Focus revision excerpts on the first visible difference. Point to the affected row of a named table and the changed occurrence of a repeated bound value.
- Add optional page thumbnails and private LibreOffice previews of DOCX files. Report renderer identity and preview pagination separately.

### Packets and artwork

- Declare named packets with exact profile, format, delivery name and audience. `verify --packet NAME --proof DIR` verifies all selected documents and labels the delivery files in the proof.
- Extend `verify --anonymous` to imports, contact clues, links, embedded media metadata, package parts, review traces and header or footer text. Withhold private values from failure reports.
- Block packets missing the target of a cross-document reference. Link each referenced file from the private proof.
- Export a named packet from one intact proof with `makedoc pack NAME --from DIR --out NEW_DIR`. Check delivery names, roles, hashes and proof integrity before and after installation.
- Show a runnable export command in each packet proof and after verification. Explain unexpected office lock files and Finder metadata without printing their names.
- Extend batch publication to a fresh directory with exclusive installation, pre- and post-copy checks and rollback of earlier files.
- Bind explicit `delivery` artwork to figure IDs and computed filenames. `figures_from` adds checked originals to packets. Compare manuscript graphics and proposed deliveries side by side.
- Add `figures.placement: legends_end`. Require complete production artwork and a declared packet for any legends-only profile, including previews.
- Place and number separate legends and explicitly numbered tables by first mention with `legends_at_call` and `tables.placement: at_call`. Warn about stale numeric links to numbered tables.

### Tests and documentation

- Ignore local proof and handover folders in the tool checkout as well as newly initialised projects.
- Test the built wheel from a fresh directory on Python 3.10 in CI, including a blind proof and byte-for-byte export.
- Update installation, upgrade and handover instructions for the v3 command.
- Add a separate four-profile synthetic study to exercise a shared article, blind copy, supplement and two-page brief.
- Download the CI Pandoc installer into the runner's temporary directory so a clean checkout reports clean manuscript provenance.
- Simplify contributor instructions while retaining the build, compatibility and fixture checks.

### Build and source integrity

- Stage all selected profiles before replacing final files. Reject collisions with build inputs, work files or other selected outputs. On a strict warning or failed render, keep previous outputs and manifests intact. Restore previous files on a replacement error.
- Check input identity before installation and record hashes from the build, including manuscript files found by the TeX recorder. Retained work directories no longer seed the next build.
- Reject duplicate explicit YAML keys, ambiguous CSL IDs, quoted author flags, invalid profile names, non-file inputs and impossible margins. Keep YAML merge overrides and render multiple corresponding-author stars literally.
- Detect excess pipe-table cells before parsing. Lint also checks short rows against the separator. Improve Unicode citekeys and share code and comment handling across lint, citation checks and review markup.
- Check every source boundary, protect occupied placeholders and preserve captions across Markdown hard breaks. Correct the previous anonymity guidance. See [migration notes](MIGRATING.md).

### Submission checks and layout

- Add `makedoc verify` to lint sources, audit parsed citations, strictly build both formats, check PDF pages and link destinations, check DOCX bookmarks, media and drawing dimensions, and validate the installed files and manifest before releasing backups. Verified manifests include counts and anonymous mode. PDF inspection uses `pypdf`.
- Add `verify --anonymous` to reject profile author data and identifying metadata in the parsed manuscript, PDF information and XMP, and DOCX properties. Existing authored builds retain their metadata.
- Warn on incorrect numeric figure links, absent or repeated figure targets, duplicate supplementary numbers and final TeX overflow greater than 1 pt. DOCX-only builds also check figure links. Check excess cells outside `lint_sources` during `check`.
- Scale DOCX drawings in both dimensions, reserve caption space and bind the correct image and caption in either order. Start line numbering at 1 and restart at level-one headings in section mode. Document the existing PDF and Word spacing multipliers.
- Rank CSL matches across local and remote sources. Show style IDs, require `--style-id` for weak or ambiguous results, honour `--force` and validate downloads before replacement. Record local independent parents and warn on remote ones. See [migration notes](MIGRATING.md).

### Build efficiency

- Parse the config once per command. Reuse validated profiles, tool versions, shared bibliography keys, local CSL parent lookups and input hashes within a build. Recheck each distinct input before installing the batch.
- Index images and citations together, prepare DOCX image replacements without retaining every parsed manuscript in memory, and read only 26 bytes for the PNG header check. Invalid or truncated headers now name the image.
- Skip the second Pandoc PDF call when TeX has settled. Retain it for pagewise line numbering, missing auxiliary data and rerun signals. Preserve unrelated warnings and report unresolved rerun requests. Add a regression where a page reference silently changes line wrapping.
- During metadata inspection, recognise short and running authors, author notes, affiliations and PDF author aliases. Skip generated image destinations while still checking the authored image text and file properties.

## 2.0.1 (2026-11-20)

### Fixed

- The manifest's `manuscript_git.dirty` ignores the PDF, DOCX and manifest files that the config's profiles write. A repository that tracks its built outputs was recorded as dirty on every second build.
- `manuscript_git` is `null` in a repository with no commit.
- Docs: a missing figure image fails `makedoc build`; `makedoc check` does not look at image files.

## 2.0.0 (2026-11-20)

makedoc becomes an installable command-line tool. [MIGRATING.md](MIGRATING.md) gives the v1 to v2 steps.

### Changed

- The Makefile and `scripts/` are replaced by the `makedoc` command: `build`, `check`, `profiles`, `show`, `init`, `doctor`, `csl`.
- A manuscript repository pins makedoc by release tag or commit in its `uvx` invocation, not by the HEAD of a shared checkout.
- Authors, figures, the bibliography anchor and page breaks are arranged on the document after Pandoc has parsed it (a Lua filter), not by matching lines of Markdown. Code blocks, code spans and HTML comments can no longer be mistaken for structure.
- A paragraph holding only an image is a figure whether or not it has an attribute block. Review markup is expanded in figure captions.
- Every build starts from the sources in a private temporary directory. Builds can run concurrently, and there is no cache to go stale.
- `output_dir` is always relative to the config file. The v1 routing of `output_dir: dist` into the makedoc checkout is gone.
- Pandoc and LaTeX warnings are printed and recorded in the manifest. `--strict` makes them fail the build.
- A character the PDF font cannot render fails the build. v1 dropped it from the PDF.
- A 16-bit PNG with an alpha channel fails the PDF build. xelatex embeds such an image fully transparent, so v1 produced a blank figure.
- A missing LaTeX package (`lineno`, `geometry`, `etoolbox`) fails the build. v1 warned and built without the feature.
- DOCX output takes paper size, margins and page numbers from the profile, and carries title and author metadata.
- `csl` is optional.
- Each figure has one label. `pages` and `inline` placement print `Fig. 1. Caption` with the image; Pandoc's second `Figure 1:` caption, which v1 also printed, is gone. Caption and image share a page, the image is centred and scaled to fit. With line numbering on, each caption line is numbered and the image is not.
- DOCX page breaks are `pageBreakBefore` on the paragraph that starts the page, not standalone paragraphs.
- A manuscript's own `header-includes` metadata reaches the LaTeX preamble. It was dropped before.

### Added

- LaTeX fallbacks for Greek letters, relations, arrows and Unicode sub- and superscripts in body text.
- `fonts` profile key for the PDF main, sans, mono and math fonts.
- `makedoc init` starter layout and `makedoc doctor` environment check.
- `--all` and repeatable `-p` to act on several profiles in one call.
- Manifest records the makedoc version and installed commit, the manuscript repository's commit, figure image hashes and warnings.
- A top-level `common:` config key for YAML anchors.
- `figures.placement: in_place` leaves each figure where it is written.
- PDF figure images are converted to PNG for the DOCX.

### Fixed

- In-text figure links were dead in the PDF in `captions_page` mode.
- The fixture figures were 16-bit RGBA PNGs and invisible in every fixture PDF; they are now 8-bit.
- An empty bibliography is accepted when nothing is cited.
- `line_numbering: section` never restarted the numbers.
- A document with a YAML title block ignored `page_numbers` on its first page.
- Without a `References` heading, end-of-document figures came before the bibliography.
- The citation audit truncated keys containing `/`, `&` or `?`.
- Captions containing a bracketed citation, and image paths with a title or angle brackets, escaped image checks.
- A mistyped optional profile value was silently replaced by the default.
- DOCX images could overflow the text area set by the profile margins.
- Figure lines and citations inside HTML comment blocks were extracted and linted.
- A standalone supplement received a "Supplementary Information" divider page.

### Removed

- Profile keys `golden_contract` and `edgecases` (they served makedoc's own tests).
- `make-vars`, the profile cache, `profile-scaffold`, `diagnose`, the dependency installer and the `wsl-smoke` target.
- GitHub Actions annotations from lint output.

## 1.0.0

The Makefile-driven tool, frozen at tag `v1.0.0`.
