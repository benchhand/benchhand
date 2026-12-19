# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The resolved inputs behind three gate credits (spec 006 verify review, bhn-mol-592.8): a step's access evidence
relies on the composed poses of the occurrences its access check places and on a unit's members, a place step's
order evidence on which of its retainers record order accepts (FR-018), and the product's export evidence on each
part's grouping, labels and frame. Each edit below changes only that input, and turns a qualified pass stale.

Each test runs the production path: it edits the lamp-arm record, writes ledger evidence with the fingerprints a
producer records for its family, and assesses the built version against the record as it stands now."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.guidelines import with_guideline_digests
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.evidence.view import view
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record

from ..test_existing_parts import MOUNT, edit, with_mount
from .test_assembly_evidence import ACCESS, ORDER, PLACE, _add_steps, _assessed, _entries, _grow, _step
from .test_evidence import ledger_entry, write_ledger
from .test_item_subjects import _write_bytes


def _subassembly(data: Any, ident: str) -> dict[str, Any]:
    return next(group for group in data["subassemblies"] if group["id"] == ident)


def _nest_ring(data: Any) -> None:
    """@ring-base moves from arm_sub into its own subassembly ring_sub, a child of arm_sub, at the identity."""
    _subassembly(data, "arm_sub")["occurrences"].remove("@ring-base")
    data["subassemblies"].append(
        {"id": "ring_sub", "title": "The base ring", "parent": "arm_sub", "occurrences": ["@ring-base"]}
    )


def test_moving_only_the_operated_occurrences_parent_subassembly_stales_the_steps_access_evidence(
    built: tuple[Path, str],
) -> None:
    """ring_base operates @ring-base, which ring_sub holds: placing ring_sub moves the ring's composed placement
    (FR-012), and no part, step or occurrence entry changes. The step's order evidence reads no placement."""
    root, sha = built
    edit(root, "assembly.yaml", _nest_ring)
    _entries(root, sha, (ORDER, "op:ring_base"), (ACCESS, "op:ring_base"))
    ids = (f"{ORDER}@op:ring_base", f"{ACCESS}@op:ring_base")
    assert _assessed(root)[ids[1]] == ("pass", ["EV-002 geometrically_manufacturable pass"])
    placed = {"translation_mm": [0, 0, 5]}
    edit(root, "assembly.yaml", lambda data: _subassembly(data, "ring_sub").update(placement=placed))
    found = _assessed(root)
    assert found[ids[0]] == ("pass", ["EV-001 process_planned pass"])
    assert found[ids[1]] == ("stale", ["EV-002 relied on geometry that changed"])


# A sub-build of arm_sub, benched on LMP-0002, whose unit a place step installs into LMP-0001. LMP-0004 is a member
# of the unit that no step names.
BENCH_ARM = {"id": "bench_arm", "kind": "bench", "part": "LMP-0002", "sub_build": "arm_sub"}
PLACE_ARM = {
    "id": "place_arm",
    "kind": "place",
    "part": "arm_sub",
    "into": "LMP-0001",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "seated", "features": ["boss_face", "link_face"]},
    "retained_by": {"status": "unknown", "reason": "the clip isn't chosen yet"},
}


def test_a_unit_members_geometry_stales_the_access_evidence_of_the_step_that_installs_the_unit(
    built: tuple[Path, str],
) -> None:
    root, sha = built
    edit(root, "assembly.yaml", lambda data: data["operations"].extend([BENCH_ARM, PLACE_ARM]))
    _entries(root, sha, (ACCESS, "op:place_arm"))
    ident = f"{ACCESS}@op:place_arm"
    assert _assessed(root)[ident] == ("pass", ["EV-001 geometrically_manufacturable pass"])
    _grow(root, "LMP-0004")
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on geometry that changed"])


def _retainer_first(data: Any) -> None:
    """tighten_cap, which retains seat_washer, moves to just before it: FR-018 no longer accepts it."""
    steps = data["operations"]
    steps.insert(steps.index(_step(data, "seat_washer")), steps.pop(steps.index(_step(data, "tighten_cap"))))


def test_moving_a_retainer_before_its_place_stales_the_places_order_evidence(built: tuple[Path, str]) -> None:
    root, sha = built
    edit(root, "assembly.yaml", _add_steps)
    _entries(root, sha, (ORDER, PLACE))
    ident = f"{ORDER}@{PLACE}"
    assert _assessed(root)[ident] == ("pass", ["EV-001 process_planned pass"])
    edit(root, "assembly.yaml", _retainer_first)
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on interface that changed"])


