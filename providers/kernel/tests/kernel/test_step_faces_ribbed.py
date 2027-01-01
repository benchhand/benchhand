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
from test_inspect import World
from test_ribbed_bore import (
    COUNT,
    SEAT,
    TIP,
    _bearing,
    _judged,
    _od,
    _press,
    _ring,
    _scene,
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


@pytest.fixture
def rings(tmp_path: Path) -> Iterator[Callable[..., Study]]:
    """Makes the study of the ring, plain or with its lead-in cones, below ``tmp_path``, and stops its provider when
    the test ends."""
    made: list[Study] = []

    def make(chamfer: float = 0.0) -> Study:
        made.append(Study(tmp_path, _ring(chamfer=chamfer)))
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
    the one written by hand from the listed witnesses, and a press fit on the features it gives resolves as a ribbed
    bore that credits every rib, as it does on the hand-written table's."""
    ring = rings(chamfer)
    faces = _faces(ring)
    assert [len(faces[region]) for region in ("tip", "seat", "flank", "lead_in")] == [
        COUNT,
        COUNT,
        2 * COUNT,
        COUNT if chamfer else 0,
    ]

    written = _written(ring, {RIBBED: _choice(faces)})

    assert written == {RIBBED: _by_hand(ring, faces)}
    regions = [patch["region"] for patch in written[RIBBED]["patches"]]
    assert regions == sorted(regions, key=("tip", "seat", "flank", "lead_in").index)
    from_kernel = _built(ring, written)
    from_hand = _built(ring, {RIBBED: _by_hand(ring, faces)})
    assert from_kernel == from_hand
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
    rings: Callable[..., Study], name: str, choose: Callable[..., Any], message: str
) -> None:
    ring = rings(CHAMFER)
    faces = _faces(ring)
    finding = ring.refused({"kind": "features", "features": {RIBBED: _choice(choose(faces, ring))}})
    assert finding["code"] == "kernel.query_invalid", name
    assert message in finding["message"], finding["message"]


def test_a_rib_count_the_faces_dont_make_is_refused(rings: Callable[..., Study]) -> None:
    ring = rings()
    finding = ring.refused({"kind": "features", "features": {RIBBED: _choice(_faces(ring), ribs=COUNT - 1)}})
    assert finding["code"] == "kernel.query_invalid"
    assert f"{COUNT} rib" in finding["message"] or f"{COUNT} group" in finding["message"], finding["message"]


def test_a_face_named_in_two_regions_is_refused(rings: Callable[..., Study]) -> None:
    ring = rings()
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


@pytest.mark.parametrize("left_out", ["ribs", "tip", "seat", "flank"])
def test_a_ribbed_bore_without_its_rib_count_or_a_region_is_refused(
    rings: Callable[..., Study], left_out: str
) -> None:
    """The count and each region but ``lead_in`` are the ribbed bore's own, and the schema can't say which kind needs
    them, so the kernel refuses a choice without one, and writes nothing."""
    ring = rings()
    choice = {key: value for key, value in _choice(_faces(ring)).items() if key != left_out}
    finding = ring.refused({"kind": "features", "features": {RIBBED: choice}})
    assert finding["code"] == "kernel.query_invalid"
    assert finding["message"] == f"{RIBBED}: a ribbed_bore needs its {left_out}"


def test_a_ribbed_bore_named_by_a_faces_list_is_refused_and_says_how_to_name_it(
    rings: Callable[..., Study],
) -> None:
    """The contract's ``faces`` list validated a ``ribbed_bore`` at 2.34.0: that request is still accepted, and still
    refused, now with the reason."""
    ring = rings()
    finding = ring.refused({"kind": "features", "features": {RIBBED: {"kind": "ribbed_bore", "faces": [0]}}})
    assert finding["code"] == "kernel.query_invalid"
    assert finding["message"] == f"{RIBBED}: a ribbed_bore names its faces by region, not as a faces list"


@pytest.mark.parametrize(
    ("choice", "message"),
    [
        ({"kind": "bore", "ribs": 6, "faces": [0]}, "a bore has no ribs, only a ribbed_bore has"),
        ({"kind": "shaft", "tip": [0], "faces": [0]}, "a shaft has no tip, only a ribbed_bore has"),
        ({"kind": "bore"}, "a bore needs its faces"),
    ],
    ids=["ribs of a bore", "tip of a shaft", "bore without faces"],
)
def test_a_choice_of_another_kind_than_its_fields_is_refused(
    rings: Callable[..., Study], choice: dict[str, Any], message: str
) -> None:
    ring = rings()
    finding = ring.refused({"kind": "features", "features": {"seat": choice}})
    assert (finding["code"], finding["message"]) == ("kernel.query_invalid", f"seat: {message}")
