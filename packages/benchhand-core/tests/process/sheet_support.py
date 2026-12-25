# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Shared setup of the sheet plugin's tests: the ``sheet-bracket`` and ``sheet-box`` fixtures through the production
loaders, the press brake ``brake-a`` with the changes a case makes to it, and the unfolds of ``sheet_unfolds.json``.

The fixtures' ``brake-a`` is design-v8.7 §7's, whose ``v12`` has a 1.5 mm shoulder: no die of flatmat's catalogue, whose
V12 has 1.2 mm. A case is made on ``brake-a`` with that catalogue die (``CATALOGUE_DIE``) unless it says otherwise, so
its bends are searched against tools flatmat knows; ``bracket-fixture-brake`` keeps the fixture's own die.

``sheet_unfolds.json`` holds the answers of the real ``sheet-flatmat`` provider: for each folded part the request of the
plugin's first round (a DIN 6935 ``probe``) and each case's second, with the reply to it, as ``cad-app/unfold`` gives
it (``coverage`` and ``output``). ``providers/sheet-flatmat/tests/test_plugin_recordings.py`` unfolds the same parts
again and holds the replies equal, so a flatmat bump that changes an answer fails there, and ``python -m
process.sheet_support`` here rewrites the requests from the plugin. A test that runs the plugin hands it a recorded
reply only for the request the plugin made, so the plugin and the provider are held to one another."""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from benchhand_contracts.models.process.sheet_schema import SheetBend, SheetMachine, SheetMaterial
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_core.process.plugin import MeasureRequest, Part, PartMeasurements
from benchhand_core.process.sheet import SheetPlugin
from benchhand_core.project.load import load_materials, load_part
from repo_support import CHECKOUT

FIXTURES = CHECKOUT / "tests" / "fixtures"
RECORDED = Path(__file__).with_name("sheet_unfolds.json")
BRAKE = "brake-a"
COUPON = {
    "material": "dc01",
    "thickness_mm": 2.0,
    "punch": "straight-88",
    "die": "v12",
    "convention": "din",
    "k": 0.84,
    "source": {"kind": "coupon", "ref": "three 90° coupons", "date": "2026-12-20"},
}
CATALOGUE_DIE = {"name": "v12", "v_mm": 12, "angle_deg": 88, "shoulder_radius_mm": 1.2}
"""``brake-a``'s v12 as flatmat's catalogue V12 has it, with its 1.2 mm shoulder."""


@dataclass(frozen=True)
class Case:
    """A folded part, in a fixture, with the press brake it is made on: ``brake`` gives the fields of ``brake-a`` the
    case changes, a ``None`` removing one, ``bends`` the rows of its bend table, ``catalogue`` whether its v12 is
    flatmat's catalogue die, and ``thickness`` the sheet the probe measures."""

    step: str
    fixture: str = "sheet-bracket"
    brake: Mapping[str, Any] = field(default_factory=dict)
    bends: Sequence[Mapping[str, Any]] = (COUPON,)
    catalogue: bool = True
    thickness: float = 2.0


CASES = {
    "bracket-din": Case("BRK-0001.step", bends=()),
    "bracket-coupon": Case("BRK-0001.step"),
    "bracket-no-force": Case("BRK-0001.step", brake={"max_force_kn": None}),
    "bracket-weak-brake": Case("BRK-0001.step", brake={"max_force_kn": 2.0}),
    "bracket-flange4": Case("BRK-0001-flange4.step"),
    "bracket-hole1": Case("BRK-0001-hole1.step"),
    "bracket-norelief": Case("BRK-0001-norelief.step"),
    "bracket-sharp": Case("sharp-bracket"),
    "box": Case("BOX-0001.step", fixture="sheet-box", bends=(), thickness=1.5),
    "bracket-fixture-brake": Case("BRK-0001.step", catalogue=False),
    "zigzag": Case("zigzag", thickness=1.5),
    "joggle": Case("joggle"),
}
"""``zigzag`` is the provider's 24-bend strip (``providers/sheet-flatmat/tests/parts.py``, ``SLOW_SEARCH``) under the
bracket's part file: its bend-order search runs to flatmat's 2,000 nodes. ``joggle`` is its two opposite bends 3 mm
apart (``JOGGLE``), whose flange flatmat doesn't judge."""


