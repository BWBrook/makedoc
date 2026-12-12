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


@needs_pandoc
def test_resolved_collects_independent_errors_without_writers(tmp_path, monkeypatch, capsys):
    import subprocess

    manuscript(tmp_path, "# Rainfall\n\nUnknown [@missing].\n\nSee Fig. [1](#fig-absent).\n\n"
               "![Sites](missing.pdf){#fig-sites}\n")
    original = subprocess.run
    calls = []

    def run(args, *a, **kw):
        calls.append(args)
        assert args[0] == "pandoc" and "json" in args and "--citeproc" not in args
        return original(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", run)
    config = tmp_path / "build.yaml"
    invoke(capsys, config, "check")
    assert calls == []
    result = invoke(capsys, config, "check", "--resolved")
    assert len(calls) == 1
    assert result["not_run"] == ["render", "publish"]
    assert {i["code"] for i in result["findings"]} == {"CITATION_UNKNOWN", "FIGURE_TARGET", "IMAGE_MISSING"}
    assert next(i for i in result["findings"] if i["code"] == "FIGURE_TARGET")["line"] == 5
    assert not (tmp_path / "out").exists()


@needs_pandoc
def test_resolved_human_summary_and_no_page_guess(tmp_path, capsys):
    manuscript(tmp_path, "# A paper\n\n![Chart](bad.png){#fig-bad}")
    (tmp_path / "bad.png").write_bytes(b"not a valid PNG")
    config = tmp_path / "build.yaml"
    assert main(["check", "--resolved", "-c", str(config)]) == 1
    result = capsys.readouterr()
    assert "not measured" in result.out
    assert "IMAGE_PNG" in result.err and "#fig-bad" in result.err


def test_nested_origins_come_from_yaml_not_value_comparison(tmp_path, capsys):
    import yaml

    config = tmp_path / "profiles.yaml"
    config.write_text("""default_profile: paper
common: &common
  output_stem: text
  margins: {top: 2}
  bibliography: refs.yaml
  manuscript_sources: [main.md]
profiles:
  paper:
    <<: *common
    output_stem: text
    output_dir: out
""")
    assert main(["show", "--origins", "-c", str(config)]) == 0
    origins = yaml.safe_load(capsys.readouterr().out)["paper"]["_origins"]
    assert origins["margins.top"] == "merge"
    assert origins["margins.bottom"] == "default"
    assert origins["output_stem"] == "override"
    assert origins["output_dir"] == "profile"
    assert origins["pdf_out"] == "derived"


@needs_pdf
def test_profile_doctor_checks_optional_tools(tmp_path, capsys, monkeypatch):
    import shutil

    manuscript(tmp_path, "Report.")
    find = shutil.which
    monkeypatch.setattr(shutil, "which", lambda tool: None if tool in ("soffice", "libreoffice") else find(tool))
    args = ["doctor", "-p", "p", "-c", str(tmp_path / "build.yaml")]
    assert main(args) == 0
    assert main([*args, "--render-docx"]) == 1
    assert "MISSING  LibreOffice" in capsys.readouterr().out
