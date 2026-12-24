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
from benchhand_core.record.evidence.fingerprinting import values_base
from benchhand_core.record.evidence.guidelines import with_guideline_digests
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.evidence.view import view
from benchhand_core.record.rules import interfaces as interface_rules
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record

from ..test_existing_parts import MOUNT, edit, with_mount
from .test_assembly_evidence import (
    ACCESS,
    LEVELS,
    ORDER,
    PLACE,
    _add_steps,
    _assessed,
    _entries,
    _grow,
    _step,
)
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


# QA of spec 006 at a8ab92e3 (bhn-tbldj): the export projection held every step field, so a step edit that changes
# no placement, part or label staled the export. It now leaves out only the fields no export reads.


def _fasten_direction(data: Any) -> None:
    _step(data, "tighten_cap")["direction"] = [0, 1, 0]


def _retained_by_open(data: Any) -> None:
    _step(data, "seat_washer")["retained_by"] = {"status": "unknown", "reason": "the cap isn't chosen yet"}


@pytest.mark.parametrize("change", [_fasten_direction, _retained_by_open], ids=["direction", "retained_by"])
def test_a_step_field_no_export_reads_leaves_the_product_exports_fresh(
    built: tuple[Path, str], change: Any
) -> None:
    """A fasten's travel direction and a place's retaining steps move no occurrence and change no part or label. The
    product's shared fingerprints, which other families read, and those of evidence that names no family still
    change."""
    root, sha = built
    edit(root, "assembly.yaml", _add_steps)
    write_ledger(root, _export_entry(root, sha))
    ident = f"{EXPORTS}@product"
    before = _product_values(root)
    edit(root, "assembly.yaml", change)
    after = _product_values(root)
    assert after[0]["interface"] != before[0]["interface"]
    assert after[1]["interface"] != before[1]["interface"]
    assert _assessed(root)[ident] == ("pass", ["EV-001 cad_valid pass"])


