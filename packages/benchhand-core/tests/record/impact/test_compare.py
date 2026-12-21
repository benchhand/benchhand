# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What a change between two record states affects: `compare(before, after)` and its `flow.impact` payload (spec
013 FR-019 to FR-025, FR-030, FR-031, FR-056, FR-057, FR-070, FR-076; research R6).

Each test reads the lamp-arm record (converted to record_version 3) as a side, edits it on disk as a user would,
reads it again and compares the two. Every comparison checks that the project tree is byte-identical after the
side reads and the comparison (FR-030, SC-005).

Ported from the prototype's `test_impact.py` (reference_commit 412b5d9) onto the lamp-arm record, under the
prototype's names. The prototype compared a synthetic TST record; where the lamp arm owes no obligation of a
family the prototype named (it records no loads or fits, so it owes no `engineering.*` or `feature.fit`), a case
asserts the lamp arm's obligations of the same domains. The stage a change reopens and the decisions it reopens
are B5's (bhn-7894a) and the approvals spec's, and are not asserted here.

The 61 prototype cases (reference/skills/cad-record/tests/test_impact.py), each with the test here that
ports it or the reason it has none. "same name" is a test of this module under the prototype's name.

| Prototype case | Port or reason |
| --- | --- |
| Fingerprints.test_each_record_domain_is_fingerprinted_and_stable | same name |
| Fingerprints.test_the_evidence_ledger_is_never_a_dependency | same name |
| Variants.test_a_grade_change_stales_engineering_fit_support_and_tests_not_geometry | same name |
| Variants.test_a_route_change_stales_the_process_plan_and_its_consumers | same name |
| Variants.test_an_orientation_change_stales_support_anisotropy_and_fit_and_reopens_its_approval | same name |
| Variants.test_a_geometry_change_stales_the_readback | same name |
| Variants.test_a_declared_heat_set_hole_change_stales_its_declared_dimensions_check_and_not_the_readback | same name |
| Variants.test_an_added_moved_or_rejointed_occurrence_stales_the_glb_step_agreement_of_its_part_not_its_readback | same name |
| Variants.test_a_heat_set_host_named_apart_from_the_interface_endpoints_stales_its_declared_dimension_on_a_model_change | same name |
| Variants.test_swapping_the_parts_of_two_heat_set_host_occurrences_stales_both_declared_dimensions | same name |
| Variants.test_a_colour_change_stales_only_a_check_family_that_declares_appearance | same name |
| Variants.test_a_color_change_stales_export_3mf_evidence_and_no_other_accepted_evidence | same name |
| Variants.test_a_colour_change_leaves_every_catch_all_family_current_but_a_geometry_change_stales_it | same name |
| Variants.test_a_material_change_stales_the_3mf_family_of_that_part_only | same name |
| Variants.test_record_derived_obligations_are_recomputed_never_stale | same name |
| Variants.test_an_interface_only_edit_stales_the_stop_reaction | same name |
| Variants.test_nothing_changed_is_no_impact | same name |
| CoupledMechanismStaleness.test_a_crank_nominal_that_turns_the_coupled_cams_stales_the_camshaft_agreement | same name |
| CoupledMechanismStaleness.test_a_lift_profile_or_mechanism_edit_stales_the_agreement_of_the_parts_it_moves | same name |
| ProductOrderStaleness.test_deleting_an_installer_named_by_occurrence_stales_the_product_order | same name |
| ProductOrderStaleness.test_an_occurrence_no_operation_names_stales_the_product_order | same name |
| ProductOrderStaleness.test_a_sequence_only_change_stales_the_product_order | same name |
| ProductOrderStaleness.test_a_product_policy_obligation_goes_stale_on_the_same_change_through_everything | same name |
| ProductOrderStaleness.test_an_edit_outside_the_assembly_domains_leaves_the_product_order_fresh | same name |
| OptInDomain.test_a_family_that_declares_it_goes_stale_when_only_that_domain_changes | same name |
| OptInDomain.test_a_family_that_declares_it_must_record_it | same name |
| OptInDomain.test_a_family_that_does_not_declare_it_ignores_a_change_in_it | same name |
| OptInDomain.test_a_declared_domain_the_subject_lacks_counts_only_when_the_entry_recorded_it | same name |
| OptInDomain.test_export_3mf_evidence_that_recorded_appearance_goes_stale_when_the_subject_has_none | same name |
| PurchaseMountingStaleness.test_an_added_occurrence_with_its_operation_stales_the_mounting_check | same name |
| PurchaseMountingStaleness.test_an_added_occurrence_no_operation_installs_stales_the_mounting_check | same name |
| PurchaseMountingStaleness.test_a_moved_occurrence_stales_the_mounting_check | same name |
| PurchaseMountingStaleness.test_a_moved_occurrence_leaves_an_unrelated_part_alone_but_for_its_coarse_agreement | same name |
| PurchaseMountingStaleness.test_a_part_with_no_explicit_occurrence_keeps_its_fingerprint | same name |
| PurchaseMountingStaleness.test_an_occurrence_placed_part_keeps_its_interface_fingerprint | same name |
| PurchaseMountingStaleness.test_only_an_occurrence_placed_bought_part_and_the_made_parts_carry_the_occurrences_domain | same name |
| PurchaseMountingStaleness.test_a_non_part_subject_carries_no_opt_in_domain_whatever_its_name | same name |
| PurchaseMountingStaleness.test_an_accepted_entry_is_current_while_nothing_changed | same name |
| PurchaseMountingStaleness.test_an_accepted_entry_goes_stale_when_only_an_occurrence_moves | same name |
| PurchaseMountingStaleness.test_an_accepted_entry_goes_stale_when_only_an_uninstalled_occurrence_is_added | same name |
| PurchaseMountingStaleness.test_an_accepted_entry_goes_stale_when_the_part_loses_its_last_explicit_occurrence | same name |
| PurchaseMountingStaleness.test_an_accepted_entry_that_never_recorded_occurrences_stays_current_while_the_part_has_none | same name |
| PurchaseMountingStaleness.test_a_wrong_container_shape_is_a_named_inventory_problem | test_sides.py, same name |
| PurchaseMountingStaleness.test_an_old_entry_is_unqualified_once_a_bought_part_is_placed_as_occurrences | same name |
| PurchaseMountingStaleness.test_an_old_entry_of_a_bought_part_without_occurrences_stays_current | same name |
| PurchaseMountingStaleness.test_every_family_but_purchase_fingerprints_byte_identically_to_main | not ported: it pins digests of the prototype's main branch over its TST record, and this repository has no such main to match. The family domains are pinned by test_every_other_family_keeps_its_domains_and_purchase_depends_on_occurrences |
| PurchaseMountingStaleness.test_every_other_family_keeps_its_domains_and_purchase_depends_on_occurrences | same name |
| PurchaseMountingStaleness.test_a_part_without_a_valid_inventory_reports_the_problem_and_never_an_empty_result | test_sides.py, same name; through compare(): test_a_broken_current_inventory_is_incomplete_and_names_every_subject |
| PurchaseMountingStaleness.test_an_occurrence_view_lists_occurrences_by_id_with_placement_and_operations | not ported: the prototype's public `part_occurrences` view has no counterpart; spec 007 forms the view inside the occurrences fingerprint (`mounting_inputs`), which test_a_moved_occurrence_stales_the_mounting_check and test_an_added_occurrence_with_its_operation_stales_the_mounting_check exercise |
| PurchaseMountingStaleness.test_a_broken_inventory_never_fingerprints_like_a_valid_one | test_sides.py, same name |
| EvidenceAndFlow.test_changed_evidence_is_stale_and_unchanged_evidence_is_only_a_carry_forward_candidate | same name |
| EvidenceAndFlow.test_a_reopened_stage_never_raises_the_recheck_threshold | test_reopen.py, same name |
| Selection.test_a_changed_selection_input_reopens_the_confirmed_choice | the comparison half: test_a_material_change_since_a_built_version_is_reported_and_nothing_is_written (selection changed); the assessment going stale: selection/test_digest.py test_a_recorded_assessment_goes_stale_when_its_inputs_change. The decisions it reopens are the approvals spec's |
| Selection.test_a_colour_change_keeps_a_confirmed_selection_current | selection/test_digest.py test_a_colour_change_keeps_the_assessment_current. The decisions it reopens are the approvals spec's |
| Selection.test_a_material_profile_change_still_reopens_a_confirmed_selection | same name |
| Selection.test_records_without_a_colour_keep_their_recorded_selection_digest | not ported: it pins the prototype's digest bytes, and `input_digest` (selection/digest.py) is its own canonical form; colour's absence from the scope is selection/test_digest.py test_a_colour_change_keeps_the_assessment_current |
| Selection.test_confirming_the_choice_is_no_selection_input | selection/test_digest.py, same name |
| Selection.test_an_assessment_of_other_inputs_is_reopened_without_a_change | same name |
| Selection.test_without_digests_the_selection_is_not_compared | same name |
| Cli.test_a_material_change_since_a_built_version_is_reported_and_nothing_is_written | same name |
| Cli.test_an_unsupported_record_version_refuses | not ported: it runs the prototype's CLI, and flow.impact's service is out of scope (stubbed in tools/wiring.py); load_record's record_version refusal is test_record_store.py test_any_record_version_but_3_is_refused_and_nothing_changes |
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts.models.record.change_impact_schema import (
    ChangeImpact,
)
from benchhand_contracts.models.record.common_schema import Obligation, Stage
from benchhand_core.record.errors import RecordError
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.obligations import required_checks
from benchhand_core.record.evidence.reader import current_geometry
from benchhand_core.record.evidence.view import view
from benchhand_core.record.impact.compare import (
    CARRY_FORWARD_NOTE,
    CarryForward,
    Impact,
    SelectionComparison,
    UnreadInput,
    compare,
    payload,
)
from benchhand_core.record.impact.limits import IMPACT_MAX_ENTRIES
from benchhand_core.record.impact.reopen import Reopened, reopen, shipped_table
from benchhand_core.record.impact.sides import (
    NoSide,
    Side,
    Since,
    current_read_side,
    current_side,
    record_side,
    version_side,
)
from benchhand_core.record.selection.digest import input_digest, is_current
from benchhand_core.record.store import load_record, read_record

from ..evidence.conftest import build_legacy as build
from ..evidence.conftest import seal
from ..evidence.test_evidence import ROUTE, cite_in_the_print_profile, edit_with_no_record_edit
from .test_sides import RING, SEALED, SNAPSHOT, edit_yaml, tree

Change = Callable[[Path], None]

MOUNTING = f"purchase.mounting@{RING}/buy"
BUSHING = "LMP-0008"  # the base bushing: bought, placed by its PN, with no explicit occurrence
PIN = "LMP-0005"  # the base pin: bought, turned and passivated, placed by its PN
SELECTION = "manufacturing/selection.yaml"


def document(root: Path, rel: str, change: Callable[[Any], None]) -> None:
    edit_yaml(root / "design" / rel, change)


def part(root: Path, pn: str, change: Callable[[Any], None]) -> None:
    document(root, f"parts/{pn}/part.yaml", change)


