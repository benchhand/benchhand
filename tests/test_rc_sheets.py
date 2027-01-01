# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The rc.10 acceptance's judgement of the lamp's sheets (tests/_rc_sheets.py; bead bhn-hdcaj.36, batch K), on the
committed blocks of `lamp-fdm-sheets` and on painted lists built here: so that the acceptance, which only the release
gate runs, can't credit an item it never saw drawn."""

from __future__ import annotations

import copy
import json
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from _rc_sheets import (
    DIAMETERS,
    MODEL_NOTE_PREFIX,
    PROFILE,
    PROFILE_NOTE,
    SHEETS,
    Known,
    StripError,
    check_round,
    check_verbatim,
    clearance_unpainted,
    frame_owners,
    hidden,
    item_of,
    known,
    refused_items,
    stale,
    strip,
    unlisted,
    unpainted,
    versions,
)

LAMP_SHEETS = Path(__file__).resolve().parent / "fixtures" / "lamp-fdm-sheets"
DRAWN = Path(__file__).resolve().parent / "fixtures" / "lamp-fdm-sheets-drawn" / "LMP-0004"
HEAD_SHEET: dict[str, Any] = json.loads((DRAWN / "sheet.json").read_text(encoding="utf-8"))
"""LMP-0004's painted list as the build123d kernel suite's `draw_sheet` draws the head's block as `lamp-fdm-full`
states it, with the build's fits and IF-006's note, each view's SVG cut to a stub: not installed-wheel output
(tests/fixtures/lamp-fdm-sheets-drawn/README.md)."""
DRAWN_FEATURES = DRAWN.parent / "LMP-0004-features"
FEATURES_SHEET: dict[str, Any] = json.loads((DRAWN_FEATURES / "sheet.json").read_text(encoding="utf-8"))
FEATURES_TABLE: dict[str, Any] = json.loads((DRAWN_FEATURES / "drawing.json").read_text(encoding="utf-8"))
"""The head's block with rc.12's drawing features, and its painted list as the kernel suite draws it: the two profiles
under their own `profile_tolerance_mm` in place of `form_profile`, and the rounds and chamfers in the general note
(beads bhn-3w8cg, bhn-xpml3; the fixture's README)."""
NOTED = ("bore_entry_chamfers", "cap_roll", "knuckle_rounds", "rim_round")
HEAD_FEATURES: dict[str, Any] = json.loads((DRAWN / "features.json").read_text(encoding="utf-8"))["parts"][
    "LMP-0004"
]["features"]
"""The features that sheet was drawn from: the copy of the build's `features.json` in `sheets/LMP-0004/`."""
FEATURES: dict[str, dict[str, Any]] = {"LMP-0001": {}, "LMP-0004": HEAD_FEATURES}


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


