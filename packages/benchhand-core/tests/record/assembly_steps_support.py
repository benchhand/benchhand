# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The shared builders of the assembly step tests (test_assembly_steps*.py)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from benchhand_core.record.model import Assembly, Part
from benchhand_core.record.rules import assembly_steps as ops
from benchhand_core.record.rules.assembly import Inventory, inventory
from benchhand_core.record.rules.steps import (
    sequence,
)

# --------------------------------------------------------------------------- builds (FR-021 to FR-023)

ASSEMBLY_OPERATION = "https://benchhand.dev/contracts/record/assembly.schema.json#/$defs/assembly_operation"


# #334 SubBuildTests' part numbers: the housing, the hanger and its magnets; and a tab and a lid beside them.
HOUSING, HANGER, MAGNET, TAB, LID = "TST-0101", "TST-0102", "TST-0103", "TST-0104", "TST-0105"


BENCH: dict[str, Any] = {"id": "bench-hanger", "kind": "bench", "part": HANGER, "sub_build": "hanger"}


# An open retainer (FR-017): it satisfies `assembly.place_unretained` and names no step, so it leaves every other rule
# as it was.
HELD: dict[str, Any] = {"status": "unknown", "reason": "the retaining joint isn't designed yet"}


# #334's INSTALL, an `install` of the hanger unit, as a `place` (research R13).
PLACE: dict[str, Any] = {
    "id": "install-hanger",
    "kind": "place",
    "part": "hanger",
    "into": HOUSING,
    "direction": [0, 0, -1],
    "acceptance": {"kind": "engaged", "features": ["hinge_pin"]},
    "retained_by": HELD,
}


def unit_record(extra: tuple[str, ...] = (), **hanger: Any) -> dict[str, Any]:
    """#334 SubBuildTests.inventory: the housing in `main`, and the hanger subassembly of the hanger and two
    magnets, which `hanger` adds fields to."""
    return {
        "occurrences": [{"id": name, "PN": MAGNET} for name in ("mag-a", "mag-b")],
        "subassemblies": [
            {"id": "main", "title": "Main", "parts": [HOUSING, *extra]},
            {
                "id": "hanger",
                "title": "Hanger",
                "parts": [HANGER],
                "occurrences": ["@mag-a", "@mag-b"],
                **hanger,
            },
        ],
        "joints": [],
    }


def placed_and_facts(record: dict[str, Any]) -> tuple[Inventory, ops.BuildFacts]:
    """The inventory of `record` with no part records, and the roles and subassemblies the bench rules read."""
    assembly = Assembly.model_validate(record)
    placed, _ = inventory(assembly, {})
    return placed, ops.build_facts(assembly, {}, placed)


def bond(magnet: str, build: str = "hanger") -> dict[str, Any]:
    """#334 SubBuildTests.bond: a magnet bonded into the hanger on the bench."""
    return {
        "id": f"bond-{magnet}",
        "kind": "join",
        "sub_build": build,
        "part": f"@{magnet}",
        "into": HANGER,
        "direction": [0, 0, -1],
        "acceptance": {"kind": "flush", "features": ["magnet_face", "pocket_rim"]},
        "consumables": ["epoxy"],
    }


def unit_steps() -> list[dict[str, Any]]:
    """#334 SubBuildTests.items with a bench step first; its cure hold is bhn-b120's."""
    return [dict(BENCH), bond("mag-a"), bond("mag-b"), dict(PLACE)]


DATASHEET = {
    "kind": "datasheet",
    "reference": "Loctite EA 9466 TDS, cure schedule",
    "url": "https://example.com/ea9466.pdf",
    "accessed": "2026-11-24",
}