def intent(root: Path, pn: str, change: Callable[[Any], None]) -> None:
    part(root, pn, lambda data: change(data["intent"]))


def print_step(data: dict[str, Any]) -> dict[str, Any]:
    """The print step of LMP-0001's route."""
    return data["intent"]["route"][0]


def assembly(root: Path, change: Callable[[Any], None]) -> None:
    document(root, "assembly.yaml", change)


def interfaces(root: Path, change: Callable[[Any], None]) -> None:
    document(root, "interfaces.yaml", change)


def read_side(root: Path, geometry: dict[str, str | None] | None = None) -> Side:
    """The record at `root` as an in-process side, with its model sources' geometry or `geometry`."""
    record = load_record(root)
    found = record_side(record, current_geometry(root) if geometry is None else geometry)
    assert isinstance(found, Side), found
    return found


def compared(root: Path, before: Side | NoSide, after: Side | NoSide) -> Impact:
    """`compare(before, after)`, asserting that it left the tree at `root` byte-identical (FR-030)."""
    snapshot = tree(root)
    found = compare(before, after)
    assert tree(root) == snapshot, "the comparison wrote to the project"
    return found


def impact_of(root: Path, *changes: Change, geometry: dict[str, str | None] | None = None) -> Impact:
    """The impact of applying `changes` to the record at `root`, the later side read with `geometry` if given."""
    before = read_side(root)
    for change in changes:
        change(root)
    return compared(root, before, read_side(root, geometry))


def moved_geometry(root: Path, pn: str) -> dict[str, str | None]:
    return {**current_geometry(root), pn: "9" * 64}


def assert_stale(result: Impact, stale: tuple[str, ...], kept: tuple[str, ...]) -> None:
    for ident in stale:
        assert ident in result.stale_obligations, ident
    for ident in kept:
        assert ident not in result.stale_obligations, ident


def ledger_entry(
    side: Side, ident: str, obligation: str, subject: dict[str, Any], *, record: bool = True, **fields: Any
) -> dict[str, Any]:
    """A planned ledger entry of v1 for `obligation`, with the fingerprints `side` has for its subject now, or with
    none when `record` is false."""
    entry: dict[str, Any] = {
        "id": ident,
        "obligation": obligation,
        "subject": subject,
        "level": "cad_valid",
        "result": "planned",
        "method": "TST",
        "configuration": {"version": "v1", "manifest_sha256": "a" * 64},
    }
    if record:
        entry["fingerprints"] = dict(side.fingerprints()[fp.subject_key(subject)])
    return {**entry, **fields}


def write_ledger(root: Path, *entries: dict[str, Any]) -> None:
    path = root / "design" / "manufacturing" / "evidence.yaml"
    path.write_text(yaml.safe_dump({"entries": list(entries)}, sort_keys=False), encoding="utf-8")


def known(value: Any) -> dict[str, Any]:
    """A known fact of `value`, supplier-typical with one source."""
    source = {
        "kind": "supplier",
        "reference": "TST",
        "url": "https://example.org/tst",
        "accessed": "2026-12-10",
    }
    return {"status": "known", "value": value, "basis": "supplier_typical", "sources": [source]}


def other_grade(root: Path) -> None:
    """A grade change of the PETG profile, which LMP-0001 and LMP-0004 print in."""
    document(
        root,
        "manufacturing/materials.yaml",
        lambda data: data["profiles"][0].update(
            grade={"status": "not_applicable", "reason": "TST other grade"}
        ),
    )


# --- class Fingerprints ---------------------------------------------------------------------------------------


def test_each_record_domain_is_fingerprinted_and_stable(lamp_arm: Path) -> None:
    side = read_side(lamp_arm)
    record = view(side.record)
    prints = fp.fingerprints(record, side.inventory, {"PN": "LMP-0001"}, side.geometry)
    assert set(prints) == set(fp.DOMAINS) - {"lot"}, "the lot belongs to physical evidence"
    assert prints == side.fingerprints()["LMP-0001"]
    assert read_side(lamp_arm).fingerprints() == side.fingerprints(), "a second read fingerprints alike"
    shared = fp.fingerprints(record, side.inventory, {"PN": "LMP-0001", "operation": "print"}, side.geometry)
    assert shared == prints, "an operation shares its part's fingerprints"


def test_the_evidence_ledger_is_never_a_dependency(lamp_arm: Path) -> None:
    before = read_side(lamp_arm)
    write_ledger(lamp_arm, ledger_entry(before, "EV-001", "cad.readback@LMP-0001", {"PN": "LMP-0001"}))
    after = read_side(lamp_arm)
    assert after.fingerprints() == before.fingerprints(), "no ledger-rebuild recursion"
    result = compared(lamp_arm, before, after)
    assert (result.status, result.changed, result.stale_obligations) == ("unchanged", {}, {})


# --- class Variants -------------------------------------------------------------------------------------------


def test_a_grade_change_stales_engineering_fit_support_and_tests_not_geometry(lamp_arm: Path) -> None:
    """The lamp arm owes no engineering or fit check of the bracket; its material-dependent checks stand in."""
    result = impact_of(lamp_arm, other_grade)
    assert result.changed["LMP-0001"] == ("material",)
    assert_stale(
        result,
        (
            "process.fdm.support@LMP-0001/print",
            "process.fdm.trial@LMP-0001/print",
            "process.fdm.thermal_distortion@LMP-0001/print",
            "export.3mf@LMP-0001",
        ),
        ("cad.readback@LMP-0001", "cad.readback@LMP-0002", f"route.operation_plan@{PIN}/turn"),
    )
    assert result.stale_obligations["process.fdm.support@LMP-0001/print"] == ("material",)


def test_a_route_change_stales_the_process_plan_and_its_consumers(lamp_arm: Path) -> None:
    def route(root: Path) -> None:
        def second_printer(data: dict[str, Any]) -> None:
            data["profiles"].append({**data["profiles"][0], "id": "h2d_2"})

        document(root, "manufacturing/capabilities.yaml", second_printer)
        part(root, "LMP-0001", lambda data: print_step(data).update(capability="h2d_2"))

    result = impact_of(lamp_arm, route)
    assert {"capability", "route"} <= set(result.changed["LMP-0001"])
    assert_stale(
        result,
        ("process.fdm.geometry@LMP-0001/print", "route.operation_plan@LMP-0001/print"),
        ("cad.readback@LMP-0001", "process.fdm.geometry@LMP-0004/print"),
    )


def test_an_orientation_change_stales_support_anisotropy_and_fit_and_reopens_its_approval(
    lamp_arm: Path,
) -> None:
    """The decision it reopens is the approvals spec's (FR-027); this asserts the stale checks."""

    def orientation(root: Path) -> None:
        part(
            root,
            "LMP-0001",
            lambda data: print_step(data)["orientation"].update(
                rotation={"axis": [1, 0, 0], "angle_deg": 90}
            ),
        )

    result = impact_of(lamp_arm, orientation)
    assert result.changed["LMP-0001"] == ("orientation",)
    assert_stale(
        result,
        ("process.fdm.support@LMP-0001/print", "process.fdm.orientation@LMP-0001/print"),
        ("cad.readback@LMP-0001", "assembly.order@op:heat_set_base_bushing"),
    )


def test_a_geometry_change_stales_the_readback(lamp_arm: Path) -> None:
    result = impact_of(lamp_arm, geometry=moved_geometry(lamp_arm, "LMP-0001"))
    assert_stale(
        result,
        ("cad.readback@LMP-0001", "cad.declared_dimensions@IF-001#heat_set_1"),
        ("cad.readback@LMP-0002",),
    )


def heat_set(data: dict[str, Any], interface: int = 0) -> list[dict[str, Any]]:
    return data["interfaces"][interface]["limits"]["heat_set"]


def test_a_declared_heat_set_hole_change_stales_its_declared_dimensions_check_and_not_the_readback(
    lamp_arm: Path,
) -> None:
    result = impact_of(
        lamp_arm, partial(interfaces, change=lambda data: heat_set(data)[0].update(hole_diameter_mm=7.9))
    )
    assert_stale(
        result,
        ("cad.declared_dimensions@IF-001#heat_set_1",),
        ("cad.readback@LMP-0001", "cad.glb_step_agreement@LMP-0001"),
    )


def add_ring(root: Path, *, installed: bool = True, ring: str = "ring-spare") -> None:
    """Place one more ring occurrence in the arm, installed onto the base pin by an operation when asked."""

    def place(data: dict[str, Any]) -> None:
        data["occurrences"].append({"id": ring, "PN": RING, "placement": {"translation_mm": [0, 0, 60]}})
        data["subassemblies"][1]["occurrences"].append(f"@{ring}")
        if installed:
            mount = next(op for op in data["operations"] if op["id"] == "ring_base")
            data["operations"].append({**mount, "id": f"mount_{ring.replace('-', '_')}", "part": f"@{ring}"})

    assembly(root, place)


def move_ring_base(root: Path) -> None:
    assembly(root, lambda data: data["occurrences"][0]["placement"].update(translation_mm=[5, 0, 21.495]))


def rejoint_ring_base(root: Path) -> None:
    assembly(
        root, lambda data: next(j for j in data["joints"] if j["id"] == "J-010").update(origin=[0, 0, 45])
    )


@pytest.mark.parametrize(
    "change", [add_ring, move_ring_base, rejoint_ring_base], ids=["added", "moved", "rejointed"]
)
def test_an_added_moved_or_rejointed_occurrence_stales_the_glb_step_agreement_of_its_part_not_its_readback(
    lamp_arm: Path, change: Change
) -> None:
    """The agreement of a made part reads all of assembly.yaml, so any occurrence edit stales it; the part's model
    is unchanged, so its read-back and 3MF export stay current."""
    result = impact_of(lamp_arm, change)
    assert result.stale_obligations.get("cad.glb_step_agreement@LMP-0001") == ("occurrences",)
    assert "cad.readback@LMP-0001" not in result.stale_obligations
    assert "export.3mf@LMP-0001" not in result.stale_obligations


def host_on_ring(root: Path) -> None:
    """A second heat-set entry of IF-001 whose host is the ring occurrence @ring-base, named apart from the
    interface's endpoints (base_sub and lower_link are descriptive words)."""

    def second(data: dict[str, Any]) -> None:
        heat_set(data).append({**heat_set(data)[0], "pair": ["@ring-base", BUSHING]})

    interfaces(root, second)


@pytest.mark.parametrize(
    ("host", "owed"),
    [
        ("LMP-0001", "cad.declared_dimensions@IF-001#heat_set_1"),
        (RING, "cad.declared_dimensions@IF-001#heat_set_2"),
    ],
)
def test_a_heat_set_host_named_apart_from_the_interface_endpoints_stales_its_declared_dimension_on_a_model_change(
    lamp_arm: Path, host: str, owed: str
) -> None:
    host_on_ring(lamp_arm)
    result = impact_of(lamp_arm, geometry=moved_geometry(lamp_arm, host))
    assert result.stale_obligations[owed] == ("occurrences",)


