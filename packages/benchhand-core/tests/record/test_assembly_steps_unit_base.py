# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/assembly_steps.py's unit base (FR-024) and the unit rules through validate."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record import documents
from benchhand_core.record.finding import Finding, Severity
from benchhand_core.record.model import Assembly
from benchhand_core.record.rules import assembly_steps as ops
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.validate import validate

from .assembly_steps_support import (
    BENCH,
    HANGER,
    HOUSING,
    MOUNT,
    PLACE,
    bond,
    codes,
    counting_step_visits,
    existing_order,
    existing_part,
    heat_set,
    interference,
    mounted,
    order,
    placed_and_facts,
    unit_record,
    unit_steps,
    units,
)
from .test_record_validate import edit, us4_record

# --------------------------------------------------------------------------- a unit's base (FR-024, bhn-gh8m)

BASE_ABSENT_TEXT = "the step installs a unit whose base occurrence isn't in place in the sub-build"


BASE_REMOVED_TEXT = (
    "the step disassembles the base of an installed unit while other parts of that unit are still on it"
)


def take_off(ident: str, part: str, build: str | None = None) -> dict[str, Any]:
    """A disassemble of `part` (by PN or `@id`) from the housing, in `build` or the main build."""
    step = {"id": ident, "kind": "disassemble", "part": part, "into": HOUSING, "direction": [0, 0, 1]}
    return step if build is None else {**step, "sub_build": build}


def validate_findings(record: dict[str, Any], steps: list[dict[str, Any]]) -> list[Finding]:
    document = {**record, "operations": steps}
    placed, facts = placed_and_facts(document)
    return ops.validator_findings(document, placed, facts)


def base_disassembled(install: dict[str, Any]) -> list[dict[str, Any]]:
    """The hanger's own steps disassemble its base, then `install` installs the unit."""
    return [dict(BENCH), bond("mag-a"), bond("mag-b"), take_off("drop-base", HANGER, "hanger"), install]


def test_declared_interference_gives_none_for_a_unit_whose_base_was_disassembled() -> None:
    """A missing base is never a silent pair: a heat_set of a unit whose own step disassembled its base declares
    none, and validate gives `assembly.sub_build_base_absent` at the installing step."""
    steps = base_disassembled(heat_set("hanger"))
    assert interference(steps) == []
    [mine] = [
        item for item in validate_findings(unit_record(), steps) if item.code == ops.SUB_BUILD_BASE_ABSENT
    ]
    assert (mine.severity, mine.subject, mine.message) == (Severity.error, "heat-set", BASE_ABSENT_TEXT)
    assert mine.pointer == "/operations/4"
    for value in ("hanger", "drop-base", HANGER, HOUSING, "mag-"):
        assert value not in mine.message
        assert value not in (mine.action or "")


def test_a_place_install_of_a_unit_whose_base_was_disassembled_gives_base_absent() -> None:
    steps = base_disassembled(dict(PLACE))
    report = order(steps)
    assert ops.SUB_BUILD_BASE_ABSENT in codes(report, "install-hanger")
    assert [item.code for item in validate_findings(unit_record(), steps)].count(
        ops.SUB_BUILD_BASE_ABSENT
    ) == 1


def test_a_repeat_install_is_installed_twice_not_a_second_base_absent() -> None:
    steps = [*base_disassembled(dict(PLACE)), {**PLACE, "id": "install-again"}]
    report = order(steps)
    assert ops.SUB_BUILD_BASE_ABSENT in codes(report, "install-hanger")
    assert codes(report, "install-again") == ["assembly.installed_twice"]


def test_an_install_with_its_base_in_place_isnt_base_absent() -> None:
    assert ops.SUB_BUILD_BASE_ABSENT not in codes(order(unit_steps()))


def test_an_existing_base_is_refused_once_by_existing_base_not_base_absent() -> None:
    """An existing occurrence is never moved, so the rule leaves it to `existing.base`: the mount, existing
    equipment, is the sub-build's bench base and the unit is then installed, and the report has one
    `existing.base` and no `assembly.sub_build_base_absent`."""
    steps = [{**BENCH, "part": MOUNT}, bond("mag-a"), bond("mag-b"), dict(PLACE)]
    report = existing_order(steps, mounted(in_hanger=True))
    assert ops.EXISTING_BASE in codes(report, "bench-hanger")
    assert codes(report).count(ops.EXISTING_BASE) == 1
    assert ops.SUB_BUILD_BASE_ABSENT not in codes(report)


