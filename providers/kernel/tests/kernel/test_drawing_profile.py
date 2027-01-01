# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Profiles the 3D model defines (design-v8.7 §10 Part sheets; the lead's ruling D6 on bead bhn-hdcaj.36, batch G;
``drawing/profile.py``): the lamp head's neck transition and shade, each under ``form_profile``'s frame, on the real
part, and what the layer refuses of a profile. The head's other cases are in ``test_drawing_frame.py``."""

from __future__ import annotations

import math
import os
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest
from benchhand_kernel import adapters

SUITE = os.environ.get("BENCHHAND_KERNEL_SUITE", "")
if SUITE not in adapters.KERNELS:
    pytest.fail("run this suite through `task kernel-test -- cadquery|build123d`", pytrace=False)
if SUITE != "build123d":
    pytest.skip("draw_sheet is kernel-build123d's", allow_module_level=True)

import build123d as bd  # noqa: E402
from benchhand_contracts.models.drawing.annotations_schema import DrawingAnnotations  # noqa: E402
from benchhand_contracts.models.drawing.sheet_schema import DrawingSheet  # noqa: E402
from benchhand_kernel.drawing.checks import check_sheet  # noqa: E402
from benchhand_kernel.drawing.compose import _notes, seen_profiles  # noqa: E402
from benchhand_kernel.drawing.findings import DrawingRefused  # noqa: E402
from benchhand_kernel.drawing.geometry import Point, Segment  # noqa: E402
from benchhand_kernel.drawing.layout import symbol  # noqa: E402
from benchhand_kernel.drawing.plan import ViewPlan  # noqa: E402
from benchhand_kernel.drawing.primitives import Line, Polygon, Text  # noqa: E402
from benchhand_kernel.drawing.profile import PROFILE_NOTE, refuse_shared_faces  # noqa: E402
from benchhand_kernel.drawing.resolve import resolve_features, resolve_surfaces  # noqa: E402
from benchhand_kernel.drawing.sheet import Sheet, painted_list  # noqa: E402
from test_drawing_frame import B_HEAD, C_HEAD, D_HEAD, END_VIEW, UNSTOOD_C, _entry, _fitted, _shifted, shapes  # noqa: E402, F401
from test_drawing_general import _compose as _plate  # noqa: E402
from test_drawing_general import _patch, _table  # noqa: E402

PROFILES = ("neck_transition", "shade_profile")
FORM_PROFILE = {
    "id": "form_profile",
    "characteristic": "profile_surface",
    "features": list(PROFILES),
    "zone_mm": 0.4,
    "datum_frame": ["A", "B", "C"],
}
PROFILED: dict[str, Any] = C_HEAD | {
    "views": [*C_HEAD["views"], END_VIEW],
    "features": C_HEAD["features"] | {name: {"profile": "controlled_model"} for name in PROFILES},
    "geometric_tolerances": [FORM_PROFILE],
}
"""``C_HEAD`` with the reference block's two profiles and ``form_profile`` on them, its datums A, B and C drawn."""
OWNERS = {name: f"form_profile_on_{name}" for name in PROFILES}
SURFACES = {"neck_transition": 1, "shade_profile": 3}
"""Each profile's edge-connected surfaces on the real head: the shade's outer skin, its cones and its inner skin with
its floor lie apart (PR #1776 review r1)."""
FRAMES = [
    (name, part, OWNERS[name] + (f"_{part + 1}" if part else ""))
    for name in PROFILES
    for part in range(SURFACES[name])
]
MISSING = "drawing.characteristic_missing"


@pytest.fixture(scope="module")
def profiled(shapes: dict[str, Any]) -> Sheet:  # noqa: F811
    """About 70 s: the head's four views, its section and both profile frames, through auto to A2 at 1:2."""
    return _fitted(shapes, "LMP-0004", PROFILED)


def _refused(shapes: dict[str, Any], table: dict[str, Any]) -> list[tuple[str, str]]:  # noqa: F811
    with pytest.raises(DrawingRefused) as refusal:
        _fitted(shapes, "LMP-0004", table)
    return [(f.code, f.message) for f in refusal.value.findings]


