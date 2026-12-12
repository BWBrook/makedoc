"""A separately built supplement has its own namespace and its own file."""

import json
import subprocess
from zipfile import ZipFile

import pytest

from makedoc import build
from makedoc.cli import main
from support import FIGURES_DIR, FIXTURE_REFS, docx_stats, needs_pandoc, needs_pdf, needs_poppler, pdf_text, write_config


def pair(root, alias="supplement", identifier="fig-sites-s1"):
    common = dict(bibliography=str(FIXTURE_REFS), output_dir="out")
    fig = FIGURES_DIR / "fig1_dummy.png"
    (root / "main.md").write_text(
        f"# Article\n\nSee [](#fig-sites-s1){{.xref from={alias}}} for sampling.\n\n![River.]({fig}){{#fig-map}}")
    (root / "si.md").write_text(
        f"# Supplement\n\nCompare Fig. [](#fig-map){{.number from=article}} here.\n\n![Sites.]({fig}){{#{identifier}}}")
    return write_config(root / "build.yaml", {
        "main": dict(common, manuscript_sources=["main.md"], output_stem="paper", imports={"supplement": "si"}),
        "si": dict(common, manuscript_sources=["si.md"], output_stem="extra", imports={"article": "main"}),
    })


@needs_pdf
@needs_poppler
def test_reciprocal_indexes_only_publish_selected_files(tmp_path, monkeypatch):
    config = pair(tmp_path)
    work = tmp_path / "work"
    reads = []
    run = subprocess.run

    def observe(args, *a, **kw):
        if args[0] == "pandoc" and build.PANDOC_FROM in args:
            reads.append(args[1])
        return run(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", observe)
    assert main(["verify", "-c", str(config), "--workdir", str(work)]) == 0
    assert len(reads) == 2
    out = tmp_path / "out"
    assert not list(out.glob("extra*"))
    assert "Fig. S1 for sampling" in pdf_text(out / "paper.pdf")
    assert "Fig. S1 for sampling" in docx_stats(out / "paper.docx")[0]
    manifest = json.loads((out / "paper_build_manifest.json").read_bytes())
    assert str(tmp_path / "si.md") in [f["path"] for f in manifest["inputs"]]
    assert manifest["measurements"]["references"][0]["profile"] == "si"
    assert manifest["verification"]["pdf"]["internal_links"] == 0
    assert manifest["verification"]["docx"]["internal_links"] == 0
    assert "makedoc-imports" not in (work / "resolved.json").read_text()
    with ZipFile(out / "paper.docx") as doc:
        assert b"fig-sites-s1" not in doc.read("word/document.xml")
    reads.clear()
    assert main(["build", "--all", "--docx", "-c", str(config)]) == 0
    assert len(reads) == 2
    assert "Compare Fig. 1 here." in docx_stats(out / "extra.docx")[0]


@needs_pandoc
@pytest.mark.parametrize("alias,identifier,code", [
    ("missing", "fig-sites-s1", "IMPORT_UNKNOWN"), ("supplement", "fig-renamed", "IMPORT_TARGET")])
def test_unresolvable_import(tmp_path, alias, identifier, code, capsys):
    config = pair(tmp_path, alias, identifier)
    for command in (["check", "--resolved"], ["build", "--docx"]):
        assert main([*command, "--json", "-c", str(config)]) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["findings"][0]["code"] == code
        assert result["findings"][0]["profile"] == "main"
    assert not (tmp_path / "out").exists()


@needs_pandoc
def test_import_changed_during_render(tmp_path, monkeypatch, capsys):
    config = pair(tmp_path)
    write = build._build_docx

    def edited(*args):
        result = write(*args)
        (tmp_path / "si.md").write_text("Changed after capture.")
        return result

    monkeypatch.setattr(build, "_build_docx", edited)
    assert main(["build", "-c", str(config), "--docx"]) == 1
    assert "Input changed during build" in capsys.readouterr().err
    assert not list((tmp_path / "out").glob("*"))
