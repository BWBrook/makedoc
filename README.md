# makedoc

Build a PDF and an editable Word manuscript from the same Markdown, figures and bibliography. Check a revision in a private, offline proof. Export the exact files you read, even after a later build.

[Quick start](#quick-start) · [Commands](#commands) · [Proofs and packets](#proofs-and-packets) · [Profiles](#build-profiles) · [Automatic references](#automatic-references) · [Checks](#checks) · [Migration](MIGRATING.md)

**Version 3** changes the way makedoc chooses templates, handles PDF figures and sets document titles. Existing projects keep their pins. See the [changes since v2](CHANGELOG.md) before moving a paper.

> This project is developed in public. Its synthetic fixtures test the software. They carry no scientific conclusions.

## Install

Use [uv](https://docs.astral.sh/uv/) and Python 3.10 or later. Install Pandoc 3 and XeLaTeX. Poppler provides PDF image conversion, page thumbnails and more precise checks on PDF text. LibreOffice is optional for Word previews. Check the Pandoc version supplied by your distribution.

```bash
brew install pandoc texlive poppler   # macOS
```

```bash
# Ubuntu
sudo apt-get install pandoc texlive-xetex texlive-latex-extra texlive-fonts-recommended lmodern fonts-lmodern poppler-utils
```

Install the command once and check your system.

```bash
uv tool install git+https://github.com/BWBrook/makedoc@v3.0.0
makedoc doctor
```

For a manuscript repository, pin the release in its build script. This also works without a permanent installation. Use the following command with the desired arguments in place of `--version`.

```bash
uvx --from git+https://github.com/BWBrook/makedoc@v3.0.0 makedoc --version
```

## Quick start

```bash
makedoc init paper
cd paper
makedoc check --all --resolved
makedoc build
makedoc verify --packet review --proof proofs/r1
```

**Open the proof at `proofs/r1/index.html`.** Read the named files. Check names, acknowledgements, figures, equations and page breaks. When satisfied, close the files and export that revision.

```bash
makedoc pack review --from proofs/r1 --out handoff/r1
```

In this starter, `handoff/r1/` contains just `manuscript.docx` for anonymous review. The separate `editor` packet selects `article.pdf` with author details. You control what leaves the project. Makedoc sends nothing.

Edit `text/main.md`, `text/figures.md`, `authors.yaml` and `references/refs.yaml`. Both profiles read the same article. `settings/build.yaml` controls layout, audience and filenames. To see the effects of the next edit, keep `r1` and run

```bash
makedoc verify --packet review --proof proofs/r2 --against proofs/r1
```

Read `proofs/r2/index.html`. Use a fresh proof and handover directory each time. `init` adds `build/`, `proofs/` and `handoff/` to a new `.gitignore`. If one already exists, it leaves that file alone. Keep generated copies, logs and reports private.

For an **existing paper**, start with its pinned command and `makedoc profiles`. You can use `makedoc verify --all --proof proofs/read-1` without defining any packets. Only a proof created with `--packet` can be exported with `pack`. See the [complete synthetic example](testbed/study/README.md) for an article, a supplement and a two-page brief.

## Commands

Every command that reads a config takes `-c PATH` (default `settings/build.yaml`). Use `-p NAME` (repeatable) or `--all` to select profiles. The default is the config's `default_profile`. For `verify` a named packet can select the profiles instead. Plain `doctor` checks the system without loading a project.

| Command | What it does |
| --- | --- |
| `makedoc build` | Builds PDF and DOCX and writes a build manifest. `--pdf` or `--docx` builds one format. `--strict` turns warnings into a failing exit code. `--workdir DIR` keeps the intermediate files (`prepared.md`, `resolved.json`, `layout.tex`, LaTeX logs). |
| `makedoc check` | Validates the config, lints the sources and audits citations against the bibliography. `--resolved` also runs the Pandoc reader, checks links, audits parsed citations and inspects local figures. Neither mode renders. |
| `makedoc verify` | Checks the sources, strictly builds both formats and checks the submission files and hashes. Add `--proof DIR` for a private reading copy, `--against OLD` for a comparison and `--packet NAME` to choose deliverables. Supports `--workdir DIR` and `--anonymous`. |
| `makedoc pack NAME --from PROOF --out DIR` | Copies the named packet into a new folder and checks the exported bytes. Works without the sources or a renderer. |
| `makedoc profiles` | Lists the profiles and packets in a config. |
| `makedoc show` | Prints a profile with every path and default resolved. `--origins` distinguishes profile settings, YAML merges, overrides, defaults and derived values. |
| `makedoc init [DIR]` | Writes the starter layout. Refuses to overwrite files. |
| `makedoc doctor` | Checks Pandoc, xelatex and LaTeX packages. Add `-p NAME` or `--all` to resolve the project and check declared fonts and PDF image conversion. `--render-docx` requires LibreOffice. |
| `makedoc csl search JOURNAL` | Lists matching citation styles, local and from the Zotero style repository. |
| `makedoc csl fetch JOURNAL` | Uses a local style or downloads an exact match to `./csl` (or `--dest DIR`). Choose a specific result with `--style-id ID`. Use `--force` to refresh from the repository. |

`check`, `build`, `verify` and `pack` support [JSON reports](#command-reports). Exit code 0 means success, 1 means failure and 2 indicates an invalid command line.

A build starts from the sources in a private directory. Give each profile distinct output paths. A build refuses collisions with inputs, other selected outputs and retained work files. Builds can render concurrently. On macOS and Linux, makedoc locks the output directories during replacement and rollback.

All selected profiles must finish before makedoc replaces any final files. A render error, a changed input or a warning under `--strict` leaves the previous successful outputs in place. Check the exit status before using those files. With `--workdir DIR`, a strict failure can leave drafts as `out.pdf` or `out.docx` there. A single-format build refreshes only that format and its manifest.

Use `--all` or repeat `-p` to build related profiles together. A command reads the config once, reuses shared bibliography keys and input hashes, and checks the inputs again before installing the files. The next command starts fresh.

## Proofs and packets

### Keep the exact files you read

Run `makedoc verify --all --proof proofs/read-1` and open `proofs/read-1/index.html` locally. Use a fresh directory outside `--workdir`. The proof contains read-only copies of the checked files, a receipt with their SHA-256 hashes and a private index with source locations, claim mentions and optional value markers such as `[42]{.C01 .V003}` and `[]{.C01}`. Read all the copies, even on a clean run. Equality of two displayed numbers establishes no scientific conclusion.

Keep the directory private and intact. Ignore the proof tree in your paper’s Git configuration or put it outside the checkout. Proofs detect substitutions against a trusted receipt. They cannot authenticate a replacement of the entire proof and receipt together. A failed installation restores the earlier batch where possible. This is protection against handled errors, without a guarantee across a power loss.

The proof gallery shows a local preview, the printed caption, the supplied description and available measurements for each use. It renders ordinary raster images and single-page PDFs when supported. Inspect unsupported or very large images directly in the finished copies. A preview never substitutes for supplied artwork.

### Read a revision

```bash
makedoc verify --all --proof proofs/read-2 --against proofs/read-1
```

Open `proofs/read-2/index.html`. The first panel groups shared edits and links changed values to other occurrences of that claim. It keeps the earlier image beside the new one even if you move the earlier proof. A new number for the same object appears separately. Check unmatched passages and omitted profiles. A page link appears only if there is evidence for the location.

For a changed passage or numbered table the proof shows the first difference it can locate. Row numbers include headings. If an edit falls outside the bounded excerpts in the private index, compare the original copies directly. Several cells may have changed.

The comparison uses stable object IDs, paragraph fingerprints, selected CSL records, settings and output observations. It ignores container timestamps. It can miss changes in appearance or suggest a pairing between similar passages. Read the documents alongside the comparison.

Add `--thumbnails` for clickable PDF pages, `--render-docx` for a local LibreOffice reading copy of each DOCX, or both for both sets of pages. These flags require `--proof`. Install Poppler for thumbnails and put LibreOffice’s `soffice` on PATH for DOCX previews. A requested conversion that fails stops publication. Original Word files stay unchanged. Check page breaks in the target word processor.

### Choose the files for a reader

A profile describes one document. A packet selects what to send together. For example, with `blind` and `si` profiles in [this project](testbed/settings/study.yaml), add this top-level mapping in `settings/build.yaml`.

```yaml
packets:
  review:
    anonymous: true
    files:
      - {profile: blind, format: docx, as: manuscript.docx}
      - {profile: si, format: pdf, as: supplement.pdf}
```

Run `makedoc profiles` to see packets. Then run `makedoc verify --packet review --proof proofs/review-2`. Optionally add `--against proofs/review-1`. A packet selects the profiles itself. Both formats are checked. Only the named files are selected for delivery. Read the private proof, inspect every selected copy and keep the full proof directory intact.

Keep the authored article in a separate packet with `anonymous: false`. Use simple ASCII file names with a matching extension. Names must be unique even when case is ignored. Use a separate ordinary profile proof for a marked-up draft. Packets require resolved review edits.

Include every profile the text refers to in the packet’s `files` list. `check --resolved` checks membership before rendering. The proof lists the destination document beside each imported label. A single-profile proof can still index a reference without building or exporting the other file.

### Export the copies you actually read

```bash
makedoc pack review --from proofs/review-2 --out handoff/review-2
```

This works offline, even if the project has moved or you have built a newer revision. It reads only the selected proof. Compare the printed date, source revision and file fingerprint with the proof. The new folder contains only the selected files with their delivery names. Add `--json` for individual SHA-256 hashes. Changes to a reviewed file, an extra file, a missing member, a different packet or an occupied destination stop the handover. Use a new, separate directory.

The proof includes an export command that works from its own directory, even after moving it. Close the files first. If an office lock file or Finder metadata remains, move the extra file outside the proof and retry. The original files must be intact.

Packing does not record approval or submit anything. Only send the contents of the handover folder after the responsible author has reviewed them.

## Build profiles

A config holds one or more profiles. Paths are relative to the config file.

```yaml
default_profile: main

profiles:
  main:
    description: Review layout
    manuscript_sources:            # required, concatenated in order
      - ../text/main.md
      - ../text/figures.md
    lint_sources:                  # optional, defaults to manuscript_sources
      - ../text/main.md
    author_metadata: ../authors.yaml          # optional
    bibliography: ../references/refs.yaml     # required
    csl: ../csl/journal.csl                   # optional, Pandoc's default style otherwise
    # csl_search_dirs: [../csl]              # additional local search paths
    journal: Journal Name                     # optional label
    output_dir: ../build                      # required
    output_stem: manuscript                   # required, gives manuscript.pdf, manuscript.docx
    page_numbers: lower_right      # lower_right | none
    line_spacing: single           # single | 1.1 | 1.25 | 1.5 | 2
    line_numbering: continuous     # continuous | page | section | none
    references_new_page: true      # page break before the References heading
    figures:
      placement: pages             # pages | captions_page | inline | in_place
      caption_position: top        # top | bottom
      placeholder_id: figures      # the <div id="..."> used by inline placement
    tables: {placement: in_place}  # in_place | at_call
    # imports: {supplement: si}    # requires a profile named si
    # limits: {max_pdf_pages: 12, max_abstract_words: 250, required_sections: [abstract], require_figure_alt: true}
    margins:
      unit: cm                     # cm | in
      paper_size: a4               # a4 | letter
      top: 1.5
      right: 1.5
      bottom: 1.5
      left: 1.5
    fonts:                         # optional PDF fonts, by a name `fc-list` shows
      main: STIX Two Text
      math: STIX Two Math          # also: sans, mono
    review_markup:
      enabled: false               # render CriticMarkup-style tokens as visible traces
```

For separate artwork see [production layouts](#production-layouts). For declarations, word counts and page limits see [page and section budgets](#page-and-section-budgets).

A top-level `common:` key can hold a YAML anchor shared by several profiles (`<<: *common`). Local overrides are allowed. Unknown profile keys and duplicate explicit YAML keys are errors. Margins must be finite and leave a positive text area. Use unquoted `true` or `false` for an author's `corresponding` flag.

`line_numbering: section` restarts at each level-one heading (`#`). In DOCX, makedoc inserts continuous sections at those headings. The spacing presets preserve existing PDF pagination. Use the table when a journal specifies a literal baseline multiplier.

| `line_spacing` | PDF `\linespread` | Word line spacing |
| --- | ---: | ---: |
| `single` | 1 | 1 |
| `1.1` | 1.05 | 1.1 |
| `1.25` | 1.125 | 1.25 |
| `1.5` | 1.25 | 1.5 |
| `2` | 2 | 2 |

### Choosing a citation style

`makedoc csl search "Ecology Letters"` lists the title and ID of each match. Fetch ranks an exact normalised ID first, then an exact title, across the local directories and the Zotero index. The local file wins on equal quality. A fuzzy or ambiguous result needs a choice, for example `makedoc csl fetch "Ecology" --style-id ecology-letters`. `--force` requires a remote match. A failed download or mismatched style ID leaves an existing file in place.

Some styles delegate to an `independent-parent`. Keep the parent file locally too. Point the link's `href` at the local file, using an absolute path or a path relative to the directory where you run makedoc. That is where Pandoc looks. A remote parent raises a warning and stops a strict build before citation processing.

### Page and section budgets

Add `limits: {max_pdf_pages: 2}` to a brief profile to enforce a positive, whole-page limit. Every build that writes this PDF checks the count and paper size before installing any selected output. Use `--workdir DIR` to see the first excess page in `out.pdf`. A DOCX-only build reports that the PDF was not measured. `verify` always checks the declared paper size, allowing rotation and rounding within one point.

To require an abstract and data statement add `limits: {max_abstract_words: 250, required_sections: [abstract, availability]}`. Use IDs such as `## Summary {#abstract}`. Each required ID must occur once and have prose before the next heading of equal or higher rank. An abstract budget also requires that section. `check --resolved`, `build` and `verify` enforce configured source limits.

The makedoc count includes paragraphs and list text, including written link text and subsections. Apostrophes and hyphens inside a word and decimal points inside a number do not split it. Headings, notes, code, maths, captions, tables, generated labels, citations and the generated bibliography are excluded. The journal portal can count differently.

## What the build does to the sources

- **Authors.** With `author_metadata` set, an author block with superscript affiliations replaces `<div id="authors"></div>`, or follows the first `# Title` heading if that placeholder is absent. A page break follows it. Omitting this setting does not anonymise the files. Manuscript metadata can identify authors in both formats.
- **Sections.** The first `Introduction` heading starts a new page. A `References` heading receives the bibliography, on a new page unless `references_new_page: false`. Without that heading the bibliography follows the text, before any figures placed at the end.
- **Figures.** A figure is a paragraph holding only an image, normally with an attribute block: `![Caption.](../figures/fig1.png){#fig-one width=90%}`. Several such lines in a row, one image per line, are each a figure. Image paths are relative to the Markdown file. An id ending in `-s1`, `-s2`, … marks a supplementary figure. Use `[](#fig-one){.xref}` for its current label. An explicit `Fig. [1](#fig-one)` remains valid.
  - `pages`: figures move after the references, one per page, each as `Fig. 1. Caption` with its image. Supplementary figures (Fig. S1, …) follow.
  - `captions_page`: a Figure Captions page lists every caption, then each figure follows on its own page with its label only.
  - `inline`: all figures are gathered at `<div id="figures"></div>`.
  - `in_place`: each figure stays where it is written.
  - Each numbered figure has one label. DOCX fitting preserves aspect ratio, limits both dimensions and reserves estimated space for the caption above or below the image. Check long captions in your word processor. An image inside a fenced div is left to Pandoc. Each local PDF image must be one readable, unencrypted page. It stays vector where supplied as vector in PDF and is converted to PNG for DOCX. Multiple figures can reuse the same file.
  - A build warns when a numeric link such as `[Fig. 2](#fig-one)` or `[S1](#fig-sites-s1)` disagrees with its label, when a figure target is missing or repeated, or when supplementary numbers repeat. Descriptive links and panel references stay as written.
- **LaTeX additions.** `header-includes` in a source file's YAML metadata is added to the preamble after makedoc's layout.
- **Unicode.** Greek letters, relations, arrows and Unicode sub- and superscripts typed in body text are rendered through LaTeX fallbacks when the PDF font lacks them. If any character still has no glyph, the build fails and names it. Code spans use the monospace font and get no fallback.
- **Images.** The PDF build checks the first 26 bytes of each PNG for an invalid or truncated header and for 16-bit images with an alpha channel, which XeLaTeX renders fully transparent. Re-export those images as 8-bit. Repeated uses of a local PDF image share one 300 dpi PNG per DOCX.
- **Source boundaries.** Close comments, fences and divs within each file. The filter checks each file marker in sequence and refuses to replace an author or figure placeholder containing content.
- **Metadata images.** Relative paths in YAML metadata use the shared directory of the Markdown sources. When those sources span several directories, use absolute paths for metadata images.
- **Code and comments.** makedoc arranges the document after Pandoc parses it. Lint, review markup and the citation audit share a source scanner that skips comments and code, including indented code, quoted fences and multiline code spans.
- **DOCX.** After Pandoc writes the DOCX, makedoc applies the profile's page size, margins, line spacing, line numbering and page numbers, sets headings to black, and fills in title and author metadata.
- **Review markup** (off by default). `{++added++}`, `{--deleted--}`, `{~~old~>new~~}` and `{>>note<<}` on a single line render as bold bracketed traces. This is outbound only. Word comments, tracked changes and DOCX-to-Markdown reconciliation are outside makedoc. Review at the source with scrivmark ([review boundary](docs/docx_review_boundary.md)).

### Titles in file properties

The title property in both formats uses `title-meta` when provided. Otherwise it uses the authored `title` or the first block if it is a level-one heading. Supply `subtitle` in metadata, or mark an immediately following level-two heading with `{.subtitle}`. An ordinary `## Abstract` starts a section. Inferred properties add no title to the page.

### A description for each graphic

Write `![](rain.pdf){#fig-summary width=80% fig-alt="Rain averaged 82 mm in the north and 53 mm in the south."}`. With `figures.placement: in_place` this has no printed caption or number. A caption between the brackets remains distinct from the description. Each use of a file can have a different description.

Set `limits: {require_figure_alt: true}` to require a description for each manuscript image. A DOCX build with the rule checks each drawing, as does `verify`. The private manifest records requested width, placed millimetres and effective dpi along both axes when measurable. A PDF source has page dimensions. Only its Word preview has a pixel count. Check the placed size, as Pandoc versions can size small images differently. None of this establishes PDF tagging or accessibility.

### Tables across pages

Give long tables a real heading row. It repeats on later pages. Word can split an unusually tall row, which makedoc flags for inspection using estimated text height. XeLaTeX can break between rows. Split a single oversized row in the source if it clips. A vertical overflow diagnostic points to unusually large cells when present, counting header rows. Inspect the caption, units and last row in both documents.

## Automatic references

Give each figure a stable ID. `[](#fig-map){.xref}` prints the current linked label, such as “Fig. 2”. Write `Fig. [](#fig-map){.number}a` for “Fig. 2a”. Both forms follow source order and the existing `-s1` supplementary convention. The link text must be empty and its target unambiguous and numbered. Handwritten labels remain supported. Keep `@` for bibliography keys. Rebuild after editing the source to refresh the printed numbers.

For a separate supplement, set `imports: {supplement: si}` on the article profile. Then `[](#fig-sites-s1){.xref from=supplement}` prints “Fig. S1” as text. The alias names another profile in the same config. Each document has its own local numbering, so reciprocal imports work. Even a main-only build indexes the imported sources, checks their hashes and records the references in the manifest. Only selected outputs are written.

Put one captioned native table inside a top-level fenced div opening with `::: {#tbl-sites .numbered}` and closing with `:::` on its own line. `[](#tbl-sites){.xref}` prints “Table 1”. Tables have a separate counter. Both formats retain native cells. Keep the caption inside the div.

For an equation use a top-level `::: {#eq-loss .numbered}` div containing exactly one display such as `$$ L = x - y $$`. Close with `:::`. Write `[](#eq-loss){.xref}` for “Eq. 1” or `[](#eq-loss){.number}` for “1”. Leave out manual `\tag` and `\label`. The PDF uses a right-aligned equation tag and Word retains editable maths. Inspect unusually wide equations.

## Production layouts

**Experimental.** These controls cover separate artwork and first-mention layouts. Start with the [three tested arrangements](testbed/settings/destinations.yaml). Record each journal's requirements and the date you checked them in the manuscript project. Inspect the proposed delivery images against the originals and review the final layout before use.

### Supply original artwork

A top-level figure can name a separate local file relative to its source.

```markdown
![Survey sites.](sites.pdf){#fig-map delivery="sites.tif" fig-alt="Survey sites along two rivers."}
```

```yaml
packets:
  production:
    anonymous: false
    files:
      - {profile: production, format: docx, as: article.docx}
    figures_from: [production]
```

For each listed profile, provide one numbered figure with a unique ID per delivery file. The verified packet includes exactly the supplied files under names such as `Fig1.tif` or `FigS1.pdf`. Compare the artwork and labels in the proof. A Word preview is never substituted. Inspect the actual files for scientific equivalence and journal specifications.

Makedoc checks single-image TIFF, JPEG and PNG, single-page PDF, or an EPS header with an explicit numeric bounding box. EPS content needs a separate reader. The blind check withholds clearance for separate PDF or EPS artwork. Use a raster with inspectable metadata for anonymous delivery. See the [synthetic production example](testbed/study/README.md).

### Legends and tables

Use `figures: {placement: legends_end}` when the article should contain a page of legends after the references and the artwork will be sent separately. Use a unique ID and visible caption on every top-level figure. Declare one or more packets using this profile and list it in each packet's `figures_from`. Even a plain proof keeps the originals and proposed names, but only a named packet can be exported. For a document that should also print the figures use `captions_page`.

Use `figures: {placement: legends_at_call}` for a separate legend immediately after the first citing paragraph. Use `tables: {placement: at_call}` to move each explicitly numbered native table to its first call. The default `tables.placement` is `in_place`. The two choices are independent.

Link each item in a top-level paragraph. When one paragraph introduces several items, their order follows the links. Automatic references, ordinary links and repeated mentions are supported. The main figure and table counters are independent. Supplementary figure IDs keep their explicit `-s1` numbers. Captions, table cells, bibliography entries and imported references never choose placement. Move a first mention out of a heading, note, quote, list or nested block. An uncited object stops the build. See the [three arrangements of one article](testbed/study/README.md).

## Checks

`makedoc check` reports these problems.

- Invalid config or missing input file.
- An unresolved `[REF]` placeholder.
- A hand-typed author–year citation such as `(Smith 2020)`. Use `[@smith2020]`.
- A pipe-table header or row whose cell count differs from its separator.
- A missing citation, a missing or duplicate CSL `id`, or a `citation-key` that differs from `id`.

Bibliography entries nobody cites are counted but do not fail.

`makedoc build` permits unfinished citations in drafts. It always validates the bibliography and rejects excess table cells that Pandoc would discard, even outside `lint_sources`. A missing local figure image fails the build. Plain `makedoc check` does not open images or require Pandoc. Use `makedoc check --resolved --all` while writing to check the layout instructions, local image files and references without invoking either writer. This treats structural warnings as errors. It cannot measure final pages or TeX overflow. The build warns on horizontal or vertical overflow greater than 1 pt in the final TeX log. Use `--workdir DIR` to inspect the surrounding text in `DIR/latex/input.log`. Line numbers in that log refer to generated TeX. `--strict` rejects warnings.

### Before submission

Run `makedoc verify -p NAME`. It lints the sources, uses Pandoc's parsed citation keys with source locations where available, then builds PDF and DOCX strictly. It compares the parsed content with the arranged document, including repeated uses of a single graphic. This check starts after Markdown parsing, so source checks still matter. It checks PDF pages and internal link destinations, DOCX bookmarks, embedded files and drawing dimensions. It compares the installed outputs with the manifest hashes while it can still restore the previous files. The manifest records the page, drawing and internal link counts. External URLs are not tested.

### What a verification pass means

A verified file has passed the required machine checks. Each observation is `confirmed`, `contradicted`, `needs_inspection` or `not_run`. A contradiction or a failed required check stops publication. A match can cover text, a target or an image without establishing that the page reads well. Inspect uncertain items and the complete documents.

### Anonymous review

For blinded review, run `makedoc verify -p NAME --anonymous` on a profile without `author_metadata`. This rejects known identifying fields in manuscript metadata, PDF document information and XMP, and DOCX core, custom and application properties. These include `author-meta`, `short-author`, `author-affiliation` and `pdfauthor`. It reports the field without printing its value. It does not redact files. Inspect both documents yourself, including the text, images, acknowledgements and file names. Send only the reviewed submission files. Manifests and work directories contain local paths.

Blind checks include declared imports, email addresses, ORCID patterns, local paths, image descriptions, PDF annotations, Word headers, footers, unused XML, relationships and common embedded image metadata. They reject visible review edits, attachments and unexpected header or footer text. Only ordinary web hyperlinks are supported in a blind copy. The checker never follows them. Use `check --resolved` privately to investigate a suppressed source error.

These checks cannot recognise faces, initials in an image, identifying prose, self-citations or the owners of a public link. Read all copies yourself. No automatic redaction or certification is performed.

### Content that only one writer understands

Run `check --resolved` before building. It identifies a raw body fragment that would be left out of either output, including a raw paragraph next to a page break. Standalone page breaks, HTML comments and preamble settings are separate. A draft build warns and a strict build stops when an intended format cannot carry the fragment. For a deliberately TeX-only document, `build --pdf --strict` can include TeX body content.

The scanner checks for visible review notation before expansion, skipping code and comments. Resolve these edits in Markdown. Use `review_markup: {enabled: true}` for a deliberate review copy. Its manifest records the affected source ordinals and lines.

### What changed in the references

Resolved checks and verification record the selected CSL records by key and SHA-256, including `nocite` and `@*`. A separate list fingerprints the local style followed by any local parents. An empty list means Pandoc’s default. Records with the same normalised DOI appear together for inspection. Record identity is independent of whether the style prints a bibliography. Makedoc does no external DOI lookup.

### Where links really go

`verify` checks local Word links against the bookmarks in the finished package and compares PDF annotations with TeX’s final label map. A link to the wrong numbered object fails. Wrapped or reordered annotations can be ambiguous. The manifest lists the evidence under `verification.observations` and summarises it under `measurements.coverage`. A page number for a confirmed PDF link points to the destination.

### Reading the Word checks

Verification reads the final DOCX after layout. It joins split runs in reading order, checks literal passages around citations and equations, and checks table rows and cells separately. A missing paragraph or a lost minus sign in an ordinary cell fails. Finding a native Word equation confirms its presence. Check the equation itself, complex fields and ambiguous matches in the proof.

### Reading the PDF checks

When available, `pdftotext` locates words and their positions. Makedoc recognises ligatures and line-end hyphenation. It checks for changed numbers in otherwise identical wording and for vanished text between two distinct neighbours. Ambiguous text, visual maths, complex tables and page breaks still need a reader. If positioned text is unavailable, the basic PDF reader can supply some matches. Missing evidence stays explicit.

### Artwork evidence

A PNG used twice can appear just once in the PDF’s internal resources. Makedoc counts drawing operations, matches comparable raster bytes and masks, and reports the PDF page, millimetres and effective dpi under `measurements.artwork[].pdf`. It flags suspected caption separation. Inspect vector art, re-encoded or very large images and uncertain positions yourself. Successful matching does not assess the scientific content.

## Reproducibility

All reader and writer calls use a private empty Pandoc data directory. This selects Pandoc’s bundled defaults, including its Word reference file. A personal `reference.docx` or LaTeX template cannot add headers to a blind file. Choose fonts and citation styles explicitly. System fonts, TeX and authored includes still matter.

Pandoc runs XeLaTeX as needed. makedoc makes one extra PDF call for pagewise line numbering, missing auxiliary data or signs that references or layout still need another pass. A page reference can change line wrapping without a TeX warning. If a rerun request persists, inspect `latex/input.log` with `--workdir`. Strict builds reject unresolved warnings.

Each successful build writes `<output_stem>_build_manifest.json` beside the outputs. It records tool versions, manuscript Git state, resolved settings, warnings and SHA-256 hashes for the config, sources, author data, bibliography, CSL, local images and requested outputs. PDF builds also include project-local dependencies found by XeLaTeX's recorder. System TeX files and remote resources are outside that inventory. Keep manifests private when submitting a blinded paper because they contain absolute paths.

Pin makedoc by release tag, as in the `uvx` command above, or by commit hash for an immutable pin. TeX and Pandoc remain system dependencies. The manifest records which versions ran.

## Command reports

Use `check --json`, `build --json`, `verify --json` or `pack --json` for a single JSON object on stdout, including on configuration and build failures. Schema 1 includes `operation`, `status`, `profiles`, `results`, `findings`, `measurements`, `not_run` and `installed`. A staged profile can have passed its checks even when the command failed and nothing was installed. Use exit status and the installed list before consuming files.

Findings carry a code such as `CITATION_UNKNOWN` or `PDF_PAGE_LIMIT`, a severity, phase and profile. Locations, format and page are null when unknown. Locations in Markdown are one-based. Anonymous mode limits identifying details. All reports are private, including their filenames.

## Development

```bash
git clone git@github.com:BWBrook/makedoc.git && cd makedoc
uv run pytest -q                                              # unit and end-to-end tests
uv run makedoc build -c testbed/settings/build.yaml --all     # build the fixture
uv run makedoc verify -c testbed/settings/build.yaml --all    # strict build and output checks
```

`testbed/` contains the original regression fixture and a [synthetic rainfall study](testbed/study/README.md) with an authored article, a blind variant, a linked supplement and a two-page brief. [AGENTS.md](AGENTS.md) describes how the repository is organised and what to run after a change. [docs/makedoc_primer_for_agents.md](docs/makedoc_primer_for_agents.md) is the guide for an agent setting up or maintaining a manuscript repository that builds with makedoc.

## Licence

Code is under the MIT licence ([LICENSE](LICENSE)). Text and figures are under CC BY-SA 4.0 ([LICENSE-CONTENT](LICENSE-CONTENT)).