def _leader(sheet: Sheet, owner: str) -> Segment:
    (leader,) = [
        p.segment
        for p in sheet.annotations
        if isinstance(p, Line) and p.owner == owner and p.role == "leader"
    ]
    return leader


def test_each_surface_of_the_head_s_form_profile_gets_a_frame_on_its_own_leader_and_the_note_says_the_model_is_its_profile(
    profiled: Sheet,
) -> None:
    """Ruling D6: one frame on each surface, reading 0.4 | A | B | C with the profile symbol and no CZ, its leader
    ending with one dot on a point of that surface a view sees, a witness of its own faces; the model note once; the
    sheet passes every check, and both the painted list and the annotation model are valid contracts."""
    assert check_sheet(profiled) == []
    assert [(p.tolerance, p.owner, p.frame.feature, p.part) for p in profiled.model.profiles] == [
        ("form_profile", owner, name, part) for name, part, owner in FRAMES
    ]
    for profile in profiled.model.profiles:
        name, owner = profile.frame.feature, profile.owner
        texts = sorted(
            (p for p in profiled.annotations if isinstance(p, Text) and p.owner == owner),
            key=lambda t: t.box.x0,
        )
        assert [t.text for t in texts] == ["0.4", "A", "B", "C"]
        patches = _entry("LMP-0004")[name]["locator"]["patches"]
        witnesses = {tuple(patches[i]["point_mm"]) for i in profiled.surfaces[name].parts[profile.part]}
        tip = _leader(profiled, owner).b
        ends = [
            point
            for view in profile.views
            for point in profile.anchors(view)
            if (profiled.views[view].to_sheet(point) - tip).length() < 1e-9
        ]
        assert ends and set(ends) <= witnesses
        dots = [p for p in profiled.annotations if isinstance(p, Polygon) and p.owner == owner and p.filled]
        assert len(dots) == 1
    notes = [p.text for p in profiled.annotations if isinstance(p, Text) and p.role == "note"]
    assert [n for n in notes if n.endswith(PROFILE_NOTE)] == [f"2. {PROFILE_NOTE}"]
    DrawingSheet.model_validate(painted_list(profiled))
    contract = DrawingAnnotations.model_validate(profiled.model.contract()).model_dump(mode="json")
    assert [
        (f["id"], f["feature"]) for f in contract["frames"] if f["characteristic"] == "profile_surface"
    ] == [(owner, name) for name, _, owner in FRAMES]


def _moved_tip(sheet: Sheet, owner: str, to: Point) -> list[Any]:
    """The painted list with the owner's leader ending at ``to`` and its dot moved there."""
    leader = _leader(sheet, owner)
    out = []
    for p in sheet.annotations:
        if isinstance(p, Line) and p.owner == owner and p.role == "leader":
            p = replace(p, segment=Segment(leader.a, to))
        elif isinstance(p, Polygon) and p.owner == owner and p.filled:
            p = _shifted(p, to - leader.b)
        out.append(p)
    return out


def test_a_feature_s_own_profile_tolerance_draws_a_profile_frame_on_it_with_no_datums(
    shapes: dict[str, Any],  # noqa: F811
) -> None:
    """Bead bhn-3w8cg: ``profile_tolerance_mm`` on a ``controlled_model`` feature, with no ``profile_surface``
    tolerance in the table, paints one ISO 1101 profile frame on that surface, reading its zone alone, since the
    intent names no datum; the sheet passes every check and notes once that the shape is per the 3D model. About 70 s."""
    table = C_HEAD | {
        "views": [*C_HEAD["views"], END_VIEW],
        "features": C_HEAD["features"]
        | {name: {"profile": "controlled_model", "profile_tolerance_mm": 0.3} for name in PROFILES},
    }
    sheet = _fitted(shapes, "LMP-0004", table)
    assert check_sheet(sheet) == []
    owners = [
        (f"{name}_profile", owner.replace("form_profile", f"{name}_profile"), name)
        for name, _, owner in FRAMES
    ]
    assert [(p.tolerance, p.owner, p.frame.feature) for p in sheet.model.profiles] == owners
    for _, owner, _ in owners:
        texts = [p.text for p in sheet.annotations if isinstance(p, Text) and p.owner == owner]
        assert texts == ["0.3"]
    notes = [p.text for p in sheet.annotations if isinstance(p, Text) and p.role == "note"]
    assert [n for n in notes if n.endswith(PROFILE_NOTE)] == [f"2. {PROFILE_NOTE}"]
    assert PROFILE_NOTE.startswith("Shape per 3D model")
    DrawingSheet.model_validate(painted_list(sheet))


