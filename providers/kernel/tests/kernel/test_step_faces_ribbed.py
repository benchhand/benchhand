# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``step_query`` writes a ``ribbed_bore`` ``[features]`` table (bead bhn-2ehl1; protocol 2.35.0; design note
bhn-7m48k sections 1 and 3; the rib rule is ``docs/phases/rc-12-ribbed-bore.md``). Driven over the protocol against the
real provider and the real kernel, on the public six-rib ring ``test_ribbed_bore`` builds with OCP: list its faces, choose
the tips, seat, flanks and lead-ins, write the table, build the part with it and judge a press fit on the features the
build wrote.

`task kernel-test -- build123d providers/kernel/tests/kernel/test_step_faces_ribbed.py`. The ring is the suite's own, so
no test reads a record of the owner's."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from benchhand_kernel import step_faces
from test_inspect import World
from test_ribbed_bore import (
    COUNT,
    OUTSIDE,
    SEAT,
    TIP,
    _angles,
    _bearing,
    _cylinder,
    _judged,
    _od,
    _press,
    _rib,
    _ring,
    _scene,
    _unified,
    _unresolved,
    _verdicts,
)
from test_step_faces import PN, Study, _written

pytestmark = pytest.mark.skipif(
    os.environ.get("BENCHHAND_KERNEL_SUITE") != "build123d",
    reason="the ring is built with OCP, and its press fit is judged with the build123d environment's sweep tools",
)

CHAMFER = 0.4
"""The lead-in cone on each rib's lower tip edge of the chamfered ring, in mm."""
RIBBED = "bearing_seat"
RIBS_TO, COLLAR_FROM = 7.0, 8.0
"""The collared ring's ribs run over z 0 to ``RIBS_TO``; its collar, past a relieved band, over ``COLLAR_FROM`` to 10."""


@pytest.fixture(scope="module")
def ring(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Study]:
    """One study of the ring with its lead-in cones, listed once, for the refusals: a refused query writes nothing
    the next one reads."""
    study = Study(tmp_path_factory.mktemp("ring"), _ring(chamfer=CHAMFER))
    yield study
    study.close()


@pytest.fixture
def rings(tmp_path: Path) -> Iterator[Callable[..., Study]]:
    """Makes the study of a ring, by default the plain one, below ``tmp_path``, and stops its provider when the test
    ends."""
    made: list[Study] = []

    def make(shape: Any = None) -> Study:
        made.append(Study(tmp_path, _ring() if shape is None else shape))
        return made[-1]

    yield make
    for each in made:
        each.close()


def _faces(study: Study) -> dict[str, list[int]]:
    """The listed faces of the ring by what they are in its rib set: its tips, its seat, its flanks and its lead-ins,
    each as the listing gives their type, radius and outward normal. The ring's two end faces and its outside are
    left out, as an author leaves out what isn't the hole."""
    found: dict[str, list[int]] = {"tip": [], "seat": [], "flank": [], "lead_in": []}
    for row in study.rows():
        kind, radius = row["type"], row.get("radius_mm")
        if kind == "cylinder" and radius == pytest.approx(TIP):
            found["tip"].append(row["face"])
        elif kind == "cylinder" and radius == pytest.approx(SEAT):
            found["seat"].append(row["face"])
        elif kind == "plane" and abs(row["witness"]["normal"][2]) < 1e-6:
            found["flank"].append(row["face"])
        elif kind == "cone":
            found["lead_in"].append(row["face"])
    return found


def _choice(faces: dict[str, list[int]], ribs: int = COUNT) -> dict[str, Any]:
    return {"kind": "ribbed_bore", "ribs": ribs, **{region: each for region, each in faces.items() if each}}


def _by_hand(study: Study, faces: dict[str, list[int]], ribs: int = COUNT) -> dict[str, Any]:
    """The ``ribbed_bore`` an author writes from the listing's witnesses and the regions of the faces, in the order the
    kernel writes its patches."""
    rows = {row["face"]: row for row in study.rows()}
    patches = [
        {
            "support_type": rows[index]["type"],
            "point_mm": rows[index]["witness"]["point_mm"],
            "normal": rows[index]["witness"]["normal"],
            "region": region,
        }
        for region in ("tip", "seat", "flank", "lead_in")
        for index in faces[region]
    ]
    return {"kind": "ribbed_bore", "ribs": ribs, "patches": patches}


def _built(study: Study, table: dict[str, Any]) -> dict[str, Any]:
    """The ``bearing_seat`` feature the build of the ring with ``table`` wrote to its ``features.json``."""
    shutil.rmtree(study.base / "out", ignore_errors=True)  # each build writes its own files
    row = study.build(table)
    assert row["status"] == "pass", row
    document = json.loads((study.base / "out" / "parts" / PN / "features.json").read_text(encoding="utf-8"))
    return document["parts"][PN]["features"][RIBBED]