def _product_values(root: Path) -> tuple[dict[str, str], dict[str, str]]:
    """The product's shared fingerprints, and those of product evidence that names no family."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    current = fp.with_cited_files(with_guideline_digests(view(record), built.guidelines), built.files)
    placed, _ = inventory(record.assembly, record.parts)
    shared = fp.subject_fingerprints(current, placed, built.current_geometry)["product"]
    return shared, fp.fingerprints(current, placed, {"product": True}, built.current_geometry)


def _move_ring_base(root: Path) -> None:
    """@ring-base, a product occurrence, moves 5 mm along x."""

    def change(data: Any) -> None:
        next(o for o in data["occurrences"] if o["id"] == "ring-base")["placement"]["translation_mm"][0] += 5

    edit(root, "assembly.yaml", change)


def _grow_cap(root: Path) -> None:
    _grow(root, "LMP-0006")


def _rename_cap(root: Path) -> None:
    edit(root, "parts/LMP-0006/part.yaml", lambda part: part.update(title="Cap screw, renamed"))


@pytest.mark.parametrize(
    ("change", "domains"),
    [(_move_ring_base, "interface, occurrences"), (_grow_cap, "geometry"), (_rename_cap, "occurrences")],
    ids=["placement", "geometry", "label"],
)
def test_a_placement_geometry_or_label_edit_still_stales_the_product_exports_with_steps(
    built: tuple[Path, str], change: Any, domains: str
) -> None:
    """With the fasten and place steps in the record, a shipped occurrence's placement, a shipped part's geometry
    and its label are still export inputs."""
    root, sha = built
    edit(root, "assembly.yaml", _add_steps)
    write_ledger(root, _export_entry(root, sha))
    ident = f"{EXPORTS}@product"
    assert _assessed(root)[ident] == ("pass", ["EV-001 cad_valid pass"])
    change(root)
    assert _assessed(root)[ident] == ("stale", [f"EV-001 relied on {domains} that changed"])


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


# The access fingerprints of tighten_cap verifying J-005, as origin/main (319cc5aaa) computes them on the lamp-arm
# record with `_verified_fasten`. A fix of an order rule that read a joint's parent must not move them: an old
# qualified access pass stays a pass (FR-028, spec 007).
ACCESS_FINGERPRINTS_BEFORE_THE_JOINT_PARENT_RULE = {
    "use_case": "6870640420413b8c96a65106baf041cea73e6d095b4cad7664cb5c583508aead",
    "load": "ce135910659c159a3a0ccc25b8f51cab9ba29f26d24d7fd95b27eedb31331768",
    "environment": "8a7c5363fcb28e05f9496e9b111a5243d02529879a7de1c370c1cc8a104df90a",
    "material": "83274e78862226a7db9dbf4ed0d775f0190c58ad7dbf239ae6929e972068d2d1",
    "condition": "1715cc16146b54c39a9e5eace28073e19eef755ee9e0ccf1c16b787ce974611a",
    "process": "e707f4c399e888c172f03149d58810bc01a5a4d7f1dcab7cb6227b22169fdb8e",
    "route": "1939466760ac4f9ebc530bf41d2dded524727065abd8565d99c9bc30c8839da5",
    "capability": "48b50bfe9e3d74841a46e5496e93c5288154024bc28e7e9d278af65f859b8202",
    "setup": "0d06b07bc64fbfb677e751a2a3509c76071758d2c321b7de5b45c92557a6cdf9",
    "orientation": "71a5f3ede8919f5ad83ab8abce7225c364ecdb8f87ee7921a883f8d4fe84b12a",
    "finish": "6c8e7e893a0517ac61ed2cb0e60ccdfd88ec60dd6528f9db682588b4486a9d35",
    "geometry": "2d7acd89d40e34b518944b1ba05de0d754bd561824cf3ccda26dfbcdac0cfaa9",
    "interface": "ffb5a1b8d62f0ee578438d5816538a39611140edc13071b53c81f326bde9e886",
    "criterion": "5f80eadd06e0df00d2450ac89055adce79c8ee0db6b1b58138095f513d1b4a40",
    "source": "8484303f9fc3f845fc1328cda8b8b4870dcc74e7e6cfe2a95b811edfcf4b4fa7",
}


def test_a_qualified_access_pass_stamped_before_the_joint_parent_rule_still_passes(
    built: tuple[Path, str],
) -> None:
    """The unit-joint parent rule is an order rule: the joint's parent is no input of the access check, so the
    ledger pass that origin/main stamped on a verified fasten stays `pass`, not `stale`."""
    root, sha = built
    edit(root, "assembly.yaml", _verified_fasten)
    write_ledger(
        root,
        ledger_entry(
            root,
            sha,
            id="EV-001",
            obligation=f"{ACCESS}@{TIGHTEN_CAP}",
            subject={"assembly_operation": "tighten_cap"},
            level=LEVELS[ACCESS],
            configuration={"version": "v1", "manifest_sha256": sha},
            fingerprints=ACCESS_FINGERPRINTS_BEFORE_THE_JOINT_PARENT_RULE,
        ),
    )
    assert _assessed(root)[f"{ACCESS}@{TIGHTEN_CAP}"] == (
        "pass",
        ["EV-001 geometrically_manufacturable pass"],
    )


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


# r1 review of #693 (bhn-mol-592.13): the order rule reads other steps beyond the ones a step names (what an earlier
# close encloses, the unit's steps still to come), so each step's order row holds the whole sequence; the access
# check reads how the planner resolved each reference the step names.

ELBOW_ORDER = f"{ORDER}@op:press_elbow_pin"
# A close of the upper link into the head that encloses the elbow pin, LMP-0006, which press_elbow_pin presses: that
# step names it only in `closes`, and the close names none of that step's parts otherwise.
CLOSE_ELBOW = {
    "id": "close_elbow",
    "kind": "close",
    "part": "LMP-0003",
    "into": "LMP-0004",
    "closes": ["LMP-0006"],
}


def _close_after_elbow(data: Any) -> None:
    """close_elbow comes after ring_elbow, before press_head_pin presses into the upper link it installs."""
    steps = data["operations"]
    steps.insert(steps.index(_step(data, "ring_elbow")) + 1, CLOSE_ELBOW)


def _move_before(moved: str, anchor: str) -> Any:
    def change(data: Any) -> None:
        steps = data["operations"]
        step = steps.pop(steps.index(_step(data, moved)))
        steps.insert(steps.index(_step(data, anchor)), step)

    return change


def test_a_close_moved_ahead_of_the_step_whose_part_it_encloses_stales_that_steps_order_evidence(
    built: tuple[Path, str],
) -> None:
    """Only close_elbow moves: press_elbow_pin's entry, its parts and its joint are as they were, but its pin is
    now enclosed before it is pressed (`assembly.closed_before_install`)."""
    root, sha = built
    edit(root, "assembly.yaml", _close_after_elbow)
    _entries(root, sha, (ORDER, "op:press_elbow_pin"))
    assert _assessed(root)[ELBOW_ORDER] == ("pass", ["EV-001 process_planned pass"])
    edit(root, "assembly.yaml", _move_before("close_elbow", "press_elbow_pin"))
    assert _assessed(root)[ELBOW_ORDER] == ("stale", ["EV-001 relied on interface that changed"])


# An inspection of the lower link in arm_sub's sub-build, between the bench and the unit's install.
INSPECT_ARM = {
    "id": "inspect_arm",
    "kind": "inspect",
    "part": "LMP-0002",
    "sub_build": "arm_sub",
    "acceptance": {"kind": "seated", "features": ["boss_face", "link_face"]},
}


def test_a_bench_step_moved_after_its_unit_install_stales_the_installs_order_evidence(
    built: tuple[Path, str],
) -> None:
    """Only inspect_arm moves: fasten_arm's entry, its joint, the joint's child and the unit's base are as they were,
    but the unit now goes in before one of its own steps (`assembly.sub_build_unfinished`)."""
    root, sha = built
    edit(root, "assembly.yaml", lambda data: data["operations"].extend([BENCH_ARM, INSPECT_ARM, FASTEN_ARM]))
    _entries(root, sha, (ORDER, "op:fasten_arm"))
    ident = f"{ORDER}@op:fasten_arm"
    assert _assessed(root)[ident] == ("pass", ["EV-001 process_planned pass"])
    edit(root, "assembly.yaml", _move_after("inspect_arm", "fasten_arm"))
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on interface that changed"])


def _material(value: str) -> Any:
    return lambda part: part.update(material=value)


def test_a_part_material_edit_leaves_every_order_row_fresh_and_a_reorder_anywhere_stales_every_one(
    built: tuple[Path, str],
) -> None:
    """The material of the socket insert, LMP-0010, a part of neither step, is no input of the order rule. Moving
    heat_set_head_bushing, which neither step names and which crosses neither, still stales both: each order row
    holds the whole sequence. (A step's own parts' values are in its row: their material stales it.)"""
    root, sha = built
    _entries(root, sha, (ORDER, "op:press_elbow_pin"), (ORDER, "op:ring_elbow"))
    ids = (ELBOW_ORDER, f"{ORDER}@op:ring_elbow")
    edit(root, "parts/LMP-0010/part.yaml", _material("Brass CW614N, renamed"))
    found = _assessed(root)
    assert (found[ids[0]], found[ids[1]]) == (
        ("pass", ["EV-001 process_planned pass"]),
        ("pass", ["EV-002 process_planned pass"]),
    )
    edit(root, "assembly.yaml", _move_after("heat_set_head_bushing", "heat_set_socket_insert"))
    found = _assessed(root)
    assert (found[ids[0]], found[ids[1]]) == (
        ("stale", ["EV-001 relied on interface that changed"]),
        ("stale", ["EV-002 relied on interface that changed"]),
    )


# A bench sub-build of its own subassembly spare_sub, benched on a spare ring, that nothing installs: its members are
# no obstacle of any main-build step.
SPARE_SUB = {"id": "spare_sub", "title": "Spares", "occurrences": ["@spare-ring"]}
BENCH_SPARE = {"id": "bench_spare", "kind": "bench", "part": "@spare-ring", "sub_build": "spare_sub"}


def _with_spares(data: Any) -> None:
    """close_elbow after ring_elbow; the elbow pin is the explicit occurrence elbow-pin, which every other step and
    joint names by its id, so only close_elbow names it by its bare PN."""
    _close_after_elbow(data)
    arm = next(group for group in data["subassemblies"] if group["id"] == "arm_sub")
    arm["parts"].remove("LMP-0006")
    arm["occurrences"].append("@elbow-pin")
    data["occurrences"] += [{"id": "elbow-pin", "PN": "LMP-0006"}, {"id": "spare-ring", "PN": "LMP-0011"}]
    _step(data, "press_elbow_pin")["part"] = "@elbow-pin"
    _step(data, "ring_elbow")["into"] = "@elbow-pin"
    _joint(data, "J-005")["child"] = "@elbow-pin"
    _joint(data, "J-011")["parent"] = "@elbow-pin"
    data["subassemblies"].append(SPARE_SUB)
    data["operations"].append(BENCH_SPARE)


def _spare_pin(data: Any) -> None:
    """A second occurrence of LMP-0006 in spare_sub: close_elbow's bare `closes: [LMP-0006]` is now ambiguous."""
    data["occurrences"].append({"id": "spare-pin", "PN": "LMP-0006"})
    next(group for group in data["subassemblies"] if group["id"] == "spare_sub")["occurrences"].append(
        "@spare-pin"
    )