def _other_surface_point(sheet: Sheet) -> Point:
    """A point of the shade that the view the neck's frame stands in, or another, sees."""
    shade = next(p for p in sheet.model.profiles if p.frame.feature == "shade_profile")
    view = shade.views[0]
    return sheet.views[view].to_sheet(shade.anchors(view)[0])


def test_the_reconciliation_holds_each_profile_frame_to_its_own_surface_its_record_and_the_note(
    profiled: Sheet,
) -> None:
    """A neck frame whose leader ends on the shade, or 1 mm off its surface, or with no dot or a dot of three coincident
    points that encloses nothing; its zone painted as
    another; its symbol another characteristic's; its frame lost from the painted list or from the model too; or the
    note lost, each fails the reconciliation, which reads what it expects from the record."""
    neck = OWNERS["neck_transition"]
    tip = _leader(profiled, neck).b
    zone = [
        replace(p, text="0.5") if isinstance(p, Text) and p.owner == neck and p.text == "0.4" else p
        for p in profiled.annotations
    ]
    cell = next(p for p in profiled.annotations if p.owner == neck and p.role == "symbol").box
    flat = symbol("flatness", cell.grown(0.0), neck)
    unsymbolled = [p for p in profiled.annotations if not (p.owner == neck and p.role == "symbol")]
    painted = {
        "real": list(profiled.annotations),
        "on the shade": _moved_tip(profiled, neck, _other_surface_point(profiled)),
        "off its surface": _moved_tip(profiled, neck, tip + Point(1.0, 0.0)),
        "no dot": [p for p in profiled.annotations if not (p.owner == neck and p.role == "arrow")],
        "a point dot": [
            replace(p, points=(tip, tip, tip))
            if isinstance(p, Polygon) and p.owner == neck and p.filled
            else p
            for p in profiled.annotations
        ],
        "zone": zone,
        "symbol": unsymbolled + flat,
        "lost": [p for p in profiled.annotations if p.owner != neck],
        "unnoted": [p for p in profiled.annotations if p.owner != "profile"],
    }
    sheets = {name: replace(profiled, annotations=each) for name, each in painted.items()}
    sheets["lost from the model"] = replace(
        sheets["lost"], model=replace(profiled.model, profiles=profiled.model.profiles[1:])
    )
    found = {
        name: sorted(
            f.message
            for f in check_sheet(sheet)
            if f.code == MISSING
            and (f.message.startswith("tolerance form_profile") or f.message.startswith("profiles"))
        )
        for name, sheet in sheets.items()
    }
    where = "tolerance form_profile: its frame on neck_transition"
    assert found == {
        "real": [],
        "on the shade": [f"{where}: its leader doesn't end on a point of neck_transition that a view sees"],
        "off its surface": [
            f"{where}: its leader doesn't end on a point of neck_transition that a view sees"
        ],
        "no dot": [f"{where}: its leader doesn't end with one dot on the surface"],
        "a point dot": [f"{where}: its leader doesn't end with one dot on the surface"],
        "zone": [f"{where}: the sheet paints no frame reading 0.4 | A | B | C"],
        "symbol": [
            f"{where}: its frame doesn't paint the profile_surface symbol and every compartment's strokes"
        ],
        "lost": [f"{where}: the sheet paints no frame reading 0.4 | A | B | C"],
        "unnoted": [
            f"profiles: the sheet doesn't paint the note {PROFILE_NOTE!r} exactly once, and only then"
        ],
        "lost from the model": [f"{where}: the annotation model holds no frame of it on neck_transition"],
    }