@pytest.mark.parametrize("chamfer", [0.0, CHAMFER], ids=["plain", "lead-in"])
def test_a_ribbed_table_the_kernel_writes_builds_as_the_hand_written_one_does_and_the_rib_rule_applies(
    tmp_path: Any, rings: Callable[..., Study], chamfer: float
) -> None:
    """The regression of bhn-2ehl1: the faces chosen from the listing give a table the build accepts, patch for patch
    the one written by hand from the listed witnesses, and a press fit on the features its build gives resolves as a
    ribbed bore that credits every rib."""
    ring = rings(_ring(chamfer=chamfer))
    faces = _faces(ring)
    assert [len(faces[region]) for region in ("tip", "seat", "flank", "lead_in")] == [
        COUNT,
        COUNT,
        2 * COUNT,
        COUNT if chamfer else 0,
    ]

    written = _written(ring, {RIBBED: _choice(faces)})

    assert written == {RIBBED: _by_hand(ring, faces)}
    from_kernel = _built(ring, written)
    assert (from_kernel["kind"], from_kernel["source"], from_kernel["ribs"]) == (
        "ribbed_bore",
        "record",
        COUNT,
    )

    (tmp_path / "world").mkdir()
    world = World(tmp_path / "world")
    low = -0.1 if chamfer else 2.0
    scene = _scene(world, _ring(chamfer=chamfer), _bearing(low=low), from_kernel, _od(low=low))
    result = _judged(world, scene)
    assert (result.status.value, _verdicts(result)) == ("pass", ["intended"] * COUNT)
    assert _press(result)["ribbed"]["ribs_credited"] == COUNT


def _flank_as(faces: dict[str, list[int]], region: str) -> dict[str, list[int]]:
    """``faces`` with its first flank named as a ``region`` face, and no longer a flank."""
    return {
        **faces,
        "flank": faces["flank"][1:],
        region: [*faces[region], faces["flank"][0]],
    }


def _outside(study: Study) -> int:
    """The ring's outside: the one cylinder that isn't a tip or the seat."""
    (index,) = [
        row["face"]
        for row in study.rows()
        if row["type"] == "cylinder" and row["radius_mm"] == pytest.approx(30.0)
    ]
    return index


REFUSED = [
    (
        "a flank that is a cylinder",
        lambda faces, ring: {**faces, "flank": [*faces["flank"][1:], _outside(ring)]},
        "it isn't a ribbed_bore",
    ),
    (
        "a tip that is a plane",
        lambda faces, ring: _flank_as(faces, "tip"),
        "it isn't a ribbed_bore",
    ),
    (
        "a seat that is a cone",
        lambda faces, ring: {
            **faces,
            "seat": [*faces["seat"], faces["lead_in"][0]],
            "lead_in": faces["lead_in"][1:],
        },
        "it isn't a ribbed_bore",
    ),
]


@pytest.mark.parametrize(("name", "choose", "message"), REFUSED, ids=[each[0] for each in REFUSED])
def test_a_ribbed_bore_of_a_wrong_face_kind_is_refused_with_the_builds_reason(
    ring: Study, name: str, choose: Callable[..., Any], message: str
) -> None:
    faces = _faces(ring)
    finding = ring.refused({"kind": "features", "features": {RIBBED: _choice(choose(faces, ring))}})
    assert finding["code"] == "kernel.query_invalid", name
    assert message in finding["message"], finding["message"]


def test_a_rib_count_the_faces_dont_make_is_refused(ring: Study) -> None:
    finding = ring.refused({"kind": "features", "features": {RIBBED: _choice(_faces(ring), ribs=COUNT - 1)}})
    assert finding["code"] == "kernel.query_invalid"
    assert f"{COUNT} rib" in finding["message"] or f"{COUNT} group" in finding["message"], finding["message"]


def test_a_face_named_in_two_regions_is_refused(ring: Study) -> None:
    faces = _faces(ring)
    finding = ring.refused(
        {
            "kind": "features",
            "features": {RIBBED: _choice({**faces, "flank": [*faces["flank"], faces["tip"][0]]})},
        }
    )
    assert finding["code"] == "kernel.query_invalid"
    assert finding["message"] == (
        f"{RIBBED}: face {faces['tip'][0]} is named as a tip and as a flank, and a face has one region"
    )


def _planned(name: str, choice: dict[str, Any]) -> str:
    """Why the kernel refuses ``choice`` by its fields alone, before it reads a face: the checks need no shape."""
    with pytest.raises(step_faces.StepFacesError) as refused:
        step_faces._regions({name: choice}, 8)
    return str(refused.value)


@pytest.mark.parametrize("left_out", ["ribs", "tip", "seat", "flank"])
def test_a_ribbed_bore_without_its_rib_count_or_a_region_is_refused(left_out: str) -> None:
    """The count and each region but ``lead_in`` are the ribbed bore's own, and the schema can't say which kind needs
    them, so the kernel refuses a choice without one, and writes nothing."""
    choice = {
        key: value
        for key, value in _choice({"tip": [0], "seat": [1], "flank": [2]}).items()
        if key != left_out
    }
    assert _planned(RIBBED, choice) == f"{RIBBED}: a ribbed_bore needs its {left_out}"


