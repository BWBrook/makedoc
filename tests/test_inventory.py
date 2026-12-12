"""Check both sides of the filter independently. Damage is introduced after capture."""

import copy
import json

import pytest

from makedoc.build import _parse
from makedoc.report import Problem
from support import FIGURES_DIR, manuscript, needs_pandoc, text

pytestmark = needs_pandoc


def study(tmp_path, placement="pages"):
    fig = FIGURES_DIR / "fig1_dummy.png"
    profile = manuscript(tmp_path, {
        "main.md": "# Survey\n\nFirst passage.\n\nSee [the sites](#fig-map).\n\n"
                   "A value of [−2.31]{.C07 .V003} with a note.^[Margin of error.]\n",
        "plates/figs.md": f"![Sampling area.]({fig}){{#fig-map}}\n\n![Sites.]({fig}){{#fig-sites}}",
    }, figures={"placement": placement})
    doc, inventory, _ = _parse(profile, tmp_path, inspect=True)
    assert "makedoc-inventory" not in doc["meta"]
    assert json.loads((tmp_path / "resolved.json").read_bytes()) == doc
    inventory.check_arrangement(doc)
    return doc, inventory


@pytest.mark.parametrize("mode", ["pages", "in_place", "captions_page"])
def test_distinguish_occurrences_and_origins(tmp_path, mode):
    _, inventory = study(tmp_path, mode)
    figures = [f for f in inventory.items if f["kind"] == "image"]
    assert [i["id"] for i in figures] == ["fig-map", "fig-sites"]
    assert [i["source"] for i in figures] == [2, 2]
    assert all(i["action"] == ("printed" if mode == "in_place" else "moved") for i in figures)
    value, = [i for i in inventory.items if i["kind"] == "claim"]
    assert value["keys"] == ["C07", "V003"] and value["text"] == "−2.31"
    assert any(i.get("context") == "note" and i["source"] == 1 for i in inventory.items)


@pytest.mark.parametrize("remove,missing", [
    ("Sampling area.", "caption"), ("First passage.", "paragraph"), ("the sites", "link|paragraph"),
])
def test_original_inventory_exposes_deletion(tmp_path, remove, missing):
    original, inventory = study(tmp_path)
    doc = copy.deepcopy(original)
    doc["blocks"] = [b for b in doc["blocks"] if not (b["t"] == "Para" and remove in text(b)
                     and not any(i["t"] == "Image" for i in b["c"]))]
    with pytest.raises(Problem, match=missing):
        inventory.check_arrangement(doc)