def part_of(fixture: str) -> Part:
    pn = {"sheet-bracket": "BRK-0001", "sheet-box": "BOX-0001"}[fixture]
    loaded = load_part(FIXTURES / fixture, pn).model
    assert isinstance(loaded, PartFile)
    return Part(pn, loaded)


def material_of(fixture: str) -> SheetMaterial:
    found = load_materials(FIXTURES / fixture).model
    assert found is not None
    material = found.root["dc01"].sheet
    assert isinstance(material, SheetMaterial)
    return material


def machine_of(case: Case) -> SheetMachine:
    """``brake-a`` of the fixture with the case's changes."""
    fields = tomllib.loads((FIXTURES / case.fixture / "machines.toml").read_text(encoding="utf-8"))[BRAKE]
    fields = {**fields, **case.brake, "bends": list(case.bends)}
    if case.catalogue:
        fields["dies"] = [CATALOGUE_DIE if each["name"] == "v12" else each for each in fields["dies"]]
    return SheetMachine.model_validate({name: value for name, value in fields.items() if value is not None})


def row(**changes: Any) -> SheetBend:
    """The coupon row with ``changes``."""
    return SheetBend.model_validate({**COUPON, **changes})


def recorded() -> dict[str, Any]:
    return json.loads(RECORDED.read_text(encoding="utf-8"))


def reply_of(found: Mapping[str, Any]) -> dict[str, Any]:
    return dict(found["reply"])


def measure_with(case_name: str) -> Any:
    """A ``measure`` that answers a request with its recorded reply, and fails for a request that isn't the one the
    case recorded: its ``arguments`` must be the recorded ``input``."""
    case, found = CASES[case_name], recorded()

    def measure(part: Part, requests: Sequence[MeasureRequest]) -> PartMeasurements:
        replies: dict[str, Any] = {}
        for request in requests:
            held = found["probes"][case.step] if request.key == "probe" else found["unfolds"][case_name]
            assert dict(request.arguments) == held["input"], (case_name, request.key)
            assert request.provider == "sheet-flatmat"
            replies[request.key] = reply_of(held)
        return replies

    return measure


def probe_reply(thickness: float) -> dict[str, Any]:
    """A probe's reply that measured ``thickness`` mm sheet, as the plugin reads it; its other figures are no part's."""
    output = {
        "thickness": thickness,
        "flatSize": {"x": 1.0, "y": 1.0},
        "flatArea": 1.0,
        "bends": [],
        "warnings": [],
    }
    return {"coverage": {"status": "pass"}, "output": output}


def requests_of(plugin: SheetPlugin, case_name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The probe's and the second unfold's arguments the plugin gives ``case_name``, from a probe that measured the
    case's sheet."""
    case = CASES[case_name]
    part = part_of(case.fixture)
    probe = probe_reply(case.thickness)
    (first,) = plugin.measurements(part, None)
    (second,) = plugin.measurements_after(
        part, None, material_of(case.fixture), machine_of(case), {"probe": probe}
    )
    return dict(first.arguments), dict(second.arguments)


def skeleton() -> dict[str, Any]:
    """The recorded document with the plugin's requests and the replies it already holds."""
    plugin = SheetPlugin()
    before = recorded() if RECORDED.exists() else {"probes": {}, "unfolds": {}}
    probes: dict[str, Any] = {}
    unfolds: dict[str, Any] = {}
    for name, case in CASES.items():
        first, second = requests_of(plugin, name)
        probes[case.step] = {"input": first, "reply": before["probes"].get(case.step, {}).get("reply")}
        unfolds[name] = {
            "step": case.step,
            "input": second,
            "reply": before["unfolds"].get(name, {}).get("reply"),
        }
    return {"probes": dict(sorted(probes.items())), "unfolds": unfolds}


if __name__ == "__main__":
    RECORDED.write_text(json.dumps(skeleton(), indent=1, sort_keys=True) + "\n", encoding="utf-8")