def test_declared_interference_gives_none_for_a_unit_on_an_existing_base() -> None:
    """FR-007, FR-030: the reader reads the existing occurrences as validate does, so the existing mount as the
    hanger's bench base is never moved, and the unit's heat_set declares no pair against it."""
    steps = [{**BENCH, "part": MOUNT}, bond("mag-a"), bond("mag-b"), heat_set("hanger")]
    record = mounted(in_hanger=True)
    assert ops.EXISTING_BASE in codes(existing_order(steps, record), "bench-hanger")
    assembly = Assembly.model_validate(record)
    parts = {MOUNT: existing_part(MOUNT)}
    placed, _ = inventory(assembly, parts)
    facts = ops.build_facts(assembly, parts, placed)
    assert ops.declared_interference({"operations": steps}, placed, facts) == ()


def test_a_base_disassembled_under_its_installed_unit_gives_base_removed() -> None:
    steps = [*unit_steps(), take_off("drop-base", HANGER)]
    report = order(steps)
    assert codes(report, "drop-base") == [ops.SUB_BUILD_BASE_REMOVED]
    assert ops.SUB_BUILD_BASE_REMOVED not in codes(report, "install-hanger")
    [mine] = [
        item for item in validate_findings(unit_record(), steps) if item.code == ops.SUB_BUILD_BASE_REMOVED
    ]
    assert (mine.severity, mine.subject, mine.message) == (Severity.error, "drop-base", BASE_REMOVED_TEXT)
    assert mine.pointer == "/operations/4"
    for value in ("hanger", "drop-base", HANGER, HOUSING, "mag-"):
        assert value not in mine.message
        assert value not in (mine.action or "")


def test_the_base_after_the_other_moved_members_is_allowed_teardown() -> None:
    steps = [
        *unit_steps(),
        take_off("drop-a", "@mag-a"),
        take_off("drop-b", "@mag-b"),
        take_off("drop-base", HANGER),
    ]
    assert ops.SUB_BUILD_BASE_REMOVED not in codes(order(steps))


@pytest.mark.parametrize("magnets", [4, 32])
def test_base_removed_looks_each_unit_up_once_without_rescanning_steps(
    monkeypatch: pytest.MonkeyPatch, magnets: int
) -> None:
    """One unit of M magnets, then M disassembles of its base: each is one lookup of the unit by its base, so the
    rules visit a build's steps O(steps) times, never M x steps."""
    record, steps = units(1, magnets)
    base = "TST-2000"
    steps += [take_off(f"drop-{number}", base) for number in range(magnets)]
    placed, facts = placed_and_facts(record)
    visits = counting_step_visits(monkeypatch)
    report = ops.check_order(ops.normalize({"operations": steps}), placed, facts)
    assert codes(report).count(ops.SUB_BUILD_BASE_REMOVED) == magnets
    assert visits[0] <= len(steps)


# ------------------------------------------------------- the same rules through the public validate (FR-024)

ARM_BASE = "LMP-0002"


ARM_INSTALL = "place_arm"


HEAT_SET_ARM: dict[str, Any] = {
    "id": ARM_INSTALL,
    "kind": "heat_set",
    "part": "arm_sub",
    "into": "LMP-0001",
    "interface": "IF-001",
    "verify_joint": "J-001",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "flush", "features": ["top_end", "boss_top_face"]},
}


DROP_ARM_BASE: dict[str, Any] = {
    "id": "drop_arm_base",
    "kind": "disassemble",
    "part": ARM_BASE,
    "into": "LMP-0001",
    "direction": [0, 0, 1],
}


def install_arm_by(install: dict[str, Any]) -> Callable[[dict[str, Any]], None]:
    """Replace the arm unit's `place_arm` with `install`."""

    def change(assembly: dict[str, Any]) -> None:
        assembly["operations"] = [
            install if step["id"] == ARM_INSTALL else step for step in assembly["operations"]
        ]

    return change


