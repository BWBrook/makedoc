from __future__ import annotations

import json
import re
import shutil
import subprocess
from collections import Counter
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
import yaml
from pypdf import PdfWriter

from makedoc import build
from makedoc.cli import main
from support import (
    FIGURES_DIR, FIXTURE_REFS, TESTBED, manuscript, needs_pandoc, needs_pdf,
    needs_poppler, nodes, pdf_text, write_config,
)


@needs_pandoc
def test_shared_config_library_and_versions_are_read_once_per_invocation(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "study.md").write_text("# Study\n\nObservations.")
    bibliography = tmp_path / "refs.yaml"
    bibliography.write_text("references: []\n")
    config = write_config(tmp_path / "study.yaml", {
        name: dict(manuscript_sources=["study.md"], bibliography="refs.yaml", output_dir="out", output_stem=name)
        for name in ("paper", "blind", "revision")
    })
    git = ["git", "-C", str(tmp_path), "-c", "user.name=Test", "-c", "user.email=test@example.org"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "Sources"], check=True)

    reads = Counter()
    original_yaml = yaml.load
    original_run = subprocess.run

    def load(stream, **kwargs):
        reads[Path(stream.name)] += 1
        return original_yaml(stream, **kwargs)

    def run(cmd, *args, **kwargs):
        if cmd[1:] == ["--version"]:
            reads[cmd[0]] += 1
        return original_run(cmd, *args, **kwargs)

    monkeypatch.setattr(yaml, "load", load)
    monkeypatch.setattr(subprocess, "run", run)
    for command in ("show", "check", "build"):
        reads.clear()
        extra = ["--docx"] if command == "build" else []
        assert main([command, "-c", str(config), "--all", *extra]) == 0
        assert reads[config] == 1
        if command != "show":
            assert reads[bibliography] == 1
    assert reads["pandoc"] == reads["xelatex"] == 1
    manifests = [json.loads(p.read_bytes()) for p in (tmp_path / "out").glob("*.json")]
    assert {m["profile"]["name"] for m in manifests} == {"paper", "blind", "revision"}
    assert all(m["manuscript_git"]["dirty"] is False for m in manifests)

    bibliography.write_text("references: [{id: same}, {id: same}]\n")
    assert main(["build", "-c", str(config), "-p", "revision", "--docx"]) == 1
    assert reads[bibliography] == 2


@needs_pandoc
def test_shared_file_is_still_rechecked_after_the_last_render(tmp_path: Path, monkeypatch, capsys) -> None:
    shared = tmp_path / "text.md"
    shared.write_text("# First edition\n")
    config = write_config(tmp_path / "build.yaml", {
        k: dict(manuscript_sources=["text.md"], bibliography=str(FIXTURE_REFS), output_dir="out", output_stem=k)
        for k in ("paper", "revision")
    })
    writer = build._build_docx

    def edit(profile, document, work):
        result = writer(profile, document, work)
        if profile.name == "revision":
            shared.write_text("# Second edition\n")
        return result

    monkeypatch.setattr(build, "_build_docx", edit)
    assert main(["build", "-c", str(config), "--all", "--docx"]) == 1
    assert "Input changed during build" in capsys.readouterr().err
    assert shared.read_text() == "# Second edition\n"
    assert not list((tmp_path / "out").iterdir())


@pytest.mark.parametrize("header", [b"", b"\x89PNG\r\n\x1a\n", b"not a PNG" * 4])
def test_invalid_png_has_a_named_build_error(tmp_path: Path, header: bytes) -> None:
    broken = tmp_path / "broken.png"
    broken.write_bytes(header)
    with pytest.raises(build.BuildError, match="PNG header: .*broken.png"):
        build.invisible_pngs([broken])


def test_png_probe_bounds_its_read(monkeypatch) -> None:
    png = FIGURES_DIR / "fig1_dummy.png"
    data = png.read_bytes()
    reads = []

    class Probe(BytesIO):
        def read(self, size=-1):
            reads.append(size)
            return super().read(size)

    original = Path.open
    monkeypatch.setattr(Path, "open", lambda path, *a, **kw: Probe(data) if path == png else original(path, *a, **kw))
    assert build.invisible_pngs([png]) == []
    assert reads == [26]