def bushing_as_occurrence(root: Path) -> None:
    """The base bushing placed as the explicit occurrence @bushing-base, and IF-001's two heat-set entries hosted by
    @bushing-base and @ring-base."""

    def place(data: dict[str, Any]) -> None:
        data["subassemblies"][0]["parts"] = ["LMP-0001"]
        data["subassemblies"][0]["occurrences"] = ["@bushing-base"]
        data["occurrences"].append(
            {"id": "bushing-base", "PN": BUSHING, "placement": {"translation_mm": [0, 0, 0]}}
        )

    def hosts(data: dict[str, Any]) -> None:
        entry = heat_set(data)[0]
        heat_set(data)[:] = [
            {**entry, "pair": ["@bushing-base", "LMP-0009"]},
            {**entry, "pair": ["@ring-base", "LMP-0009"]},
        ]

    part(root, BUSHING, lambda data: data.update(model_frame="part_local"))
    assembly(root, place)
    interfaces(root, hosts)


def test_swapping_the_parts_of_two_heat_set_host_occurrences_stales_both_declared_dimensions(
    lamp_arm: Path,
) -> None:
    """interfaces.yaml is unchanged: each entry still names its host occurrence. assembly.yaml gives each host
    occurrence the other's part, so each entry's host has another model."""
    bushing_as_occurrence(lamp_arm)

    def swap(root: Path) -> None:
        def give(data: dict[str, Any]) -> None:
            ring, bushing = data["occurrences"][0], data["occurrences"][-1]
            ring["PN"], bushing["PN"] = bushing["PN"], ring["PN"]

        assembly(root, give)

    result = impact_of(lamp_arm, swap)
    assert_stale(
        result, ("cad.declared_dimensions@IF-001#heat_set_1", "cad.declared_dimensions@IF-001#heat_set_2"), ()
    )


def colour(root: Path) -> None:
    intent(root, "LMP-0001", lambda data: data.update(color="#FF8000"))


def test_a_colour_change_stales_only_a_check_family_that_declares_appearance(lamp_arm: Path) -> None:
    """Of the obligations the record owes, only the printed part's `export.3mf` declares the appearance domain."""
    before = read_side(lamp_arm)
    entry = ledger_entry(
        before, "EV-001", "process.fdm.support@LMP-0001/print", {"PN": "LMP-0001", "operation": "print"}
    )
    assert "appearance" in entry["fingerprints"], "the ledger records every domain, appearance included"
    write_ledger(lamp_arm, entry)
    before = read_side(lamp_arm)
    colour(lamp_arm)
    result = compared(lamp_arm, before, read_side(lamp_arm))
    assert dict(result.changed) == {"LMP-0001": ("appearance",)}
    assert result.stale_obligations == {"export.3mf@LMP-0001": ("appearance",)}
    assert result.stale_evidence == {}


def test_a_color_change_stales_export_3mf_evidence_and_no_other_accepted_evidence(lamp_arm: Path) -> None:
    before = read_side(lamp_arm)
    write_ledger(
        lamp_arm,
        ledger_entry(
            before, "EV-001", "process.fdm.support@LMP-0001/print", {"PN": "LMP-0001", "operation": "print"}
        ),
        ledger_entry(before, "EV-002", "export.3mf@LMP-0001", {"PN": "LMP-0001"}),
    )
    result = impact_of(lamp_arm, colour)
    assert result.stale_evidence == {"EV-002": ("appearance",)}


def obligation(family: str, subject: dict[str, Any], key: str) -> Obligation:
    return Obligation.model_validate(
        {
            "id": f"{family}@{key}",
            "family": family,
            "subject": subject,
            "level": "cad_valid",
            "stage": "layout",
            "basis": "TST",
        }
    )


@pytest.mark.parametrize(
    ("family", "subject", "key"),
    [
        ("policy.simulation_supported", {"PN": "LMP-0001"}, "LMP-0001"),
        ("requirement.cad_valid", {"product": True, "requirements": ["REQ-001"]}, "REQ-001"),
        ("tst_unlisted.check", {"PN": "LMP-0001"}, "LMP-0001"),
    ],
    ids=["part-scoped policy", "requirement", "unlisted family"],
)
def test_a_colour_change_leaves_every_catch_all_family_current_but_a_geometry_change_stales_it(
    family: str, subject: dict[str, Any], key: str
) -> None:
    """policy.*, requirement.* and an unlisted family depend on every domain except the opt-in ones."""
    owed = [fp.SubjectOf(obligation(family, subject, key), subject)]
    assert fp.stale_obligations(owed, {key: ("appearance",)}) == {}
    assert fp.stale_obligations(owed, {key: ("appearance", "geometry")}) == {f"{family}@{key}": ("geometry",)}


@pytest.mark.parametrize(
    ("family", "subject", "key"),
    [
        ("assembly.access", {"assembly_operation": "ring_base"}, "op:ring_base"),
        ("cad.product_exports", {"product": True}, "product"),
    ],
    ids=["step access", "product export"],
)
def test_a_family_that_reads_its_projection_is_stale_by_the_projection_alone(
    family: str, subject: dict[str, Any], key: str
) -> None:
    """r1 review of #686: the projection holds every input of the subject's own values, so a change only to the
    subject's own leaves the obligation current, and one to the projection stales it. With no projections given,
    the subject's own decide."""
    owed = [fp.SubjectOf(obligation(family, subject, key), subject)]
    assert fp.stale_obligations(owed, {key: ("geometry",)}, {}) == {}
    assert fp.stale_obligations(owed, {}, {key: ("geometry",)}) == {f"{family}@{key}": ("geometry",)}
    assert fp.stale_obligations(owed, {key: ("geometry",)}) == {f"{family}@{key}": ("geometry",)}


def second_profile(root: Path) -> None:
    document(
        root,
        "manufacturing/materials.yaml",
        lambda data: data["profiles"].append(
            {**data["profiles"][0], "id": "petg_2", "title": "PETG, second spool"}
        ),
    )


@pytest.mark.parametrize(
    "change",
    [
        lambda root: part(root, "LMP-0001", lambda data: data.update(material="TST other material")),
        lambda root: intent(root, "LMP-0001", lambda data: data.update(material_profile="petg_2")),
    ],
    ids=["declared material", "material profile"],
)
def test_a_material_change_stales_the_3mf_family_of_that_part_only(lamp_arm: Path, change: Change) -> None:
    second_profile(lamp_arm)
    result = impact_of(lamp_arm, change)
    assert result.changed["LMP-0001"] == ("material",)
    three_mf = {
        key: result.stale_obligations[key]
        for key in result.stale_obligations
        if key.startswith("export.3mf@")
    }
    assert three_mf == {"export.3mf@LMP-0001": ("material",)}


def test_record_derived_obligations_are_recomputed_never_stale(lamp_arm: Path) -> None:
    def purpose(root: Path) -> None:
        document(
            root, "product.yaml", lambda data: data["use_case"].update(purpose=known("TST another purpose"))
        )

    owed = {o.id for o in required_checks(view(load_record(lamp_arm))).obligations}
    result = impact_of(lamp_arm, purpose)
    assert "use_case" in result.changed["product"]
    assert {"intent.use_case@product", "intent.functions@LMP-0001"} <= owed
    assert [ident for ident in result.stale_obligations if ident.startswith(fp.RECORD_FAMILIES)] == []


def loaded_stop(root: Path) -> None:
    """IF-002 critical, structural and loaded through its contact, so it owes engineering.stop_reaction."""

    def functional(data: dict[str, Any]) -> None:
        data["interfaces"][1]["functional"] = {
            "critical": known(True),
            "functions": [{"function": "structural"}],
            "contact": {
                "materials": [{"status": "unknown", "reason": "fixture"}] * 2,
                "load": known({"value": 240, "units": "N"}),
            },
        }

    interfaces(root, functional)


def test_an_interface_only_edit_stales_the_stop_reaction(lamp_arm: Path) -> None:
    """The stop reaction reads the interface's recorded contact load, so an edit of nothing but the interface stales
    it. The generic engineering. domains leave `interface` out."""
    loaded_stop(lamp_arm)

    def contact_load(root: Path) -> None:
        interfaces(
            root,
            lambda data: data["interfaces"][1]["functional"]["contact"]["load"]["value"].update(value=400),
        )

    result = impact_of(lamp_arm, contact_load)
    assert result.changed.get("IF-002") == ("interface",)
    assert "engineering.stop_reaction@IF-002" in result.stale_obligations


def test_nothing_changed_is_no_impact(lamp_arm: Path) -> None:
    result = impact_of(lamp_arm)
    assert (result.status, result.changed, result.additions, result.removals) == ("unchanged", {}, (), ())
    assert result.stale_obligations == {}


# --- class CoupledMechanismStaleness --------------------------------------------------------------------------


def test_a_crank_nominal_that_turns_the_coupled_cams_stales_the_camshaft_agreement(lamp_arm: Path) -> None:
    """A placement follows joints off a part's own parent chain, so the agreement of a made part reads all of
    assembly.yaml: turning the head hinge J-003 stales the base plate's agreement, never its read-back."""
    result = impact_of(
        lamp_arm,
        partial(
            assembly,
            change=lambda data: next(j for j in data["joints"] if j["id"] == "J-003").update(nominal=30),
        ),
    )
    assert result.stale_obligations.get("cad.glb_step_agreement@LMP-0001") == ("occurrences",)
    assert "cad.readback@LMP-0001" not in result.stale_obligations


def couple_the_arm(root: Path) -> None:
    """A synthetic mechanism on the lamp arm: the base hinge J-001 drives the elbow J-002 through a slider-crank
    `lift` and the head hinge J-003 through a periodic table `nod`."""

    def couple(data: dict[str, Any]) -> None:
        data["profiles"] = {
            "nod": {
                "input_unit": "deg",
                "output_unit": "deg",
                "period_deg": 360,
                "interpolation": "linear",
                "samples": [[0, 0], [180, 10], [360, 0]],
            }
        }
        data["mechanisms"] = [
            {
                "id": "lift",
                "type": "slider_crank",
                "driver": "J-001",
                "origin_mm": [0, 0, 40],
                "crank_axis": [0, 0, 1],
                "bank_axis": [1, 0, 0],
                "crank_radius_mm": 10,
                "rod_length_mm": 50,
            }
        ]
        joints = {joint["id"]: joint for joint in data["joints"]}
        for ident, coupling in (
            ("J-002", {"type": "slider_crank", "mechanism": "lift", "output": "rod_angle"}),
            ("J-003", {"type": "periodic_table", "driver": "J-001", "profile": "nod"}),
        ):
            del joints[ident]["nominal"]
            joints[ident]["coupling"] = coupling

    assembly(root, couple)


def lift_profile(data: dict[str, Any]) -> None:
    data["profiles"]["nod"]["samples"][1][1] += 0.5


def lift_mechanism(data: dict[str, Any]) -> None:
    data["mechanisms"][0]["rod_length_mm"] += 1.0