def test_a_closes_target_made_ambiguous_by_an_occurrence_in_another_build_stales_the_steps_access_evidence(
    built: tuple[Path, str],
) -> None:
    """close_elbow's part, receiver and obstacles are as they were: the new occurrence is a member of spare_sub's
    sub-build. Its `closes` target now names two occurrences, so the planner marks its access unknown."""
    root, sha = built
    edit(root, "parts/LMP-0006/part.yaml", _frame("part_local"))  # a part placed twice is modelled part_local
    edit(root, "assembly.yaml", _with_spares)
    _entries(root, sha, (ACCESS, "op:close_elbow"))
    ident = f"{ACCESS}@op:close_elbow"
    assert _assessed(root)[ident] == ("pass", ["EV-001 geometrically_manufacturable pass"])
    edit(root, "assembly.yaml", _spare_pin)
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on geometry that changed"])


def test_each_joint_is_projected_once_per_view_and_the_joints_indexed_once(
    built: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """J-001 is verified by ring_base and by fasten_arm, a joining unit install whose order and access rows both read
    it, and is a subject of its own; every joint is formed once in one view, and the joint list is scanned once."""
    root, _ = built
    edit(root, "assembly.yaml", lambda data: data["operations"].extend([BENCH_ARM, FASTEN_ARM]))
    record = load_record(root)
    built_version = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    current = fp.with_cited_files(
        with_guideline_digests(view(record), built_version.guidelines), built_version.files
    )
    placed, _ = inventory(record.assembly, record.parts)
    formed: list[str] = []
    indexed: list[object] = []
    real_inputs, real_index = fp._Values._joint_inputs, values_base._index_joints

    def inputs(self: fp._Values, key: str) -> dict[str, Any]:
        formed.append(key)
        return real_inputs(self, key)

    def index(assembly: Any) -> dict[str, list[Any]]:
        indexed.append(assembly)
        return real_index(assembly)

    monkeypatch.setattr(fp._Values, "_joint_inputs", inputs)
    monkeypatch.setattr(values_base, "_index_joints", index)
    shared = fp.FingerprintView(current, placed, built_version.current_geometry)
    fp.subject_fingerprints(current, placed, built_version.current_geometry, shared)
    fp.access_fingerprints(current, placed, built_version.current_geometry, shared)
    fp.item_subject_fingerprints(current, placed, built_version.current_geometry, shared)
    assert sorted(formed) == [f"joint:J-{n:03d}" for n in range(1, 13)]
    assert len(indexed) == 1


# bhn-fmpgk (#693 final round): two inputs of the checkers the rows hashed through a different reading.

# arm_sub's unit, benched on the ring occurrence and fastened into LMP-0001; `verify_joint` J-010 has that ring as its child.
BENCH_RING = {"id": "bench_ring", "kind": "bench", "part": "@ring-base", "sub_build": "arm_sub"}
FASTEN_RING = {**FASTEN_ARM, "id": "fasten_ring"}


def _ring_unit(*, joint: bool) -> Any:
    def change(data: Any) -> None:
        fasten = dict(FASTEN_RING) if joint else {k: v for k, v in FASTEN_RING.items() if k != "verify_joint"}
        if joint:
            fasten["verify_joint"] = "J-010"
        data["operations"].extend([BENCH_RING, fasten])

    return change


def _bare_ring(data: Any) -> None:
    _step(data, "bench_ring")["part"] = "ring-base"


@pytest.mark.parametrize("joint", [False, True], ids=["unit install", "unit install verifying a joint"])
def test_a_bench_part_that_stops_resolving_stales_the_access_evidence_of_the_unit_install(
    built: tuple[Path, str], joint: bool
) -> None:
    """`@ring-base` to the bare `ring-base` leaves the bench step's part and the build's base as they were, but the
    access check no longer resolves the unit's base (`unresolved_part`)."""
    root, sha = built
    edit(root, "assembly.yaml", _ring_unit(joint=joint))
    _entries(root, sha, (ACCESS, "op:fasten_ring"))
    ident = f"{ACCESS}@op:fasten_ring"
    assert _assessed(root)[ident] == ("pass", ["EV-001 geometrically_manufacturable pass"])
    edit(root, "assembly.yaml", _bare_ring)
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on geometry that changed"])


# GPT delta review of #693: the contract allows a repeated interface id, and the order rule reads the first one.

# seat_washer places LMP-0007; IF-003 joins upper_link and head, words that name no occurrence, so the interface
# may join it. A repeated IF-003 inserted before it joins two other parts, and the rule then refuses the step.


def _cite_interface(data: Any) -> None:
    _add_steps(data)
    _step(data, "seat_washer")["interface"] = "IF-003"


def _repeat_interface_first(data: Any) -> None:
    interfaces = data["interfaces"]
    first = next(item for item in interfaces if item["id"] == "IF-003")
    interfaces.insert(0, {**first, "from": "LMP-0001", "to": "LMP-0002"})


def test_a_repeated_interface_id_inserted_before_the_cited_one_stales_the_places_order_evidence(
    built: tuple[Path, str],
) -> None:
    root, sha = built
    edit(root, "assembly.yaml", _cite_interface)
    _entries(root, sha, (ORDER, PLACE))
    ident = f"{ORDER}@{PLACE}"
    assert _assessed(root)[ident] == ("pass", ["EV-001 process_planned pass"])
    edit(root, "interfaces.yaml", _repeat_interface_first)
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on interface that changed"])


# bhn-3rq2n: the order row hashes the cited interface's `from`, `to` and `pair`, nothing else of the entry.


def _edit_first_interface(**changes: Any) -> Any:
    def change(data: Any) -> None:
        first = next(item for item in data["interfaces"] if item["id"] == "IF-003")
        first.update(changes)

    return change


def _as_clearance_interface(pair: list[str]) -> Any:
    """IF-003 as a valid clearance requirement on `pair`: the type and `min_clearance_mm` the contract asks of a pair."""

    def change(data: Any) -> None:
        first = next(item for item in data["interfaces"] if item["id"] == "IF-003")
        first.update(type="clearance", min_clearance_mm=1, pair=pair)

    return change


def test_a_description_only_edit_of_the_cited_interface_keeps_the_places_order_evidence(
    built: tuple[Path, str],
) -> None:
    root, sha = built
    edit(root, "assembly.yaml", _cite_interface)
    _entries(root, sha, (ORDER, PLACE))
    ident = f"{ORDER}@{PLACE}"
    assert _assessed(root)[ident] == ("pass", ["EV-001 process_planned pass"])
    edit(root, "interfaces.yaml", _edit_first_interface(description="reworded, the ends are the same"))
    assert _assessed(root)[ident] == ("pass", ["EV-001 process_planned pass"])


@pytest.mark.parametrize(
    ("end", "value"),
    [("from", "LMP-0001"), ("to", "LMP-0001")],
    ids=["from", "to"],
)
def test_an_end_edit_of_the_cited_interface_stales_the_places_order_evidence(
    built: tuple[Path, str], end: str, value: Any
) -> None:
    root, sha = built
    edit(root, "assembly.yaml", _cite_interface)
    _entries(root, sha, (ORDER, PLACE))
    ident = f"{ORDER}@{PLACE}"
    assert _assessed(root)[ident] == ("pass", ["EV-001 process_planned pass"])
    edit(root, "interfaces.yaml", _edit_first_interface(**{end: value}))
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on interface that changed"])


def test_a_pair_only_edit_of_the_cited_interface_stales_the_places_order_evidence(
    built: tuple[Path, str],
) -> None:
    """IF-003 is a valid clearance interface before and after: only `pair` changes. Neither pair names an occurrence
    a step operates, so the interface reaches the order row through the projection alone, not through a member's
    inputs."""
    root, sha = built
    edit(root, "assembly.yaml", _cite_interface)
    edit(root, "interfaces.yaml", _as_clearance_interface(["@ring-base", "@ring-elbow"]))
    _entries(root, sha, (ORDER, PLACE))
    ident = f"{ORDER}@{PLACE}"
    assert _assessed(root)[ident] == ("pass", ["EV-001 process_planned pass"])
    edit(root, "interfaces.yaml", _edit_first_interface(pair=["@ring-base", "@ring-head"]))
    record = load_record(root)
    assert interface_rules.check(record.interfaces, inventory(record.assembly, record.parts)[0]) == []
    assert _assessed(root)[ident] == ("stale", ["EV-001 relied on interface that changed"])
