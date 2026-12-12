from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from makedoc import build
from makedoc.cli import main
from makedoc.manifest import sha256_file
from makedoc.outputs import publish
from support import FIGURES_DIR, FIXTURE_REFS, manuscript, needs_pandoc, needs_pdf, write_config


def paper(tmp_path: Path, body: str = "# Survey\n\nFirst edition.\n", **settings) -> Path:
    manuscript(tmp_path, body, **settings)
    return tmp_path / "build.yaml"


def previous_files(tmp_path: Path) -> dict[Path, bytes]:
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    files = {out / name: name.encode() for name in ("p.pdf", "p.docx", "p_build_manifest.json")}
    for path, data in files.items():
        path.write_bytes(data)
    return files


def test_two_profiles_must_have_distinct_outputs(tmp_path: Path, capsys) -> None:
    source = tmp_path / "study.md"
    source.write_text("# Study\n")
    common = dict(manuscript_sources=["study.md"], bibliography=str(FIXTURE_REFS), output_stem="p")
    config = write_config(tmp_path / "build.yaml", {
        "paper": dict(common, output_dir="out"),
        "revision": dict(common, output_dir="results/../out"),
    })
    for command in ("check", "build"):
        assert main([command, "-c", str(config), "--all"]) == 1
        error = capsys.readouterr().err
        assert "collision" in error and "paper" in error and "revision" in error
    assert not (tmp_path / "out").exists()


@needs_pdf
@pytest.mark.parametrize("alias", ["direct", "symlink", "hardlink"])
def test_destination_cannot_replace_a_figure_in_another_profile(tmp_path: Path, alias: str, capsys) -> None:
    old = previous_files(tmp_path)
    original = tmp_path / "out/p.pdf"
    figure = tmp_path / "figure.pdf"
    if alias == "symlink":
        figure.symlink_to(original)
    elif alias == "hardlink":
        figure.hardlink_to(original)
    else:
        figure = original
    (tmp_path / "main.md").write_text("# Main\n")
    (tmp_path / "supp.md").write_text(f"![A map.]({figure}){{#fig-map}}\n")
    common = dict(bibliography=str(FIXTURE_REFS), output_dir="out")
    config = write_config(tmp_path / "build.yaml", {
        "main": dict(common, output_stem="p", manuscript_sources=["main.md"]),
        "supplement": dict(common, output_stem="supp", manuscript_sources=["supp.md"]),
    })
    assert main(["build", "-c", str(config), "--all"]) == 1
    assert "collision" in capsys.readouterr().err
    assert {path: path.read_bytes() for path in old} == old


@needs_pandoc
def test_retained_work_cannot_overwrite_a_source(tmp_path: Path, capsys) -> None:
    manuscript(tmp_path, {"prepared.md": "# Original\n"})
    assert main(["build", "-c", str(tmp_path / "build.yaml"), "--docx", "--workdir", str(tmp_path)]) == 1
    assert "collision" in capsys.readouterr().err
    assert (tmp_path / "prepared.md").read_text() == "# Original\n"
    assert not (tmp_path / "out/p.docx").exists()


@needs_pandoc
def test_build_checks_for_lost_cells_even_outside_lint_sources(tmp_path: Path, capsys) -> None:
    (tmp_path / "other.md").write_text("No tables.\n")
    path = paper(tmp_path, "# Survey\n\n| Place | Site | Count |\n|---|---|\n| Hobart | Mary | 2149 |\n",
                 lint_sources=["other.md"])
    assert main(["build", "-c", str(path), "--docx"]) == 1
    assert "main.md:3: Malformed markdown table header" in capsys.readouterr().err


@needs_pandoc
def test_duplicate_citations_fail_build_even_without_check(tmp_path: Path, capsys) -> None:
    path = paper(tmp_path, "Citation [@field].\n", bibliography="library.yaml")
    (tmp_path / "library.yaml").write_text("references: [{id: field, title: North}, {id: field, title: South}]\n")
    assert main(["build", "-c", str(path), "--docx"]) == 1
    assert "duplicate bibliography id 'field'" in capsys.readouterr().err