@pytest.mark.parametrize(
    ("change", "moved"),
    [(lift_profile, "LMP-0004"), (lift_mechanism, "LMP-0003")],
    ids=["profile", "mechanism"],
)
def test_a_lift_profile_or_mechanism_edit_stales_the_agreement_of_the_parts_it_moves(
    lamp_arm: Path, change: Callable[[Any], None], moved: str
) -> None:
    """The prototype's V6 engine is not a record here; a synthetic mechanism on the lamp arm stands in. The nod
    profile turns the head LMP-0004 and the lift mechanism the upper link LMP-0003."""
    couple_the_arm(lamp_arm)
    result = impact_of(lamp_arm, partial(assembly, change=change))
    assert "occurrences" in result.stale_obligations[f"cad.glb_step_agreement@{moved}"]
    assert f"cad.readback@{moved}" not in result.stale_obligations


# --- class ProductOrderStaleness ------------------------------------------------------------------------------

PRODUCT_ORDER = "assembly.order@product"


def operations(root: Path, change: Callable[[list[dict[str, Any]]], None]) -> None:
    assembly(root, lambda data: change(data["operations"]))


def test_deleting_an_installer_named_by_occurrence_stales_the_product_order(lamp_arm: Path) -> None:
    def delete(ops: list[dict[str, Any]]) -> None:
        ops[:] = [op for op in ops if op["id"] != "ring_head"]

    result = impact_of(lamp_arm, partial(operations, change=delete))
    assert PRODUCT_ORDER in result.stale_obligations
    assert "op:ring_head" in result.removals


def test_an_occurrence_no_operation_names_stales_the_product_order(lamp_arm: Path) -> None:
    result = impact_of(lamp_arm, partial(add_ring, installed=False))
    assert PRODUCT_ORDER in result.stale_obligations


def swap_ring_installers(ops: list[dict[str, Any]]) -> None:
    """The ring_base and ring_elbow installers trade places in the sequence, and nothing else changes."""
    first = next(index for index, op in enumerate(ops) if op["id"] == "ring_base")
    second = next(index for index, op in enumerate(ops) if op["id"] == "ring_elbow")
    ops[first], ops[second] = ops[second], ops[first]


def test_a_sequence_only_change_stales_the_product_order(lamp_arm: Path) -> None:
    result = impact_of(lamp_arm, partial(operations, change=swap_ring_installers))
    assert PRODUCT_ORDER in result.stale_obligations


def test_a_product_policy_obligation_goes_stale_on_the_same_change_through_everything(lamp_arm: Path) -> None:
    """policy.*@product depends on every domain but the opt-in ones, so it goes stale on the sequence-only change
    that stales the product order."""
    result = impact_of(lamp_arm, partial(operations, change=swap_ring_installers))
    owed = [fp.SubjectOf(obligation("policy.cad_valid", {"product": True}, "product"), {"product": True})]
    assert fp.stale_obligations(owed, result.changed) == {"policy.cad_valid@product": ("interface",)}
    assert PRODUCT_ORDER in result.stale_obligations


def test_an_edit_outside_the_assembly_domains_leaves_the_product_order_fresh(lamp_arm: Path) -> None:
    """A finish edit moves the part's finish fingerprint, which no assembly.* check depends on."""
    result = impact_of(
        lamp_arm, partial(part, pn=PIN, change=lambda data: data.update(finish="TST bead blasted"))
    )
    assert PRODUCT_ORDER not in result.stale_obligations
    assert result.changed[PIN] == ("finish",), "the edit is seen, just not by the order check"


# --- class OptInDomain ----------------------------------------------------------------------------------------
# The prototype patched in a synthetic opt-in domain. These cases use `appearance`, the opt-in domain that
# export.3mf declares and process.* does not, through the ledger of the comparison.

DECLARING = ("export.3mf@LMP-0001", {"PN": "LMP-0001"})
OTHER = ("process.fdm.support@LMP-0001/print", {"PN": "LMP-0001", "operation": "print"})


def without(entry: dict[str, Any], domain: str) -> dict[str, Any]:
    return {**entry, "fingerprints": {d: value for d, value in entry["fingerprints"].items() if d != domain}}


def stale_after(root: Path, entry: dict[str, Any], *changes: Change) -> tuple[str, ...] | None:
    write_ledger(root, entry)
    return impact_of(root, *changes).stale_evidence.get(entry["id"])


def test_a_family_that_declares_it_goes_stale_when_only_that_domain_changes(lamp_arm: Path) -> None:
    entry = ledger_entry(read_side(lamp_arm), "EV-001", *DECLARING)
    assert stale_after(lamp_arm, entry, colour) == ("appearance",)


def test_a_family_that_declares_it_must_record_it(lamp_arm: Path) -> None:
    entry = without(ledger_entry(read_side(lamp_arm), "EV-001", *DECLARING), "appearance")
    assert fp.unrecorded_domains(entry, read_side(lamp_arm).fingerprints()["LMP-0001"]) == ("appearance",)
    assert stale_after(lamp_arm, entry) == ("appearance",)


def test_a_family_that_does_not_declare_it_ignores_a_change_in_it(lamp_arm: Path) -> None:
    recorded = ledger_entry(read_side(lamp_arm), "EV-001", *OTHER)
    assert stale_after(lamp_arm, recorded, colour) is None
    assert stale_after(lamp_arm, without(recorded, "appearance"), colour) is None


def test_a_declared_domain_the_subject_lacks_counts_only_when_the_entry_recorded_it(lamp_arm: Path) -> None:
    """A bought part placed by its PN has no occurrences domain; purchase.* declares it."""
    subject = {"PN": BUSHING, "operation": "buy"}
    entry = ledger_entry(read_side(lamp_arm), "EV-001", f"purchase.mounting@{BUSHING}/buy", subject)
    assert "occurrences" not in entry["fingerprints"]
    assert stale_after(lamp_arm, entry) is None
    assert stale_after(
        lamp_arm, {**entry, "fingerprints": {**entry["fingerprints"], "occurrences": "a" * 64}}
    ) == ("occurrences",)


def test_export_3mf_evidence_that_recorded_appearance_goes_stale_when_the_subject_has_none() -> None:
    """The same transition for the family that declares `appearance`: the rule is not specific to purchase.*."""
    current = {"geometry": "g", "material": "m"}
    recorded = {
        "obligation": "export.3mf@LMP-0001",
        "fingerprints": {"geometry": "g", "material": "m", "appearance": "a"},
    }
    unrecorded = {"obligation": "export.3mf@LMP-0001", "fingerprints": {"geometry": "g", "material": "m"}}
    assert fp.evidence_staleness(recorded, current) == ("appearance",)
    assert fp.evidence_staleness(unrecorded, current) == ()


# --- class PurchaseMountingStaleness --------------------------------------------------------------------------
# The ring LMP-0011 is bought, part-local and placed three times as @ring-base, @ring-elbow and @ring-head.


def test_an_added_occurrence_with_its_operation_stales_the_mounting_check(lamp_arm: Path) -> None:
    assert MOUNTING in impact_of(lamp_arm, add_ring).stale_obligations


def test_an_added_occurrence_no_operation_installs_stales_the_mounting_check(lamp_arm: Path) -> None:
    assert MOUNTING in impact_of(lamp_arm, partial(add_ring, installed=False)).stale_obligations


def test_a_moved_occurrence_stales_the_mounting_check(lamp_arm: Path) -> None:
    assert impact_of(lamp_arm, move_ring_base).stale_obligations[MOUNTING] == ("occurrences",)


def test_a_moved_occurrence_leaves_an_unrelated_part_alone_but_for_its_coarse_agreement(
    lamp_arm: Path,
) -> None:
    """Moving the ring changes nothing the base plate's checks read but all of assembly.yaml, which its GLB-STEP
    agreement depends on by design (#174 option A)."""
    result = impact_of(lamp_arm, move_ring_base)
    assert result.changed.get("LMP-0001") == ("occurrences",)
    owed = {ident: domains for ident, domains in result.stale_obligations.items() if "LMP-0001" in ident}
    assert owed == {"cad.glb_step_agreement@LMP-0001": ("occurrences",)}


def test_a_part_with_no_explicit_occurrence_keeps_its_fingerprint(lamp_arm: Path) -> None:
    """The prototype pinned a digest of its own; a digest here is not byte-compatible with it (fingerprints.py), so
    this asserts the property: the bushing, placed by its PN, has no occurrences domain and keeps every fingerprint
    when a ring occurrence moves."""
    before = read_side(lamp_arm).fingerprints()[BUSHING]
    move_ring_base(lamp_arm)
    assert "occurrences" not in before
    assert read_side(lamp_arm).fingerprints()[BUSHING] == before


def test_an_occurrence_placed_part_keeps_its_interface_fingerprint(lamp_arm: Path) -> None:
    before = read_side(lamp_arm).fingerprints()[RING]
    move_ring_base(lamp_arm)
    after = read_side(lamp_arm).fingerprints()[RING]
    assert "occurrences" in before
    assert after["interface"] == before["interface"]
    assert after["occurrences"] != before["occurrences"]


def test_only_an_occurrence_placed_bought_part_and_the_made_parts_carry_the_occurrences_domain(
    lamp_arm: Path,
) -> None:
    side = read_side(lamp_arm)
    carrying = sorted(pn for pn in side.record.parts if "occurrences" in side.fingerprints()[pn])
    made = sorted(pn for pn in side.record.parts if view(side.record).made(pn))
    assert carrying == sorted({*made, RING}), "the ring placed as occurrences, and each made part's agreement"
    assert BUSHING not in carrying


def test_a_non_part_subject_carries_no_opt_in_domain_whatever_its_name(lamp_arm: Path) -> None:
    """Only a part carries `appearance`; the product's occurrences value is its exports' placements, and a heat-set
    interface's its declared dimensions."""
    prints = read_side(lamp_arm).fingerprints()
    for key in ("product", "op:ring_base", "REQ-001", "IF-002"):
        assert "appearance" not in prints[key], key
    assert "occurrences" not in prints["op:ring_base"]


def mounting_entry(root: Path, ident: str = "EV-010", **fields: Any) -> dict[str, Any]:
    """A purchase.mounting entry of the ring at every fingerprint domain the ring has now, occurrences included."""
    return ledger_entry(read_side(root), ident, MOUNTING, {"PN": RING, "operation": "buy"}, **fields)


def test_an_accepted_entry_is_current_while_nothing_changed(lamp_arm: Path) -> None:
    assert stale_after(lamp_arm, mounting_entry(lamp_arm)) is None


def test_an_accepted_entry_goes_stale_when_only_an_occurrence_moves(lamp_arm: Path) -> None:
    assert stale_after(lamp_arm, mounting_entry(lamp_arm), move_ring_base) == ("occurrences",)


def test_an_accepted_entry_goes_stale_when_only_an_uninstalled_occurrence_is_added(lamp_arm: Path) -> None:
    assert stale_after(lamp_arm, mounting_entry(lamp_arm), partial(add_ring, installed=False)) == (
        "occurrences",
    )


