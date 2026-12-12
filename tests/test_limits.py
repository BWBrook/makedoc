"""Page budgets apply to the actual staged pages, including a PDF-only build."""

import json
from pathlib import Path

import pytest
from pypdf import PdfWriter

from makedoc.cli import main
from makedoc.verify import verify_outputs
from support import FIXTURE_REFS, manuscript, needs_pandoc, needs_pdf, write_config


@pytest.mark.parametrize("value", [True, False, -1, 0, 2.5, "2", None])
def test_invalid_limit(tmp_path, value):
    with pytest.raises(ValueError, match="positive integer"):
        manuscript(tmp_path, "Report", limits={"max_pdf_pages": value})


def test_stock_and_rotation(tmp_path):
    profile = manuscript(tmp_path, "Report", limits={"max_pdf_pages": 2})
    target = tmp_path / "brief.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=595, height=842).rotate(90)
    writer.add_blank_page(width=842, height=595)
    writer.write(target)
    assert verify_outputs({target: target}, False, profile)["pdf"]["pages"] == 2
    writer.pages[-1].mediabox.upper_right = (612, 792)
    writer.write(target)
    with pytest.raises(ValueError, match="page 2 .*Expected A4"):
        verify_outputs({target: target}, False, profile)


@needs_pandoc
def test_docx_only_does_not_certify_pdf(tmp_path, capsys):
    manuscript(tmp_path, "Report", limits={"max_pdf_pages": 1})
    assert main(["build", "-c", str(tmp_path / "build.yaml"), "--docx", "--strict"]) == 0
    assert "not measured" in capsys.readouterr().out
    manifest = json.loads((tmp_path / "out/p_build_manifest.json").read_text())
    assert manifest["measurements"]["pdf_pages"] is None


@needs_pdf
def test_last_profile_cannot_publish_an_oversize_brief(tmp_path: Path, capsys):
    profiles = {}
    for name in ("main", "si", "brief"):
        (tmp_path / f"{name}.md").write_text(f"# {name}\n\nFirst page.\n")
        profiles[name] = dict(manuscript_sources=[f"{name}.md"], bibliography=str(FIXTURE_REFS),
                              limits={"max_pdf_pages": 2}, output_dir="out", output_stem=name)
    config = write_config(tmp_path / "build.yaml", profiles)
    cmd = ["build", "--pdf", "--all", "-c", str(config)]
    source = tmp_path / "brief.md"
    source.write_text(source.read_text() + "\n\\clearpage\n\nSecond page.\n")
    assert main(cmd) == 0
    assert "PDF pages: 2, maximum 2" in capsys.readouterr().out

    def snapshot():
        return {file.name: file.read_bytes() for file in (tmp_path / "out").iterdir()}

    before = snapshot()
    assert len(before) == 6
    (tmp_path / "main.md").write_text("Revised content.")
    source.write_text(source.read_text() + "\n\\clearpage\n\nThird page.\n")
    assert main([*cmd, "--workdir", str(tmp_path / "review")]) == 1
    assert "[brief]" in (message := capsys.readouterr().err)
    assert "3 pages, maximum 2" in message
    assert (tmp_path / "review/brief/out.pdf").exists()
    assert snapshot() == before
    assert main(["verify", "-p", "brief", "-c", str(config)]) == 1
    assert snapshot() == before