def test_a_profile_surface_resolves_from_its_exact_faces(shapes: dict[str, Any]) -> None:  # noqa: F811
    """The neck transition is its nine B-spline faces, the shade its surfaces of revolution, its cones and its flat
    rim, each witness on its own face."""
    found = resolve_surfaces(shapes["LMP-0004"], _entry("LMP-0004"), set(PROFILES))

    assert set(found["neck_transition"].supports) == {"bspline"}
    assert len(found["neck_transition"].faces) == 9
    assert set(found["shade_profile"].supports) == {"revolution", "cone", "plane"}
    assert found["shade_profile"].witnesses == tuple(
        tuple(p["point_mm"]) for p in _entry("LMP-0004")["shade_profile"]["locator"]["patches"]
    )


def _patched(name: str, index: int, **changes: Any) -> dict[str, Any]:
    entry = _entry("LMP-0004")
    patches = [dict(p) for p in entry[name]["locator"]["patches"]]
    patches[index] |= changes
    return entry | {name: {**entry[name], "locator": {"patches": patches}}}


def test_an_unresolvable_profile_surface_is_refused_by_name(shapes: dict[str, Any]) -> None:  # noqa: F811
    """A witness moved off its face is unknown; one on a torus, or a surface of planes only, is unsupported; each
    names the feature."""
    shape = shapes["LMP-0004"]
    stale = _patched("neck_transition", 3, point_mm=[0.0, 0.0, 0.0])
    torus = _patched("shade_profile", 1, support_type="torus")
    flat = _entry("LMP-0004") | {"neck_transition": _entry("LMP-0004")["knuckle_seating_face"]}
    found = {}
    for label, entry, name in (
        ("stale", stale, "neck_transition"),
        ("torus", torus, "shade_profile"),
        ("flat", flat, "neck_transition"),
    ):
        with pytest.raises(DrawingRefused) as refusal:
            resolve_surfaces(shape, entry, {name})
        found[label] = [(f.code, f.message) for f in refusal.value.findings]
    assert found == {
        "stale": [
            (
                "drawing.feature_unknown",
                "feature neck_transition: patch 3 matches no bspline face of the part's STEP at its witness point "
                "with its normal",
            )
        ],
        "torus": [
            (
                "drawing.unsupported",
                "feature shade_profile: patch 1 is on a torus; a profile the sheet draws lies on B-spline, revolution, "
                "cone and plane faces",
            )
        ],
        "flat": [
            (
                "drawing.unsupported",
                "feature neck_transition: its witnesses lie on no curved face, so it has no profile to control",
            )
        ],
    }


def _with(**changes: Any) -> dict[str, Any]:
    return PROFILED | changes


