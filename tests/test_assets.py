"""Checks on the captured source figure, before either writer runs."""

import json

import pytest
from pypdf import PdfWriter

from makedoc import build
from makedoc.cli import main
from support import FIXTURE_REFS, manuscript, needs_pandoc, needs_pdf, write_config


def asset(path, count, *, password=None):
    writer = PdfWriter()
    for _ in range(count):
        writer.add_blank_page(width=100, height=100)
    if password:
        writer.encrypt(password)
    writer.write(path)


@needs_pdf
@pytest.mark.parametrize("flags", [["--docx"], ["--pdf"], []])
def test_multipage_asset_identified_before_raster_planning(tmp_path, monkeypatch, capsys, flags):
    asset(tmp_path / "two.PDF", 2)
    manuscript(tmp_path, "![Map.](two.PDF){#fig-north}")
    for fn in ("_plan_rasters", "_render"):
        monkeypatch.setattr(build, fn, lambda *a, **k: pytest.fail("Should fail before this point"))
    assert main(["build", *flags, "-c", str(tmp_path / "build.yaml")]) == 1
    message = capsys.readouterr().err
    assert "[p]" in message and "#fig-north" in message and "two.PDF has 2 pages" in message
    assert not (tmp_path / "out").exists()


@needs_pandoc
@pytest.mark.parametrize("locked", [True, False])
def test_unreadable_figure(tmp_path, locked, capsys):
    source = tmp_path / "locked.pdf"
    if locked:
        asset(source, 1, password="test")
    else:
        source.write_bytes(b"invalid")
    manuscript(tmp_path, "![Map.](locked.pdf){#fig-map}")
    assert main(["build", "--docx", "-c", str(tmp_path / "build.yaml")]) == 1
    assert "Unreadable PDF image" in (message := capsys.readouterr().err)
    assert "#fig-map" in message and "locked.pdf" in message


@needs_pandoc
def test_image_checked_once_per_batch_and_inventory_is_private(tmp_path, monkeypatch):
    asset(tmp_path / "one.pdf", 1)
    (tmp_path / "text.md").write_text("![North.](one.pdf){#fig-n}\n\n![South.](one.pdf){#fig-s}\n")
    config = write_config(tmp_path / "build.yaml", {
        name: dict(manuscript_sources=["text.md"], bibliography=str(FIXTURE_REFS), output_dir="out", output_stem=name)
        for name in ("a", "b")
    })
    pages = build._image_pages
    calls = []

    def inspect(path):
        calls.append(path)
        return pages(path)

    monkeypatch.setattr(build, "_image_pages", inspect)
    work = tmp_path / "work"
    assert main(["build", "--docx", "--all", "--workdir", str(work), "-c", str(config)]) == 0
    assert calls == [tmp_path / "one.pdf"]
    for path in work.rglob("resolved*.json"):
        assert "makedoc-inventory" not in json.loads(path.read_bytes())["meta"]


@needs_pandoc
def test_reserved_metadata(tmp_path, capsys):
    manuscript(tmp_path, "---\nmakedoc-inventory: author text\n---\n\n# Survey")
    assert main(["build", "--docx", "-c", str(tmp_path / "build.yaml")]) == 1
    assert "makedoc-inventory is reserved" in capsys.readouterr().err