@needs_pandoc
def test_warning_rejects_strict_output_but_allows_draft(tmp_path: Path, capsys) -> None:
    config = paper(tmp_path, "Unresolved [@absent].")
    old = previous_files(tmp_path)
    work = tmp_path / "inspection"
    assert main(["build", "-c", str(config), "--docx", "--strict", "--workdir", str(work)]) == 1
    assert "absent" in capsys.readouterr().err
    assert {path: path.read_bytes() for path in old} == old
    assert (work / "out.docx").is_file()
    assert main(["build", "-c", str(config), "--docx"]) == 0
    manifest = json.loads((tmp_path / "out/p_build_manifest.json").read_text())
    assert len(manifest["outputs"]) == 1
    assert manifest["outputs"][0]["sha256"] == sha256_file(tmp_path / "out/p.docx")
    assert (tmp_path / "out/p.pdf").read_bytes() == old[tmp_path / "out/p.pdf"]


@needs_pdf
def test_failed_second_writer_preserves_previous_set(tmp_path: Path, monkeypatch, capsys) -> None:
    config = paper(tmp_path)
    old = previous_files(tmp_path)

    def fail_docx(profile, resolved, work):
        assert (work / "out.pdf").is_file()
        raise build.BuildError("conversion failed")

    monkeypatch.setattr(build, "_build_docx", fail_docx)
    assert main(["build", "-c", str(config)]) == 1
    assert "conversion failed" in capsys.readouterr().err
    assert {path: path.read_bytes() for path in old} == old


@needs_pandoc
@pytest.mark.parametrize("filename", ["main.md", "build.yaml", "plate.png"])
def test_mid_build_edit_cannot_be_certified(tmp_path: Path, monkeypatch, capsys, filename: str) -> None:
    (tmp_path / "plate.png").write_bytes((FIGURES_DIR / "fig1_dummy.png").read_bytes())
    config = paper(tmp_path, "![Survey](plate.png){#survey}\n")
    old = previous_files(tmp_path)
    writer = build._build_docx

    def save_after_render(*args):
        result = writer(*args)
        (tmp_path / filename).write_bytes(b"New content")
        return result

    monkeypatch.setattr(build, "_build_docx", save_after_render)
    assert main(["build", "-c", str(config), "--docx"]) == 1
    error = capsys.readouterr().err
    assert filename in error and "changed during build" in error
    assert {path: path.read_bytes() for path in old} == old


def test_failed_manifest_replacement_undoes_changes(tmp_path: Path, monkeypatch) -> None:
    old = previous_files(tmp_path)
    draft = tmp_path / "draft"
    draft.write_bytes(b"new")
    brand_new = tmp_path / "supplement.pdf"
    files = {brand_new: draft, **{path: draft for path in old}}
    replace = os.replace

    def fail_last_file(source, destination):
        if destination.name.endswith(".json"):
            raise OSError("disk full")
        replace(source, destination)

    monkeypatch.setattr(os, "replace", fail_last_file)
    with pytest.raises(OSError, match="disk full"):
        publish(files, lambda: None)
    assert not brand_new.exists()
    assert {path: path.read_bytes() for path in old} == old


@needs_pdf
def test_manifest_records_local_tex_dependencies(tmp_path: Path) -> None:
    include = tmp_path / "estimates.tex"
    include.write_text("The estimate was 145.")
    config = paper(tmp_path, f"# Results\n\n\\input{{{include}}}\n")
    assert main(["build", "-c", str(config), "--pdf", "--strict"]) == 0
    manifest = json.loads((tmp_path / "out/p_build_manifest.json").read_text())
    inputs = {item["path"]: item["sha256"] for item in manifest["inputs"]}
    assert inputs[str(include)] == sha256_file(include)
    assert not any(path.endswith((".aux", ".log", "/input.tex")) for path in inputs)


@needs_pandoc
def test_retargeted_image_link_rejects_build(tmp_path: Path, monkeypatch, capsys) -> None:
    link = tmp_path / "plot.png"
    link.symlink_to(FIGURES_DIR / "fig1_dummy.png")
    config = paper(tmp_path, "![Plot](plot.png){#fig-plot}")
    original = build._build_docx

    def switch(*args):
        new = tmp_path / "other"
        new.symlink_to(FIGURES_DIR / "fig2_dummy.png")
        new.replace(link)
        return original(*args)

    monkeypatch.setattr(build, "_build_docx", switch)
    assert main(["build", "-c", str(config), "--docx"]) == 1
    assert "plot.png" in capsys.readouterr().err
    assert not (tmp_path / "out/p.docx").exists()