def painting(table: dict[str, Any], pn: str = "LMP-0001") -> dict[str, Any]:
    """A painted list that paints every item of ``pn``'s ``table`` as `unpainted` looks for it: the general sizes
    the model defines by the model note, an interface size and each of `DIAMETERS` by the diameter the layer adds,
    and each profile tolerance's frames, with the views they stand in, as LMP-0004's real sheet paints them
    (`HEAD_SHEET`)."""
    profiles = {
        owner
        for each in table.get("geometric_tolerances", [])
        if each["characteristic"] == PROFILE
        for owner in frame_owners(each)
    }
    items: list[dict[str, Any]] = [
        *({"owner": each["id"], "role": "value"} for each in table.get("dimensions", [])),
        *(
            {"owner": owner, "role": "frame"}
            for each in table.get("geometric_tolerances", [])
            if each["characteristic"] != PROFILE
            for owner in frame_owners(each)
        ),
        *(copy.deepcopy(each) for each in HEAD_SHEET["items"] if each["owner"] in profiles),
        *({"owner": f"datum_{label}", "role": "datum"} for label in table.get("datum_features", {})),
        *(
            {"kind": "text", "role": "note", "owner": "notes", "text": f"{n + 2}. {note['text']}"}
            for n, note in enumerate(table.get("notes", []))
        ),
        *(
            item
            for n, note in enumerate(table.get("notes", []))
            if "reference" in note
            for item in (
                {"kind": "rect", "role": "frame", "owner": f"note_flag_{n + 1}"},
                {"kind": "text", "role": "note", "owner": f"note_flag_{n + 1}", "text": str(n + 2)},
            )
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
            if intent.get("size") == "interface" or name in DIAMETERS[pn]
        ),
        {"kind": "text", "role": "note", "owner": "profile", "text": f"8. {PROFILE_NOTE}"},
        {"owner": "edges", "role": "note"},
        {"owner": "texture", "role": "note"},
    ]
    real = {each["id"]: each for each in HEAD_SHEET["views"]} if profiles else {}
    views = [copy.deepcopy(real.get(each["id"], {"id": each["id"]})) for each in table.get("views", [])]
    return {"scale": HEAD_SHEET["scale"], "views": views, "items": items}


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

    removed = {entry.item for entry in known(pn)}
    assert _items(stripped) == _items(table) - removed - {
        f"feature {e.item.split(' ')[-1]}" for e in known(pn) if e.item.startswith("interface")
    }
    assert all(
        "reference" not in note
        for n, note in enumerate(stripped.get("notes", []), start=1)
        if f"note {n}" in removed
    )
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

    assert unpainted(pn, stripped, painting(stripped, pn), FEATURES[pn]) == []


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

    assert unpainted("LMP-0001", stripped, _lose(painting(stripped), lost)) == missing


def test_a_general_size_needs_its_diameter_or_the_model_note_and_a_missing_view_is_unpainted() -> None:
    stripped = strip(block("LMP-0001"), [entry.item for entry in known("LMP-0001")])
    painted = _lose(painting(stripped), "model")
    painted["items"].append({"owner": "seat_diameter", "role": "value"})
    painted["views"] = painted["views"][1:]

    gone = unpainted("LMP-0001", stripped, painted)

    assert gone[0] == f"view {stripped['views'][0]['id']}"
    assert "feature seat" not in gone  # its added diameter paints it
    drawn = {"seat", *DIAMETERS["LMP-0001"]}  # so do theirs
    assert {each for each in gone if each.startswith("feature ")} == {
        f"feature {name}" for name in stripped["features"] if name not in drawn
    }


def test_a_clocking_datum_needs_no_indicator_but_a_plane_datum_does() -> None:
    """Datum C clocks LMP-0001's frame and has no indicator (ruling D3 (b)); datum A's is its own."""
    stripped = strip(block("LMP-0001"), [entry.item for entry in known("LMP-0001")])
    assert stripped["datum_features"]["C"]["role"] == "clocking_feature"

    assert unpainted("LMP-0001", stripped, _lose(painting(stripped), "datum_C")) == []
    assert unpainted("LMP-0001", stripped, _lose(painting(stripped), "datum_A")) == ["datum A"]


def test_a_note_s_reference_is_painted_by_its_flag() -> None:
    """A note's reference counts as painted only with its flag: a frame and the note's number, as the notes list
    paints it, under `note_flag_<n>` (ruling D4)."""
    table = block("LMP-0004")
    referenced = {**table, "notes": [{**table["notes"][0], "reference": "cap"}]}
    flagged = painting(referenced, "LMP-0004")
    numbered = copy.deepcopy(flagged)
    for each in numbered["items"]:
        if each.get("owner") == "note_flag_1" and each.get("kind") == "text":
            each["text"] = "3"

    assert "note 1" not in unpainted("LMP-0004", referenced, flagged, HEAD_FEATURES)
    assert unpainted("LMP-0004", referenced, _lose(flagged, "note_flag_1"), HEAD_FEATURES)[:1] == ["note 1"]
    assert unpainted("LMP-0004", referenced, numbered, HEAD_FEATURES)[:1] == ["note 1"]


NECK, SHADE = "form_profile_on_neck_transition", "form_profile_on_shade_profile"