def test_moving_a_retainer_within_its_accepted_window_leaves_the_places_order_evidence_fresh(
    built: tuple[Path, str],
) -> None:
    """The retainer stays a later step of the place's build: record order still accepts it."""
    root, sha = built
    edit(root, "assembly.yaml", _add_steps)
    _entries(root, sha, (ORDER, PLACE))
    edit(root, "assembly.yaml", lambda data: data["operations"].insert(-1, data["operations"].pop(0)))
    assert _assessed(root)[f"{ORDER}@{PLACE}"] == ("pass", ["EV-001 process_planned pass"])


EXPORTS = "cad.product_exports"


def _export_entry(root: Path, sha: str) -> dict[str, Any]:
    """A qualified pass of cad.product_exports@product with the fingerprints a producer records for the family."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    current = fp.with_cited_files(with_guideline_digests(view(record), built.guidelines), built.files)
    placed, _ = inventory(record.assembly, record.parts)
    subject = {"product": True}
    found = fp.fingerprints(current, placed, subject, built.current_geometry, EXPORTS)
    return ledger_entry(root, sha, obligation=f"{EXPORTS}@product", subject=subject, fingerprints=found)


def _purchased(value: str) -> Any:
    return lambda data: data.update(purchased_class=value)


def test_a_purchased_class_only_edit_stales_the_product_exports(built: tuple[Path, str]) -> None:
    """roles.py groups a bought part under its purchased class in the product tree: the export's grouping."""
    root, sha = built
    edit(root, "parts/LMP-0011/part.yaml", _purchased("retaining"))
    write_ledger(root, _export_entry(root, sha))
    ident = f"{EXPORTS}@product"
    assert _assessed(root)[ident] == ("pass", ["EV-001 cad_valid pass"])
    edit(root, "parts/LMP-0011/part.yaml", _purchased("fasteners"))
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on occurrences that changed"])


def test_a_title_or_model_frame_only_edit_stales_the_product_exports(built: tuple[Path, str]) -> None:
    root, sha = built
    write_ledger(root, _export_entry(root, sha))
    ident = f"{EXPORTS}@product"
    edit(root, "parts/LMP-0004/part.yaml", lambda data: data.update(title="Lamp head shell"))
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on occurrences that changed"])
    edit(root, "parts/LMP-0004/part.yaml", lambda data: data.update(title="Lamp head housing"))
    assert _assessed(root)[ident] == ("pass", ["EV-001 cad_valid pass"])
    edit(root, "parts/LMP-0004/part.yaml", lambda data: data.update(model_frame="part_local"))
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on occurrences that changed"])


# r1 review of #686 (bhn-mol-592.8): a bought part's STEP, existing equipment outside a sub-build's subassembly and
# the effective value of a defaulted field.

RING_BASE = "op:ring_base"
RING_ACCESS = f"{ACCESS}@{RING_BASE}"


def _step_file(root: Path, pn: str, data: bytes) -> None:
    """`pn` gets a bought STEP: a committed artifact whose declared sha256 is that of `data`, written now."""
    rel = f"parts/{pn}/sources/model.step"
    step = {"origin": "supplier", "sha256": _write_bytes(root, rel, data), "artifact": rel}
    edit(root, f"parts/{pn}/part.yaml", lambda part: part.update(bought_geometry={"step": step}))


def _rewrite_step(root: Path, pn: str, data: bytes) -> None:
    """The STEP of `pn` gets new bytes; the record still declares the old sha256."""
    _write_bytes(root, f"parts/{pn}/sources/model.step", data)


@pytest.mark.parametrize(
    "pn",
    [
        "LMP-0010",  # an obstacle: the heat-set insert is in place when the ring goes on
        "LMP-0011",  # the operated occurrence's part: the ring itself
    ],
)
def test_a_bought_parts_step_bytes_stale_the_access_evidence_of_a_step_that_places_it(
    built: tuple[Path, str], pn: str
) -> None:
    """The access check places a bought part by its STEP, so the STEP's bytes are in the access projection of every
    step that places it, as read: no record edit, only the file changes."""
    root, sha = built
    _step_file(root, pn, b"ISO-10303-21; A\n")
    _entries(root, sha, (ORDER, RING_BASE), (ACCESS, RING_BASE))
    assert _assessed(root)[RING_ACCESS] == ("pass", ["EV-002 geometrically_manufacturable pass"])
    _rewrite_step(root, pn, b"ISO-10303-21; B\n")
    found = _assessed(root)
    assert found[f"{ORDER}@{RING_BASE}"] == ("pass", ["EV-001 process_planned pass"])
    assert found[RING_ACCESS] == ("stale", ["EV-002 relied on geometry that changed"])


