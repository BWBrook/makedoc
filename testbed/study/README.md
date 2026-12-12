# Synthetic rainfall study

This regression study is invented. Its only purpose is to test a complete revision with linked objects and different audiences. From the repository root run

```sh
uv run makedoc check --all --resolved -c testbed/settings/study.yaml
uv run makedoc verify --all -c testbed/settings/study.yaml
uv run makedoc verify -c testbed/settings/study.yaml --packet review --proof testbed/build/reading/r1
```

Open `testbed/build/reading/r1/index.html`. The anonymous packet has exactly two proposed uploads, `manuscript.docx` and `supplement.pdf`. Both the article PDF and the supplementary DOCX are private reading copies. The separate `editor` packet selects the authored article, supplement and brief as PDFs. Use a new proof name each time.

After reading those files run `uv run makedoc pack review --from testbed/build/reading/r1 --out testbed/build/handoff/r1`. The handover must contain exactly the two files listed above with hashes matching the proof.

The authored article and blind article share `article.md`. Expect 42 gauges, a 29 mm difference, Table 1, Eq. 1, Fig. 1 and a plain-text Fig. S1 reference. The single supplement figure is Fig. S1. The two-page brief has a graphical abstract without a figure number. The two Markdown sources using `rain.png` have different descriptions. No claim identifier should print.

The small PNGs were generated from the included SVGs using `rsvg-convert -w 1980 rain.svg -o rain.png` and the same command for `coverage.svg`. They are committed so a build needs no drawing tool. Replacing the PNG under the same name is a deliberate test of revision comparisons.

## Separate artwork

Use `uv run makedoc verify -c testbed/settings/destinations.yaml --packet production --proof testbed/build/reading/art`. Check the local gallery against the two original PNGs and the two TIFFs in `art/`. Packing this proof must deliver `article.docx`, `Fig1.tif` (rainfall) and `Fig2.tif` (gauge coverage). The tables remain editable. Expect one Figure legends page after the bibliography and zero drawings in the Word article. Switch to `--packet review` with a new proof directory to print both figures beside their legends. This distinction follows the approach illustrated by the [Nature formatting guide](https://www.nature.com/nature/for-authors/formatting-guide), checked 12 December 2026.

These TIFFs are explicit alternate exports of the supplied synthetic artwork. To reproduce each one from this directory run `magick rain.png -alpha off -strip -units PixelsPerInch -density 360 -compress LZW art/rain.tif` and similarly for `coverage.png`. No ImageMagick installation is required to build the paper.

The example uses the file naming and separate artwork pattern in the [PLOS ONE figure instructions](https://journals.plos.org/plosone/s/figures), checked 12 December 2026. It tests the machinery, without claiming journal compliance. Inspect the source of each production image, fonts, resolution, dimensions, file size, colour and meaning against the instructions in force for your paper.

## First mention

Use `--packet first` with the same configuration and a fresh proof. This example follows the placement pattern in the [PLOS ONE submission instructions](https://journals.plos.org/plosone/s/submission-guidelines), checked 12 December 2026. It uses exactly the same `layouts.md` as the other arrangements.

The Methods paragraph introduces the gauge figure before the gauge table. Expect its legend and then the table immediately below. The Results paragraph introduces the rainfall table first. Expect the table followed by the rainfall legend. Both counters restart at 1 in the new order. Check that `Fig1.tif` is now gauge coverage and `Fig2.tif` is rainfall. A plain table outside a `.numbered` wrapper stays where the author put it.