def _tip(sheet: dict[str, Any], owner: str) -> tuple[float, float]:
    (leader,) = [each for each in sheet["items"] if each["owner"] == owner and each["role"] == "leader"]
    return leader["b"][0], leader["b"][1]


def _neck(change: Any) -> dict[str, Any]:
    """`HEAD_SHEET` with each item of the neck's profile frame passed through ``change``, which drops it on None."""
    sheet = copy.deepcopy(HEAD_SHEET)
    kept = []
    for each in sheet["items"]:
        if each["owner"] == NECK:
            each = change(each)
        if each is not None:
            kept.append(each)
    sheet["items"] = kept
    return sheet


def _one_divider() -> Any:
    """Keep the first compartment line of the neck's frame only: a `frame`-role item with its owner and nothing else."""
    seen: list[int] = []

    def change(each: dict[str, Any]) -> dict[str, Any] | None:
        if each["kind"] == "line" and each["role"] == "frame" and not seen:
            seen.append(1)
            return each
        return None

    return change


def _tip_to(to: tuple[float, float]) -> Any:
    """Move the neck leader's tip to ``to`` and its dot with it, the frame and the leader's start intact."""
    tip = _tip(HEAD_SHEET, NECK)
    dx, dy = to[0] - tip[0], to[1] - tip[1]

    def change(each: dict[str, Any]) -> dict[str, Any]:
        if each["role"] == "leader":
            return {**each, "b": [to[0], to[1]]}
        if each["role"] == "arrow":
            return {**each, "points": [[x + dx, y + dy] for x, y in each["points"]]}
        return each

    return change


def _point_dot(each: dict[str, Any]) -> dict[str, Any]:
    tip = list(_tip(HEAD_SHEET, NECK))
    return {**each, "points": [tip, tip, tip]} if each["role"] == "arrow" else each


def _zone(each: dict[str, Any]) -> dict[str, Any]:
    return {**each, "text": "0.5"} if each.get("text") == "0.4" else each


def _flat_symbol(each: dict[str, Any]) -> dict[str, Any]:
    if each["role"] != "symbol":
        return each
    (x0, y0), (x1, _) = each["points"][0], each["points"][-1]
    return {**each, "points": [[x0, y0], [(x0 + x1) / 2, y0 - 0.01], [x1, y0]]}


def test_lmp_0004_s_real_sheet_paints_each_profile_by_its_frame_on_a_witness_of_its_own_surface() -> None:
    """LMP-0004's painted list as the kernel suite drew it paints its whole verbatim block: each profile by
    `form_profile`'s frame on it, reading 0.4 | A | B | C with the profile symbol, its leader ending with one dot on a
    witness of that surface a view projects, and the profile note once (ruling D6). Without the `features.json` it was
    drawn from no profile is painted, and without the note, or with it twice, neither profile is."""
    table = block("LMP-0004")
    (form,) = [each for each in table["geometric_tolerances"] if each["id"] == "form_profile"]
    unnoted = copy.deepcopy(HEAD_SHEET)
    unnoted["items"] = [
        each for each in unnoted["items"] if not str(each.get("text", "")).endswith(PROFILE_NOTE)
    ]
    twice = copy.deepcopy(HEAD_SHEET)
    twice["items"].append({"kind": "text", "role": "note", "owner": "notes", "text": f"10. {PROFILE_NOTE}"})
    profiles = ["feature neck_transition", "feature shade_profile"]

    assert frame_owners(form) == [NECK, SHADE]
    assert unpainted("LMP-0004", table, HEAD_SHEET, HEAD_FEATURES) == []
    assert clearance_unpainted("LMP-0004", table, HEAD_SHEET) == []
    assert unpainted("LMP-0004", table, HEAD_SHEET) == ["tolerance form_profile", *profiles]
    assert unpainted("LMP-0004", table, unnoted, HEAD_FEATURES) == profiles
    assert unpainted("LMP-0004", table, twice, HEAD_FEATURES) == profiles


