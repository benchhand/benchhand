# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The structural obligations a made part owes, and the loads that choose them (bhn-tw6t2, mutmut "no tests").

Each case edits the lamp-arm record on disk (LMP-0001 is made, printed in FDM), reads it back through the record
loader, and asks `required_checks` for the obligations the record implies: strength and stiffness for a part that
declares the structural function, the load-dependent creep, fatigue and impact rows from the loads its service
names, and anisotropy only on an additive route.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.evidence.obligations import part_loads, required_checks, subject_of
from benchhand_core.record.evidence.view import RecordView, view
from benchhand_core.record.store import load_record

PART = "LMP-0001"
OTHER_PART = "LMP-0002"
UNKNOWN = {"status": "unknown", "reason": "TST: not recorded"}
STRUCTURAL = [{"function": "structural"}]
# The families a structural part owes whatever its loads are.
ALWAYS = {"engineering.strength", "engineering.stiffness"}
LOAD_FAMILIES = {"engineering.load_cases", "engineering.creep", "engineering.fatigue", "engineering.impact"}
ANISOTROPY = "engineering.anisotropy"


def _edit(path: Path, change: Callable[[Any], None]) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def load(ident: str, kind: str) -> dict[str, Any]:
    return {"id": ident, "kind": kind, "magnitude": UNKNOWN, "direction": [0, 0, 1]}


def route_of(kind: str) -> Callable[[dict[str, Any]], None]:
    """A change to LMP-0001 that makes its print operation of kind `kind`."""

    def change(data: dict[str, Any]) -> None:
        route = data["intent"]["route"]
        data["intent"]["route"] = [{**op, "kind": kind} if op.get("id") == "print" else op for op in route]

    return change


def bought(data: dict[str, Any]) -> None:
    data["make_buy"] = "buy"


def record_with(
    root: Path,
    *,
    functions: Any = STRUCTURAL,
    loads: Any = UNKNOWN,
    service: Any = UNKNOWN,
    change: Callable[[dict[str, Any]], None] | None = None,
) -> RecordView:
    """The lamp-arm record with LMP-0001's functions, service and route replaced, and the use case's loads."""
    design = root / "design"

    def part(data: dict[str, Any]) -> None:
        data["intent"]["functions"] = functions
        data["intent"]["service"] = service
        if change is not None:
            change(data)

    _edit(design / "parts" / PART / "part.yaml", part)
    _edit(design / "product.yaml", lambda data: data["use_case"].update(loads=loads))
    return view(load_record(root))


def families(record: RecordView, pn: str = PART) -> set[str]:
    """The obligation families the record owes `pn`."""
    return {o.family for o in required_checks(record).obligations if subject_of(o).get("PN") == pn}


def structural(record: RecordView, pn: str = PART) -> set[str]:
    return {family for family in families(record, pn) if family.startswith("engineering.")}


def test_a_made_structural_part_owes_strength_and_stiffness(lamp_arm: Path) -> None:
    record = record_with(lamp_arm, loads=[load("tst_load", "static")], service={"loads": ["tst_load"]})

    assert ALWAYS <= structural(record)


def test_a_part_that_is_not_structural_owes_none_of_them(lamp_arm: Path) -> None:
    record = record_with(lamp_arm, functions=[{"function": "cosmetic"}])

    assert structural(record) == set()


def test_a_bought_structural_part_owes_none_of_them(lamp_arm: Path) -> None:
    """A catalogue item's function is its rating: the purchase checks cover it."""
    record = record_with(lamp_arm, change=bought)

    assert not record.made(PART)
    assert structural(record) == set()


def test_a_service_that_is_a_fact_gives_one_load_cases_row_and_no_load_dependent_rows(lamp_arm: Path) -> None:
    record = record_with(lamp_arm, loads=[load("tst_load", "sustained")], service=UNKNOWN)

    assert structural(record) == ALWAYS | {"engineering.load_cases", ANISOTROPY}
    rows = [o for o in required_checks(record).obligations if o.family == "engineering.load_cases"]
    assert [dict(subject_of(o)) for o in rows] == [{"PN": PART}]


def test_a_use_case_whose_loads_are_unrecorded_gives_load_cases(lamp_arm: Path) -> None:
    record = record_with(lamp_arm, loads=UNKNOWN, service={"loads": ["tst_load"]})

    assert "engineering.load_cases" in structural(record)
    assert part_loads(record, {"service": {"loads": ["tst_load"]}}) is None