def unplace_ring(root: Path) -> None:
    """The ring placed once by its PN in assembly zero: no explicit occurrence left, one installer and one joint."""

    def plain(data: dict[str, Any]) -> None:
        del data["occurrences"]
        del data["subassemblies"][1]["occurrences"]
        data["subassemblies"][1]["parts"].append(RING)
        data["joints"] = [j for j in data["joints"] if j["id"] not in ("J-011", "J-012")]
        next(j for j in data["joints"] if j["id"] == "J-010")["child"] = RING
        data["operations"] = [op for op in data["operations"] if op["id"] not in ("ring_elbow", "ring_head")]
        next(op for op in data["operations"] if op["id"] == "ring_base")["part"] = RING

    part(root, RING, lambda data: data.pop("model_frame"))
    assembly(root, plain)


def test_an_accepted_entry_goes_stale_when_the_part_loses_its_last_explicit_occurrence(
    lamp_arm: Path,
) -> None:
    write_ledger(lamp_arm, mounting_entry(lamp_arm))
    before = read_side(lamp_arm)
    unplace_ring(lamp_arm)
    result = compared(lamp_arm, before, read_side(lamp_arm))
    assert "occurrences" not in read_side(lamp_arm).fingerprints()[RING]
    assert "occurrences" in result.stale_evidence["EV-010"]


def test_an_accepted_entry_that_never_recorded_occurrences_stays_current_while_the_part_has_none(
    lamp_arm: Path,
) -> None:
    entry = ledger_entry(
        read_side(lamp_arm), "EV-010", f"purchase.mounting@{BUSHING}/buy", {"PN": BUSHING, "operation": "buy"}
    )
    assert stale_after(lamp_arm, entry, move_ring_base) is None


def old_entry(root: Path) -> dict[str, Any]:
    """A ring mounting entry recorded before the occurrences domain existed: every domain but that one, the
    appearance and the lot."""
    entry = mounting_entry(root, "EV-009")
    return {
        **entry,
        "fingerprints": {
            d: v for d, v in entry["fingerprints"].items() if d not in ("occurrences", "appearance")
        },
    }


def test_an_old_entry_is_unqualified_once_a_bought_part_is_placed_as_occurrences(lamp_arm: Path) -> None:
    """The evidence assessment calls such an entry unqualified (test_evidence.py); the comparison lists it stale in
    the declared domain it never recorded."""
    assert stale_after(lamp_arm, old_entry(lamp_arm), partial(add_ring, installed=False)) == ("occurrences",)


def test_an_old_entry_of_a_bought_part_without_occurrences_stays_current(lamp_arm: Path) -> None:
    entry = ledger_entry(
        read_side(lamp_arm), "EV-009", f"purchase.mounting@{BUSHING}/buy", {"PN": BUSHING, "operation": "buy"}
    )
    old = {**entry, "fingerprints": {d: v for d, v in entry["fingerprints"].items() if d != "appearance"}}
    assert stale_after(lamp_arm, old) is None


MAIN_DOMAINS = ("capability", "condition", "criterion", "environment", "finish", "geometry", "interface", "load", "lot",
                "material", "orientation", "process", "route", "setup", "source", "use_case")  # fmt: skip
# The domain set of every family prefix before the occurrences domain (prototype origin/main 88be42e).
MAIN_FAMILIES: dict[str, tuple[str, ...]] = {
    "cad.": ("geometry",),
    "route.": ("capability", "condition", "criterion", "finish", "material", "orientation", "process", "route", "setup",
               "source"),
    "process.": ("capability", "condition", "criterion", "finish", "geometry", "material", "orientation", "process",
                 "route", "setup", "source"),
    "optical.": ("criterion", "finish", "material", "process", "route", "source"),
    "engineering.": ("condition", "criterion", "environment", "finish", "geometry", "load", "material", "orientation",
                     "process", "route", "source", "use_case"),
    "feature.": ("capability", "condition", "criterion", "finish", "geometry", "interface", "material", "orientation",
                 "process", "route", "setup", "source"),
    "interface.": ("capability", "condition", "criterion", "environment", "finish", "geometry", "interface", "load",
                   "material", "process", "route", "source"),
    "contact.": ("condition", "criterion", "environment", "finish", "geometry", "interface", "load", "material",
                 "source"),
    "motion.": ("criterion", "finish", "geometry", "interface", "load", "material", "process", "source"),
    "assembly.": ("criterion", "geometry", "interface", "source"),
    "export.3mf": ("appearance", "geometry", "material"),
    "function.": ("condition", "criterion", "environment", "finish", "geometry", "interface", "load", "material",
                  "process", "source"),
    "requirement.": MAIN_DOMAINS,
    "policy.": MAIN_DOMAINS,
}  # fmt: skip


@pytest.mark.parametrize("prefix", list(MAIN_FAMILIES))
def test_every_other_family_keeps_its_domains_and_purchase_depends_on_occurrences(prefix: str) -> None:
    assert tuple(sorted(fp.family_domains(prefix))) == MAIN_FAMILIES[prefix]
    main_purchase = {"criterion", "source", "process", "route", "load", "environment", "geometry"}
    assert fp.family_domains("purchase.") == main_purchase | {"occurrences"}


# --- class EvidenceAndFlow ------------------------------------------------------------------------------------


def sealed_v1(root: Path, current: Any) -> Side | NoSide:
    """v1 of the project at `root` as the earlier side, asserting that reading it wrote nothing."""
    snapshot = tree(root)
    found = version_side(root, current, "v1", legacy_record=True)
    assert tree(root) == snapshot, "reading the sealed version wrote to the project"
    return found


def current_record(root: Path) -> Side | NoSide:
    snapshot = tree(root)
    found = current_side(root, load_record(root))
    assert tree(root) == snapshot, "reading the current record wrote to the project"
    return found


def since_v1(root: Path) -> Impact:
    """The current record compared with its sealed v1."""
    return compared(root, sealed_v1(root, load_record(root)), current_record(root))


def built_with_ledger(root: Path) -> str:
    """v1 built and sealed, then a ledger of three v1 entries: EV-001 on the PETG bracket, EV-002 on the aluminium
    lower link and EV-003 with no dependency metadata. Returns the version manifest's sha256."""
    manifest_sha256 = build(root)
    side = read_side(root)
    write_ledger(
        root,
        ledger_entry(
            side, "EV-001", "process.fdm.support@LMP-0001/print", {"PN": "LMP-0001", "operation": "print"}
        ),
        ledger_entry(side, "EV-002", "cad.readback@LMP-0002", {"PN": "LMP-0002"}),
        ledger_entry(side, "EV-003", "cad.readback@LMP-0003", {"PN": "LMP-0003"}, record=False),
    )
    return manifest_sha256


def test_changed_evidence_is_stale_and_unchanged_evidence_is_only_a_carry_forward_candidate(
    lamp_arm: Path,
) -> None:
    manifest_sha256 = built_with_ledger(lamp_arm)
    other_grade(lamp_arm)
    result = since_v1(lamp_arm)
    assert result.since == Since("v1", manifest_sha256)
    assert result.stale_evidence["EV-001"] == ("material",)
    assert result.stale_evidence["EV-003"] == ("unrecorded",), "absent dependency metadata is never current"
    assert result.carry_forward == (CarryForward("EV-002"),)
    assert "candidate only" in result.carry_forward[0].note


def test_a_cited_envelope_parts_geometry_stales_access_evidence_and_not_order_evidence(
    lamp_arm: Path,
) -> None:
    """Spec 006 FR-053: the access projection of a step that cites an envelope part, in the comparison too."""

    def cite(data: dict[str, Any]) -> None:
        step = next(op for op in data["operations"] if op["id"] == "press_head_pin")
        step["tool_access"] = [{"tool": "1.5 mm hex key", "approach": [1, 0, 0], "envelope_part": "LMP-0011"}]

    assembly(lamp_arm, cite)
    side = read_side(lamp_arm)
    subject = {"assembly_operation": "press_head_pin"}
    access = side.access_fingerprints()["op:press_head_pin"]
    order = side.fingerprints()["op:press_head_pin"]
    assert access["geometry"] != order["geometry"]
    write_ledger(
        lamp_arm,
        ledger_entry(
            side, "EV-001", "assembly.access@op:press_head_pin", subject, level="geometrically_manufacturable"
        )
        | {"fingerprints": dict(access)},
        ledger_entry(side, "EV-002", "assembly.order@op:press_head_pin", subject, level="process_planned"),
    )
    result = impact_of(lamp_arm, geometry=moved_geometry(lamp_arm, "LMP-0011"))
    assert result.stale_evidence == {"EV-001": ("geometry",)}
    assert result.stale_obligations["assembly.access@op:press_head_pin"] == ("geometry",)
    assert "assembly.order@op:press_head_pin" not in result.stale_obligations
    assert "op:press_head_pin" not in result.changed


STEP_ARTIFACT = "parts/LMP-0011/sources/ring.step"


def read_current(root: Path) -> Side:
    """The record at `root` as the current side, which reads each cited file's bytes as they are now."""
    found = current_side(root, load_record(root))
    assert isinstance(found, Side), found
    return found


def test_a_step_byte_only_change_of_a_cited_envelope_part_is_an_impact_that_stales_access_evidence(
    lamp_arm: Path,
) -> None:
    """Spec 006 FR-053: the bytes of a cited bought part's STEP change and no YAML does. Only the family projections
    move: the access projection of the step that cites it and of every step that places the ring or has it in place
    (the access check places a bought part by its STEP), and the product's export projection (an export writes it
    as its STEP). The verdict, the recheck domains and the stale access evidence all say so."""
    step = lamp_arm / "design" / STEP_ARTIFACT
    step.parent.mkdir(parents=True, exist_ok=True)
    step.write_bytes(b"ISO-10303-21; ring v1")
    digest = hashlib.sha256(step.read_bytes()).hexdigest()

    def cite(data: dict[str, Any]) -> None:
        operation = next(op for op in data["operations"] if op["id"] == "press_head_pin")
        operation["tool_access"] = [
            {"tool": "1.5 mm hex key", "approach": [1, 0, 0], "envelope_part": "LMP-0011"}
        ]

    assembly(lamp_arm, cite)
    part(
        lamp_arm,
        "LMP-0011",
        lambda data: data.update(
            bought_geometry={"step": {"origin": "supplier", "artifact": STEP_ARTIFACT, "sha256": digest}}
        ),
    )
    frozen = {"version": "v1", "manifest_sha256": "0" * 64, "decision": "DR-010"}
    document(lamp_arm, "product.yaml", lambda data: data["flow"].update(frozen=frozen))
    side = read_current(lamp_arm)
    subject = {"assembly_operation": "press_head_pin"}
    write_ledger(
        lamp_arm,
        ledger_entry(
            side, "EV-001", "assembly.access@op:press_head_pin", subject, level="geometrically_manufacturable"
        )
        | {"fingerprints": dict(side.access_fingerprints()["op:press_head_pin"])},
        ledger_entry(side, "EV-002", "assembly.order@op:press_head_pin", subject, level="process_planned"),
    )
    before = read_current(lamp_arm)
    step.write_bytes(b"ISO-10303-21; ring v2")
    after = read_current(lamp_arm)
    result = compared(lamp_arm, before, after)
    assert result.status == "impact"
    assert result.changed == {}
    placing = ("press_elbow_pin", "press_head_pin", "ring_base", "ring_elbow", "ring_head")
    assert result.access_changed == {
        **{f"op:{ident}": ("geometry",) for ident in placing},
        "product": ("geometry",),
    }
    assert result.stale_evidence == {"EV-001": ("geometry",)}
    assert result.stale_obligations["assembly.access@op:press_head_pin"] == ("geometry",)
    assert result.stale_obligations["cad.product_exports@product"] == ("geometry",)
    assert "assembly.order@op:press_head_pin" not in result.stale_obligations
    reopened = reopen(result, before, after, shipped_table())
    assert reopened.recheck_stages == (Stage.layout,)
    assert reopened.affected_parts == tuple(f"LMP-{number:04d}" for number in range(1, 12))