def _on_sheet_two(sheet: dict[str, Any], owners: set[str], views: set[str]) -> dict[str, Any]:
    """``sheet`` with the items of ``owners`` and the views ``views`` moved to a sheet 2, at the same page
    coordinates."""
    moved = copy.deepcopy(sheet)
    further = {
        "number": 2,
        "views": [each for each in moved["views"] if each["id"] in views],
        "items": [each for each in moved["items"] if each.get("owner") in owners],
    }
    moved["views"] = [each for each in moved["views"] if each["id"] not in views]
    moved["items"] = [each for each in moved["items"] if each.get("owner") not in owners]
    return moved | {"sheets": [further]}


def test_a_drawing_of_several_sheets_is_read_page_by_page() -> None:
    """PR #1780 review r1, P2: LMP-0004's sheet with every view and both profile frames on sheet 2 paints its whole
    block, each frame held to a witness a view on its own page projects; with the frames there and the views left on
    sheet 1, neither profile is painted. A view, or a dimension, painted on both sheets is drawn twice, not once."""
    table = block("LMP-0004")
    views = {each["id"] for each in HEAD_SHEET["views"]}
    frames = {
        str(each["owner"]) for each in HEAD_SHEET["items"] if str(each.get("owner")).startswith((NECK, SHADE))
    }
    profiles = ["tolerance form_profile", "feature neck_transition", "feature shade_profile"]
    dimension = table["dimensions"][0]["id"]
    twice = _on_sheet_two(HEAD_SHEET, set(), set())
    twice["sheets"][0]["views"] = [copy.deepcopy(HEAD_SHEET["views"][0])]
    twice["sheets"][0]["items"] = [
        copy.deepcopy(e) for e in HEAD_SHEET["items"] if e.get("owner") == dimension
    ]

    assert unpainted("LMP-0004", table, _on_sheet_two(HEAD_SHEET, frames, views), HEAD_FEATURES) == []
    assert unpainted("LMP-0004", table, _on_sheet_two(HEAD_SHEET, frames, set()), HEAD_FEATURES) == profiles
    assert unpainted("LMP-0004", table, twice, HEAD_FEATURES) == [
        f"view {HEAD_SHEET['views'][0]['id']}",
        f"dimension {dimension}",
    ]


@pytest.mark.parametrize(
    "change",
    [
        _one_divider(),
        _tip_to(_tip(HEAD_SHEET, SHADE)),
        _tip_to((_tip(HEAD_SHEET, NECK)[0] + 0.5, _tip(HEAD_SHEET, NECK)[1])),
        _point_dot,
        lambda each: None if each["role"] == "arrow" else each,
        _zone,
        _flat_symbol,
        lambda each: None if each["kind"] == "rect" else each,
    ],
    ids=[
        "one-divider",
        "on-a-shade-witness",
        "off-its-surface",
        "point-dot",
        "no-dot",
        "zone",
        "symbol",
        "no-outline",
    ],
)
def test_a_neck_frame_that_isn_t_its_record_s_on_its_own_surface_paints_neither_the_neck_nor_the_tolerance(
    change: Any,
) -> None:
    """One predicate credits the neck's profile and `form_profile` (PR #1642 review r1): LMP-0004's real list with only
    one compartment line of the neck's frame left; its intact leader and dot moved to a witness of the shade, or
    0.5 mm off the neck; its dot three coincident points, or gone; its zone 0.5; its symbol flattened; or its outline
    gone, paints neither, and the shade's own frame still paints the shade."""
    assert unpainted("LMP-0004", block("LMP-0004"), _neck(change), HEAD_FEATURES) == [
        "tolerance form_profile",
        "feature neck_transition",
    ]


_IF_006 = "IF-006: 0.2 mm clearance to LMP-0003 head_clevis"


def _with_if_006(sheet: dict[str, Any], printed: str = "5", flagged: str = "5") -> dict[str, Any]:
    """``sheet`` with the head's IF-006 clearance note painted after the verbatim block's three: row ``printed`` and
    the number ``flagged`` in ``note_flag_4``'s frame."""
    added = [
        {"kind": "text", "role": "note", "owner": "notes", "text": f"{printed}. {_IF_006}"},
        {"kind": "rect", "role": "frame", "owner": "note_flag_4"},
        {"kind": "text", "role": "note", "owner": "note_flag_4", "text": flagged},
    ]
    return {**sheet, "items": [*sheet["items"], *added]}