def test_a_bought_parts_step_bytes_stale_the_product_exports(built: tuple[Path, str]) -> None:
    """A product export writes each bought part as its STEP."""
    root, sha = built
    _step_file(root, "LMP-0010", b"ISO-10303-21; A\n")
    write_ledger(root, _export_entry(root, sha))
    ident = f"{EXPORTS}@product"
    assert _assessed(root)[ident] == ("pass", ["EV-001 cad_valid pass"])
    _rewrite_step(root, "LMP-0010", b"ISO-10303-21; B\n")
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on geometry that changed"])


def _bench_arm_with_pin(data: Any) -> None:
    """arm_sub becomes a bench sub-build on LMP-0002 whose first own step presses the base pin; place_arm installs
    the unit. MOUNT, existing equipment in base_sub, is outside the sub-build's subassembly."""
    data["operations"].insert(0, BENCH_ARM)
    _step(data, "press_base_pin")["sub_build"] = "arm_sub"
    data["operations"].append(PLACE_ARM)


def _mount_depth(upper: int) -> Any:
    def change(part: Any) -> None:
        part["existing"]["dimensions"]["value"]["upper"] = upper

    return change


def test_existing_equipment_outside_the_bench_subassembly_is_an_obstacle_of_the_sub_builds_access_evidence(
    built: tuple[Path, str],
) -> None:
    """FR-007: existing equipment is in place from the start of every build, a sub-build's included, as validate
    walks it. A step of arm_sub's sub-build has MOUNT as an obstacle, so a change to MOUNT's geometry stales its
    access evidence."""
    root, sha = built
    with_mount(root)
    edit(root, "assembly.yaml", _bench_arm_with_pin)
    _entries(root, sha, (ACCESS, "op:press_base_pin"))
    ident = f"{ACCESS}@op:press_base_pin"
    assert _assessed(root)[ident] == ("pass", ["EV-001 geometrically_manufacturable pass"])
    edit(root, f"parts/{MOUNT}/part.yaml", _mount_depth(45))
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on geometry that changed"])


def _frame(value: str) -> Any:
    return lambda part: part.update(model_frame=value)


def test_an_explicit_default_model_frame_leaves_the_access_evidence_fresh_and_another_frame_stales_it(
    built: tuple[Path, str],
) -> None:
    """LMP-0004, in place when the ring goes on, states no model_frame: it is modelled in assembly_zero, so stating
    that frame changes nothing the access check places; part_local does."""
    root, sha = built
    _entries(root, sha, (ACCESS, RING_BASE))
    edit(root, "parts/LMP-0004/part.yaml", _frame("assembly_zero"))
    assert _assessed(root)[RING_ACCESS] == ("pass", ["EV-001 geometrically_manufacturable pass"])
    edit(root, "parts/LMP-0004/part.yaml", _frame("part_local"))
    assert _assessed(root)[RING_ACCESS] == ("stale", ["EV-001 relied on geometry that changed"])


@pytest.mark.parametrize(
    ("pn", "change"),
    [
        ("LMP-0004", _frame("assembly_zero")),  # a part with no model_frame is modelled in assembly_zero
        ("LMP-0005", _purchased("other")),  # a bought part with no purchased_class is grouped under other
    ],
)
def test_an_explicit_default_leaves_the_product_exports_fresh(
    built: tuple[Path, str], pn: str, change: Any
) -> None:
    root, sha = built
    write_ledger(root, _export_entry(root, sha))
    edit(root, f"parts/{pn}/part.yaml", change)
    assert _assessed(root)[f"{EXPORTS}@product"] == ("pass", ["EV-001 cad_valid pass"])


def test_a_context_parts_title_leaves_the_product_exports_fresh(built: tuple[Path, str]) -> None:
    """MOUNT is existing equipment, a context occurrence: no product export ships it, so its label is no input of
    the export. A shipped part's title is (`test_a_title_or_model_frame_only_edit_stales_the_product_exports`)."""
    root, sha = built
    with_mount(root)
    write_ledger(root, _export_entry(root, sha))
    ident = f"{EXPORTS}@product"
    assert _assessed(root)[ident] == ("pass", ["EV-001 cad_valid pass"])
    edit(root, f"parts/{MOUNT}/part.yaml", lambda part: part.update(title="Desk clamp, renamed"))
    assert _assessed(root)[ident] == ("pass", ["EV-001 cad_valid pass"])


