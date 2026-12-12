"""Verify a named selection and export from precisely one reviewed proof."""

from copy import deepcopy
import json
import shlex
import shutil
import subprocess

import pytest
import yaml

from makedoc import outputs, packet
from makedoc.cli import main
from makedoc.manifest import sha256_file
from makedoc.packet import delivery, packets
from makedoc.receipt import fingerprint, load_snapshot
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
    refs = page.split("References between documents</h2>")[1].split("</section>")[0]
    assert "Fig. S1" in refs and "supplement.pdf" in refs and "fig-coverage-s1" in refs


@needs_pdf
def test_cannot_export_a_reference_without_the_target_document(tmp_path, capsys, monkeypatch):
    from makedoc import build

    config = copy_study(tmp_path)
    data = sample()
    data["packets"]["review"]["files"].pop()
    config.write_text(yaml.safe_dump(data))
    monkeypatch.setattr(build, "_render", lambda *a, **kw: pytest.fail("rendered an incomplete packet"))
    for args in (["check", "--resolved", "-p", "blind"],
                 ["verify", "--packet", "review", "--proof", str(tmp_path / "review")]):
        assert main([*args, "-c", str(config), "--json"]) == 1
        result = json.loads(capsys.readouterr().out)
        assert result["findings"][0]["code"] == "PACKET_REFERENCE" and not result["installed"]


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


def export(reviewed, target, *options):
    return main(["pack", "review", "--from", str(reviewed), "--out", str(target), *options])


@needs_pdf
def test_export_command_in_the_proof_works_after_moving_it(tmp_path, monkeypatch, reviewed):
    local = tmp_path / "new space" / "draft"
    shutil.copytree(reviewed, local)
    monkeypatch.chdir(local)
    page = (local / "index.html").read_text()
    command = page.split("How to export these copies")[1].split("<code>")[1].split("</code>")[0]
    assert main(shlex.split(command)[1:]) == 0
    assert {p.name for p in (local.parent / "review-files").iterdir()} == {"manuscript.docx", "supplement.pdf"}


@needs_pdf
@pytest.mark.parametrize("extra", [".DS_Store", "files/~$private.docx", "files/.~lock.private.docx#"])
def test_temporary_files_block_export_with_a_private_remedy(tmp_path, capsys, reviewed, extra):
    local = tmp_path / "local"
    shutil.copytree(reviewed, local)
    occupied = local / extra
    occupied.write_text("keep")
    target = tmp_path / "handoff"
    capsys.readouterr()
    assert export(local, target, "--json") == 1
    result = json.loads(capsys.readouterr().out)
    assert not target.exists() and occupied.read_text() == "keep"
    assert result["findings"][0]["code"] == "PROOF_TEMPORARY"
    assert "Close the documents" in result["findings"][0]["message"]
    assert main(["verify", "-c", str(copy_study(tmp_path)), "--packet", "review", "--proof",
                 str(tmp_path / "r3"), "--against", str(local), "--json"]) == 1
    output = capsys.readouterr().out
    assert "Close the documents" in output and "private.docx" not in output and str(tmp_path) not in output


@needs_pdf
def test_later_build_cannot_change_reviewed_bytes(tmp_path, capsys, monkeypatch, reviewed):
    local = tmp_path / "snapshot"
    shutil.copytree(reviewed, local)
    config = copy_study(tmp_path)
    source = config.parents[1] / "study/article.md"
    source.write_text(source.read_text().replace("[29]", "[30]"))
    later = tmp_path / "r3"
    assert main(["verify", "-c", str(config), "--packet", "review", "--proof", str(later)]) == 0
    old, new = [delivery(load_snapshot(p).receipt) for p in (local, later)]
    assert old[0]["sha256"] != new[0]["sha256"]
    newer_copy = (later / new[0]["path"]).read_bytes()
    config.parents[1].rename(tmp_path / "moved")
    monkeypatch.chdir(tmp_path)
    def forbidden(*args, **kwargs):
        pytest.fail("pack must not start a subprocess or rebuild")
    monkeypatch.setattr(subprocess, "run", forbidden)
    target = tmp_path / "handover/r2"
    capsys.readouterr()
    assert export(local, target, "--json") == 0
    result = json.loads(capsys.readouterr().out)
    assert result["proof"]["fingerprint"] == load_snapshot(local).receipt["fingerprint"]
    assert {p.name for p in target.iterdir()} == {"manuscript.docx", "supplement.pdf"}
    for item in old:
        path = target / item["export"]
        assert sha256_file(path) == item["sha256"] and not path.samefile(local / item["path"])
    # Substituting a perfectly good newer build in the proof must also fail.
    member = local / old[0]["path"]
    member.chmod(0o600)
    member.write_bytes(newer_copy)
    assert export(local, tmp_path / "mixed") == 1
    assert not (tmp_path / "mixed").exists()