def test_an_in_process_comparison_has_no_carry_forward_candidate(lamp_arm: Path) -> None:
    """Carry-forward is of the earlier side's sealed version; two records compared in process name none."""
    built_with_ledger(lamp_arm)
    result = impact_of(lamp_arm, other_grade)
    assert result.since is None
    assert "EV-002" not in result.stale_evidence
    assert result.carry_forward == ()


def test_evidence_of_a_removed_subject_is_no_carry_forward_candidate(lamp_arm: Path) -> None:
    """A v1 entry on LMP-0010 that records only `appearance`, which cad.readback does not declare, reports no
    stale domain once LMP-0010 is removed. It is still no candidate: its subject is not on the current side."""
    built_with_ledger(lamp_arm)
    path = lamp_arm / "design" / "manufacturing" / "evidence.yaml"
    entries = yaml.safe_load(path.read_text(encoding="utf-8"))["entries"]
    side = read_side(lamp_arm)
    removed = ledger_entry(side, "EV-004", "cad.readback@LMP-0010", {"PN": "LMP-0010"}, record=False)
    write_ledger(lamp_arm, *entries, {**removed, "fingerprints": {"appearance": "0" * 64}})
    remove_the_socket_insert(lamp_arm)
    result = since_v1(lamp_arm)
    assert "LMP-0010" in result.removals
    assert "EV-004" not in result.stale_evidence
    assert "EV-004" not in {item.evidence for item in result.carry_forward}
    assert CarryForward("EV-002") in result.carry_forward


# --- the current side's cited files (spec 007 `with_cited_files`) ----------------------------------------------


@pytest.mark.parametrize("edit", ["removed", "changed"])
def test_a_cited_file_edited_alone_changes_source_since_a_built_version(lamp_arm: Path, edit: str) -> None:
    """Ported from tests/record/evidence/test_evidence.py through compare(): the current side's `source` takes
    each cited file as read now, so a file LMP-0001's print profile cites, removed or changed with no record edit,
    changes `source` and stales its route check."""
    cited = cite_in_the_print_profile(lamp_arm)
    build(lamp_arm)
    assert "LMP-0001" not in since_v1(lamp_arm).changed
    edit_with_no_record_edit(cited, edit)
    result = since_v1(lamp_arm)
    assert result.status == "impact"
    assert "source" in result.changed["LMP-0001"]
    assert "source" in result.stale_obligations[ROUTE]


def test_a_cited_file_edited_alone_changes_source_between_two_current_reads(lamp_arm: Path) -> None:
    cited = cite_in_the_print_profile(lamp_arm)
    before = current_record(lamp_arm)
    edit_with_no_record_edit(cited, "changed")
    result = compared(lamp_arm, before, current_record(lamp_arm))
    assert "source" in result.changed["LMP-0001"]


# --- class Selection ------------------------------------------------------------------------------------------


def selection_yaml(root: Path, change: Callable[[Any], None]) -> None:
    document(root, SELECTION, change)


def record_assessment(root: Path, input_sha256: str | None = None) -> None:
    """One candidate for LMP-0001 and an assessment that records `input_sha256`, or the record's own digest."""

    def write(data: dict[str, Any]) -> None:
        data.update(
            status="assessed",
            assessment={"input_sha256": "0" * 64, "method": "selection 1", "date": "2026-12-10"},
            candidates=[
                {
                    "id": "printed",
                    "title": "Printed lamp arm",
                    "architecture": "printed PETG links",
                    "parts": [
                        {
                            "PN": "LMP-0001",
                            "material_profile": "petg",
                            "route": [{"kind": "fdm", "capability": "h2d"}],
                        }
                    ],
                    "evaluations": [],
                    "pros": ["cheap"],
                    "cons": ["creep unknown"],
                    "tradeoffs": ["speed against evidence"],
                }
            ],
        )

    selection_yaml(root, write)
    digest = input_sha256 or input_digest(load_record(root))
    selection_yaml(root, lambda data: data["assessment"].update(input_sha256=digest))


def test_a_material_profile_change_still_reopens_a_confirmed_selection(lamp_arm: Path) -> None:
    record_assessment(lamp_arm)
    second_profile(lamp_arm)
    result = impact_of(
        lamp_arm, lambda root: intent(root, "LMP-0001", lambda data: data.update(material_profile="petg_2"))
    )
    assert result.selection == SelectionComparison(compared=True, changed=True)
    assert result.status == "impact"


def test_two_equal_recorded_digests_over_different_inputs_report_the_selection_changed(
    lamp_arm: Path,
) -> None:
    """Each side's digest is `input_digest()` of its own inputs, so an input edit can't hide behind two equal
    recorded digests (FR-022, critique C5)."""
    record_assessment(lamp_arm)
    recorded = load_record(lamp_arm).manufacturing["selection"]
    before = read_side(lamp_arm)
    other_grade(lamp_arm)
    after = read_side(lamp_arm)
    assert after.record.manufacturing["selection"] == recorded, (
        "the recorded assessment is the same on both sides"
    )
    assert compared(lamp_arm, before, after).selection == SelectionComparison(compared=True, changed=True)


def test_an_assessment_of_other_inputs_is_reopened_without_a_change(lamp_arm: Path) -> None:
    """Whether the recorded assessment is current is FR-044's fact, not the comparison's: with no input change the
    selection is compared unchanged and the comparison is unchanged (test_digest.py covers the fact)."""
    record_assessment(lamp_arm, input_sha256="0" * 64)
    result = impact_of(lamp_arm)
    assert is_current(load_record(lamp_arm)) is False
    assert (result.selection, result.status) == (
        SelectionComparison(compared=True, changed=False),
        "unchanged",
    )


def test_without_digests_the_selection_is_not_compared(lamp_arm: Path) -> None:
    """A side without manufacturing/selection.yaml has no digest: the selection is not compared, never unchanged."""
    before = read_side(lamp_arm)
    (lamp_arm / "design" / SELECTION).unlink()
    other_grade(lamp_arm)
    after = read_side(lamp_arm)
    result = compared(lamp_arm, before, after)
    assert result.selection == SelectionComparison(compared=False)
    assert payload(result, reopen(result, before, after, shipped_table())).selection.changed is None


# --- class Cli ------------------------------------------------------------------------------------------------


def test_a_material_change_since_a_built_version_is_reported_and_nothing_is_written(lamp_arm: Path) -> None:
    """The prototype's stale creep obligation is one the lamp arm doesn't owe; its material-dependent support check
    stands in."""
    build(lamp_arm)
    before, now = sealed_v1(lamp_arm, load_record(lamp_arm)), current_record(lamp_arm)
    assert isinstance(before, Side) and isinstance(now, Side)
    assert input_digest(before.record) == input_digest(now.record), "nothing changed since v1"
    assert compared(lamp_arm, before, now).status == "unchanged"
    document(lamp_arm, "manufacturing/materials.yaml", lambda data: data["profiles"][0].update(revision=2))
    result = since_v1(lamp_arm)
    assert result.status == "impact"
    assert "material" in result.changed["LMP-0001"]
    assert "material" in result.stale_obligations["process.fdm.support@LMP-0001/print"]
    assert result.selection == SelectionComparison(compared=True, changed=True), (
        "materials.yaml is a selection input"
    )


# --- the change set (FR-057) ----------------------------------------------------------------------------------


def remove_the_socket_insert(root: Path) -> None:
    """LMP-0010, the head's threaded insert, removed with its joint and its operation."""
    shutil.rmtree(root / "design" / "parts" / "LMP-0010")
    assembly(root, lambda data: data["subassemblies"][1]["parts"].remove("LMP-0010"))
    assembly(root, lambda data: data.update(joints=[j for j in data["joints"] if j["child"] != "LMP-0010"]))
    operations(root, lambda ops: ops.remove(next(op for op in ops if op["id"] == "heat_set_socket_insert")))


def test_a_removed_part_is_a_removal_and_counts_toward_status(lamp_arm: Path) -> None:
    result = impact_of(lamp_arm, remove_the_socket_insert)
    assert "LMP-0010" in result.removals
    assert "LMP-0010" not in result.changed
    assert result.status == "impact"


def test_an_added_part_is_an_addition_whose_obligations_are_open_not_stale(lamp_arm: Path) -> None:
    """Deviation from the prototype, whose changed domains held a new subject: a new part has no evidence to
    stale, so it is only an addition (FR-057) and its obligations are open."""

    def add(root: Path) -> None:
        shutil.copytree(root / "design" / "parts" / "LMP-0001", root / "design" / "parts" / "LMP-0012")
        part(root, "LMP-0012", lambda data: data.update(PN="LMP-0012"))
        assembly(root, lambda data: data["subassemblies"][0]["parts"].append("LMP-0012"))

    result = impact_of(lamp_arm, add)
    assert result.additions == ("LMP-0012",)
    assert "LMP-0012" not in result.changed
    assert [ident for ident in result.stale_obligations if "LMP-0012" in ident] == []
    assert result.status == "impact"


# --- IR-068, impact side --------------------------------------------------------------------------------------


def clearance(pair: list[str]) -> dict[str, Any]:
    return {
        "id": "IF-090",
        "from": "base_sub",
        "to": "lower_link",
        "type": "clearance",
        "description": "keep the ring clear of the lower link",
        "pair": pair,
        "min_clearance_mm": 1.0,
    }


def test_an_interface_named_by_occurrence_keeps_the_fingerprint_of_its_part(lamp_arm: Path) -> None:
    """IR-068, impact side: IF-090's pair names the ring by its occurrence @ring-elbow. The occurrence resolver
    selection reads puts the ring in the interface's fingerprint, so a change of the ring changes IF-090."""
    interfaces(lamp_arm, lambda data: data["interfaces"].append(clearance(["@ring-elbow", "LMP-0002"])))
    result = impact_of(
        lamp_arm, partial(part, pn=RING, change=lambda data: data.update(finish="TST zinc flake"))
    )
    assert "finish" in result.changed["IF-090"]
    assert "finish" in result.changed[RING]
    assert result.findings == ()


def test_an_interface_end_that_names_no_occurrence_gives_one_finding(lamp_arm: Path) -> None:
    interfaces(lamp_arm, lambda data: data["interfaces"].append(clearance(["@ring-nowhere", "LMP-0002"])))
    result = impact_of(lamp_arm)
    assert [(found.code, found.subject) for found in result.findings] == [
        ("selection.occurrence_unresolved", "@ring-nowhere")
    ]