@pytest.mark.parametrize(
    ("table", "expected"),
    [
        (
            {key: value for key, value in PROFILED.items() if key != "geometric_tolerances"},
            [
                f"feature {name}: profile controlled_model: no profile tolerance controls it, so its shape is "
                "undefined (ISO 1101); give it a profile_tolerance_mm, or name it in a profile_surface tolerance"
                for name in PROFILES
            ],
        ),
        (
            _with(features=PROFILED["features"] | {"neck_transition": {"size": "general"}}),
            [
                'tolerance form_profile: neck_transition states no profile = "controlled_model"; the sheet draws a '
                "profile frame only on a surface whose true profile the 3D model defines"
            ],
        ),
        (
            _with(
                features=PROFILED["features"]
                | {"neck_transition": {"profile": "controlled_model", "size": "general"}}
            ),
            [
                "feature neck_transition: profile controlled_model: it states a size too; the sheet draws a surface "
                "the model defines with no size of its own"
            ],
        ),
        (
            _with(
                geometric_tolerances=[
                    FORM_PROFILE,
                    {
                        "id": "flat",
                        "characteristic": "flatness",
                        "features": ["shade_profile"],
                        "zone_mm": 0.1,
                    },
                ]
            ),
            [
                "feature shade_profile: profile controlled_model: tolerance flat names it too; the sheet draws a "
                "surface the model defines under its profile frame only"
            ],
        ),
        (
            _with(
                dimensions=[
                    *PROFILED["dimensions"],
                    {
                        "id": "form_profile_on_shade_profile",
                        "operation": "length",
                        "features": ["cap_inner_wall"],
                    },
                ]
            ),
            [
                "tolerance form_profile: shade_profile: its frame's id form_profile_on_shade_profile is another id of "
                "the table's or longer than 64 characters"
            ],
        ),
    ],
    ids=["no-frame", "frame-on-a-sized-feature", "profile-and-size", "named-elsewhere", "id-taken"],
)
def test_a_profile_the_sheet_doesn_t_draw_is_refused_before_anything_is_resolved(
    shapes: dict[str, Any],  # noqa: F811
    table: dict[str, Any],
    expected: list[str],
) -> None:
    found = _refused(shapes, table)

    assert [m for code, m in found if code == "drawing.unsupported" and ("profile" in m)] == expected


def test_a_feature_s_own_profile_tolerance_whose_id_the_table_uses_is_invalid(
    shapes: dict[str, Any],  # noqa: F811
) -> None:
    """Bead bhn-3w8cg: a feature's own profile tolerance takes the id ``<feature>_profile``, so a table id of that
    text refuses the table before anything is resolved."""
    table = _with(
        features=PROFILED["features"]
        | {"shade_profile": {"profile": "controlled_model", "profile_tolerance_mm": 0.2}},
        dimensions=[
            *PROFILED["dimensions"],
            {"id": "shade_profile_profile", "operation": "length", "features": ["cap_inner_wall"]},
        ],
    )
    assert _refused(shapes, table) == [
        (
            "drawing.table_invalid",
            "feature shade_profile: profile_tolerance_mm: its tolerance's id shade_profile_profile is another id of "
            "the table's",
        )
    ]


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        (
            {"diameter_zone": True},
            "tolerance form_profile: profile_surface has a zone between two offset surfaces, not a cylindrical one",
        ),
        ({"datum_frame": ["A", "D"]}, "tolerance form_profile: datum D is not in datum_features"),
    ],
    ids=["diameter-zone", "undeclared-datum"],
)
def test_a_profile_frame_that_breaks_iso_1101_is_invalid(
    shapes: dict[str, Any],  # noqa: F811
    change: dict[str, Any],
    expected: str,
) -> None:
    assert _refused(shapes, _with(geometric_tolerances=[FORM_PROFILE | change])) == [
        ("drawing.tolerance_invalid", expected)
    ]


def test_a_profile_surface_that_shares_a_face_with_another_feature_is_refused(
    shapes: dict[str, Any],  # noqa: F811
) -> None:
    """A profile whose witnesses take in datum A's face resolves on its own, but is refused beside datum A's
    feature: its frame's leader could end on that face."""
    shape, entry = shapes["LMP-0004"], _entry("LMP-0004")
    patches = [
        *entry["neck_transition"]["locator"]["patches"],
        *entry["knuckle_seating_face"]["locator"]["patches"],
    ]
    mixed = entry | {"neck_transition": {**entry["neck_transition"], "locator": {"patches": patches}}}
    surfaces = resolve_surfaces(shape, mixed, {"neck_transition"})
    features = resolve_features(shape, entry, {"knuckle_seating_face"})
    refuse_shared_faces(
        resolve_surfaces(shape, entry, {"neck_transition"}), features
    )  # its own faces are its

    with pytest.raises(DrawingRefused) as refusal:
        refuse_shared_faces(surfaces, features)
    (finding,) = refusal.value.findings
    assert finding.code == "drawing.unsupported"
    assert finding.message.startswith("feature neck_transition: face ")
    assert finding.message.endswith(
        "is feature knuckle_seating_face's too, so a leader to it may end on that feature"
    )


