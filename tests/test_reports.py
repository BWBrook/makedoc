import json
from pathlib import Path

from makedoc.cli import main
from support import FIXTURE_REFS, manuscript, needs_pandoc, needs_pdf, write_config


def invoke(capsys, config, *command, code=1):
    assert main([*command, "-c", str(config), "--json"]) == code
    output = capsys.readouterr()
    result = json.loads(output.out)
    assert result["schema"] == 1
    assert result["status"] == ("failed" if code else "ok")
    assert result["operation"] == command[0]
    if code:
        assert not result["installed"]
        assert result["findings"]
    return result


def test_invalid_config_also_has_a_single_report(tmp_path, capsys):
    config = tmp_path / "invalid.yaml"
    config.write_text("profiles: [")
    result = invoke(capsys, config, "verify")
    assert result["findings"][0]["code"] == "CONFIG_ERROR"
    assert "publish" in result["not_run"]


def test_source_locations_and_independent_profiles(tmp_path, capsys):
    (tmp_path / "paper.md").write_text("# Report\n\n[REF]\n\n[@oops]\n")
    (tmp_path / "brief.md").write_text("# The brief\n")
    config = write_config(tmp_path / "profiles.yaml", {
        name: dict(manuscript_sources=[f"{name}.md"], bibliography=str(FIXTURE_REFS),
                   output_dir="out", output_stem=name) for name in ("paper", "brief")
    })
    result = invoke(capsys, config, "check", "--all")
    assert result["results"] == {"paper": "failed", "brief": "ok"}
    assert [(i["line"], i["code"]) for i in result["findings"]] == [
        (3, "PLACEHOLDER"), (5, "CITATION_UNKNOWN")]
    assert Path(result["findings"][0]["source"]) == tmp_path / "paper.md"


@needs_pdf
def test_pdf_limit_retains_structured_measurement(tmp_path, capsys):
    manuscript(tmp_path, "Page one.\n\n\\clearpage\n\nPage two.", limits={"max_pdf_pages": 1})
    data = invoke(capsys, tmp_path / "build.yaml", "build", "--pdf")
    error, = data["findings"]
    assert error["code"] == "PDF_PAGE_LIMIT"
    assert error["format"] == "pdf" and error["page"] == 2
    assert data["measurements"]["p"]["pdf_pages"] == 2
    assert data["results"]["p"] == "failed"


@needs_pandoc
def test_successful_and_failed_build_report(tmp_path, capsys):
    manuscript(tmp_path, "# A report\n\nMissing [@oops].")
    config = tmp_path / "build.yaml"
    result = invoke(capsys, config, "build", "--docx", code=0)
    assert result["results"] == {"p": "ok"}
    assert all(Path(p).is_file() for p in result["installed"])
    assert result["findings"][0]["severity"] == "warning"
    assert result["findings"][0]["format"] == "docx"
    failed = invoke(capsys, config, "build", "--docx", "--strict")
    assert failed["findings"][0]["severity"] == "error"


@needs_pdf
def test_anonymous_failure_keeps_data_out_of_json(tmp_path, capsys):
    manuscript(tmp_path, "---\nauthor: A Secret\n---\n\n# Report")
    result = invoke(capsys, tmp_path / "build.yaml", "verify", "--anonymous")
    assert result["findings"][0]["code"] == "ANONYMOUS_METADATA"
    assert "A Secret" not in json.dumps(result)
    assert str(tmp_path) not in json.dumps(result)