def _occurrences_of(root: Path, pn: str) -> str:
    record = load_record(root)
    placed, _ = inventory(record.assembly, record.parts)
    return fp.subject_fingerprints(view(record), placed, {})[pn]["occurrences"]


def test_an_explicit_default_model_frame_leaves_a_made_parts_occurrences_fingerprint_as_it_was(
    built: tuple[Path, str],
) -> None:
    """LMP-0004 is made and states no model_frame: stating assembly_zero changes nothing a cad.* check of the part
    reads of its occurrences, and part_local does."""
    root, _ = built
    before = _occurrences_of(root, "LMP-0004")
    edit(root, "parts/LMP-0004/part.yaml", _frame("assembly_zero"))
    assert _occurrences_of(root, "LMP-0004") == before
    edit(root, "parts/LMP-0004/part.yaml", _frame("part_local"))
    assert _occurrences_of(root, "LMP-0004") != before


# r6p review of spec 006 at 4be6c85a (bhn-mol-592.13): the order rule reads where each predecessor stands (FR-014) and
# the joint a unit install verifies (FR-024); the access check reads the joint a fasten verifies, its axis (FR-028).

RING_ORDER = f"{ORDER}@{RING_BASE}"


def _after_socket_insert(data: Any) -> None:
    """ring_base names heat_set_socket_insert, a step on LMP-0010 and LMP-0004 that no part of ring_base names, as
    its predecessor."""
    _step(data, "ring_base")["predecessors"] = ["heat_set_socket_insert"]


def _move_after(moved: str, anchor: str) -> Any:
    def change(data: Any) -> None:
        steps = data["operations"]
        step = steps.pop(steps.index(_step(data, moved)))
        steps.insert(steps.index(_step(data, anchor)) + 1, step)

    return change


def test_an_unrelated_predecessor_moved_past_the_step_stales_its_order_evidence(
    built: tuple[Path, str],
) -> None:
    """Only heat_set_socket_insert moves: ring_base's own entry and its parts' are as they were, but its predecessor
    now comes after it, so the order rule fails it."""
    root, sha = built
    edit(root, "assembly.yaml", _after_socket_insert)
    _entries(root, sha, (ORDER, RING_BASE))
    assert _assessed(root)[RING_ORDER] == ("pass", ["EV-001 process_planned pass"])
    edit(root, "assembly.yaml", _move_after("heat_set_socket_insert", "ring_base"))
    assert _assessed(root)[RING_ORDER] == ("stale", ["EV-001 relied on interface that changed"])


def test_a_predecessor_moved_but_still_before_the_step_leaves_its_order_evidence_fresh(
    built: tuple[Path, str],
) -> None:
    root, sha = built
    edit(root, "assembly.yaml", _after_socket_insert)
    _entries(root, sha, (ORDER, RING_BASE))
    edit(root, "assembly.yaml", _move_after("heat_set_socket_insert", "press_base_pin"))
    assert _assessed(root)[RING_ORDER] == ("pass", ["EV-001 process_planned pass"])


def _joint(data: Any, ident: str) -> dict[str, Any]:
    return next(joint for joint in data["joints"] if joint["id"] == ident)


def _joint_field(ident: str, **values: Any) -> Any:
    return lambda data: _joint(data, ident).update(values)


# arm_sub's unit, benched on LMP-0002, fastened into LMP-0001 through J-001, whose child LMP-0002 is the unit's base.
FASTEN_ARM = {
    "id": "fasten_arm",
    "kind": "fasten",
    "part": "arm_sub",
    "into": "LMP-0001",
    "direction": [0, 0, -1],
    "acceptance": {"kind": "seated", "features": ["boss_face", "link_face"]},
    "verify_joint": "J-001",
}


def test_an_edit_to_the_joint_a_unit_install_verifies_stales_its_order_evidence(
    built: tuple[Path, str],
) -> None:
    """FR-024: the order rule checks that the joint's child is the unit's base. Only the joint record changes."""
    root, sha = built
    edit(root, "assembly.yaml", lambda data: data["operations"].extend([BENCH_ARM, FASTEN_ARM]))
    _entries(root, sha, (ORDER, "op:fasten_arm"))
    ident = f"{ORDER}@op:fasten_arm"
    assert _assessed(root)[ident] == ("pass", ["EV-001 process_planned pass"])
    edit(root, "assembly.yaml", _joint_field("J-001", child="LMP-0003"))
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on interface that changed"])