def test_a_profile_surface_no_view_sees_is_refused(profiled: Sheet, shapes: dict[str, Any]) -> None:  # noqa: F811
    """Seen from +y, the side the knuckle faces, no witness of the shade has a clear ray: no leader can end on it."""
    shade = next(p for p in profiled.model.profiles if p.frame.feature == "shade_profile")
    side = cast(ViewPlan, SimpleNamespace(id="side", direction=(0.0, 1.0, 0.0)))
    with pytest.raises(DrawingRefused) as refusal:
        seen_profiles(shapes["LMP-0004"], _entry("LMP-0004"), [replace(shade, seen=())], [side])
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "tolerance form_profile: no view sees a face of surface 1 of shade_profile, so no leader can end on it",
        )
    ]


def test_a_record_note_of_the_profile_note_s_text_stands_for_it_but_two_fail(profiled: Sheet) -> None:
    """A record note that says what the profile note says stands for it, so the sheet paints the text once and
    passes; painted twice, it fails the reconciliation."""
    stated = replace(profiled.model, notes=(*profiled.model.notes, PROFILE_NOTE))
    texts = [p.text for p in _notes(stated, 0.0, 400.0) if isinstance(p, Text)]
    assert [t for t in texts if t.endswith(PROFILE_NOTE)] == [f"{len(stated.notes) + 1}. {PROFILE_NOTE}"]

    standing = [
        replace(p, owner="notes") if isinstance(p, Text) and p.owner == "profile" else p
        for p in profiled.annotations
    ]
    twice = [
        *profiled.annotations,
        *(p for p in profiled.annotations if isinstance(p, Text) and p.owner == "profile"),
    ]
    note = f"profiles: the sheet doesn't paint the note {PROFILE_NOTE!r} exactly once, and only then"
    assert note not in [f.message for f in check_sheet(replace(profiled, annotations=standing))]
    assert note in [f.message for f in check_sheet(replace(profiled, annotations=twice))]


# A frame is drawn with its datums' indicators, or not at all: a refusal of a datum, or of the diameter a datum's
# indicator stands on, names each profile frame that refers to it, as it names every other frame (PR #1667 review
# r1, P2; bead bhn-002ws).


def _profiled(table: dict[str, Any], datums: list[str]) -> dict[str, Any]:
    """``table`` with ``form_profile`` on the head's two profiles, referring to ``datums``, and ``END_VIEW``, which
    sees the shade's cones."""
    return table | {
        "views": [*table["views"], END_VIEW],
        "features": table["features"] | {name: {"profile": "controlled_model"} for name in PROFILES},
        "geometric_tolerances": [
            *table.get("geometric_tolerances", []),
            FORM_PROFILE | {"datum_frame": datums},
        ],
    }


def _drawn_with(key: str) -> list[tuple[str, str]]:
    return [
        (
            "drawing.layout_unplaced",
            f"tolerance {owner}: its frame is drawn with {key}, which has no place",
        )
        for _, _, owner in FRAMES
    ]


def test_a_refusal_of_a_diameter_no_view_draws_names_the_profile_frame_on_its_axis_datum_only(
    shapes: dict[str, Any],  # noqa: F811
) -> None:
    """Without the side view no view draws the seat's own rim, so the stated diameter datum B's indicator stands on
    has no leader to end on. The neck's profile frame refers to B, so the refusal names it beside the dimension; the
    shade's refers to A alone, so it isn't named."""
    head = B_HEAD | {
        "views": [v for v in B_HEAD["views"] if v["id"] != "side"],
        "features": B_HEAD["features"] | {"seat": {"size": "general"}},
        "dimensions": [
            *B_HEAD["dimensions"],
            {"id": "seat_diameter", "operation": "diameter", "features": ["seat"]},
        ],
    }
    neck = FORM_PROFILE | {"features": ["neck_transition"], "datum_frame": ["A", "B"]}
    shade = FORM_PROFILE | {"id": "shade_form", "features": ["shade_profile"], "datum_frame": ["A"]}
    table = _profiled(head, ["A"]) | {"geometric_tolerances": [neck, shade]}
    assert _refused(shapes, table) == [
        (
            "drawing.layout_unplaced",
            "dimension seat_diameter: no view draws seat's own rim, so no leader can end on it",
        ),
        (
            "drawing.layout_unplaced",
            "tolerance form_profile_on_neck_transition: its frame is drawn with dimension seat_diameter, which has "
            "no place",
        ),
    ]