@needs_pandoc
@pytest.mark.skipif(shutil.which("pdftoppm") is None, reason="Poppler required")
def test_repeated_pdf_figure_rasterizes_once_without_changing_the_pdf_source(
    tmp_path: Path, monkeypatch
) -> None:
    plate = tmp_path / "map.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=90, height=60)
    writer.write(plate)
    manuscript(tmp_path, "# Survey\n\n![North.](map.pdf){#fig-n}\n\n![South.](map.pdf){#fig-s}")
    calls = []
    rasterize = build._rasterize

    def track(source, stem):
        calls.append(source)
        return rasterize(source, stem)

    monkeypatch.setattr(build, "_rasterize", track)
    work = tmp_path / "work"
    assert main(["build", "--docx", "--strict", "-c", str(tmp_path / "build.yaml"), "--workdir", str(work)]) == 0
    assert calls == [plate]
    paths = [node["c"][2][0] for node in nodes(json.loads((work / "resolved.json").read_bytes()), "Image")]
    assert paths == [str(plate)] * 2
    rewritten = [node["c"][2][0] for node in nodes(json.loads((work / "resolved_docx.json").read_bytes()), "Image")]
    assert len(rewritten) == 2 and rewritten[0] == rewritten[1] and rewritten[0].endswith(".png")
    with ZipFile(tmp_path / "out/p.docx") as archive:
        assert archive.read("word/document.xml").count(b"<w:drawing>") == 2
    manifest = json.loads((tmp_path / "out/p_build_manifest.json").read_bytes())
    assert [entry["path"] for entry in manifest["inputs"]].count(str(plate)) == 1


@needs_pdf
@needs_poppler
def test_pagewise_lines_after_page_references_shorten_the_first_paragraph(tmp_path: Path) -> None:
    source = TESTBED / "edgecases/pagewise_reference.md"
    config = write_config(tmp_path / "build.yaml", {"numbered": {
        "manuscript_sources": [str(source)], "bibliography": str(FIXTURE_REFS),
        "output_dir": "out", "output_stem": "study", "line_numbering": "page",
    }})
    assert main(["build", "--pdf", "--strict", "-c", str(config)]) == 0
    pages = pdf_text(tmp_path / "out/study.pdf").split("\f")
    assert "pages 2, 3, and 4" in " ".join(pages[0].split())
    for page, section in zip(pages[1:4], ("First", "Second", "Third"), strict=True):
        assert re.match(rf"\s*1\s+{section} appendix\s+2\s+", page), page


@pytest.mark.parametrize("line", [
    "LaTeX Warning: Label(s) may have changed. Rerun to get cross-references right.",
    "Package lineno Warning: Line number reference failed, re-run to get it right.",
    "Package longtable Warning: Table widths have changed. Rerun LaTeX.",
    "Package rerunfilecheck Warning: File 'input.out' has changed.",
    "LaTeX Warning: There were undefined references.",
])
def test_transient_warnings_clear_but_others_survive_the_extra_call(tmp_path: Path, monkeypatch, line: str) -> None:
    runs = []
    (tmp_path / "input.aux").write_text("settled")

    def run(args, label):
        runs.append(label)
        (tmp_path / "input.log").write_text(line if len(runs) == 1 else "finished")
        return [line, "Citeproc: missing key"] if len(runs) == 1 else []

    monkeypatch.setattr(build, "_run_pandoc", run)
    assert build._render_pdf([], tmp_path, pagewise=False) == ["Citeproc: missing key"]
    assert runs == ["PDF", "PDF"]


@pytest.mark.parametrize("pagewise,aux,passes", [
    (False, r"\def\@LN@column{1}", 1),
    (True, "", 2),
    (False, r"\@LN{1}{2}", 2),
])
def test_stable_log_and_manual_pagewise_numbering(tmp_path: Path, monkeypatch, pagewise, aux, passes) -> None:
    (tmp_path / "input.aux").write_text(aux)
    (tmp_path / "input.log").write_text("Package: rerunfilecheck 2025-06-21 Rerun checks for auxiliary files")
    runs = []

    def run(args, label):
        runs.append(label)
        return []

    monkeypatch.setattr(build, "_run_pandoc", run)
    assert build._render_pdf([], tmp_path, pagewise=pagewise) == []
    assert len(runs) == passes


def test_unsettled_log_is_reported_after_one_extra_call(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "input.aux").write_text("labels")
    (tmp_path / "input.log").write_text("LaTeX Warning: Label(s) may have changed. Rerun to get it right.")
    runs = []

    def run(args, label):
        runs.append(label)
        return []

    monkeypatch.setattr(build, "_run_pandoc", run)
    warnings = build._render_pdf([], tmp_path, pagewise=False)
    assert len(runs) == 2
    assert len(warnings) == 1 and "Label(s) may have changed" in warnings[0]
