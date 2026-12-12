"""A blind review copy must surface identity risks without repeating private values."""

import json
from io import BytesIO
from zipfile import ZipFile

import pytest
from PIL import Image, PngImagePlugin
from pypdf import PdfWriter
from pypdf.annotations import Link

from makedoc.anonymity import check_package
from makedoc.cli import main
from makedoc.docx import W_NS
from makedoc.verify import verify_outputs
from support import FIXTURE_REFS, TESTBED, manuscript, needs_pdf, write_config

SECRET = "private.person@example.org"


@pytest.mark.parametrize("part,xml", [
    ("word/header1.xml", "<w:hdr><w:t>Private Person</w:t></w:hdr>"),
    ("word/footer2.xml", "<w:ftr><w:t>Private Person</w:t></w:ftr>"),
    ("word/comments.xml", '<w:comments><w:comment w:author="Private Person"/></w:comments>'),
    ("word/unused.xml", '<w:p><w:t>private.person@</w:t><w:t>example.org</w:t></w:p>'),
    ("word/other.xml", '<w:pic descr="private.person@example.org"/>'),
    ("word/other.xml", '<w:pic title="0000-0000-1234-567X"/>'),
    ("word/document.xml", '<w:p><w:del><w:delText>Private Person</w:delText></w:del></w:p>'),
    ("word/document.xml", '<w:ins><w:t>added</w:t></w:ins>'),
    ("word/document.xml", '<w:pic name="/Users/Private Person/diagram.png"/>'),
    ("word/document.xml", r'<w:pic name="C:\Users\Private Person\fig.png"/>'),
    ("customXml/item1.xml", '<w:property name="creator">Private Person</w:property>'),
    ("word/_rels/unused.xml.rels", '<w:rel Target="file:///home/test/report.pdf" TargetMode="External"/>'),
    ("word/_rels/unused.xml.rels", '<w:rel Target="mailto:private.person%40example.org" TargetMode="External"/>'),
    ("word/_rels/unused.xml.rels", '<w:rel Target="https://example.org/x.png" TargetMode="External" Type="/image"/>'),
    ("word/_rels/unused.xml.rels", '<w:rel Target="https://secret@example.org/x" TargetMode="External" Type="/hyperlink"/>'),
])
def test_unused_and_hidden_parts_are_examined(tmp_path, part, xml):
    path = tmp_path / "blind.docx"
    with ZipFile(path, "w") as document:
        document.writestr(part, f'<r xmlns:w="{W_NS}">{xml}</r>')
    with pytest.raises(ValueError, match="Anonymous submission") as err:
        verify_outputs({path: path}, True)
    assert SECRET not in str(err.value) and "Private Person" not in str(err.value)


def test_image_text_metadata():
    image = BytesIO()
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("Author", "Private Person")
    Image.new("RGB", (20, 30)).save(image, format="PNG", pnginfo=metadata)
    stream = BytesIO()
    with ZipFile(stream, "w") as document:
        document.writestr("word/media/unreferenced.png", image.getvalue())
    with ZipFile(stream) as document, pytest.raises(ValueError, match="artwork metadata") as err:
        check_package(document)
    assert "Private Person" not in str(err.value)


def test_web_citations_and_empty_comments_are_allowed():
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        archive.writestr("word/_rels/document.xml.rels",
                         '<r><l Target="https://doi.org/10.1000/paper" Type="/hyperlink" TargetMode="External"/></r>')
        archive.writestr("word/comments.xml", "<comments/>")
    with ZipFile(stream) as document:
        check_package(document)


@pytest.mark.parametrize("url", ["mailto:" + SECRET, "file:///Users/private/person.png"])
def test_pdf_uris_checked_even_when_not_printed(tmp_path, url):
    path = tmp_path / "blind.pdf"
    pdf = PdfWriter()
    pdf.add_blank_page(width=595, height=842)
    pdf.add_annotation(0, Link(rect=(2, 3, 20, 30), url=url))
    pdf.write(path)
    with pytest.raises(ValueError, match="PDF page 1") as issue:
        verify_outputs({path: path}, True)
    assert "private" not in str(issue.value)


@needs_pdf
def test_pdf_only_visible_contact_without_metadata(tmp_path):
    manuscript(tmp_path, "# Paper\n\nPlease contact private.person@example.org.")
    assert main(["build", "--pdf", "-c", str(tmp_path / "build.yaml")]) == 0
    path = tmp_path / "out/p.pdf"
    with pytest.raises(ValueError, match="PDF page 1") as issue:
        verify_outputs({path: path}, True)
    assert SECRET not in str(issue.value)


@needs_pdf
@pytest.mark.parametrize("text,code", [
    (f"Contact {SECRET}.", "ANONYMOUS_CONTENT"),
    (f'![Caption]({TESTBED / "study/rain.png"}){{#fig-rain fig-alt="{SECRET}"}}', "ANONYMOUS_CONTENT"),
    ("{++a private change++}", "REVIEW_VISIBLE"),
    ("![Private](missing-private-file.png)", "IMAGE_MISSING"),
])
def test_redacted_terminal_and_machine_reports(tmp_path, capsys, text, code):
    manuscript(tmp_path, "# Example\n\n" + text, review_markup=True)
    for flags in ([], ["--json"]):
        assert main(["verify", "--anonymous", "-c", str(tmp_path / "build.yaml"), *flags]) == 1
        captured = capsys.readouterr()
        output = captured.out + captured.err
        assert code in output
        assert not any(value in output for value in (SECRET, "a private change", "missing-private-file", str(tmp_path)))
        if flags:
            assert not json.loads(output)["installed"]


@needs_pdf
def test_check_imported_profile_even_if_omitted_from_exports(tmp_path, capsys):
    (tmp_path / "article.md").write_text("# Rain\n\nFindings.\n")
    (tmp_path / "other.md").write_text("# Supplement\n\nContact " + SECRET)
    settings = {"bibliography": str(FIXTURE_REFS), "output_dir": "out"}
    config = write_config(tmp_path / "build.yaml", {
        "blind": {**settings, "manuscript_sources": ["article.md"], "output_stem": "paper", "imports": {"si": "si"}},
        "si": {**settings, "manuscript_sources": ["other.md"], "output_stem": "supplement"},
    })
    assert main(["verify", "--anonymous", "-c", str(config), "--json"]) == 1
    output = capsys.readouterr().out
    assert SECRET not in output and not (tmp_path / "out").exists()
    issue = json.loads(output)["findings"][0]
    assert issue["profile"] == "si" and issue["code"] == "ANONYMOUS_CONTENT"