def test_the_head_s_sheet_paints_if_006_s_clearance_note_as_note_5_flagged_by_note_flag_4() -> None:
    """The build adds IF-006's note after the head's three (ruling D14), which no block holds: the installed-wheel
    check holds the sheet to it as printed note 5 with its flag ``note_flag_4`` (PR #1627 review r1), so a sheet
    that drops it, prints it at another number, flags another or contradicts it at 5 isn't drawn with it."""
    table = block("LMP-0004")
    painted = painting(table, "LMP-0004")
    contradicted = _with_if_006(painted)
    contradicted["items"].append(
        {
            "kind": "text",
            "role": "note",
            "owner": "notes",
            "text": "5. IF-006: 2 mm clearance to LMP-0003 head_clevis",
        }
    )
    missing = [f"clearance note 5. {_IF_006}"]

    assert len(table["notes"]) == 3
    assert clearance_unpainted("LMP-0004", table, _with_if_006(painted)) == []
    assert clearance_unpainted("LMP-0001", block("LMP-0001"), painting(block("LMP-0001"))) == []
    assert clearance_unpainted("LMP-0004", table, painted) == missing
    assert clearance_unpainted("LMP-0004", table, _with_if_006(painted, printed="6", flagged="6")) == missing
    assert clearance_unpainted("LMP-0004", table, _with_if_006(painted, flagged="4")) == missing
    assert clearance_unpainted("LMP-0004", table, contradicted) == missing


def test_a_finding_names_its_item_and_the_plan_s_refusal_names_its_interface() -> None:
    kernel = {
        "report": {
            "findings": [
                {"message": "datum C: role clocking_feature: the sheet draws plane and axis datums only"},
                {"message": "note 3: reference: the sheet paints a note's text only"},
                {"message": "interface IF-006 knuckle_seating_face: its clearance note 4: reference: unseen"},
                {"message": "sheet: something the acceptance can't match"},
            ]
        }
    }
    plan = {"report": {"interface": "IF-006", "feature": "knuckle_seating_face"}}

    assert refused_items(kernel) == ["datum C", "note 3", "interface IF-006 knuckle_seating_face", None]
    assert refused_items(plan) == ["interface IF-006 knuckle_seating_face"]
    assert refused_items({"report": {"file": "interfaces.toml"}}) == [None]
    assert refused_items({"report": {"findings": []}}) == [None]
    assert item_of("tolerance seat_perpendicularity: the sheet draws no perpendicularity frame yet") == (
        "tolerance seat_perpendicularity"
    )


