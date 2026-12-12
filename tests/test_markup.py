import json

import pytest

from makedoc.cli import main
from support import manuscript, needs_pandoc, needs_pdf

pytestmark = needs_pandoc


def command(tmp_path, capsys, *args, status):
    assert main([*args, "--json", "-c", str(tmp_path / "build.yaml")]) == status
    return json.loads(capsys.readouterr().out)


@pytest.mark.parametrize("token", ["{++draft++}", "{--draft--}", "{~~early~>late~~}", "{>>for review<<}",
                                   "{>>unfinished", "**[Reviewer note: for review]**"])
def test_visible_tokens_even_before_expansion(tmp_path, capsys, token):
    manuscript(tmp_path, f"# Survey\n\nNote {token}\n")
    for args, code in ((("check", "--resolved"), 1), (("build", "--docx"), 0),
                       (("build", "--strict", "--docx"), 1)):
        data = command(tmp_path, capsys, *args, status=code)
        finding, = data["findings"]
        assert (finding["code"], finding["line"]) == ("REVIEW_VISIBLE", 3)
        assert finding["severity"] == ("error" if code else "warning")
        assert "draft" not in finding["message"]


def test_only_deliberate_review_and_no_literal_examples(tmp_path, capsys):
    source = ("# Survey\n\nChange {++the wording++}.\n\n`{++literal++}`\n\n"
              "<!-- {--comment--} -->\n\n    {>>example<<}\n\n```text\n{++example++}\n```")
    manuscript(tmp_path, source, review_markup={"enabled": True})
    data = command(tmp_path, capsys, "check", "--resolved", status=0)
    assert data["measurements"]["p"]["review_lines"] == [{"source": 1, "line": 3}]
    assert data["findings"] == []


def test_raw_material_accounted_before_layout(tmp_path, capsys):
    manuscript(tmp_path, r"""---
header-includes:
  - \setlength{\parskip}{3pt}
---

# Report

```{=latex}
\clearpage
Unshared prose.
```

```{=openxml}
<w:p><w:r><w:t>Another result.</w:t></w:r></w:p>
```

```{=openxml}
<w:p><w:r><w:br w:type="page"/></w:r></w:p>
```
""")
    data = command(tmp_path, capsys, "check", "--resolved", status=1)
    assert sorted((x["code"], x["format"]) for x in data["findings"]) == [
        ("RAW_BODY", "docx"), ("RAW_BODY", "pdf")]
    draft = command(tmp_path, capsys, "build", "--docx", status=0)
    finding, = draft["findings"]
    assert (finding["severity"], finding["format"]) == ("warning", "docx")


@needs_pdf
def test_inline_tex_affects_only_other_writer(tmp_path, capsys):
    manuscript(tmp_path, r"Today's estimate is \textbf{12} across all sites.")
    data = command(tmp_path, capsys, "verify", status=1)
    assert data["findings"][0]["code"] == "RAW_BODY"
    assert data["findings"][0]["format"] == "docx"
    assert not (tmp_path / "out").exists()
    command(tmp_path, capsys, "build", "--pdf", "--strict", status=0)
