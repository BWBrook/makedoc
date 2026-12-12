"""An implicit Pandoc template can otherwise add private text to a blind submission."""

import io
import json
import subprocess
from zipfile import ZipFile

from makedoc.cli import main
from support import manuscript, needs_pdf, needs_poppler, pdf_text


def plant_header(data):
    reference = subprocess.check_output(["pandoc", "--print-default-data-file", "reference.docx"])
    word = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    with ZipFile(io.BytesIO(reference)) as src, ZipFile(data / "reference.docx", "w") as out:
        for part in src.namelist():
            content = src.read(part)
            if part == "word/document.xml":
                header = f'<w:sectPr><w:headerReference w:type="default" xmlns:r="{rel}" r:id="rId77"/>'
                content = content.replace(b"<w:sectPr>", header.encode())
            elif part == "word/_rels/document.xml.rels":
                link = f'<Relationship Id="rId77" Type="{rel}/header" Target="header1.xml"/></Relationships>'
                content = content.replace(b"</Relationships>", link.encode())
            elif part == "[Content_Types].xml":
                content = content.replace(b"</Types>", b'<Override PartName="/word/header1.xml" ContentType='
                                          b'"application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/></Types>')
            out.writestr(part, content)
        out.writestr("word/header1.xml", f'<w:hdr xmlns:w="{word}"><w:p><w:r><w:t>PROBE</w:t></w:r></w:p></w:hdr>')


@needs_pdf
@needs_poppler
def test_local_pandoc_defaults_do_not_change_any_build(tmp_path, monkeypatch):
    manuscript(tmp_path, "# Rainfall\n\nA measurement.\n")
    args = ["-c", str(tmp_path / "build.yaml")]
    data = tmp_path / "data/pandoc"
    data.mkdir(parents=True)
    monkeypatch.setenv("XDG_DATA_HOME", str(data.parent))
    monkeypatch.setenv("HOME", str(tmp_path))

    def outputs():
        with ZipFile(tmp_path / "out/p.docx") as doc:
            parts = {p: doc.read(p) for p in doc.namelist() if p != "docProps/core.xml"}
        return parts, pdf_text(tmp_path / "out/p.pdf")

    assert main(["build", *args]) == 0
    baseline = outputs()
    plant_header(data)
    (data / "templates").mkdir()
    (data / "templates/default.latex").write_text("Deliberately invalid personal template")
    probe = tmp_path / "probe.docx"
    subprocess.run(["pandoc", str(tmp_path / "main.md"), "-o", str(probe)], check=True)
    with ZipFile(probe) as doc:
        assert b"PROBE" in doc.read("word/header1.xml")
    for command in (["build", "--strict"], ["verify", "--anonymous"]):
        assert main([*command, *args]) == 0
        assert outputs() == baseline
        assert json.loads((tmp_path / "out/p_build_manifest.json").read_text())["pandoc_data"] == "isolated"