def test_a_refusal_for_an_item_the_list_doesn_t_hold_or_for_none_is_unlisted() -> None:
    listed = ["interface IF-006 knuckle_seating_face"]  # as the list held it before bhn-hdcaj.36.3

    assert unlisted("LMP-0004", ["interface IF-006 knuckle_seating_face"], listed) == []
    assert unlisted("LMP-0004", ["datum C", "view plan", None], listed) == [
        "LMP-0004: datum C",
        "LMP-0004: view plan",
        "LMP-0004: a refusal or finding that names no item",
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


@pytest.mark.parametrize(("pn", "feature"), sorted((pn, name) for pn in SHEETS for name in DIAMETERS[pn]))
def test_a_size_the_layer_draws_as_its_diameter_is_unpainted_without_it_whatever_the_model_note(
    pn: str, feature: str
) -> None:
    """The model note stands in only for a general size the model defines: a whole bore or shaft the layer sizes
    by the diameter it adds (`DIAMETERS`) is unpainted without that diameter, the note painted or not (review r1 of
    #1605)."""
    stripped = strip(block(pn), [entry.item for entry in known(pn)])
    painted = _lose(painting(stripped, pn), f"{feature}_diameter")
    assert any(MODEL_NOTE_PREFIX in each.get("text", "") for each in painted["items"])

    assert unpainted(pn, stripped, painted, FEATURES[pn]) == [f"feature {feature}"]


@pytest.mark.parametrize("pn", SHEETS)
def test_each_size_drawn_as_its_diameter_is_a_general_size_of_its_committed_block(pn: str) -> None:
    features = block(pn)["features"]

    assert {features[name].get("size") for name in DIAMETERS[pn]} == {"general"}


@dataclass
class _Built:
    """A build as the verdicts read it: its folder and its `drawing.sheet` results by subject."""

    folder: Path
    sheets: dict[str, dict[str, Any]] = field(default_factory=dict)

    def results(self, check: str) -> dict[str, dict[str, Any]]:
        assert check == "drawing.sheet"
        return self.sheets


def _unsupported(*messages: str) -> dict[str, Any]:
    return {
        "check": "drawing.sheet",
        "status": "unknown",
        "reason": "drawing.unsupported",
        "message": "the layer can't draw it yet",
        "report": {"findings": [{"code": "drawing.unsupported", "message": each} for each in messages]},
    }


def test_a_verbatim_refusal_with_no_finding_is_no_evidence_and_fails(
    tmp_path: Path, form_profile_listed: int
) -> None:
    """`unknown` with `drawing.unsupported` and `report.findings = []` names nothing the list holds, so it can't
    read as "nothing unlisted" (review r1 of #1605), here with LMP-0004's entries patched in. LMP-0001 has no entry,
    so its refusal fails as well."""
    build = _Built(tmp_path, {"LMP-0001": _unsupported(), "LMP-0004": _unsupported()})

    problems = check_verbatim(build, {pn: block(pn) for pn in SHEETS})

    assert problems == [
        "verbatim LMP-0001: KNOWN_UNSUPPORTED lists nothing, but the sheet unknown drawing.unsupported: the layer "
        "can't draw it yet",
        "verbatim LMP-0004: a refusal or finding that names no item",
    ]


_FORM_PROFILE_ENTRY = Known(
    "LMP-0004",
    "tolerance form_profile",
    "bhn-hdcaj.36 test",
    ("feature neck_transition", "feature shade_profile"),
)
"""An entry that requires others, as `form_profile`'s did before batch G drew it: what the round mechanics are
tested on now that no entry of the list requires another."""


@pytest.fixture
def form_profile_listed(monkeypatch: pytest.MonkeyPatch) -> int:
    """`KNOWN_UNSUPPORTED` holding `_FORM_PROFILE_ENTRY` and what it requires, LMP-0004's only entries; its round."""
    import _rc_sheets

    entries = (
        Known("LMP-0004", "feature neck_transition", "bhn-hdcaj.36 test"),
        Known("LMP-0004", "feature shade_profile", "bhn-hdcaj.36 test"),
        _FORM_PROFILE_ENTRY,
    )
    others = tuple(entry for entry in _rc_sheets.KNOWN_UNSUPPORTED if entry.pn != "LMP-0004")
    monkeypatch.setattr(_rc_sheets, "KNOWN_UNSUPPORTED", others + entries)
    return 2


@pytest.mark.parametrize(
    ("named", "problems", "unassessed"),
    [
        (["tolerance form_profile: the sheet draws no profile_surface frame yet"], [], []),
        (["feature neck_transition: a profile intent has no drawing yet"], [], ["unassessed"]),
        ([], ["refused for [None], not for it"], []),
    ],
)
def test_a_round_refused_only_for_what_its_entry_requires_is_unassessed_never_verified(
    tmp_path: Path, named: list[str], problems: list[str], unassessed: list[str], form_profile_listed: int
) -> None:
    """`form_profile`'s round: refused for itself, its entry holds; refused only for a profile it requires, it is
    reported unassessed, not verified; refused with no finding, it is a problem (review r1 of #1605)."""
    build = _Built(tmp_path, {"LMP-0004": _unsupported(*named)})

    found, blocked = check_round(build, form_profile_listed)

    assert [problem in each for problem, each in zip(problems, found, strict=True)] == [True] * len(problems)
    assert [word in each for word, each in zip(unassessed, blocked, strict=True)] == [True] * len(unassessed)


def test_hidden_names_an_entry_refused_only_for_what_it_requires() -> None:
    entry = _FORM_PROFILE_ENTRY

    assert hidden(entry, ["feature neck_transition", "feature shade_profile"]) is not None
    assert hidden(entry, ["tolerance form_profile", "feature neck_transition"]) is None
    assert hidden(entry, ["feature neck_transition", "datum C"]) is None  # datum C draws since B4 (#1614)
    assert hidden(entry, []) is None
    assert hidden(entry, ["view plan"]) is None


def test_a_round_keeps_its_entry_and_what_it_requires_and_takes_out_the_rest(
    form_profile_listed: int,
) -> None:
    """The round of an entry that requires others keeps the entry, with its whole datum frame, and what it requires
    in the block, and takes out every other entry: here `form_profile` with its two profiles."""
    table = versions({pn: block(pn) for pn in SHEETS})[f"round-{form_profile_listed}"]["LMP-0004"]
    assert table is not None

    (form,) = [each for each in table["geometric_tolerances"] if each["id"] == "form_profile"]
    (stated,) = [each for each in block("LMP-0004")["geometric_tolerances"] if each["id"] == "form_profile"]
    assert form == stated
    assert {"neck_transition", "shade_profile"} <= set(table["features"])


def test_with_nothing_listed_the_acceptance_builds_the_verbatim_blocks_alone(
    form_profile_listed: int,
) -> None:
    """With no entry left, the stripped blocks would be the verbatim ones, which a second save refuses as no change:
    the acceptance builds the verbatim blocks alone, and each sheet must draw and paint all of its block."""
    import _rc_sheets

    held = versions({pn: block(pn) for pn in SHEETS})
    assert {"verbatim", "stripped"} <= set(held)
    _rc_sheets.KNOWN_UNSUPPORTED = ()  # the fixture's monkeypatch restores it

    assert set(versions({pn: block(pn) for pn in SHEETS})) == {"verbatim"}


def _without(sheet: dict[str, Any], gone: Any) -> dict[str, Any]:
    """`sheet` without each item `gone` holds true of."""
    return {**sheet, "items": [each for each in sheet["items"] if not gone(each)]}


def test_the_head_s_own_profiles_and_noted_edges_are_painted_by_their_frames_lines_and_flags() -> None:
    """PR #1776 review r1: an acceptance case for rc.12's inputs, on a real painted list. A profile under its own
    `profile_tolerance_mm` is painted by its frame on each surface it paints one on, and a round or chamfer of
    `presentation = "general_note"` by its edge line and a flag of that line's number by it, never by the model note:
    without the flags, without the edge lines, or without the neck's frame, the features they paint aren't."""
    features = [f"feature {name}" for name in FEATURES_TABLE["features"] if name in NOTED]

    assert unpainted("LMP-0004", FEATURES_TABLE, FEATURES_SHEET, HEAD_FEATURES) == []
    assert clearance_unpainted("LMP-0004", FEATURES_TABLE, FEATURES_SHEET) == []
    assert any(each["owner"].startswith("edge_flag_") for each in FEATURES_SHEET["items"])
    unflagged = _without(FEATURES_SHEET, lambda each: each["owner"].startswith("edge_flag_"))
    assert unpainted("LMP-0004", FEATURES_TABLE, unflagged, HEAD_FEATURES) == features
    unlined = _without(FEATURES_SHEET, lambda each: each["owner"] == "edge_notes")
    assert any(MODEL_NOTE_PREFIX in str(each.get("text", "")) for each in unlined["items"])
    assert unpainted("LMP-0004", FEATURES_TABLE, unlined, HEAD_FEATURES) == features
    unframed = _without(
        FEATURES_SHEET, lambda each: each["owner"] == "neck_transition_profile_on_neck_transition"
    )
    assert unpainted("LMP-0004", FEATURES_TABLE, unframed, HEAD_FEATURES) == ["feature neck_transition"]
