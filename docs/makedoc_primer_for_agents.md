# makedoc primer for agents working in a manuscript repository

This guide covers v3. Start with the command that the paper already pins. For an older checkout, consult [MIGRATING.md](../MIGRATING.md). Leave that pin in place until the owner has checked the new outputs.

## 1. The arrangement

- Keep text, figures, bibliography and profiles in the manuscript repository. Install makedoc as a command. Never copy a paper into the tool repository.
- Use [uv](https://docs.astral.sh/uv/), Pandoc 3, XeLaTeX and Poppler. `makedoc doctor` checks the system and `makedoc doctor --all` also checks project requirements. LibreOffice is optional.
- Put the pin in one place, such as a `MAKEDOC` variable in the project's Makefile. This guide uses `makedoc` as shorthand for the pinned command.

```bash
uvx --from git+https://github.com/BWBrook/makedoc@v3.0.0 makedoc --version
```

## 2. Starting a new manuscript

Run `makedoc init manuscript` once for a new project. It refuses to replace existing work.

```text
manuscript/
  settings/build.yaml     profiles and packets, with paths relative to this file
  text/main.md            the manuscript
  text/figures.md         one figure per line
  authors.yaml            authors and affiliations
  references/refs.yaml    bibliography
```

Add `figures/` for images and `csl/` for a citation style. Run the following from `manuscript/`.

```bash
makedoc check --all --resolved
makedoc build
makedoc verify --packet review --proof proofs/r1
```

Open `proofs/r1/index.html`. Read both copies. Only the listed files may be exported from that proof. A successful build records machine checks. The author decides whether to send it.

The starter shares text between `main` and `blind`. `review` delivers the blind DOCX, `editor` the authored PDF. Keep `build/`, `proofs/` and `handoff/` private. `init` creates Git exclusions when there is no existing `.gitignore`.

File names are conventions. makedoc reads whatever the profile lists.

## 3. File contracts

### 3.1 Manuscript Markdown

```markdown
# Title

<div id="authors"></div>

## Abstract

Text with a citation [@alpha2020].

## Introduction

@beta2021 showed something. Several sources at once [@alpha2020; @gamma2022].

## Results

The pattern is in [](#fig-main-1){.xref}.

## References
```

- **Citations** use Pandoc keys only. `(Smith 2020)` typed by hand fails `makedoc check`.
- **`<div id="authors"></div>`** is replaced by the author block when the profile sets `author_metadata`. Without the placeholder the block follows the first `# Title`.
- **`## References`** receives the bibliography. Without it, the bibliography goes at the end.
- **Page breaks** are inserted after the author block, before the first `Introduction` heading and before `References` (`references_new_page: false` turns the last one off).
- **Symbols.** Type Greek letters, `≤ ≥ ≈ ≠ → ±`, and sub- or superscripts such as `CO₂` and `m⁻²` directly in body text, or write TeX math (`$\alpha \le 0.05$`). Inside code spans only characters the monospace font has will render. Missing glyphs fail the build by name.
- **Code blocks, code spans and HTML comments** are never treated as figures, headings or placeholders, and lint skips them. Commenting out a figure line removes the figure.

### 3.2 Figures

A figure is a paragraph that holds only an image. Write one per line with the path, ID and width.

```markdown
![Caption of the first figure.](../figures/fig1.png){#fig-main-1 width=90%}

![Caption of a supplementary figure.](../figures/figS1.png){#fig-main-s1 width=85%}
```

- The image path is relative to the Markdown file it is written in.
- `#fig-...` is the link target. Use `[](#fig-main-1){.xref}` or explicit text such as `[Figure 1](#fig-main-1)`. The build checks numeric links against the assigned numbers, including `S1`, and warns about missing or repeated figure targets. After moving figures, correct the links in the Markdown. Check panel references and descriptive links yourself.
- An ID ending in `-s1` marks a supplementary figure, `Fig. S1`.
- The text in `![...]` is the caption.

### 3.3 `authors.yaml`

```yaml
title_note: Optional line under the authors.
authors:
  - name: Jane A. Example
    affiliations: [aff1, aff2]
    corresponding: true
    email: jane@example.org
    orcid: 0000-0000-0000-0000
  - name: John B. Sample
    affiliations: [aff2]
affiliations:
  aff1: Department of Biology, Example University, City, Country
  aff2: Institute of Ecology, Example Centre, City, Country
```

Every author needs at least one affiliation key that exists under `affiliations`. Affiliations are numbered in order of first use. Write `corresponding: false` as a boolean without quotation marks. For blinded review, check both the text and file properties. Leaving out `author_metadata` alone cannot remove an identity from manuscript metadata.

### 3.4 Bibliography

Use Pandoc CSL YAML with a top-level `references:` list.

```yaml
---
references:
  - id: alpha2020
    citation-key: alpha2020
    type: article-journal
    title: Example paper title
    author:
      - family: Alpha
        given: Alice
    issued:
      - year: 2020
    container-title: Example Journal
    volume: '12'
    page: 101-118
...
```

Give each entry a unique string `id` equal to the key after `@` in the text. If present, `citation-key` must match it. Keep one bibliography file per repository.

### 3.5 Citation style

```bash
makedoc csl search "Ecology Letters"
makedoc csl fetch "Ecology Letters" --dest csl
```

Point `csl` at the selected file. With no `csl`, Pandoc uses its default author–date style. Fetch prefers exact IDs, then exact titles, with local files winning ties. For an ambiguous or partial match, pass the bracketed ID from search, for example `makedoc csl fetch "Ecology" --style-id ecology-letters`. Use `--force` for a remote refresh. If the style names an `independent-parent`, store that file in the repository and point its `href` to a local path relative to the directory where you run makedoc. Remote parents fail strict builds.

### Automatic references

Prefer `[](#fig-map){.xref}` for a full label or `Fig. [](#fig-map){.number}a` for a panel. Keep the brackets empty. The published labels follow source order on rebuild. Handwritten references stay as written.

To refer to another document, declare `imports: {supplement: si}` on the referring profile and use `[](#fig-sites-s1){.xref from=supplement}`. The destination has to exist in profile `si`. It is printed as text. Select both profiles for a joint delivery.

For a numbered table wrap one captioned Markdown table in a top-level `::: {#tbl-sites .numbered}` div. Close it with `:::`. Refer to it with `[](#tbl-sites){.xref}`.

For an equation, wrap a single `$$ ... $$` display in a top-level `::: {#eq-loss .numbered}` div. `[](#eq-loss){.xref}` prints “Eq. 1”. Avoid manual tags. Inspect the Word equation and the PDF tag after a revision.

### Titles, descriptions and tables

Use `title-meta` for a file title without an extra printed title. Mark a genuine subtitle after the leading title heading with `## A field survey {.subtitle}`. Check the title and author order on the page and in the file properties.

Use `fig-alt="…"` on the image to describe the visual evidence. With `limits.require_figure_alt: true` every manuscript image needs one. Review `measurements.artwork` for placed sizes and resolution in Word. `preview_dpi` measures the Word raster made from a PDF. Check the original artwork separately.

Review the first and last rows at page breaks. An estimated tall row in `measurements.table_reviews` needs visual inspection. If XeLaTeX clips a row, move long prose to the body or split the row in Markdown.

## 4. Build profiles

`settings/build.yaml` holds one or more profiles. The [README](../README.md) describes the keys. In this example two profiles share sources and use different layouts.

```yaml
default_profile: draft

common: &common
  manuscript_sources:
    - ../text/main.md
    - ../text/figures.md
  author_metadata: ../authors.yaml
  bibliography: ../references/refs.yaml
  csl: ../csl/journal.csl
  output_dir: ../build
  margins: {unit: cm, paper_size: a4, top: 2.0, right: 2.5, bottom: 2.0, left: 2.5}

profiles:
  draft:
    <<: *common
    output_stem: draft
    line_spacing: single
    line_numbering: none
    figures: {placement: in_place, caption_position: bottom}

  submission:
    <<: *common
    output_stem: manuscript
    line_spacing: 2
    line_numbering: continuous
    figures: {placement: captions_page}
```

`common` carries the YAML anchor. A profile may override a merged default once. Duplicate explicit YAML keys and unknown profile keys fail validation. Use finite positive margins that leave room for the text.

Select profiles with `-p NAME` (repeatable) or `--all`. With neither, `default_profile` is used. Build related profiles together so the command can share the parsed config, bibliography keys, file hashes and tool versions. Inputs are rechecked before installation. Nothing is cached across builds.

`line_numbering: section` restarts at level-one headings in both formats. The historical spacing presets `single`, `1.1`, `1.25`, `1.5` and `2` request PDF spreads of 1, 1.05, 1.125, 1.25 and 2 respectively. Word uses the literal multipliers. Confirm the journal's requirement before selecting a preset.

### Figure placement

| `figures.placement` | Result |
| --- | --- |
| `pages` (default) | Figures move after the references, one per page, each as `Fig. 1. Caption` with the image. |
| `captions_page` | A "Figure Captions" page lists all captions. Each figure then has its own page with the label only. |
| `inline` | All figures are gathered at `<div id="figures"></div>` in the text (the id is `figures.placeholder_id`). If the placeholder is missing they go at the end, with a warning. |
| `in_place` | Each figure stays where it is written, as `Fig. 1. Caption` with the image. Use it for a draft that reads with figures beside their text. A figure that does not fit the rest of a page starts the next one. |
| `legends_end` | Put legends after the references and send the artwork separately. Requires a declared production packet. |
| `legends_at_call` | Put each legend below the first citing paragraph. Requires a declared production packet. |

`figures.caption_position` is `top` or `bottom`. Inspect the caption and image together in both formats. With line numbering on, caption lines are numbered and the image is not.

makedoc arranges figures written at the top level of the document. An image inside a fenced div, a list or a table is left to Pandoc. Keep any captions it generates separate from makedoc's numbering.

Supply one readable, unencrypted page per local PDF image. Split multipage art into named figures or supply a single composite. The PDF output embeds them as they are, and the DOCX gets a 300 dpi PNG.

### LaTeX additions

A YAML metadata block at the top of a source file can add preamble lines after makedoc's layout.

```markdown
---
header-includes:
  - \usepackage{pdflscape}
---
```

A raw block (```` ```{=latex} ````) in the body is specific to LaTeX. A strict two-format build rejects raw content lost in either format.

### Page budgets

Set `limits: {max_pdf_pages: 2}` on the brief. `build --pdf` and `verify` check the real pages before replacing any files. Inspect an oversized draft with `--workdir DIR`. A DOCX-only build leaves this limit unmeasured.

Use `limits: {max_abstract_words: 250, required_sections: [abstract, availability]}` for source constraints. Give each section a unique heading ID. `check --resolved` measures abstract prose and lists, excluding headings, notes, maths, code, tables, captions and citations. Inspect declarations for substance yourself.

## 5. Checks, warnings and what a green build means

`makedoc check` reports invalid config or author data, missing declared inputs, a `[REF]` placeholder, a hand-typed author–year citation, a pipe-table header or row that disagrees with its separator, ambiguous bibliography IDs and missing citations. Unused references are counted. Plain `check` runs without Pandoc. Run `check --all --resolved` for parsed targets, citations, layout instructions and local images without rendering. It rejects structural warnings. Use `show --origins` to trace inherited values and `doctor -p NAME` to check a selected profile, its fonts and the PDF converter. `doctor --render-docx` also requires LibreOffice.

`makedoc build` permits unfinished citations in drafts. It always checks for excess table cells and ambiguous bibliographies. Close divs, code fences and comments within a source file. Leave author and figure placeholders empty. Keep all outputs and retained intermediates separate from the inputs.

Use `--strict` to reject warnings. The build stages all selected profiles. A render failure, strict warning or mid-build input edit leaves the last successful outputs untouched. Check status before using any file. With `--workdir DIR`, inspect rejected drafts in the work directory. A single-format build leaves the other format alone.

For submission, use `makedoc verify -p NAME`. It lints the sources, checks the citation keys Pandoc actually parsed, strictly builds both files, checks PDF destinations and DOCX bookmarks, embedded media and drawing dimensions, and checks the final hashes against the manifest. An independent count of parsed items checks the arrangement before writing, including the visible captions. External URLs are never followed for verification. For blind review, omit `author_metadata` and add `--anonymous` to reject identifying fields in the sources and in PDF information, XMP and DOCX properties. Remove the reported values at source. This command performs no redaction.

Inspect both files, including figures, acknowledgements and self-identifying text. DOCX fitting reserves estimated space above or below each drawing for its caption. Long captions can still split. In the PDF, horizontal or vertical overflow greater than 1 pt triggers a warning. Use `--workdir DIR` to inspect the affected passage in `DIR/latex/input.log`. The line numbers there refer to generated TeX.

If a blinded submission fails, look for short and running author names, affiliations and author notes in Markdown metadata as well as the main author field. A relative title image can stay in the manuscript. Its resolved file path is internal to the build.

Pandoc may run XeLaTeX more than once. makedoc requests another PDF build for pagewise numbering, missing auxiliary files or unresolved TeX references and layout. If that second call still reports a problem, fix the reference or inspect the log. Repeating the command starts with a fresh work directory. Re-export a PNG named in a header error before rebuilding.

### Machine-readable checks

Use `--json` on check, build, verify or pack for a versioned result. Read `findings` for source locations and remedies. Check exit status, `not_run` and `installed` before using outputs. A staged profile can belong to a failed batch. Keep the report private.

### Evidence and limitations

Treat `REVIEW_VISIBLE` and `RAW_BODY` as content checks. Resolve edits at the source, keep examples in code and use shared Markdown for results. A deliberate review profile may render edit traces.

Look under `measurements.citations` for selected record fingerprints and the local style chain. Investigate `CITATION_SHARED_DOI` before merging or deleting records. A digest records the input. Validation of the cited work stays with the authors.

On `LINK_DESTINATION` inspect the source ID and the rejected link in `--workdir`. A PDF link with an uncertain mapping needs a manual click. Imported references are labels in a separate file.

Review `verification.observations` in the private manifest. A confirmed Word passage refers to its literal text. Independently inspect complex fields, code layout, equations and superscripts.

Use the PDF page attached to a unique match. Treat `needs_inspection` as a question for a reader and `not_run` as missing evidence. A changed number in unique surrounding text can stop verification. Do not infer meaning from a matched digit.

Read the per-format coverage after verification. For PDF artwork inspect vector graphics, uncertain matches and suspected orphan captions. A matched raster establishes the recorded image data at a drawing operation. Look for cropping, overlays and unreadable labels yourself.

## 6. Reproducibility

Each build uses the bundled Pandoc templates in isolation from the user’s data directory. Keep required style settings explicit and inspect the new files before migrating.

The manifest `<output_stem>_build_manifest.json` records tool versions, manuscript Git state, resolved settings, warnings and SHA-256 hashes of declared build inputs, local figures and requested outputs. PDF builds add local manuscript dependencies found by the TeX recorder. Pin remote resources locally if they matter. Keep absolute paths in manifests and work files out of blinded submissions.

The makedoc version is fixed by the tag in the `uvx --from ...@TAG` spec. Use a commit hash there for an immutable pin. To move to a newer makedoc, try the new command in a disposable copy, inspect the files against the originals and change the pin only with the owner's agreement. Follow the paper's conventions for tracked files.

## 7. A wrapper Makefile

```make
MAKEDOC := uvx --from git+https://github.com/BWBrook/makedoc@v3.0.0 makedoc

.PHONY: all check
all:
	$(MAKEDOC) build --all --strict

check:
	$(MAKEDOC) check --all --resolved
```

Run it from the directory that holds `settings/`, or pass `-c path/to/build.yaml`.

## 8. Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `citation key 'x' is not in the bibliography` | Typo in the key, or the entry is missing. Fix the text or add the entry. |
| `Possible manual author-year citation` on a line that is not a citation | The lint matches `(Capitalised … 2020)`. Reword, or keep that file out of `lint_sources`. |
| `The PDF font has no glyph for these characters` | The character is in a code span, or is outside the fallback set. Use TeX math, or set `fonts.main` / `fonts.mono` to a font that has it. |
| `PNG files are 16-bit with an alpha channel` | xelatex would render them invisible. Re-save as 8-bit: `magick in.png -depth 8 out.png`. |
| `Image file not found` | A relative image path is resolved from the Markdown file's directory. Fix the path. |
| `Hyper reference 'fig-x' ... undefined` | The text links to a figure id that no figure line defines. |
| Author block missing | `author_metadata` is not set in the selected profile, or there is neither the placeholder nor a `# Title` heading. |
| Inline figures appear at the end | The `<div id="figures"></div>` placeholder is missing or its id differs from `figures.placeholder_id`. |
| Review markup shows as literal `{++ ++}` | `review_markup.enabled` is not `true` in the selected profile, or the token spans more than one line. |
| Need to see what makedoc did to the sources | `makedoc build --workdir /tmp/work` keeps `prepared.md` (joined sources), `resolved.json` (view the arranged document with `pandoc -f json -t markdown resolved.json`), `layout.tex` and the LaTeX log. |
| Unknown profile key error naming `golden_contract` or `edgecases` | v1 keys. Delete them. See [MIGRATING.md](../MIGRATING.md). |

## 9. Review markup (optional)

With `review_markup: {enabled: true}` in a profile, these single-line tokens render as bold bracketed traces in both outputs.

| Source | Meaning |
| --- | --- |
| `{++ added text ++}` | addition |
| `{-- deleted text --}` | deletion |
| `{~~ old ~> new ~~}` | substitution |
| `{>> note <<}` | reviewer note |

Tokens cannot nest or span lines. This produces visible traces only. It does not create Word tracked changes. For tracked changes and comment threads on the Markdown sources, use scrivmark.

## 10. Reading a private proof

Use `makedoc verify --all --proof proofs/r1` with a new directory. Read `index.html` offline, inspect the named files and check outstanding observations. Keep the whole directory private. `details.json` ties observations and `.C01` / `.V003` spans to the source. The proof is evidence of a machine check. Only a human can approve delivery.

Check the proof gallery against the displayed captions, image descriptions and both rendered documents. Keep all preview images inside the private proof.

To review a revision use `makedoc verify --all --proof proofs/r2 --against proofs/r1` with the intended selection. Check that profile and file membership agree, account for unpaired items and compare amended claims with the other displayed values. Report uncertain and missing evidence. Never infer agreement from hashes alone.

Count heading rows in a table difference. The excerpt identifies the first change it can locate. Check remaining rows and source changes outside the excerpt separately.

For page checks add `--thumbnails --render-docx` to `verify --proof DIR` when Poppler and LibreOffice are available. State the renderer. Check original DOCX files in Word separately when its pagination matters. Never deliver a PDF from `previews/`.

## 11. Selecting files for delivery

Apply `--anonymous` to a clean review selection and all its imports. Resolve any author, contact, package, attachment or local link issue in the source. Anonymous reports withhold excerpts and paths. Use `check --resolved` privately for other source errors. Personally review figures, acknowledgements, citations and public URLs.

Run `makedoc profiles` to confirm named packets. A packet declares `anonymous: true` or `false` and one or more `{profile: blind, format: docx, as: manuscript.docx}` entries in `files`. Run `verify --packet review --proof proofs/r2` without `--all` or `-p`. Check both formats, then identify the exact selected names in the proof. Keep authored files separate.

Confirm that every cross-document reference leads to a document selected for delivery. A profile-only build can resolve the imported label on its own. Packets must include the referenced document.

Use `makedoc pack review --from proofs/r2 --out handoff/r2` with the exact approved proof path and a new destination. Confirm the printed fingerprint and delivery hashes. An older proof deliberately exports that older revision. Never regenerate the files while preparing a handover. Keep proofs, logs and manifests private.

The command inside a proof assumes the proof directory as the working directory. Close open files before export. `PROOF_TEMPORARY` identifies extra Finder or office files. Preserve the originals. Never reseal an altered proof.

### Experimental production layouts

For separate art, add `delivery="sites.tif"` to a numbered image with a stable ID and include its profile in the packet's `figures_from`. Inspect the supplied images alongside the proof and hand over only the explicitly mapped originals. Compare dimensions, units and numbers by eye. EPS validation covers the header and bounding box. Separate PDF and EPS are ineligible for blind delivery.

Use `figures: {placement: legends_end}` to collect legends after the main document while delivering art separately. Declare the profile in `figures_from` in every packet selecting it. A profile-only proof can show the art but cannot be packed.

For first-mention order use `figures: {placement: legends_at_call}` with external files and optionally `tables: {placement: at_call}`. Cite targets in top-level prose via `[](#id){.xref}`. Check tie order, table values, counter changes and the ID-to-artwork map. A proof can demonstrate the layout. Check current journal requirements separately.

## 12. Reporting a makedoc problem

Correct malformed tables, unknown citations and missing figures in the manuscript repository. For wrong figure order, a broken link with a valid target, bad Word layout or a crash, isolate a small synthetic example. Record the version, command, profile and observed result. Keep private manuscripts, paths and logs out of public reports. With the owner's agreement, use the [issue tracker](https://github.com/BWBrook/makedoc/issues).