def sourced(value: float, units: str, sources: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """#334 SubBuildTests' `sourced`: a known quantity fact, from the adhesive's datasheet unless `sources` says."""
    return {
        "status": "known",
        "value": {"value": value, "units": units},
        "basis": "supplier_typical",
        "sources": [DATASHEET] if sources is None else sources,
    }


# #334 SubBuildTests.CURE: the hanger's cure hold, in the hanger sub-build.
CURE: dict[str, Any] = {
    "id": "cure-hanger",
    "kind": "hold",
    "sub_build": "hanger",
    "part": HANGER,
    "duration": sourced(24, "h"),
    "fixture": "bench cure jig",
    "orientation": [0, 0, 1],
    "cure": {"time": sourced(24, "h"), "temperature": sourced(23, "deg_C")},
}


def order(
    steps: list[dict[str, Any]], record: dict[str, Any] | None = None, *, facts: bool = True
) -> ops.OrderReport:
    placed, built = placed_and_facts(record or unit_record())
    return ops.check_order(ops.normalize({"operations": steps}), placed, built if facts else None)


def codes(report: ops.OrderReport, step: str | None = None) -> list[str]:
    """The codes of the report's findings, or only of those about `step`."""
    return [
        found["code"]
        for found in report.findings
        if step is None or found["subject"] == {"assembly_operation": step}
    ]


def two_unit_record() -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The hanger unit and a tab unit, each opened by a bench step and built before the main build's steps, so the
    first occurrence the whole list names that no step installs is the hanger, the hanger unit's base."""
    record = unit_record(extra=(LID,))
    record["occurrences"].append({"id": "clip", "PN": MAGNET})
    record["subassemblies"].append({"id": "tab", "title": "Tab", "parts": [TAB], "occurrences": ["@clip"]})
    tab = [
        {"id": "bench-tab", "kind": "bench", "part": TAB, "sub_build": "tab"},
        {**bond("clip", "tab"), "into": TAB},
    ]
    lid = {
        "id": "fasten-lid",
        "kind": "fasten",
        "part": LID,
        "into": HOUSING,
        "direction": [0, 0, -1],
        "acceptance": {"kind": "torqued", "features": ["head"]},
    }
    bench, bond_a, bond_b, place = unit_steps()
    steps = [bench, bond_a, bond_b, *tab, lid, place, {**PLACE, "id": "install-tab", "part": "tab"}]
    return record, steps


def benched_steps(assembly: dict[str, Any], base: str = "LMP-0002") -> list[dict[str, Any]]:
    """The lamp-arm steps with its arm built on the bench as the `arm_sub` unit on `base` and placed onto the base."""
    steps: list[dict[str, Any]] = assembly["operations"]
    base_bushing, arm = steps[0], steps[1:]
    bench = {"id": "bench_arm", "kind": "bench", "part": base, "sub_build": "arm_sub"}
    place = {
        "id": "place_arm",
        "kind": "place",
        "part": "arm_sub",
        "into": "LMP-0001",
        "direction": [0, 0, -1],
        "acceptance": {"kind": "engaged", "features": ["base_pin"]},
        "retained_by": HELD,
    }
    return [bench, *({**step, "sub_build": "arm_sub"} for step in arm), base_bushing, place]


# --------------------------------------------------------------------------- validate text

MAIN_ONLY: dict[str, Any] = {
    "subassemblies": [{"id": "main", "title": "Main", "parts": [HOUSING, TAB, LID]}],
    "joints": [],
}


def put(ident: str, part: str, into: str = HOUSING, **extra: Any) -> dict[str, Any]:
    """A place step of `part` into `into`, held by an open retainer unless `extra` says otherwise."""
    return {
        "id": ident,
        "kind": "place",
        "part": part,
        "into": into,
        "direction": [0, 0, -1],
        "acceptance": {"kind": "engaged", "features": ["seat"]},
        "retained_by": HELD,
        **extra,
    }


def look(ident: str, part: str) -> dict[str, Any]:
    return {
        "id": ident,
        "kind": "inspect",
        "part": part,
        "acceptance": {"kind": "inspected", "features": ["face"]},
    }


CLOSE_LID = {"id": "close-lid", "kind": "close", "part": LID, "into": HOUSING, "closes": [TAB]}


def counting_step_visits(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count each step visited by iterating a Build's `steps`."""
    visits = [0]

    class Steps(tuple[ops.AssemblyOperation, ...]):
        def __iter__(self) -> Iterator[ops.AssemblyOperation]:
            for item in super().__iter__():
                visits[0] += 1
                yield item

    class Counted(ops.Build):
        def __getattribute__(self, name: str) -> Any:
            value = super().__getattribute__(name)
            return Steps(value) if name == "steps" else value

    monkeypatch.setattr(sequence, "Build", Counted)
    return visits


def units(count: int, magnets: int = 2) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """`count` bench units, each a base and `magnets` magnets bonded into it, each placed into the housing."""
    record: dict[str, Any] = {
        "occurrences": [],
        "subassemblies": [{"id": "main", "title": "Main", "parts": [HOUSING]}],
        "joints": [],
    }
    steps: list[dict[str, Any]] = []
    for number in range(count):
        key, base = f"u{number}", f"TST-2{number:03d}"
        names = [f"m{number}-{index}" for index in range(magnets)]
        record["occurrences"] += [{"id": name, "PN": MAGNET} for name in names]
        record["subassemblies"].append(
            {"id": key, "title": key, "parts": [base], "occurrences": [f"@{name}" for name in names]}
        )
        steps.append({"id": f"bench-{key}", "kind": "bench", "part": base, "sub_build": key})
        steps += [{**bond(name, key), "id": f"bond-{name}", "into": base} for name in names]
        steps.append({**PLACE, "id": f"place-{key}", "part": key})
    return record, steps


# --------------------------------------------------------------------------- existing equipment (FR-007, FR-008)

MOUNT = "TST-0109"  # #334's existing equipment


def existing_part(pn: str) -> Part:
    """An existing part record: a dimension range with its basis and source (FR-004)."""
    return Part.model_validate(
        {
            "PN": pn,
            "rev": "A",
            "title": "Synthetic mount",
            "material": "Steel",
            "process": "other",
            "finish": "As found",
            "mass_target": None,
            "make_buy": "existing",
            "existing": {
                "dimensions": {
                    "status": "known",
                    "value": {"lower": 18, "upper": 40, "units": "mm"},
                    "basis": "user_declared",
                    "sources": [{"kind": "user", "reference": "Mount size", "origin": "product owner"}],
                }
            },
        }
    )


def mounted(in_hanger: bool = False) -> dict[str, Any]:
    """#334 SubBuildTests' record with the existing mount in the main subassembly, or in the hanger's."""
    record = unit_record(extra=() if in_hanger else (MOUNT,))
    if in_hanger:
        record["subassemblies"][1]["parts"].append(MOUNT)
    return record


def existing_order(steps: list[dict[str, Any]], record: dict[str, Any]) -> ops.OrderReport:
    """check_order with the mount's part record, so the mount resolves as existing equipment."""
    assembly = Assembly.model_validate(record)
    parts = {MOUNT: existing_part(MOUNT)}
    placed, _ = inventory(assembly, parts)
    return ops.check_order(
        ops.normalize({"operations": steps}), placed, ops.build_facts(assembly, parts, placed)
    )


FASTEN_MOUNT = {
    "id": "fasten-mount",
    "kind": "fasten",
    "part": MOUNT,
    "into": HOUSING,
    "direction": [0, 0, -1],
    "acceptance": {"kind": "torqued", "features": ["screw_head"]},
}


# --------------------------------------------------------------------------- installation findings in validate


def distinct_record(steps: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    """The hanger record with the existing mount in the main subassembly."""
    return {**mounted(), "operations": steps, **extra}


# --------------------------------------------------------------------------- hold (FR-025)


def cure_steps(hold: dict[str, Any]) -> list[dict[str, Any]]:
    """#334 SubBuildTests.items with a bench step first: the bonds, the hold, then the place of the hanger."""
    bench, bond_a, bond_b, place = unit_steps()
    return [bench, bond_a, bond_b, hold, place]


SUPPLIER = [{"kind": "supplier", "reference": "email"}]


USER = [{"kind": "user", "reference": "the user", "origin": "TST"}]


OPEN_FACT = {"status": "unknown", "reason": "not looked up"}


# --------------------------------------------------------------------------- tool envelopes (FR-053, FR-054)

TOOL_PART = "TST-0200"  # a project part the record holds, cited as a tool's envelope


TOOL_NAME = "zq-driver"


ENVELOPE_FILE = {"status": "unknown", "reason": "not measured"}


def with_tools(step: dict[str, Any], *entries: dict[str, Any]) -> dict[str, Any]:
    return {**step, "tool_access": [{"tool": TOOL_NAME, **entry} for entry in entries]}


# --------------------------------------------------------------------------- declared interference (FR-030)


def heat_set(part: str, into: str = HOUSING, ident: str = "heat-set") -> dict[str, Any]:
    return {
        "id": ident,
        "kind": "heat_set",
        "part": part,
        "into": into,
        "interface": "IF-001",
        "direction": [0, 0, -1],
        "acceptance": {"kind": "flush", "features": ["top_end", "boss_top_face"]},
    }


def interference(
    steps: list[dict[str, Any]], record: dict[str, Any] | None = None
) -> list[tuple[str, str, str]]:
    """The declared pairs of `steps` as (step, part, into), each occurrence by the PN or id it was placed under."""
    record = record or unit_record()
    placed, facts = placed_and_facts(record)
    found = ops.declared_interference({"operations": steps}, placed, facts)
    return [(pair.step, pair.part, pair.into) for pair in found]
