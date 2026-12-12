from __future__ import annotations

import json
import os
from pathlib import Path
from zipfile import ZipFile

import pytest
from pypdf import PdfWriter
from pypdf.annotations import Link
from pypdf.generic import NameObject, TextStringObject

from makedoc.build import _overflow_warnings
from makedoc.cli import main
from makedoc.manifest import sha256_file
from makedoc.verify import verify_outputs
from support import FIGURES_DIR, TESTBED, manuscript, needs_pandoc, needs_pdf

FIG = FIGURES_DIR / "fig1_dummy.png"


@needs_pdf
def test_verified_anonymous_submission_records_actual_links_and_hashes(tmp_path: Path, capsys) -> None:
    manuscript(tmp_path, f"# Report\n\nSee [Figure 1](#fig-map) and [the title](#report).\n\n"
               f"![Study region.]({FIG}){{#fig-map width=40%}}\n")
    assert main(["verify", "-c", str(tmp_path / "build.yaml"), "--anonymous"]) == 0
    assert "SHA-256" in capsys.readouterr().out
    manifest = json.loads((tmp_path / "out/p_build_manifest.json").read_bytes())
    checks = manifest["verification"]
    assert checks["anonymous"] is True
    assert checks["pdf"]["pages"] >= 2
    assert checks["pdf"]["internal_links"] == 2
    assert checks["docx"] == {"internal_links": 2, "drawings": 1}
    assert {item["path"]: item["sha256"] for item in manifest["outputs"]} == {
        str(path): sha256_file(path)
        for path in (tmp_path / "out/p.pdf", tmp_path / "out/p.docx")
    }


@needs_pdf
@pytest.mark.parametrize("header,field", [
    ("author-meta: Synthetic Name", "author-meta"),
    ("short-author: Synthetic Name", "short-author"),
    ("author-affiliation: Synthetic Name", "author-affiliation"),
    ("running-author: Synthetic Name", "running-author"),
    ("author-note: Synthetic Name", "author-note"),
    ("pdfauthor: Synthetic Name", "pdfauthor"),
    ("author:\n  - name: Synthetic Name", "author"),
    ("custom:\n  affiliation: Synthetic Name", "affiliation"),
    ("title: 'Correspondence to person@example.org'", "title"),
])
def test_anonymous_rejects_metadata_by_field_without_echoing_value(
    tmp_path: Path, capsys, header: str, field: str
) -> None:
    manuscript(tmp_path, f"---\n{header}\n---\n\n# Paper\n\nText.\n")
    assert main(["verify", "-c", str(tmp_path / "build.yaml"), "--anonymous"]) == 1
    err = capsys.readouterr().err
    assert "source metadata" in err and field in err
    assert "Synthetic Name" not in err and "person@example.org" not in err
    assert not (tmp_path / "out").exists()


@needs_pdf
def test_anonymous_rejects_profile_authors(tmp_path: Path, capsys) -> None:
    manuscript(tmp_path, "# Report", author_metadata=str(TESTBED / "manuscript/authors.yaml"))
    assert main(["verify", "-c", str(tmp_path / "build.yaml"), "--anonymous"]) == 1
    assert "remove author_metadata" in capsys.readouterr().err


@needs_pdf
def test_anonymous_title_image_ignores_only_the_generated_destination(tmp_path: Path, capsys) -> None:
    paper = tmp_path / "Users/study"
    paper.mkdir(parents=True)
    (paper / "logo.png").write_bytes(FIG.read_bytes())
    config = paper / "build.yaml"
    command = ["verify", "-c", str(config), "--anonymous"]
    source = '---\ntitle: "Survey ![Site](logo.png)"\n---\n\n# Survey\n\nText.'
    manuscript(paper, source)
    assert main(command) == 0
    (paper / "main.md").write_text(source.replace("Site", "person@example.org"))
    assert main(command) == 1
    assert "source metadata field 'title'" in capsys.readouterr().err


def test_anonymous_rejects_a_short_author_in_word_custom_properties(tmp_path: Path) -> None:
    path = tmp_path / "paper.docx"
    with ZipFile(path, "w") as archive:
        archive.writestr("docProps/custom.xml", '<Properties><property name="authors-short">'
                         '<string>Synthetic Name</string></property></Properties>')
    with pytest.raises(ValueError, match="custom.xml field 'authors-short'"):
        verify_outputs({path: path}, anonymous=True)


@needs_pdf
def test_authored_verify_preserves_authors_but_output_checks_detect_them(tmp_path: Path) -> None:
    manuscript(tmp_path, "---\nauthor-meta: Synthetic Name\n---\n\n# Survey\n\nBody.")
    assert main(["verify", "-c", str(tmp_path / "build.yaml")]) == 0
    for suffix, field in (("pdf", "/Author"), ("docx", "docProps/custom.xml")):
        path = tmp_path / f"out/p.{suffix}"
        with pytest.raises(ValueError, match=field) as error:
            verify_outputs({path: path}, anonymous=True)
        assert "Synthetic Name" not in str(error.value)


@pytest.mark.parametrize("xml", [
    '<dc:creator><rdf:Seq><rdf:li>Synthetic Name</rdf:li></rdf:Seq></dc:creator>',
    '<rdf:Description dc:creator="Synthetic Name"/>',
])
def test_anonymous_checks_embedded_xmp(tmp_path: Path, xml: str) -> None:
    pdf = tmp_path / "paper.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=600, height=800)
    writer.xmp_metadata = (
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
        f'xmlns:dc="http://purl.org/dc/elements/1.1/">{xml}</rdf:RDF>'
    ).encode()
    writer.write(pdf)
    with pytest.raises(ValueError, match="PDF XMP field 'creator'"):
        verify_outputs({pdf: pdf}, anonymous=True)


