"""Verify a named selection and export from precisely one reviewed proof."""

from copy import deepcopy
import json

import pytest
import yaml

from makedoc.cli import main
from makedoc.packet import delivery, packets
from makedoc.receipt import load_snapshot
from makedoc.validate import validate_schema
from support import TESTBED, needs_pdf
from test_proof import assert_links
from test_study import copy_study


def sample():
    return yaml.safe_load((TESTBED / "settings/study.yaml").read_text())


@pytest.mark.parametrize("name", [
    "", "..", 9, " ../paper.docx", "/tmp/paper.docx", "../paper.docx", "a/b.docx", r"a\b.docx",
    ".private.docx", "x..docx", "a.docx.pdf", "main.html", "a.docx.", "a .docx", "x:<.docx",
    "NUL.docx", "lpt1.report.docx", "aux.docx", "a\0.docx", "x" * 180 + ".docx",
])
def test_refuse_nonportable_packet_names(name):
    config = sample()
    config["packets"]["review"]["files"][0]["as"] = name
    with pytest.raises(ValueError):
        packets(config)


@pytest.mark.parametrize("patch", [
    {"anonymous": "false"}, {"extras": True}, {"anonymous": None}, {"files": []}, {"files": True},
    {"files": [{"profile": "blind", "format": "html", "as": "paper.html"}]},
    {"files": [{"profile": "blind", "format": "pdf", "as": "paper.pdf", "role": "art"}]},
    {"files": [{"profile": "missing", "format": "pdf", "as": "paper.pdf"}]},
    {"files": [{"profile": "blind", "format": "docx", "as": "paper.docx"},
               {"profile": "si", "format": "docx", "as": "Paper.docx"}]},
    {"files": [{"profile": "blind", "format": "docx", "as": "paper.docx"},
               {"profile": "blind", "format": "docx", "as": "another.docx"}]},
])
def test_require_explicit_audience_profiles_and_roles(patch):
    config = sample()
    config["packets"]["review"].update(patch)
    errors = []
    validate_schema(config, errors)
    assert len(errors) == 1


@pytest.mark.parametrize("flags", [["--all"], ["--profile", "si"]])
def test_mutually_exclusive_with_profile_selection(flags):
    with pytest.raises(SystemExit):
        main(["verify", "--packet", "review", *flags])


def test_required_proof_and_identity_policy(capsys, tmp_path):
    config = copy_study(tmp_path)
    args = ["verify", "--json", "-c", str(config), "--packet"]
    for opts in [["review"], ["unknown", "--proof", "new"], ["editor", "--anonymous", "--proof", "new"]]:
        assert main([*args, *opts]) == 1
        issue = json.loads(capsys.readouterr().out)["findings"][0]
        assert issue["code"] == "PACKET_SELECTION"
    assert main(["profiles", "-c", str(config)]) == 0
    assert "Packet review (anonymous)  manuscript.docx, supplement.pdf" in capsys.readouterr().out


@pytest.fixture(scope="module")
def reviewed(tmp_path_factory):
    root = tmp_path_factory.mktemp("journal")
    config = copy_study(root)
    proof = root / "proofs/r2"
    assert main(["verify", "-c", str(config), "--packet", "review", "--proof", str(proof)]) == 0
    return proof


@needs_pdf
def test_review_proof_marks_only_the_selected_pair(reviewed):
    snap = load_snapshot(reviewed)
    receipt = snap.receipt
    assert receipt["packet"] == "review" and receipt["anonymous"] is True
    assert receipt["profiles"] == ["blind", "si"] and len(receipt["files"]) == 4
    assert [(f["profile"], f["format"], f["export"]) for f in delivery(receipt)] == [
        ("blind", "docx", "manuscript.docx"), ("si", "pdf", "supplement.pdf")]
    assert not (reviewed.parents[1] / "paper/build/study/rainfall.pdf").exists()
    assert_links(reviewed)
    page = (reviewed / "index.html").read_text()
    assert "Files for review" in page and "manuscript.docx" in page and "supplement.pdf" in page
    assert page.count("Reading copy only") == 2 and "cannot certify anonymity" in page


@needs_pdf
@pytest.mark.parametrize("damage", ["missing", "role", "name", "format", "anonymous", "membership"])
def test_recompute_membership_from_the_verified_packet(reviewed, damage):
    receipt = deepcopy(load_snapshot(reviewed).receipt)
    if damage == "missing":
        receipt["files"].pop()
    elif damage == "anonymous":
        receipt["anonymous"] = False
    elif damage == "membership":
        receipt["selection"]["files"].pop()
    else:
        item = next(f for f in receipt["files"] if f["export"])
        if damage == "name":
            item["export"] = "other.pdf"
        elif damage == "format":
            item["format"] = "pdf"
        else:
            item["role"] = "reading"
    with pytest.raises(ValueError):
        delivery(receipt)


@needs_pdf
@pytest.mark.parametrize("problem", ["author", "contact", "visible", "missing", "identity"])
def test_packet_fails_as_a_whole_with_no_leaks(tmp_path, capsys, problem):
    config = copy_study(tmp_path)
    data = sample()
    profile = data["profiles"]["si"]
    supplement = config.parents[1] / "study/supplement.md"
    secret = "private.person@example.org"
    if problem == "author":
        profile["author_metadata"] = "../manuscript/authors.yaml"
    elif problem == "contact":
        supplement.write_text(supplement.read_text() + "\n\n" + secret)
    elif problem == "identity":
        data["packets"]["review"]["files"][1]["as"] = secret + ".pdf"
    elif problem == "missing":
        supplement.write_text("# Supplement\n\nNo target.")
    else:
        profile["review_markup"] = True
        supplement.write_text(supplement.read_text() + "\n\n{++private change++}")
    config.write_text(yaml.safe_dump(data))
    proof = tmp_path / "fresh"
    cmd = ["verify", "-c", str(config), "--packet", "review", "--proof", str(proof), "--json"]
    assert main(cmd) == 1
    output = capsys.readouterr().out
    assert secret not in output and "private change" not in output and str(tmp_path) not in output
    assert not json.loads(output)["installed"] and not proof.exists()
    assert not (config.parents[1] / "build").exists()
