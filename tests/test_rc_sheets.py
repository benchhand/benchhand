# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rc.10 acceptance's judgement of the lamp's sheets (tests/_rc_sheets.py; bead bhn-hdcaj.36, batch K), on the
committed blocks of `lamp-fdm-sheets` and on painted lists built here: so that the acceptance, which only the release
gate runs, can't credit an item it never saw drawn."""

from __future__ import annotations

import copy
import tomllib
from pathlib import Path
from typing import Any

import pytest
from _rc_sheets import (
    MODEL_NOTE_PREFIX,
    SHEETS,
    Known,
    StripError,
    item_of,
    known,
    refused_items,
    stale,
    strip,
    unlisted,
    unpainted,
)

LAMP_SHEETS = Path(__file__).resolve().parent / "fixtures" / "lamp-fdm-sheets"


def block(pn: str) -> dict[str, Any]:
    return tomllib.loads((LAMP_SHEETS / "parts" / pn / "part.toml").read_text(encoding="utf-8"))["drawing"]


def _items(table: dict[str, Any]) -> set[str]:
    """Every item of a block that a finding or `unpainted` can name."""
    found = {f"view {each['id']}" for each in table.get("views", [])}
    found |= {f"dimension {each['id']}" for each in table.get("dimensions", [])}
    found |= {f"tolerance {each['id']}" for each in table.get("geometric_tolerances", [])}
    found |= {f"datum {label}" for label in table.get("datum_features", {})}
    found |= {f"note {n}" for n, _ in enumerate(table.get("notes", []), start=1)}
    return found | {f"feature {name}" for name in table.get("features", {})}


def painting(table: dict[str, Any]) -> dict[str, Any]:
    """A painted list that paints every item of ``table`` as `unpainted` looks for it: the general sizes by the
    model note, an interface size by the diameter the layer adds for its fit."""
    items: list[dict[str, Any]] = [
        *({"owner": each["id"], "role": "value"} for each in table.get("dimensions", [])),
        *({"owner": each["id"], "role": "frame"} for each in table.get("geometric_tolerances", [])),
        *({"owner": f"datum_{label}", "role": "datum"} for label in table.get("datum_features", {})),
        *(
            {"kind": "text", "role": "note", "owner": "notes", "text": f"{n + 2}. {note['text']}"}
            for n, note in enumerate(table.get("notes", []))
        ),
        {
            "kind": "text",
            "role": "note",
            "owner": "model",
            "text": f"9. {MODEL_NOTE_PREFIX}: per the 3D model",
        },
        *(
            {"owner": f"{name}_diameter", "role": "value"}
            for name, intent in table.get("features", {}).items()
            if intent.get("size") == "interface"
        ),
        {"owner": "edges", "role": "note"},
        {"owner": "texture", "role": "note"},
    ]
    return {"views": [{"id": each["id"]} for each in table.get("views", [])], "items": items}


@pytest.mark.parametrize("pn", SHEETS)
def test_each_known_item_is_an_item_of_its_sheet_s_committed_block(pn: str) -> None:
    items = _items(block(pn))
    for entry in known(pn):
        kind, _, rest = entry.item.partition(" ")
        if kind == "interface":
            assert f"feature {rest.split(' ')[-1]}" in items, entry
        else:
            assert entry.item in items, entry
        assert set(entry.requires) <= {each.item for each in known(pn)}, entry
        assert entry.owner.startswith("bhn-hdcaj.36"), entry
    assert len({entry.item for entry in known(pn)}) == len(known(pn))


@pytest.mark.parametrize("pn", SHEETS)
def test_taking_out_every_known_item_leaves_the_rest_of_the_block_and_no_reference_to_them(pn: str) -> None:
    table = block(pn)
    stripped = strip(table, [entry.item for entry in known(pn)])

    removed = {entry.item for entry in known(pn)} - {"note 3"}  # a note's reference goes, its text stays
    assert _items(stripped) == _items(table) - removed - {
        f"feature {e.item.split(' ')[-1]}" for e in known(pn) if e.item.startswith("interface")
    }
    assert all("reference" not in note for note in stripped.get("notes", []))
    labels = set(stripped.get("datum_features", {}))
    cited = [
        label for each in stripped.get("geometric_tolerances", []) for label in each.get("datum_frame", [])
    ]
    assert set(cited) <= labels
    assert table == block(pn), "strip changed its input"


def test_taking_out_a_datum_puts_its_feature_in_the_frame_and_the_views() -> None:
    table = block("LMP-0004")
    stripped = strip(table, ["datum C", "tolerance insert_hole_coaxiality", "tolerance form_profile"])

    assert stripped["coordinate_frame"]["z"] == {"parallel_to": "cap", "toward": "cap_top"}
    assert {"id": "plan", "kind": "orthographic", "along_axis": "cap", "toward": "cap_top"} in stripped[
        "views"
    ]
    assert [each["id"] for each in stripped["geometric_tolerances"]] == ["seat_perpendicularity"]


