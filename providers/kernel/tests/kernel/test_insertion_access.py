# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's own insertion path through ``tool_reach`` with ``unit_travels`` (provider protocol 2.36.0; bead
bhn-i1lhf), on the lamp's real geometry.

`task kernel-test -- build123d|cadquery providers/kernel/tests/kernel/test_insertion_access.py` drives the real
provider over the protocol. The parts are lamp-fdm-full's, built by kernel-cadquery and committed under
``fixtures/lamp-fdm-cq/`` (its README says how): the upper link LMP-0003, the head LMP-0004, its bushing LMP-0009 and
its lampholder insert LMP-0010, each at the identity, as the lamp models them in place.

The bushing goes into the head's counterbore along 0 -1 0, so it arrives from +Y. Once the head sits in the upper
link's clevis, the clevis cheek on +Y covers the counterbore, and the cheek's 5 mm bore doesn't pass the bushing's
9.5 mm head: the order ``lamp-fdm-full`` had until bead bhn-i1lhf, which ``assembly_order`` passed. On the bench, with
no upper link in place, the bushing goes in clear."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from test_inspect import IDENTITY, World

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "lamp-fdm-cq"
NAMES = {"LMP-0003": "upper-link", "LMP-0004": "head", "LMP-0009": "head-bushing", "LMP-0010": "head-insert"}
TRAVEL_MM = 200.0
"""Past the diagonal of the box that holds the head, its bushing and insert and the upper link's tip."""


def _part(world: World, pn: str) -> dict[str, Any]:
    """The committed STEP of ``pn``, copied into the snapshot, beneath the root the provider reads."""
    path = world.snapshot / f"{pn}.step"
    shutil.copyfile(FIXTURE / f"{pn}.step", path)
    return world.entry(pn, path)


def _request(world: World, reaches: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "operation": "tool_reach",
        "geometry": [_part(world, pn) for pn in NAMES],
        "occurrences": [{"occurrence": name, "pn": pn, "placement": IDENTITY} for pn, name in NAMES.items()],
        "reaches": reaches,
    }


def _insertion(
    ident: str, part: str, pn: str, in_place: list[str], approach: list[float], **extra: Any
) -> dict:
    return {
        "id": ident,
        "base": part,
        "unit": [part],
        "in_place": in_place,
        "receiving": "head",
        "approach": approach,
        "reach_mm": TRAVEL_MM,
        "envelope": {"pn": pn},
        "unit_travels": True,
        **extra,
    }


BUSHING_SEATED_HEAD = _insertion(
    "bushing-after-head", "head-bushing", "LMP-0009", ["upper-link"], [0.0, -1.0, 0.0]
)
BUSHING_ON_BENCH = _insertion("bushing-on-bench", "head-bushing", "LMP-0009", [], [0.0, -1.0, 0.0])
INSERT_SEATED_HEAD = _insertion(
    "insert-after-head", "head-insert", "LMP-0010", ["upper-link"], [0.0, 0.0, 1.0]
)


@pytest.fixture(scope="module")
def lamp_run(tmp_path_factory: pytest.TempPathFactory) -> dict[str, dict[str, Any]]:
    """Each reach's subject, by id, from one request."""
    world = World(tmp_path_factory.mktemp("insertion"))
    values = world.values(_request(world, [BUSHING_SEATED_HEAD, BUSHING_ON_BENCH, INSERT_SEATED_HEAD]))
    return {each["id"]: each for each in values["reaches"]}


def test_the_bushing_pressed_in_after_the_head_is_seated_meets_the_clevis_cheek(
    lamp_run: dict[str, dict[str, Any]],
) -> None:
    """bhn-i1lhf's order: the bushing backs out along +Y into the upper link's cheek, a few mm from its seat."""
    found = lamp_run["bushing-after-head"]
    assert (found["status"], found["reason"], found["collision"]["obstacle"]) == (
        "fail",
        "reach.collision",
        "upper-link",
    )
    assert 0 < found["collision"]["pose"] < 10, found["collision"]
    assert found["collision"]["overlap_mm3"] > 0


def test_the_bushing_pressed_in_on_the_bench_goes_in_clear(lamp_run: dict[str, dict[str, Any]]) -> None:
    """The fixed order: the head on the bench, nothing else in place, and the bushing is clear over its whole
    travel, though its knurl meets the head's seat, the receiver, at the installed pose."""
    found = lamp_run["bushing-on-bench"]
    assert (found["status"], found["measured"]) == ("pass", TRAVEL_MM)
    assert [(each["from"], each["to"], each["status"]) for each in found["intervals"]] == [
        (0.0, TRAVEL_MM, "clear")
    ]


def test_the_insert_passes_beside_the_seated_upper_link(lamp_run: dict[str, dict[str, Any]]) -> None:
    """The lampholder insert goes up into the socket boss at x 430, past the end of the upper link: the upper link
    in place is no obstacle of its path, so a pass is the geometry's, not an empty obstacle set's."""
    found = lamp_run["insert-after-head"]
    assert (found["status"], found["measured"]) == ("pass", TRAVEL_MM)


def test_without_unit_travels_the_part_is_an_obstacle_of_its_own_path(tmp_path: Path) -> None:
    """The field is what makes a part's own path: the same reach without it meets the bushing itself, its unit,
    past the engagement tolerance, as a tool's envelope would."""
    world = World(tmp_path)
    own = {key: value for key, value in BUSHING_ON_BENCH.items() if key != "unit_travels"}
    [found] = world.values(_request(world, [own]))["reaches"]
    assert (found["status"], found["collision"]["obstacle"]) == ("fail", "head-bushing")


def test_a_travelling_unit_carries_every_member_past_the_in_place_obstacles(tmp_path: Path) -> None:
    """A unit install: the head with its bushing and insert travels as one, each member its own reach, and none of
    them is an obstacle of another; the bushing still meets the upper link, were it in place."""
    world = World(tmp_path)
    unit = ["head", "head-bushing", "head-insert"]
    reaches = [
        _insertion(f"unit-{name}", name, pn, ["upper-link"], [0.0, -1.0, 0.0], unit=unit)
        for pn, name in NAMES.items()
        if name in unit
    ]
    found = {each["id"]: each for each in world.values(_request(world, reaches))["reaches"]}
    assert found["unit-head-bushing"]["status"] == "fail"
    assert found["unit-head-bushing"]["collision"]["obstacle"] == "upper-link"
    assert found["unit-head-insert"]["status"] == "pass"