# tighten_cap fastens LMP-0006 into LMP-0002 and verifies J-005 (parent LMP-0002, child LMP-0006).
TIGHTEN_CAP = "op:tighten_cap"


def _verified_fasten(data: Any) -> None:
    _add_steps(data)
    _step(data, "tighten_cap")["verify_joint"] = "J-005"


def test_an_axis_only_edit_to_the_joint_a_fasten_verifies_stales_its_access_evidence(
    built: tuple[Path, str],
) -> None:
    """FR-028: the access check tests the fasten's direction against the joint axis."""
    root, sha = built
    edit(root, "assembly.yaml", _verified_fasten)
    _entries(root, sha, (ACCESS, TIGHTEN_CAP))
    ident = f"{ACCESS}@{TIGHTEN_CAP}"
    assert _assessed(root)[ident] == ("pass", ["EV-001 geometrically_manufacturable pass"])
    edit(root, "assembly.yaml", _joint_field("J-005", axis=[1, 0, 0]))
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on geometry that changed"])


def test_an_edit_to_a_joint_no_step_verifies_leaves_the_order_and_access_evidence_fresh(
    built: tuple[Path, str],
) -> None:
    """J-007 holds the base bushing: neither ring_base, with its predecessor, nor tighten_cap, with its joint,
    reads it."""
    root, sha = built
    edit(root, "assembly.yaml", _after_socket_insert)
    edit(root, "assembly.yaml", _verified_fasten)
    _entries(root, sha, (ORDER, RING_BASE), (ORDER, TIGHTEN_CAP), (ACCESS, TIGHTEN_CAP))
    edit(root, "assembly.yaml", _joint_field("J-007", axis=[1, 0, 0], origin=[0, 0, 41]))
    found = _assessed(root)
    assert found[RING_ORDER] == ("pass", ["EV-001 process_planned pass"])
    assert found[f"{ORDER}@{TIGHTEN_CAP}"] == ("pass", ["EV-002 process_planned pass"])
    assert found[f"{ACCESS}@{TIGHTEN_CAP}"] == ("pass", ["EV-003 geometrically_manufacturable pass"])


# GPT delta review of #686 (bhn-8emsn): a product export writes only product and kit occurrences (FR-035), so the STEP
# of a bought part that is only tooling is no input of it.

JIG = "LMP-0088"


def _with_jig(root: Path) -> None:
    """JIG, a bought drill jig (a copy of the heat-set insert's part record), placed once in base_sub as tooling."""
    shutil.copytree(root / "design/parts/LMP-0010", root / f"design/parts/{JIG}")
    edit(root, f"parts/{JIG}/part.yaml", lambda part: part.update(PN=JIG, title="Drill jig"))

    def place(data: Any) -> None:
        data["occurrences"].append({"id": "jig", "PN": JIG, "role": "tooling"})
        _subassembly(data, "base_sub").setdefault("occurrences", []).append("@jig")

    edit(root, "assembly.yaml", place)


def test_a_tooling_only_parts_step_bytes_leave_the_product_exports_fresh(built: tuple[Path, str]) -> None:
    root, sha = built
    _with_jig(root)
    _step_file(root, JIG, b"ISO-10303-21; A\n")
    write_ledger(root, _export_entry(root, sha))
    ident = f"{EXPORTS}@product"
    assert _assessed(root)[ident] == ("pass", ["EV-001 cad_valid pass"])
    _rewrite_step(root, JIG, b"ISO-10303-21; B\n")
    assert _assessed(root)[ident] == ("pass", ["EV-001 cad_valid pass"])


def _export_geometry(root: Path, placed: bool) -> str:
    """The product's export geometry fingerprint, with the record's inventory or, when `placed` is False, none."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    current = fp.with_cited_files(view(record), built.files)
    found = inventory(record.assembly, record.parts)[0] if placed else None
    return fp.fingerprints(current, found, {"product": True}, built.current_geometry, EXPORTS)["geometry"]


def test_a_tooling_only_parts_step_stays_in_the_product_exports_when_occurrences_dont_resolve(
    built: tuple[Path, str],
) -> None:
    """With no inventory no occurrence's role resolves, so every part's STEP is an input (fail closed)."""
    root, _ = built
    _with_jig(root)
    _step_file(root, JIG, b"ISO-10303-21; A\n")
    before = {placed: _export_geometry(root, placed) for placed in (True, False)}
    _rewrite_step(root, JIG, b"ISO-10303-21; B\n")
    after = {placed: _export_geometry(root, placed) for placed in (True, False)}
    assert after[True] == before[True]
    assert after[False] != before[False]