def test_pdf_checks_link_annotations_against_destination_pages(tmp_path: Path) -> None:
    pdf = tmp_path / "paper.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=600, height=800)
    writer.add_blank_page(width=600, height=800)
    link = writer.add_annotation(0, Link(rect=(0, 0, 10, 10), target_page_index=1))
    writer.add_annotation(0, Link(rect=(10, 10, 15, 15), url="https://example.org"))
    writer.write(pdf)
    assert verify_outputs({pdf: pdf}, False)["pdf"]["internal_links"] == 1
    link[NameObject("/Dest")] = TextStringObject("missing")
    writer.write(pdf)
    with pytest.raises(ValueError, match="PDF page 1: unresolved internal link to 'missing'"):
        verify_outputs({pdf: pdf}, False)


@needs_pandoc
def test_docx_rejects_dangling_bookmarks_and_missing_media(tmp_path: Path) -> None:
    manuscript(tmp_path, f"# Survey\n\n[See the map](#fig-map).\n\n![Study area.]({FIG}){{#fig-map}}")
    assert main(["build", "-c", str(tmp_path / "build.yaml"), "--docx"]) == 0
    source = tmp_path / "out/p.docx"
    bad = tmp_path / "damaged.docx"
    with ZipFile(source) as original:
        for damage, message in [("link", "0 matching bookmarks"), ("media", "media/"),
                                ("creator", "core.xml field 'creator'")]:
            with ZipFile(bad, "w") as archive:
                for name in original.namelist():
                    if damage == "media" and name.startswith("word/media/"):
                        continue
                    data = original.read(name)
                    if name == "word/document.xml" and damage == "link":
                        data = data.replace(b'w:anchor="', b'w:anchor="unknown-')
                    if name == "docProps/core.xml" and damage == "creator":
                        data = data.replace(b"<dc:creator />", b"<dc:creator>Synthetic Name</dc:creator>")
                    archive.writestr(name, data)
            with pytest.raises(ValueError, match=message):
                verify_outputs({bad: bad}, anonymous=True)


@needs_pdf
def test_failed_installed_hash_restores_all_prior_files(tmp_path: Path, monkeypatch, capsys) -> None:
    manuscript(tmp_path, "# Report\n\nNew edition.")
    out = tmp_path / "out"
    out.mkdir()
    old = {out / name: name.encode() for name in ("p.pdf", "p.docx", "p_build_manifest.json")}
    for path, contents in old.items():
        path.write_bytes(contents)
    replace = os.replace

    def corrupt(source: Path, target: Path) -> None:
        replace(source, target)
        if target == out / "p.docx" and source.parent.name != "previous":
            target.write_bytes(b"incomplete copy")

    monkeypatch.setattr(os, "replace", corrupt)
    assert main(["verify", "-c", str(tmp_path / "build.yaml")]) == 1
    assert "Installed output SHA-256" in capsys.readouterr().err
    assert {path: path.read_bytes() for path in out.iterdir()} == old


@needs_pdf
def test_verify_lints_sources_and_uses_pandoc_citations(tmp_path: Path, capsys) -> None:
    manuscript(tmp_path, "# Study\n\n[REF]. See [@missing] and a note.^[See @other.]\n")
    assert main(["verify", "-c", str(tmp_path / "build.yaml")]) == 1
    err = capsys.readouterr().err
    assert "main.md:3: Unresolved placeholder" in err
    assert "main.md:3: citation key 'missing'" in err and "citation key 'other'" in err
    assert not (tmp_path / "out").exists()


@needs_pdf
def test_verify_checks_citations_in_metadata_missed_by_line_scanner(tmp_path: Path, capsys) -> None:
    manuscript(tmp_path, '---\nabstract: |\n\n    See [@absent].\n---\n\n# Paper\n')
    assert main(["verify", "-c", str(tmp_path / "build.yaml")]) == 1
    assert "Pandoc citation key 'absent'" in capsys.readouterr().err


def test_overflow_threshold_and_vertical_boxes() -> None:
    small = r"Overfull \hbox (1.0pt too wide) in paragraph at lines 19--20"
    tall = r"Overfull \vbox (2.1pt too high) has occurred while \output is active"
    assert _overflow_warnings(f"{small}\n{tall}\n{tall}\n") == [f"{tall} (see latex/input.log with --workdir)"]


@needs_pdf
def test_strict_catches_clipped_table_in_final_log(tmp_path: Path, capsys) -> None:
    manuscript(tmp_path, "# Survey\n\n| Name | Code |\n|---|---|\n| South | " + "ABC12345" * 20 + "ENDDATA |\n")
    work = tmp_path / "work"
    assert main(["build", "-c", str(tmp_path / "build.yaml"), "--pdf", "--strict", "--workdir", str(work)]) == 1
    err = capsys.readouterr().err
    assert r"Overfull \hbox" in err and "pt too wide" in err and "lines" in err and "latex/input.log" in err
    assert (work / "latex/input.log").is_file()
    assert not (tmp_path / "out/p.pdf").exists()


@needs_pandoc
def test_missing_figure_fails_docx_only_strict_build(tmp_path: Path, capsys) -> None:
    manuscript(tmp_path, "# Visit\n\n[Figure 3](#fig-absent) and Fig. [2](#missing).\n")
    command = ["build", "-c", str(tmp_path / "build.yaml"), "--docx"]
    assert main(command + ["--strict"]) == 1
    error = capsys.readouterr().err
    assert "missing figure target #fig-absent" in error and "missing figure target #missing" in error
    assert not (tmp_path / "out/p.docx").exists()
    assert main(command) == 0
    assert "missing figure target #fig-absent" in capsys.readouterr().err