def drop_arm_base(*, before_install: bool) -> Callable[[dict[str, Any]], None]:
    """Disassemble the arm unit's base in its own sub-build before the install, or in the main build after it."""

    def change(assembly: dict[str, Any]) -> None:
        step = {**DROP_ARM_BASE, "sub_build": "arm_sub"} if before_install else dict(DROP_ARM_BASE)
        steps = assembly["operations"]
        at = next(index for index, item in enumerate(steps) if item["id"] == ARM_INSTALL)
        steps.insert(at if before_install else at + 1, step)

    return change


def errors_of(root: Path) -> list[Finding]:
    return [item for item in validate(root) if item.severity is Severity.error]


def found_by_validate(root: Path, code: str) -> list[tuple[Severity, str | None, str]]:
    """Each public-validate finding of `code` as (severity, subject, message)."""
    return [(item.severity, item.subject, item.message) for item in validate(root) if item.code == code]


def arm_pairs(root: Path) -> list[tuple[str, str, str]]:
    """`declared_interference` on the record's own assembly.yaml, as (step, part, into)."""
    document = yaml.safe_load((root / documents.ASSEMBLY.path).read_text(encoding="utf-8"))
    placed, _ = inventory(Assembly.model_validate(document), {})
    return [(pair.step, pair.part, pair.into) for pair in ops.declared_interference(document, placed)]


def test_validate_gives_base_absent_and_declared_interference_none_for_a_heat_set_install(
    lamp_arm: Path,
) -> None:
    """FR-024, FR-030 through the public validate: the arm unit installed by a heat_set is clean, then the unit's
    base is disassembled first and validate gives `assembly.sub_build_base_absent` at the install, while
    `declared_interference` gives that step no pair, and still gives the record's other heat_sets theirs."""
    others = [
        ("heat_set_head_bushing", "LMP-0009", "LMP-0004"),
        ("heat_set_socket_insert", "LMP-0010", "LMP-0004"),
        ("heat_set_base_bushing", "LMP-0008", "LMP-0001"),
    ]
    us4_record(lamp_arm)
    edit(lamp_arm, "assembly.yaml", install_arm_by(HEAT_SET_ARM))
    assert errors_of(lamp_arm) == []
    assert arm_pairs(lamp_arm) == [*others, (ARM_INSTALL, ARM_BASE, "LMP-0001")]
    edit(lamp_arm, "assembly.yaml", drop_arm_base(before_install=True))
    assert found_by_validate(lamp_arm, "assembly.sub_build_base_absent") == [
        (Severity.error, ARM_INSTALL, BASE_ABSENT_TEXT)
    ]
    assert arm_pairs(lamp_arm) == others


def test_validate_gives_base_absent_for_a_place_install(lamp_arm: Path) -> None:
    """FR-024 through the public validate: the arm unit installed by a place is clean, then its base is
    disassembled first and validate gives `assembly.sub_build_base_absent` at the place."""
    us4_record(lamp_arm)
    assert errors_of(lamp_arm) == []
    edit(lamp_arm, "assembly.yaml", drop_arm_base(before_install=True))
    assert found_by_validate(lamp_arm, "assembly.sub_build_base_absent") == [
        (Severity.error, ARM_INSTALL, BASE_ABSENT_TEXT)
    ]


def test_validate_gives_base_removed_for_the_base_of_an_installed_unit_with_members_present(
    lamp_arm: Path,
) -> None:
    """FR-024 through the public validate: the arm unit is installed and clean, then its base is disassembled while
    the unit's other parts are still on it, and validate gives `assembly.sub_build_base_removed` at that step."""
    us4_record(lamp_arm)
    assert errors_of(lamp_arm) == []
    edit(lamp_arm, "assembly.yaml", drop_arm_base(before_install=False))
    assert found_by_validate(lamp_arm, "assembly.sub_build_base_removed") == [
        (Severity.error, DROP_ARM_BASE["id"], BASE_REMOVED_TEXT)
    ]