@pytest.mark.parametrize(
    ("pn", "items", "cascade"),
    [
        ("LMP-0004", ["datum C"], "insert_hole_coaxiality"),
        ("LMP-0004", ["feature neck_transition"], "form_profile"),
        ("LMP-0001", ["feature seat"], "seat_perpendicularity"),
    ],
)
def test_taking_out_an_item_that_would_take_out_another_unlisted_one_is_refused(
    pn: str, items: list[str], cascade: str
) -> None:
    """The acceptance never credits a sheet with an item it took out without listing it."""
    with pytest.raises(StripError, match=cascade):
        strip(block(pn), items)


@pytest.mark.parametrize("pn", SHEETS)
def test_a_painted_list_that_paints_every_item_of_the_stripped_block_leaves_nothing_unpainted(
    pn: str,
) -> None:
    stripped = strip(block(pn), [entry.item for entry in known(pn)])

    assert unpainted(stripped, painting(stripped)) == []


def _lose(painted: dict[str, Any], owner: str) -> dict[str, Any]:
    lost = copy.deepcopy(painted)
    lost["items"] = [each for each in lost["items"] if each.get("owner") != owner]
    return lost


@pytest.mark.parametrize(
    ("lost", "missing"),
    [
        ("plate_thickness", ["dimension plate_thickness"]),
        ("datum_A", ["datum A"]),
        ("notes", ["note 1", "note 2", "note 3", "note 4"]),
        ("edges", ["edges"]),
        ("texture", ["surface_texture"]),
    ],
)
def test_an_item_missing_from_both_the_painted_list_and_the_known_list_is_unpainted(
    lost: str, missing: list[str]
) -> None:
    """The case the acceptance exists for: an item the layer silently left off a drawn sheet is never credited."""
    stripped = strip(block("LMP-0001"), [entry.item for entry in known("LMP-0001")])

    assert unpainted(stripped, _lose(painting(stripped), lost)) == missing


def test_a_general_size_needs_its_diameter_or_the_model_note_and_a_missing_view_is_unpainted() -> None:
    stripped = strip(block("LMP-0001"), [entry.item for entry in known("LMP-0001")])
    painted = _lose(painting(stripped), "model")
    painted["items"].append({"owner": "seat_diameter", "role": "value"})
    painted["views"] = painted["views"][1:]

    gone = unpainted(stripped, painted)

    assert gone[0] == f"view {stripped['views'][0]['id']}"
    assert "feature seat" not in gone  # its added diameter paints it
    assert {f"feature {name}" for name in stripped["features"]} - {"feature seat"} <= set(gone)


def test_a_note_s_reference_and_a_profile_intent_are_never_counted_as_painted() -> None:
    """No check finds either on a painted list yet, so the acceptance holds them unpainted until one does."""
    table = block("LMP-0004")
    referenced = {**table, "notes": [{**table["notes"][0], "reference": "cap"}]}

    assert unpainted(referenced, painting(referenced))[:1] == ["note 1"]
    assert {"feature neck_transition", "feature shade_profile"} <= set(unpainted(table, painting(table)))


def test_a_finding_names_its_item_and_the_plan_s_refusal_names_its_interface() -> None:
    kernel = {
        "report": {
            "findings": [
                {"message": "datum C: role clocking_feature: the sheet draws plane and axis datums only"},
                {"message": "note 3: reference: the sheet paints a note's text only"},
                {"message": "sheet: something the acceptance can't match"},
            ]
        }
    }
    plan = {"report": {"interface": "IF-006", "feature": "knuckle_seating_face"}}

    assert refused_items(kernel) == ["datum C", "note 3", None]
    assert refused_items(plan) == ["interface IF-006 knuckle_seating_face"]
    assert refused_items({"report": {"file": "interfaces.toml"}}) == [None]
    assert item_of("tolerance seat_perpendicularity: the sheet draws no perpendicularity frame yet") == (
        "tolerance seat_perpendicularity"
    )


def test_a_refusal_for_an_item_the_list_doesn_t_hold_or_for_none_is_unlisted() -> None:
    listed = [entry.item for entry in known("LMP-0001")]

    assert unlisted("LMP-0001", ["datum C", "note 3"], listed) == []
    assert unlisted("LMP-0001", ["datum C", "view plan", None], listed) == [
        "LMP-0001: view plan",
        "LMP-0001: a finding that names no item",
    ]


_ENTRY = Known("LMP-0004", "tolerance insert_hole_coaxiality", "bhn-hdcaj.36 batch C", ("datum C",))


@pytest.mark.parametrize(
    ("named", "why"),
    [
        (["tolerance insert_hole_coaxiality"], None),
        (["datum C"], None),
        (["tolerance insert_hole_coaxiality", "datum C"], None),
        ([], "draws: take it out"),
        (["datum C", "dimension cap_inner_depth"], "not for it"),
        ([None], "not for it"),
    ],
)
def test_an_entry_is_stale_once_its_sheet_draws_with_it_or_is_refused_for_something_else(
    named: list[str | None], why: str | None
) -> None:
    found = stale(_ENTRY, named)

    assert found is None if why is None else why in (found or "")


def test_an_entry_that_requires_nothing_is_stale_when_its_refusal_names_only_another_kept_item() -> None:
    entry = Known("LMP-0004", "datum C", "bhn-hdcaj.36.2")

    assert stale(entry, ["datum C"]) is None
    assert "not for it" in (stale(entry, ["tolerance form_profile"]) or "")