def test_an_operation_named_by_occurrence_goes_stale_on_a_change_of_that_occurrence_s_part(
    lamp_arm: Path,
) -> None:
    """FR-025: ring_base installs the ring by its occurrence @ring-base, so the ring's model is a member of the
    operation's geometry and a new ring model stales the operation's access check."""
    result = impact_of(lamp_arm, geometry=moved_geometry(lamp_arm, RING))
    assert "geometry" in result.changed["op:ring_base"]
    assert "geometry" in result.stale_obligations["assembly.access@op:ring_base"]
    assert result.findings == ()


def surface_and_installer_by_occurrence(ring: str, installer: str) -> Change:
    """IF-002's functional surface names the ring by occurrence `ring`, and ring_base installs `installer`."""

    def change(root: Path) -> None:
        loaded_stop(root)
        surface = {"PN": RING, "occurrence": ring, "feature": "groove", "role": "seat"}
        interfaces(
            root,
            lambda data: data["interfaces"][1]["functional"].update(
                surfaces=[{**surface, "dimension_state": "as_manufactured"}]
            ),
        )
        operations(root, lambda ops: next(op for op in ops if op["id"] == "ring_base").update(part=installer))

    return change


def test_a_functional_surface_or_operation_occurrence_that_names_none_gives_one_finding_each(
    lamp_arm: Path,
) -> None:
    """Both in-process sides name the same two references at the same paths: each is reported once."""
    surface_and_installer_by_occurrence("@ring-nowhere", "@ring-gone")(lamp_arm)
    result = impact_of(lamp_arm)
    assert sorted((found.path, found.pointer, found.subject) for found in result.findings) == [
        ("design/assembly.yaml", "/operations/4/part", "@ring-gone"),
        ("design/interfaces.yaml", "/interfaces/1/functional/surfaces/0/occurrence", "@ring-nowhere"),
    ]
    assert all(found.message.startswith("current side: ") for found in result.findings)


def test_an_unresolved_reference_fixed_since_a_built_version_is_named_on_the_earlier_side(
    lamp_arm: Path,
) -> None:
    """The sealed side's references are resolved too, each finding at its path in the version's snapshot."""
    interfaces(lamp_arm, lambda data: data["interfaces"].append(clearance(["@ring-nowhere", "LMP-0002"])))
    surface_and_installer_by_occurrence("@ring-nowhere", "@ring-gone")(lamp_arm)
    build(lamp_arm)
    added = len(load_record(lamp_arm).interfaces.interfaces) - 1
    interfaces(lamp_arm, lambda data: data["interfaces"][added].update(pair=["@ring-elbow", "LMP-0002"]))
    surface_and_installer_by_occurrence("@ring-elbow", "@ring-base")(lamp_arm)
    result = since_v1(lamp_arm)
    assert sorted((found.path, found.pointer, found.subject) for found in result.findings) == [
        (f"{SNAPSHOT}/assembly.yaml", "/operations/4/part", "@ring-gone"),
        (f"{SNAPSHOT}/interfaces.yaml", "/interfaces/1/functional/surfaces/0/occurrence", "@ring-nowhere"),
        (f"{SNAPSHOT}/interfaces.yaml", f"/interfaces/{added}/pair/0", "@ring-nowhere"),
    ]
    assert all(found.message.startswith("earlier side: ") for found in result.findings)


# --- an unread side (FR-031, FR-070, FR-076) ------------------------------------------------------------------


def unreadable_snapshot_selection(root: Path) -> str:
    """A sealed selection that doesn't read, sealed as it is, so the seal re-hash passes and the read names it;
    the version manifest's new sha256."""
    (root / SNAPSHOT / SELECTION).write_text("status: [not, a, status\n", encoding="utf-8")
    manifest = root / SEALED / "manifest.json"
    fields = json.loads(manifest.read_text(encoding="utf-8"))
    del fields["files"]
    return seal(root / SEALED, **fields)


def test_an_unreadable_earlier_selection_side_with_a_matching_current_digest_is_incomplete(
    lamp_arm: Path,
) -> None:
    record_assessment(lamp_arm)
    built_with_ledger(lamp_arm)
    readable = since_v1(lamp_arm)
    resealed = unreadable_snapshot_selection(lamp_arm)
    assert is_current(load_record(lamp_arm)) is True, "the current digest still matches"
    earlier = sealed_v1(lamp_arm, load_record(lamp_arm))
    assert isinstance(earlier, NoSide)
    result = compared(lamp_arm, earlier, current_record(lamp_arm))
    assert result.status == "incomplete"
    assert result.selection == SelectionComparison(compared=False)
    assert result.incomplete == (UnreadInput(f"{SNAPSHOT}/{SELECTION}", ("LMP-0001",)),)
    assert result.carry_forward == readable.carry_forward != ()
    assert result.stale_evidence == readable.stale_evidence
    assert (result.changed, result.additions, result.removals, result.stale_obligations) == ({}, (), (), {})
    assert result.since == Since("v1", resealed)
    assert {found.path for found in result.findings} == {f"{SNAPSHOT}/{SELECTION}"}


def test_an_unreadable_current_selection_side_is_incomplete(lamp_arm: Path) -> None:
    """A caller whose current record doesn't load forms no side from it: nothing of the current side is read, so
    no change, no stale evidence and no carry-forward is proved."""
    record_assessment(lamp_arm)
    build(lamp_arm)
    earlier = sealed_v1(lamp_arm, load_record(lamp_arm))
    (lamp_arm / "design" / SELECTION).write_text("status: [not, a, status\n", encoding="utf-8")
    with pytest.raises(RecordError) as refused:
        load_record(lamp_arm)
    current = NoSide(tuple(refused.value.findings()))
    result = compared(lamp_arm, earlier, current)
    assert result.status == "incomplete"
    assert result.selection == SelectionComparison(compared=False)
    assert result.incomplete == (UnreadInput(f"design/{SELECTION}", ("LMP-0001",)),)
    assert (result.changed, result.stale_evidence, result.carry_forward) == ({}, {}, ())


def test_an_unreadable_current_selection_alone_leaves_the_rest_of_the_comparison_as_computed(
    lamp_arm: Path,
) -> None:
    """FR-070: no fingerprint domain reads the selection, so a current selection.yaml that does not read leaves
    only the selection not compared. The comparison is incomplete, and its changes, stale evidence and
    carry-forward are those of the readable comparison."""
    record_assessment(lamp_arm)
    built_with_ledger(lamp_arm)
    other_grade(lamp_arm)
    readable = since_v1(lamp_arm)
    (lamp_arm / "design" / SELECTION).write_text("status: [not, a, status\n", encoding="utf-8")
    snapshot = tree(lamp_arm)
    current = current_read_side(lamp_arm, read_record(lamp_arm))
    assert tree(lamp_arm) == snapshot, "reading the current record wrote to the project"
    assert isinstance(current, Side) and current.unread
    earlier = sealed_v1(lamp_arm, current.record)
    result = compared(lamp_arm, earlier, current)
    assert result.status == "incomplete"
    assert result.selection == SelectionComparison(compared=False)
    assert result.incomplete == (UnreadInput(f"design/{SELECTION}", ("LMP-0001",)),)
    assert result.stale_evidence == readable.stale_evidence != {}
    assert result.carry_forward == readable.carry_forward != ()
    assert (result.changed, result.stale_obligations) == (readable.changed, readable.stale_obligations)
    assert {found.path for found in result.findings} == {f"design/{SELECTION}"}


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_a_current_selection_and_model_that_do_not_read_are_both_named(lamp_arm: Path) -> None:
    """FR-070 and the contract's `incomplete`: when the selection and a model source both fail to read, the
    comparison names both inputs, not only the one that stopped the side forming."""
    built_with_ledger(lamp_arm)
    earlier = sealed_v1(lamp_arm, load_record(lamp_arm))
    (lamp_arm / "design" / SELECTION).write_text("status: [not, a, status\n", encoding="utf-8")
    model = lamp_arm / "design/parts/LMP-0001/model.py"
    model.chmod(0)
    try:
        current = current_read_side(lamp_arm, read_record(lamp_arm))
    finally:
        model.chmod(0o644)
    assert isinstance(current, NoSide)
    result = compared(lamp_arm, earlier, current)
    assert result.status == "incomplete"
    assert {entry.input for entry in result.incomplete} == {
        f"design/{SELECTION}",
        "design/parts/LMP-0001/model.py",
    }


def test_a_broken_current_inventory_is_incomplete_and_names_every_subject(lamp_arm: Path) -> None:
    """FR-031 through the comparison: a broken inventory is a named problem and never an empty result."""
    before = read_side(lamp_arm)
    assembly(lamp_arm, lambda data: data["occurrences"].append({**data["occurrences"][0]}))
    current = current_record(lamp_arm)
    assert isinstance(current, NoSide)
    result = compared(lamp_arm, before, current)
    assert result.status == "incomplete"
    assert result.findings == current.findings
    subjects = set(before.fingerprints())
    assert {unread.input for unread in result.incomplete} == {found.path for found in current.findings}
    assert all(set(unread.subjects) == subjects for unread in result.incomplete)


def test_a_refused_side_raises(lamp_arm: Path) -> None:
    refused = version_side(lamp_arm, load_record(lamp_arm), "v9", legacy_record=True)
    assert isinstance(refused, NoSide) and refused.refused
    with pytest.raises(ValueError, match="refused side"):
        compare(refused, read_side(lamp_arm))


# --- the payload (FR-056) -------------------------------------------------------------------------------------


NOTHING_REOPENED = Reopened(None, (), (), ())


def wide(count: int) -> Impact:
    """A comparison with `count` changed subjects and stale obligations, listed in reverse key order."""
    keys = [f"TST-{number:04d}" for number in reversed(range(1, count + 1))]
    return Impact(
        "impact",
        {key: ("geometry",) for key in keys},
        (),
        (),
        {f"cad.readback@{key}": ("geometry",) for key in keys},
        {},
        (),
        SelectionComparison(compared=False),
    )


def test_the_payload_cuts_each_list_at_the_bound_and_the_in_process_result_keeps_every_item() -> None:
    count = IMPACT_MAX_ENTRIES + 5
    result = wide(count)
    last = f"TST-{count:04d}"
    assert last in result.changed and len(result.stale_obligations) == count, (
        "the in-process result is never cut"
    )
    shown = payload(result, NOTHING_REOPENED)
    assert len(shown.changed) == len(shown.stale_obligations) == IMPACT_MAX_ENTRIES
    assert list(shown.changed) == sorted(shown.changed) and "TST-0001" in shown.changed
    assert last not in shown.changed
    assert {name.value: omitted for name, omitted in shown.truncated.items()} == {
        "changed": 5,
        "stale_obligations": 5,
    }