def test_an_axis_datum_whose_axis_isn_t_proven_is_refused_with_the_profile_frames_that_refer_to_it(
    shapes: dict[str, Any],  # noqa: F811
) -> None:
    """Datum D on the knuckle's round, whose axis the sheet can't prove, is refused before layout, and both profile
    frames that refer to it with it: neither is drawn."""
    head = D_HEAD | {
        "datum_features": D_HEAD["datum_features"] | {"D": {"feature": "knuckle_round", "role": "axis"}},
        "features": D_HEAD["features"] | {"knuckle_round": {"size": "general"}},
        "dimensions": [
            *D_HEAD["dimensions"],
            {"id": "knuckle_round_diameter", "operation": "diameter", "features": ["knuckle_round"]},
        ],
    }
    assert _refused(shapes, _profiled(head, ["A", "D"])) == [
        (
            "drawing.unsupported",
            "datum D: role axis: knuckle_round isn't a whole bore or shaft by its face trims, nor one each piece of "
            "whose wall goes once round its axis and each face of which turns about its line, so it holds no axis",
        ),
        *(
            ("drawing.unsupported", f"tolerance {owner}: datum D isn't drawn, so neither is its frame")
            for _, _, owner in FRAMES
        ),
    ]


def test_a_refusal_of_a_diameter_no_section_place_takes_names_the_profile_frames_on_its_axis_datum(
    shapes: dict[str, Any],  # noqa: F811
) -> None:
    """At 1:5 the cap's stated diameter, which datum C's indicator stands on, goes across the outline in the section,
    where its arrows don't fit between its extension lines. The section holds no frame of its own, but both profile
    frames refer to C, so the refusal names each beside the dimension."""
    cap = {"id": "cap_diameter", "operation": "diameter", "features": ["cap"]}
    head = C_HEAD | {"dimensions": [*C_HEAD["dimensions"], cap], "sheet": {"sizes": ["A2"], "scale": "1:5"}}
    assert _refused(shapes, _profiled(head, ["A", "B", "C"])) == [
        (
            "drawing.layout_unplaced",
            "dimension cap_diameter: no placement on its views passes the overlap lint",
        ),
        *_drawn_with("dimension cap_diameter"),
    ]


def test_an_axis_datum_on_an_added_diameter_no_place_takes_is_refused_with_its_profile_frames(
    shapes: dict[str, Any],  # noqa: F811
) -> None:
    """At 1:5 no place takes the diameter the sheet adds for datum C, so the datum is refused as one with no
    diameter to stand on, and each profile frame that refers to C with it: neither is drawn."""
    table = _profiled(C_HEAD, ["A", "B", "C"]) | {"sheet": {"sizes": ["A2"], "scale": "1:5"}}
    assert _refused(shapes, table) == [
        *UNSTOOD_C,
        *(
            ("drawing.unsupported", f"tolerance {owner}: datum C isn't drawn, so neither is its frame")
            for _, _, owner in FRAMES
        ),
    ]


HALF = math.sqrt(0.5)
SINKS = bd.Box(40, 30, 10) - bd.Cylinder(4, 10)
for _x in (-12.0, 12.0):
    SINKS = SINKS - bd.Pos(_x, 0, 0) * bd.Cylinder(2, 10) - bd.Pos(_x, 0, 4) * bd.Cone(2, 4, 2)