@needs_pandoc
def test_metadata_image_is_resolved_and_recorded(tmp_path: Path) -> None:
    logo = tmp_path / "logo.png"
    logo.write_bytes((FIGURES_DIR / "fig1_dummy.png").read_bytes())
    config = paper(tmp_path, '---\ntitle: "Survey ![Logo](logo.png)"\n---\n\nBody.')
    assert main(["build", "-c", str(config), "--docx", "--strict"]) == 0
    manifest = json.loads((tmp_path / "out/p_build_manifest.json").read_text())
    hashes = {i["path"]: i["sha256"] for i in manifest["inputs"]}
    assert hashes[str(logo)] == sha256_file(logo)


@needs_pdf
def test_raw_tex_figure_outside_source_tree_is_protected(tmp_path: Path, capsys) -> None:
    source = tmp_path / "study"
    source.mkdir()
    original = paper(tmp_path)
    assert main(["build", "-c", str(original), "--pdf"]) == 0
    plot = tmp_path / "out/p.pdf"
    digest = sha256_file(plot)
    body = "---\nheader-includes: ['\\usepackage{graphicx}']\n---\n\n"
    config = paper(source, body + f"\\includegraphics[width=2cm]{{{plot}}}\n", output_dir="../out")
    assert main(["build", "-c", str(config), "--pdf", "--strict"]) == 1
    assert "collision" in capsys.readouterr().err
    assert sha256_file(plot) == digest


def test_publication_locks_directories_through_replacement(tmp_path: Path) -> None:
    import fcntl

    source = tmp_path / "new"
    source.write_text("new")
    destination = tmp_path / "out/paper.pdf"

    def check_lock():
        fd = os.open(destination.parent, os.O_RDONLY)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)

    publish({destination: source}, check_lock)
    assert destination.read_text() == "new"


@pytest.mark.parametrize("compete", ["directory", "file", "link"])
def test_competing_proof_creator_never_loses_its_destination(tmp_path, compete):
    from makedoc.outputs import staging_directory

    previous = previous_files(tmp_path)
    target = tmp_path / "proof"
    staged = tmp_path / "new"
    staged.write_bytes(b"revision")
    with staging_directory(target, lambda p: None) as proof:
        (proof.source / "new").write_bytes(b"checked")
        def race():
            if compete == "directory":
                target.mkdir()
            elif compete == "file":
                target.write_bytes(b"another process")
            else:
                target.symlink_to(staged)
        with pytest.raises(OSError):
            publish(dict.fromkeys(previous, staged), race, directory=proof)
    assert {p: p.read_bytes() for p in previous} == previous
    if compete == "directory":
        assert not list(target.iterdir())
    elif compete == "file":
        assert target.read_bytes() == b"another process"
    else:
        assert target.is_symlink() and target.read_bytes() == b"revision"
    assert not list(tmp_path.rglob(".makedoc-*"))


@pytest.mark.parametrize("result", ["ok", "before", "after"])
def test_verify_private_directory_under_batch_rollback(tmp_path, result):
    from makedoc.outputs import staging_directory

    previous = previous_files(tmp_path)
    staged = tmp_path / "new"
    staged.write_bytes(b"revision")
    target = tmp_path / "proof"
    calls = []
    def verify(path):
        assert (path / "file").read_bytes() == b"reviewed"
        calls.append("after" if path == target else "before")
        if calls[-1] == result:
            raise OSError("incomplete copy")
    with staging_directory(target, verify) as proof:
        (proof.source / "file").write_bytes(b"reviewed")
        if result == "ok":
            publish(dict.fromkeys(previous, staged), lambda: None, directory=proof)
        else:
            with pytest.raises(OSError, match="incomplete copy"):
                publish(dict.fromkeys(previous, staged), lambda: None, directory=proof)
    assert calls == (["before"] if result == "before" else ["before", "after"])
    assert target.exists() == (result == "ok")
    for p, data in previous.items():
        assert p.read_bytes() == (b"revision" if result == "ok" else data)
    assert not list(tmp_path.rglob(".makedoc-*"))


def test_fresh_directory_separates_proof_work_and_delivery(tmp_path):
    from makedoc.outputs import fresh_directory

    path = tmp_path / "proof"
    for other in (path, path / "work", tmp_path):
        with pytest.raises(ValueError, match="overlaps"):
            fresh_directory(path, [other])
    path.symlink_to(tmp_path / "missing")
    with pytest.raises(ValueError, match="occupied"):
        fresh_directory(path)