def test_the_payload_cuts_each_unread_input_s_subjects_and_counts_them_under_incomplete() -> None:
    """The inputs past the bound and the subjects past it in each kept input are summed in one count."""
    subjects = tuple(f"TST-{number:04d}" for number in range(IMPACT_MAX_ENTRIES + 7))
    unread = [
        UnreadInput(f"design/parts/TST-{number:04d}/part.yaml", subjects)
        for number in range(IMPACT_MAX_ENTRIES + 2)
    ]
    result = Impact(
        "incomplete", {}, (), (), {}, {}, (), SelectionComparison(compared=False), incomplete=tuple(unread)
    )
    shown = payload(result, NOTHING_REOPENED)
    assert len(shown.incomplete) == IMPACT_MAX_ENTRIES
    assert all(len(item.subjects) == IMPACT_MAX_ENTRIES for item in shown.incomplete)
    assert {name.value: omitted for name, omitted in shown.truncated.items()} == {
        "incomplete": 2 + IMPACT_MAX_ENTRIES * 7
    }
    assert len(result.incomplete[0].subjects) == IMPACT_MAX_ENTRIES + 7, "the in-process result is never cut"


def decided_beyond_the_bound(root: Path, extra: int) -> None:
    """The selection's one candidate decides `extra` more parts than LMP-0001, TST-0000 onwards."""
    record_assessment(root)

    def more(data: dict[str, Any]) -> None:
        parts = data["candidates"][0]["parts"]
        parts.extend({**copy.deepcopy(parts[0]), "PN": f"TST-{number:04d}"} for number in range(extra))

    selection_yaml(root, more)


def test_an_over_limit_comparison_through_the_payload_cuts_the_subjects_of_its_unread_input(
    lamp_arm: Path,
) -> None:
    """End to end: v1's selection decides more parts than the bound and the current selection.yaml does not
    read. The one unread input names every decided part; the payload keeps IMPACT_MAX_ENTRIES of them,
    validates against record/change-impact, and counts the rest under `incomplete`."""
    decided_beyond_the_bound(lamp_arm, IMPACT_MAX_ENTRIES + 5)
    build(lamp_arm)
    (lamp_arm / "design" / SELECTION).write_text("status: [not, a, status\n", encoding="utf-8")
    current = current_read_side(lamp_arm, read_record(lamp_arm))
    assert isinstance(current, Side)
    result = compared(lamp_arm, earlier := sealed_v1(lamp_arm, current.record), current)
    assert [unread.input for unread in result.incomplete] == [f"design/{SELECTION}"]
    subjects = result.incomplete[0].subjects
    assert len(subjects) == IMPACT_MAX_ENTRIES + 6
    shown = payload(result, reopen(result, earlier, current, shipped_table()))
    assert ChangeImpact.model_validate(shown.model_dump(mode="json", by_alias=True, exclude_none=True))
    assert list(shown.incomplete[0].subjects) == sorted(subjects)[:IMPACT_MAX_ENTRIES]
    assert {name.value: omitted for name, omitted in shown.truncated.items()} == {"incomplete": 6}


def test_the_payload_of_a_comparison_within_the_bound_is_whole(lamp_arm: Path) -> None:
    built_with_ledger(lamp_arm)
    other_grade(lamp_arm)
    earlier, current = sealed_v1(lamp_arm, load_record(lamp_arm)), current_record(lamp_arm)
    result = compared(lamp_arm, earlier, current)
    shown = payload(result, reopen(result, earlier, current, shipped_table())).model_dump(
        mode="json", by_alias=True, exclude_none=True
    )
    assert shown["truncated"] == {}
    assert shown["status"] == "impact"
    assert shown["since"]["version"] == "v1"
    assert shown["changed"]["LMP-0001"] == ["material"]
    assert shown["stale_evidence"]["EV-003"] == ["unrecorded"]
    assert shown["carry_forward"] == [{"evidence": "EV-002", "note": CARRY_FORWARD_NOTE}]
    assert shown["recheck"] == {"status": "complete", "stages": []}
    assert list(shown["stale_obligations"]) == sorted(result.stale_obligations)


# --- performance (SC, quickstart §8) ----------------------------------------------------------------------------


def grow_parts(root: Path, total: int) -> None:
    """The lamp arm grown to ``total`` parts: LMP-0012 up copy the base plate, with their own models."""
    folder = root / "design" / "parts"
    for number in range(12, total + 1):
        pn = f"LMP-{number:04d}"
        shutil.copytree(folder / "LMP-0001", folder / pn)
        part(root, pn, lambda data, pn=pn: data.update(PN=pn))
        (folder / pn / "model.py").write_text(f"# {pn}\n", encoding="utf-8")
    assembly(
        root,
        lambda data: data["subassemblies"][0]["parts"].extend(f"LMP-{n:04d}" for n in range(12, total + 1)),
    )


@dataclass(frozen=True)
class Work:
    """What one comparison computed: digests, fingerprint views formed, and assembly texts written."""

    digests: int
    views: int
    assembly_texts: int


def fingerprint_work(root: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Work, Impact]:
    """One comparison against a sealed v1, as flow.impact runs it: read the current record, read both sides,
    compare and form the payload. Returns its work and the result. `assembly_texts` counts the calls of the
    serializer under the cached projection of the assembly (`Canonical`), each of which writes the whole
    assembly. The tree is checked after, so its own reads are not counted."""
    build(root)
    other_grade(root)
    snapshot = tree(root)
    computed: list[str] = []
    views: list[str] = []
    texts: list[str] = []
    digest = fp.digest
    open_view = fp._Values.__init__  # noqa: SLF001
    write_text = fp.Canonical.__init__

    def counting(value: Any) -> str:
        computed.append("digest")
        return digest(value)

    def counting_view(self: Any, *args: Any, **kwargs: Any) -> None:
        views.append("view")
        open_view(self, *args, **kwargs)

    def counting_text(self: Any, value: Any) -> None:
        texts.append("text")
        write_text(self, value)

    with monkeypatch.context() as patch:
        patch.setattr(fp, "digest", counting)
        patch.setattr(fp._Values, "__init__", counting_view)  # noqa: SLF001
        patch.setattr(fp.Canonical, "__init__", counting_text)
        current = load_record(root)
        sealed = version_side(root, current, "v1", legacy_record=True)
        after = current_side(root, current)
        result = compare(sealed, after)
        payload(result, reopen(result, sealed, after, shipped_table()))
    assert tree(root) == snapshot, "the comparison wrote to the project"
    return Work(len(computed), len(views), len(texts)), result


def test_the_work_of_one_comparison_grows_by_a_fixed_number_of_digests_per_part(
    lamp_arm: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cause the plan's 2 s budget for a sealed 50-part record guarded: a walk over the parts that is
    quadratic. Counted in digests computed, the work of a comparison at 11, 30 and 50 parts lies on one line, so
    each part adds the same number and no part is walked once per other part."""
    work: dict[int, Work] = {}
    for last in (11, 30, 50):
        root = tmp_path / f"parts-{last}"
        shutil.copytree(lamp_arm, root)
        grow_parts(root, last)
        work[last], result = fingerprint_work(root, monkeypatch)
        assert len(load_record(root).parts) == last
    assert result.changed["LMP-0050"] == ("material",)
    per_part, remainder = divmod(work[50].digests - work[11].digests, 50 - 11)
    assert (per_part, remainder) == (36, 0)
    assert work[30].digests == work[11].digests + per_part * (30 - 11)


def test_the_whole_assembly_is_written_once_per_fingerprint_view_and_not_once_per_part(
    lamp_arm: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every made part's mounting domain holds the whole assembly, so a part that wrote it again would do work
    in proportion to the assembly for each part: quadratic, with the digests and the result unchanged. The
    projection is written once for each view, so the texts written are the same at 11, 30 and 50 parts, and no
    more than the two forms (the plain and the export-step one) of each view."""
    work = {}
    for last in (11, 30, 50):
        root = tmp_path / f"parts-{last}"
        shutil.copytree(lamp_arm, root)
        grow_parts(root, last)
        work[last], _ = fingerprint_work(root, monkeypatch)
    assert work[11].views >= 2
    assert {w.views for w in work.values()} == {work[11].views}
    assert {w.assembly_texts for w in work.values()} == {work[11].assembly_texts}
    assert work[50].assembly_texts <= 2 * work[50].views


def fifty_parts(root: Path) -> None:
    grow_parts(root, 50)


def one_comparison(root: Path) -> Impact:
    """Measured as flow.impact will run it: read the current record, read both sides, compare and form the
    payload."""
    current = load_record(root)
    sealed = version_side(root, current, "v1", legacy_record=True)
    after = current_side(root, current)
    result = compare(sealed, after)
    payload(result, reopen(result, sealed, after, shipped_table()))
    return result


def python_calls(root: Path) -> int:
    """The Python function calls of one comparison: a count that a busy machine doesn't change."""
    calls = 0

    def count(_frame: object, event: str, _arg: object) -> None:
        nonlocal calls
        calls += event == "call"

    one_comparison(root)  # a first run warms the process's caches, which the counted run then finds filled
    sys.setprofile(count)
    try:
        one_comparison(root)
    finally:
        sys.setprofile(None)
    return calls


def test_the_cost_of_a_comparison_grows_with_the_parts_not_with_their_square(
    lamp_arm: Path, tmp_path: Path
) -> None:
    """The plan's budget of 2 s for 50 parts is a wall time and runs on a quiet machine, under `just bench`. This
    is the same goal in a count of function calls, which doesn't move with the host's load: doubling the parts
    from 25 to 50 must not much more than double the calls, where a quadratic walk over the parts would
    quadruple them."""
    half = tmp_path / "half"
    shutil.copytree(lamp_arm, half)
    grow_parts(half, 25)
    grow_parts(lamp_arm, 50)
    for root in (half, lamp_arm):
        build(root)
        other_grade(root)

    calls_25, calls_50 = python_calls(half), python_calls(lamp_arm)

    assert calls_50 / calls_25 < 2.3


# The plan's budget for one comparison against a sealed 50-part record (plan.md, performance goals), on a
# quiet development machine, as `just bench` runs it.
COMPARE_BUDGET_SECONDS = 2.0


@pytest.mark.bench
def test_one_comparison_against_a_sealed_50_part_record_runs_under_2_s(
    lamp_arm: Path, record_property: Any
) -> None:
    """The assertion is on the process's CPU time, best of three; the wall time is recorded beside it. The tree
    is checked after the timed runs, so its own reads are not counted."""
    fifty_parts(lamp_arm)
    build(lamp_arm)
    other_grade(lamp_arm)
    snapshot = tree(lamp_arm)

    def run() -> tuple[float, float, Impact]:
        wall, cpu = time.perf_counter(), time.process_time()
        result = one_comparison(lamp_arm)
        return time.process_time() - cpu, time.perf_counter() - wall, result

    runs = [run() for _ in range(3)]
    assert tree(lamp_arm) == snapshot, "the comparison wrote to the project"
    cpu = min(seconds for seconds, _, _ in runs)
    wall = min(seconds for _, seconds, _ in runs)
    record_property("compare_50_parts_cpu_seconds", round(cpu, 3))
    record_property("compare_50_parts_wall_seconds", round(wall, 3))
    print(f"one comparison against a sealed 50-part record: best of 3 {cpu:.3f} s CPU, {wall:.3f} s wall")
    assert len(load_record(lamp_arm).parts) == 50
    assert runs[0][2].changed["LMP-0050"] == ("material",)
    assert cpu < COMPARE_BUDGET_SECONDS