"""``test_drawing_general``'s plate with two countersunk holes apart from each other, at x = ±12."""
SINKS_FEATURES: dict[str, Any] = {
    "top": _patch("plane", (10.0, 10.0, 5.0), (0.0, 0.0, 1.0)),
    "bottom": _patch("plane", (10.0, 10.0, -5.0), (0.0, 0.0, -1.0)),
    "right": _patch("plane", (20.0, 5.0, 0.0), (1.0, 0.0, 0.0)),
    "bore": _patch("cylinder", (4.0, 0.0, 0.0), (-1.0, 0.0, 0.0)),
    "sinks": {
        "kind": "surface",
        "locator": {
            "patches": [
                {"support_type": "cone", "point_mm": [x + 3.0, 0.0, 4.0], "normal": [-HALF, 0.0, HALF]}
                for x in (-12.0, 12.0)
            ]
        },
    },
}
"""One ``controlled_model`` feature on both countersinks' cones, two surfaces that share no edge."""
SINK_OWNERS = ["sinks_profile_on_sinks", "sinks_profile_on_sinks_2"]


@pytest.fixture(scope="module")
def sinks() -> Sheet:
    table = _table(
        features={
            "bore": {"size": "general"},
            "sinks": {"profile": "controlled_model", "profile_tolerance_mm": 0.3},
        }
    )
    return _plate(SINKS, SINKS_FEATURES, table)


def test_a_profile_of_two_surfaces_apart_gets_a_frame_on_each(sinks: Sheet) -> None:
    """PR #1776 review r1: one leader for the whole feature would leave the other cone with no indication. Each cone
    gets a frame of its own, reading 0.3, whose leader ends on that cone's witness; the sheet passes every check,
    and with either frame gone it fails."""
    assert check_sheet(sinks) == []
    assert [(p.owner, p.part, p.patches) for p in sinks.model.profiles] == [
        (SINK_OWNERS[0], 0, (0,)),
        (SINK_OWNERS[1], 1, (1,)),
    ]
    view = sinks.views["plan"]
    for owner, patch in zip(SINK_OWNERS, SINKS_FEATURES["sinks"]["locator"]["patches"], strict=True):
        assert [t.text for t in sinks.annotations if isinstance(t, Text) and t.owner == owner] == ["0.3"]
        assert (_leader(sinks, owner).b - view.to_sheet(tuple(patch["point_mm"]))).length() < 1e-9
    for owner, surface in zip(SINK_OWNERS, ("sinks", "sinks (surface 2)"), strict=True):
        dropped = replace(sinks, annotations=[p for p in sinks.annotations if p.owner != owner])
        assert [f.message for f in check_sheet(dropped) if f.code == MISSING][:1] == [
            f"tolerance sinks_profile: its frame on {surface}: the sheet paints no frame reading 0.3"
        ]


def test_the_profile_note_pasted_into_a_table_with_no_profile_tolerance_is_refused(sinks: Sheet) -> None:
    """PR #1776 review r1: the profile note means something only beside a profile frame. A record note of its text on
    a table with none is refused by name, and a sheet painting it with no profile tolerance fails its checks."""
    with pytest.raises(DrawingRefused) as refusal:
        _plate(SINKS, SINKS_FEATURES, _table(notes=[{"kind": "inspection", "text": PROFILE_NOTE}]))
    assert [(f.code, f.message) for f in refusal.value.findings] == [
        (
            "drawing.unsupported",
            "note 1: it is the profile note, which the sheet paints only with a profile tolerance's frame; the "
            "table has none, so give the surface a profile_tolerance_mm or remove the note",
        )
    ]
    plain = _plate(SINKS, SINKS_FEATURES, _table())
    pasted = replace(
        plain, annotations=[*plain.annotations, *(p for p in sinks.annotations if p.owner == "profile")]
    )
    assert check_sheet(plain) == []
    assert f"profiles: the sheet doesn't paint the note {PROFILE_NOTE!r} exactly once, and only then" in [
        f.message for f in check_sheet(pasted)
    ]
