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

from pathlib import Path
from typing import Any

from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.guidelines import with_guideline_digests
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.evidence.view import view
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record

from ..test_existing_parts import edit
from .test_assembly_evidence import ACCESS, ORDER, PLACE, _add_steps, _assessed, _entries, _grow, _step
from .test_evidence import ledger_entry, write_ledger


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
