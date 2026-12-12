"""Evidence for a revision compares selected records separately from their keys."""

import json
from pathlib import Path

import yaml

from makedoc.cli import main
from makedoc.refs import citation_evidence
from support import manuscript, needs_pandoc


def test_record_identity_is_stable_to_mapping_order_only():
    records = {"a": {"title": "Study", "author": [{"family": "Abc"}]}, "b": {"title": "Unused"}}
    old = citation_evidence(records, {"a"}, set(), ["child", "parent"], False)
    assert list(old["records"]) == ["a"]
    assert old["style_sha256"] == ["child", "parent"]
    records["a"] = dict(reversed(records["a"].items()))
    records["b"]["title"] = "Changed"
    assert citation_evidence(records, {"a"}, set(), ["child", "parent"], False) == old
    records["a"]["title"] = "Another title"
    assert citation_evidence(records, {"a"}, set(), ["child", "parent"], False) != old


@needs_pandoc
def test_nocite_and_doi_inspection_even_without_bibliography(tmp_path: Path, capsys):
    config = tmp_path / "build.yaml"
    manuscript(tmp_path, "---\nnocite: |\n  @b\nsuppress-bibliography: true\n---\n\nSee [@a].")
    library = tmp_path / "refs.yaml"
    library.write_text(yaml.safe_dump({"references": [
        {"id": "a", "type": "book", "DOI": "doi:10.1234/SYN"},
        {"id": "b", "type": "book", "DOI": "https://dx.doi.org/10.1234/syn"},
        {"id": "c", "type": "book", "DOI": "10.1234/syn"},
    ]}))
    settings = yaml.safe_load(config.read_bytes())
    settings["profiles"]["p"]["bibliography"] = str(library)
    config.write_text(yaml.safe_dump(settings))
    for marker, expected in [("@b", ["a", "b"]), ("@*", ["a", "b", "c"])]:
        src = tmp_path / "main.md"
        src.write_text(src.read_text().replace("@b", marker))
        assert main(["check", "--resolved", "-c", str(config), "--json"]) == 0
        report = json.loads(capsys.readouterr().out)
        record = report["measurements"]["p"]["citations"]
        assert list(record["records"]) == expected
        assert record["suppress_bibliography"] and record["nocite"] == [marker[1:]]
        assert record["shared_dois"] == [expected]
        finding, = report["findings"]
        assert (finding["code"], finding["severity"]) == ("CITATION_SHARED_DOI", "inspection")