def test_a_ribbed_bore_named_by_a_faces_list_is_refused_and_says_how_to_name_it(ring: Study) -> None:
    """The contract's ``faces`` list validated a ``ribbed_bore`` at 2.34.0: that request is still accepted, and still
    refused, now with the reason."""
    finding = ring.refused({"kind": "features", "features": {RIBBED: {"kind": "ribbed_bore", "faces": [0]}}})
    assert finding["code"] == "kernel.query_invalid"
    assert finding["message"] == f"{RIBBED}: a ribbed_bore names its faces by region, not as a faces list"


@pytest.mark.parametrize(
    ("choice", "message"),
    [
        ({"kind": "bore", "ribs": 6, "faces": [0]}, "a bore has no ribs, only a ribbed_bore has"),
        ({"kind": "shaft", "tip": [0], "faces": [0]}, "a shaft has no tip, only a ribbed_bore has"),
    ],
    ids=["ribs of a bore", "tip of a shaft"],
)
def test_a_choice_with_a_field_of_another_kind_is_refused(choice: dict[str, Any], message: str) -> None:
    assert _planned("seat", choice) == f"seat: {message}"


def test_a_bore_without_faces_is_refused_over_the_protocol(ring: Study) -> None:
    """The request's ``faces`` is optional since 2.35.0, so the kernel, not the schema, refuses a bore without it."""
    finding = ring.refused({"kind": "features", "features": {"seat": {"kind": "bore"}}})
    assert (finding["code"], finding["message"]) == ("kernel.query_invalid", "seat: a bore needs its faces")


def _collared_ring() -> Any:
    """The six-rib ring with its ribs cut to z 0 to ``RIBS_TO``, and past a relieved band a separate collar over
    ``COLLAR_FROM`` to 10: a full ring from the tips' radius to the seat, whose bore is a whole cylinder at ``TIP``."""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse

    shape = BRepAlgoAPI_Cut(_cylinder(OUTSIDE, 0.0, 10.0), _cylinder(SEAT, -1.0, 11.0)).Shape()
    for degrees in _angles():
        shape = BRepAlgoAPI_Fuse(shape, _rib(degrees, high=RIBS_TO)).Shape()
    collar = BRepAlgoAPI_Cut(
        _cylinder(SEAT + 0.2, COLLAR_FROM, 10.0), _cylinder(TIP, COLLAR_FROM - 1.0, 11.0)
    )
    return _unified(BRepAlgoAPI_Fuse(shape, collar.Shape()).Shape())


def test_a_collar_at_the_tips_radius_counted_as_a_rib_is_refused_and_writes_no_table(
    rings: Callable[..., Study],
) -> None:
    """r1 P1 on PR #1760: an author who picks the tips by radius picks the collar too, and counts it as a seventh rib.
    It passes every tip check, and it would be a group of its own, but it is a whole cylinder, so it is no rib: the
    query is refused, and no table is written."""
    collared = rings(_collared_ring())
    faces = _faces(collared)
    assert [len(faces[region]) for region in ("tip", "flank", "lead_in")] == [COUNT + 1, 2 * COUNT, 0]

    finding = collared.refused({"kind": "features", "features": {RIBBED: _choice(faces, ribs=COUNT + 1)}})

    assert finding["code"] == "kernel.query_invalid"
    assert "wraps the whole way around its axis, so it is no rib" in finding["message"], finding["message"]
    assert [path.name for path in (collared.project / "parts" / PN).iterdir()] == ["part.step"]


def test_a_shaft_on_the_collar_alone_gets_no_rib_credit_from_a_hand_written_table(
    tmp_path: Path, rings: Callable[..., Study]
) -> None:
    """The downstream control of the collar: the same selection, written by hand into the record, and a short shaft
    that meets only the collar, 0.25 mm deep, within the limits. The collar is no rib, so the fit is unresolved and
    no rib is credited."""
    shape = _collared_ring()
    collared = rings(shape)
    hand = _by_hand(collared, _faces(collared), ribs=COUNT + 1)
    seat = {
        "kind": "ribbed_bore",
        "source": "record",
        "ribs": hand["ribs"],
        "locator": {"patches": hand["patches"]},
    }
    low, high, radius = COLLAR_FROM + 0.5, 9.5, 26.0
    od = {"kind": "shaft", "source": "record", "locator": {"patches": [
        {"support_type": "cylinder", "point_mm": [0.0, -radius, (low + high) / 2], "normal": [0.0, -1.0, 0.0]},
        {"support_type": "plane", "point_mm": [0.0, -23.0, low], "normal": [0.0, 0.0, -1.0]},
        {"support_type": "plane", "point_mm": [0.0, -23.0, high], "normal": [0.0, 0.0, 1.0]},
    ]}}  # fmt: skip
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut

    short = BRepAlgoAPI_Cut(_cylinder(radius, low, high), _cylinder(20.0, low - 1.0, high + 1.0)).Shape()
    (tmp_path / "world").mkdir()
    world = World(tmp_path / "world")

    reason = _unresolved(_judged(world, _scene(world, shape, short, seat, od)))

    assert "wraps the whole way around its axis, so it is no rib" in reason