@needs_pdf
@pytest.mark.parametrize("problem", [
    "link", "undeclared", "altered", "overlap", "occupied", "wrong", "directory", "ordinary",
    "traversal", "role", "case", "extension", "failed", "unverified", "coverage", "duplicate",
])
def test_cannot_pack_a_bad_or_ineligible_snapshot(tmp_path, reviewed, problem):
    proof = tmp_path / "local"
    shutil.copytree(reviewed, proof)
    snap = load_snapshot(proof)
    receipt = snap.receipt
    item = delivery(receipt)[0]
    target = tmp_path / "out"
    member = proof / item["path"]
    if problem == "link":
        moved = member.rename(tmp_path / "elsewhere")
        member.symlink_to(moved)
    elif problem == "undeclared":
        (proof / "files/other.docx").write_text("unreviewed")
    elif problem == "altered":
        member.chmod(0o600)
        member.write_bytes(b"x" * item["size_bytes"])
    elif problem == "overlap":
        target = proof / "new"
    elif problem == "occupied":
        target.mkdir()
    elif problem == "directory":
        proof = proof / "files"
    else:
        declared = receipt["selection"]["files"]
        entries = [f for f in receipt["files"] if f["export"]]
        if problem == "wrong":
            receipt["packet"] = "other"
        elif problem == "ordinary":
            receipt.update(packet=None, selection=None)
            for f in entries:
                f["export"] = None
        elif problem == "traversal":
            entries[0]["export"] = declared[0]["as"] = "../stolen.docx"
        elif problem == "role":
            entries[0]["role"] = "preview"
        elif problem == "case":
            declared[1]["as"] = "Manuscript.docx"
            declared[1]["format"] = "docx"
        elif problem == "extension":
            entries[0]["export"] = declared[0]["as"] = "paper.exe"
        elif problem == "failed":
            receipt["findings"] = [{"severity": "error"}]
        elif problem == "unverified":
            receipt["verification"] = "unchecked"
        elif problem == "coverage":
            receipt["coverage"]["blind"]["docx"]["contradicted"] = 1
        elif problem == "duplicate":
            receipt["files"].append(dict(entries[0]))
        receipt["fingerprint"] = fingerprint(receipt["files"])
        del receipt["receipt_sha256"]
        receipt["receipt_sha256"] = fingerprint(receipt)
        path = proof / "receipt.json"
        path.chmod(0o600)
        path.write_text(json.dumps(receipt))
    assert export(proof, target) == 1
    assert not (tmp_path / "stolen.docx").exists()
    if problem == "occupied":
        assert not list(target.iterdir())
    else:
        assert not target.exists()


@needs_pdf
@pytest.mark.parametrize("event", ["interrupted", "race", "staged", "installed", "original"])
def test_export_interruption_rollback_and_competing_creator(tmp_path, monkeypatch, reviewed, event):
    proof, target = tmp_path / "proof", tmp_path / "send"
    shutil.copytree(reviewed, proof)
    copy, install = packet._copy, outputs._rename_new

    def copying(source, staged, item):
        copy(source, staged, item)
        if item["format"] == "pdf":
            if event == "interrupted":
                raise OSError("out of space")
            if event == "staged":
                (staged / item["export"]).write_bytes(b"broken")
            if event == "original":
                path = source / item["path"]
                path.chmod(0o600)
                path.write_bytes(b"later")

    def installing(source, destination):
        if destination == target and event == "race":
            target.mkdir()
            (target / "other").write_text("keep me")
        install(source, destination)
        if destination == target and event == "installed":
            (target / "manuscript.docx").write_bytes(b"incorrect")

    monkeypatch.setattr(packet, "_copy", copying)
    monkeypatch.setattr(outputs, "_rename_new", installing)
    assert export(proof, target) == 1
    if event == "race":
        assert (target / "other").read_text() == "keep me"
    else:
        assert not target.exists()
    assert not list(tmp_path.rglob(".makedoc-*"))