@pytest.mark.parametrize(
    ("kind", "owed"),
    [
        ("sustained", {"engineering.creep"}),
        ("cyclic", {"engineering.fatigue"}),
        ("vibration", {"engineering.fatigue"}),
        ("impact", {"engineering.impact"}),
        ("static", set()),
    ],
)
def test_a_known_load_kind_owes_its_own_check(lamp_arm: Path, kind: str, owed: set[str]) -> None:
    record = record_with(lamp_arm, loads=[load("tst_load", kind)], service={"loads": ["tst_load"]})

    found = structural(record)
    assert found == ALWAYS | owed | {ANISOTROPY}
    assert found.isdisjoint({"engineering.load_cases"})


def test_every_kind_of_load_the_service_names_adds_its_row(lamp_arm: Path) -> None:
    kinds = {"a": "sustained", "b": "cyclic", "c": "impact"}
    record = record_with(
        lamp_arm,
        loads=[load(ident, kind) for ident, kind in kinds.items()],
        service={"loads": list(kinds)},
    )

    assert structural(record) == ALWAYS | {
        "engineering.creep",
        "engineering.fatigue",
        "engineering.impact",
        ANISOTROPY,
    }


def test_a_load_the_service_does_not_name_owes_nothing(lamp_arm: Path) -> None:
    record = record_with(
        lamp_arm,
        loads=[load("named", "static"), load("elsewhere", "impact"), load("also_elsewhere", "sustained")],
        service={"loads": ["named"]},
    )

    found = structural(record)
    assert found == ALWAYS | {ANISOTROPY}
    assert found.isdisjoint(LOAD_FAMILIES)


def test_part_loads_returns_the_loads_of_the_service_in_use_case_order(lamp_arm: Path) -> None:
    record = record_with(
        lamp_arm,
        loads=[load("c", "static"), load("a", "impact"), load("b", "cyclic")],
        service={"loads": ["a", "c", "missing"]},
    )

    loads = part_loads(record, {"service": {"loads": ["a", "c", "missing"]}})

    assert loads is not None
    assert [entry["id"] for entry in loads] == ["c", "a"]


@pytest.mark.parametrize(
    "intent",
    [
        pytest.param({}, id="no-service"),
        pytest.param({"service": UNKNOWN}, id="service-is-a-fact"),
        pytest.param({"service": {}}, id="service-without-loads"),
        pytest.param({"service": {"loads": []}}, id="service-with-no-loads"),
    ],
)
def test_part_loads_is_none_while_the_service_names_no_loads(lamp_arm: Path, intent: Any) -> None:
    record = record_with(lamp_arm, loads=[load("tst_load", "static")])

    assert part_loads(record, intent) is None


def test_part_loads_is_none_while_the_use_case_loads_are_unrecorded(lamp_arm: Path) -> None:
    record = record_with(lamp_arm, loads=UNKNOWN)

    assert part_loads(record, {"service": {"loads": ["tst_load"]}}) is None


def test_part_loads_is_empty_when_the_service_names_only_loads_the_use_case_lacks(lamp_arm: Path) -> None:
    record = record_with(lamp_arm, loads=[load("tst_load", "static")])

    assert part_loads(record, {"service": {"loads": ["missing"]}}) == ()


@pytest.mark.parametrize(
    ("kind", "additive"),
    [("fdm", True), ("resin", True), ("milling", False), ("drilling", False)],
)
def test_anisotropy_is_owed_only_when_the_route_has_an_additive_operation(
    lamp_arm: Path, kind: str, *, additive: bool
) -> None:
    record = record_with(
        lamp_arm, loads=[load("tst_load", "static")], service={"loads": ["tst_load"]}, change=route_of(kind)
    )

    assert (ANISOTROPY in structural(record)) is additive


def test_a_second_part_owes_its_own_rows_under_its_own_number(lamp_arm: Path) -> None:
    """The rows are per part: LMP-0001's structural function does not give LMP-0002 any."""
    record = record_with(lamp_arm, loads=[load("tst_load", "impact")], service={"loads": ["tst_load"]})

    assert "engineering.impact" in structural(record, PART)
    assert structural(record, OTHER_PART) == set()
