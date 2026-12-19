# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""record/rules/assembly_steps.py: the pin's order checks, ported unchanged (spec 006 FR-014, research R6).

Each test names its oracle: reference/skills/cad-record/tests/test_assembly_operations.py at release.toml
reference_commit 412b5d9, whose NormalizeTests (:44), NeverInstalledTests (:278), NeverInstalledPacketTests
(:365) and SchemaParity (:402) are ported here with their original assertions. The pin tests its per-step order
rules outside that file, so TestOrder ports cad-motion's kernel-free OrderTests (test_access.py:69), and
test_each_corpus_mutant_fails_the_order_and_its_twin_passes ports the order half of the cad-design corpus family
assembly_operations_order. The TST part numbers of the
packet cases are lamp-arm ones (TST-0101 is LMP-0001, TST-0102 is LMP-0008, TST-0103 is LMP-0002), because those
cases run the evidence assessment on a built copy of the lamp-arm record.

The pin's JointTests (:130) judge check_joints, which record/evidence/joints.py ports. Its cases pass in these
tests, in tests/record/evidence/ (SC-001):

- test_a_press_fit_without_retention_evidence_stays_unknown:
  test_evidence.py test_record_obligations_come_from_the_record (the press_base_pin row of the lamp-arm golden),
  and test_joints.py test_a_press_fit_without_retention_evidence_stays_unknown.
- test_a_host_softening_in_service_fails_the_joint:
  test_evidence.py test_a_joint_temperature_needs_a_valid_temperature (70 deg_C above the 60 deg_C limit).
- test_an_unknown_service_temperature_or_limit_stays_unknown:
  test_evidence.py test_record_obligations_come_from_the_record (the heat_set rows), and
  test_a_joint_temperature_needs_a_valid_temperature (a use-case temperature in mm).
- test_a_host_that_resolves_to_no_part_keeps_the_joint_unknown:
  test_joints.py test_a_host_that_resolves_to_no_part_keeps_the_joint_unknown.
- test_an_estimated_host_limit_can_fail_a_joint_but_never_pass_it:
  test_joints.py test_an_estimated_host_limit_can_fail_a_joint_but_never_pass_it.
- test_a_guideline_sourced_host_limit_never_passes_a_joint:
  test_joints.py test_a_guideline_sourced_host_limit_never_passes_a_joint.
- test_a_fastener_needs_sourced_engagement_torque_and_edge_distance:
  test_joints.py test_a_fastener_needs_sourced_engagement_torque_and_edge_distance.
- test_the_edge_distance_is_judged_against_its_criterion:
  test_joints.py test_the_edge_distance_is_judged_against_its_criterion.
- test_a_strict_edge_distance_criterion_is_refused_never_read_as_a_minimum:
  test_joints.py test_a_strict_edge_distance_criterion_is_refused_never_read_as_a_minimum.
"""

from __future__ import annotations

import copy
import json
import shutil
import types
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_contracts import violations
from benchhand_core.record.contracts import schema
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.obligations import required_checks
from benchhand_core.record.evidence.reader import read_built_version
from benchhand_core.record.evidence.view import view
from benchhand_core.record.model import Assembly, as_json
from benchhand_core.record.rules import assembly_steps as ops
from benchhand_core.record.rules.assembly import Inventory, inventory
from benchhand_core.record.store import load_record
from benchhand_core.record.validate import validate

from .conftest import REFERENCE_ROOT
from .evidence.conftest import build, seal_check

COMMON = "https://benchhand.github.io/benchhand/contracts/record/common.schema.json"
ASSEMBLY_SCHEMA = "https://benchhand.github.io/benchhand/contracts/record/assembly.schema.json"
ASSEMBLY_YAML = "design/assembly.yaml"
TODAY = date(2026, 6, 1)

PRESS = {
    "id": "fit-bearing",
    "kind": "press_fit",
    "part": "TST-0003",
    "into": "TST-0001",
    "interface": "IF-001",
    "direction": [0, 0, -2],
    "acceptance": {"kind": "seated", "features": ["bearing_face", "seat_floor"]},
    "tools": ["arbor press"],
}


def unknown(reason: str) -> dict[str, Any]:
    return {"status": "unknown", "reason": reason}


def source(kind: str, reference: str = "TST", **extra: Any) -> dict[str, Any]:
    return {"kind": kind, "reference": reference, **extra}


def known(value: Any, basis: str = "measured", sources: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"status": "known", "value": value, "basis": basis, "sources": sources or []}


def common_violations(definition: str, instance: Any) -> list[Any]:
    return violations(f"{COMMON}#/$defs/{definition}", instance)


def tst_inventory(assembly: dict[str, Any]) -> Inventory:
    """The inventory of an assembly.yaml with no part records: the order checks read occurrences only."""
    placed, _ = inventory(Assembly.model_validate({"joints": [], **assembly}), {})
    return placed


def read_yaml(root: Path, rel: str) -> Any:
    return yaml.safe_load((root / "design" / rel).read_text(encoding="utf-8"))


def write_yaml(root: Path, rel: str, data: Any) -> None:
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    (root / "design" / rel).write_text(text, encoding="utf-8")


class TestNormalize:
    def test_operations_normalize_from_the_top_level_list(self) -> None:
        """test_assembly_operations.py:45 test_operations_normalize_from_the_top_level_list."""
        current = ops.normalize({"operations": [PRESS]})
        assert current.authority == "operations"
        [op] = current.items
        assert op.direction == (0.0, 0.0, -1.0)
        assert op.installs and op.geometric_acceptance
        assert op.tool_names == ("arbor press",)
        assert not (op.tools[0].declared or op.tools[0].reach_known)
        assert op.tools[0].envelope_artifact is None

    @pytest.mark.parametrize(
        "assembly",
        [
            {"operations": [PRESS], "drawing": {"operations": [PRESS]}},
            {"drawing": {"number": "D-1", "operations": [PRESS]}},
        ],
    )
    def test_drawing_operations_are_refused_beside_or_instead_of_the_top_level_list(
        self, assembly: dict[str, Any]
    ) -> None:
        """test_assembly_operations.py:54 test_drawing_operations_are_refused_beside_or_instead_of_the_top_level_list."""
        with pytest.raises(ops.OperationsError) as caught:
            ops.normalize(assembly)
        assert caught.value.code == "intent.dual_authority"

    def test_unknown_or_absent_operations_stay_unknown(self) -> None:
        """test_assembly_operations.py:61 test_unknown_or_absent_operations_stay_unknown."""
        current = ops.normalize({"operations": unknown("not planned yet")})
        assert (current.items, current.unknown) == ((), "not planned yet")
        absent = ops.normalize({"subassemblies": []})
        assert (absent.authority, absent.unknown) == ("none", "assembly.yaml records no operations")

    @pytest.mark.parametrize(
        ("name", "items"),
        [
            ("unknown kind", [{**copy.deepcopy(PRESS), "kind": "glue"}]),
            ("press fit without interface", [{k: v for k, v in PRESS.items() if k != "interface"}]),
            (
                "close without closes",
                [{"id": "shut", "kind": "close", "part": "TST-0002", "into": "TST-0001"}],
            ),
            ("zero direction", [{**copy.deepcopy(PRESS), "direction": [0, 0, 0]}]),
            (
                "seated with one feature",
                [{**copy.deepcopy(PRESS), "acceptance": {"kind": "seated", "features": ["a"]}}],
            ),
            ("repeated id", [PRESS, PRESS]),
            ("tool without name", [{**copy.deepcopy(PRESS), "tool_access": [{"approach": [0, 0, -1]}]}]),
        ],
    )
    def test_malformed_operations_are_refused(self, name: str, items: list[dict[str, Any]]) -> None:
        """test_assembly_operations.py:67 test_malformed_operations_are_refused."""
        with pytest.raises(ops.OperationsError):
            ops.normalize({"operations": items})

    def test_a_step_given_as_read_only_mappings_normalizes_as_a_dict_does(self) -> None:
        """assembly_operations.py:299 and :334 at 412b5d9: a step is any Mapping, and its acceptance is read in
        place, so a read-only proxy normalizes as a dict does. The step keeps its own shallow copy, so a key the
        caller adds afterwards doesn't reach it."""
        entry = {**PRESS, "acceptance": types.MappingProxyType(dict(PRESS["acceptance"]))}
        [op] = ops.normalize({"operations": [types.MappingProxyType(entry)]}).items
        assert ops.summary(ops.Operations("operations", (op,))) == ops.summary(
            ops.normalize({"operations": [PRESS]})
        )
        entry["inspection"] = "look"
        assert "inspection" not in op.raw

    def test_a_tool_envelope_names_its_solid_only_when_its_fact_cites_one(self) -> None:
        """test_assembly_operations.py:85 test_a_tool_envelope_names_its_solid_only_when_its_fact_cites_one."""
        cad = source(
            "supplier", "TST socket CAD", artifact="manufacturing/sources/socket.step", sha256="a" * 64
        )
        envelope = known("TST socket", "supplier_typical", sources=[cad])
        reach = known({"value": 80, "units": "mm"}, "supplier_typical", sources=[source("supplier")])
        item = {
            **PRESS,
            "tool_access": [
                {"tool": "socket", "approach": [0, 0, -1], "envelope": envelope, "reach": reach},
                {"tool": "wrench", "envelope": known("open-end wrench")},
            ],
        }
        [op] = ops.normalize({"operations": [item]}).items
        socket, wrench = op.tools[1:]
        assert socket.envelope_artifact == ("manufacturing/sources/socket.step", "a" * 64)
        assert socket.reach_known
        assert wrench.envelope_artifact is None

    def test_a_normalized_record_reads_the_same_operations(self, lamp_arm: Path) -> None:
        """test_assembly_operations.py:96 test_a_normalized_record_reads_the_same_operations, on the lamp-arm
        record with the pin's tst_record operation in LMP part numbers."""
        document = read_yaml(lamp_arm, "assembly.yaml")
        document["operations"] = [
            {
                "id": "fit_bearing",
                "kind": "press_fit",
                "part": "LMP-0005",
                "into": "LMP-0002",
                "interface": "IF-001",
                "direction": [0, 0, -1],
                "acceptance": {"kind": "seated", "features": ["bearing_face", "seat_floor"]},
            }
        ]
        write_yaml(lamp_arm, "assembly.yaml", document)
        from_record = ops.from_record(load_record(lamp_arm))
        direct = ops.normalize(read_yaml(lamp_arm, "assembly.yaml"))
        assert ops.summary(from_record) == ops.summary(direct)
        assert from_record.ids == ("fit_bearing",)

    def test_a_declared_insertion_path_arrives_along_the_direction(self) -> None:
        """test_assembly_operations.py:106 test_a_declared_insertion_path_arrives_along_the_direction."""
        item = {**PRESS, "path": {"start": [10, 0, 30], "via": [[0, 0, 30]]}}
        [op] = ops.normalize({"operations": [item]}).items
        assert op.path == ((10.0, 0.0, 30.0), (0.0, 0.0, 30.0))
        assert ops.summary(ops.normalize({"operations": [item]}))[0]["path"] == [
            [10.0, 0.0, 30.0],
            [0.0, 0.0, 30.0],
        ]
        [request] = ops.access_plan(ops.normalize({"operations": [item]}))
        assert request.path == op.path
        [default] = ops.access_plan(ops.normalize({"operations": [PRESS]}))
        assert default.path is None, "without a path the straight line along direction is the default"
        refused = {
            "last leg across the direction": {**PRESS, "path": {"start": [10, 0, 30]}},
            "last leg against the direction": {**PRESS, "path": {"start": [0, 0, -5]}},
            "a leg of zero length": {**PRESS, "path": {"start": [0, 0, 30], "via": [[0, 0, 30]]}},
            "a path on an inspection": {
                "id": "look",
                "kind": "inspect",
                "part": "TST-0003",
                "direction": [0, 0, -1],
                "acceptance": {"kind": "inspected", "features": ["bore"]},
                "path": {"start": [0, 0, 5]},
            },
            "edge distance on a closure": {
                "id": "shut",
                "kind": "close",
                "part": "TST-0002",
                "into": "TST-0001",
                "closes": ["TST-0003"],
                "edge_distance": {},
            },
        }
        for name, bad in refused.items():
            with pytest.raises(ops.OperationsError):
                ops.normalize({"operations": [bad]})
                pytest.fail(name)


class TestNeverInstalled:
    """An occurrence no operation installs, other than the one base, is a missing installing operation."""

    PNS = ("TST-0101", "TST-0102", "TST-0103")
    SEAT = {
        "id": "seat-bearing",
        "kind": "press_fit",
        "part": "TST-0102",
        "into": "TST-0101",
        "interface": "IF-001",
        "direction": [0, 0, -1],
        "acceptance": {"kind": "seated", "features": ["outer_face", "seat_floor"]},
    }
    COVER = {
        "id": "fit-cover",
        "kind": "join",
        "part": "TST-0103",
        "into": "TST-0101",
        "direction": [0, 0, -1],
        "acceptance": {"kind": "standoff", "features": ["cover_foot", "housing_top"]},
    }

    def check(
        self, items: list[dict[str, Any]], pns: tuple[str, ...] = PNS, with_inventory: bool = True
    ) -> ops.OrderReport:
        placed = tst_inventory({"subassemblies": [{"id": "main", "title": "Main", "parts": list(pns)}]})
        return ops.check_order(ops.normalize({"operations": items}), placed if with_inventory else None)

    def test_an_occurrence_no_operation_names_fails_the_product_order(self) -> None:
        """test_assembly_operations.py:291 test_an_occurrence_no_operation_names_fails_the_product_order."""
        report = self.check([self.SEAT])
        [finding] = report.findings
        assert (finding["code"], finding["subject"], finding["severity"]) == (
            "assembly.never_installed",
            {"PN": "TST-0103"},
            "critical",
        )
        assert "TST-0103" in finding["measured"]["text"]
        assert finding["criterion"]["source"]["origin"] == "benchhand"
        row = report.outcome("assembly.order@product")
        assert (row["outcome"], row["findings"]) == ("fail", [finding["id"]])
        assert report.outcome("assembly.order@op:seat-bearing")["outcome"] == "pass"
        for item in report.findings:
            assert common_violations("finding", item) == [], item["id"]
        for outcome in report.outcomes:
            assert common_violations("obligation_outcome", outcome) == [], outcome["obligation"]

    def test_every_occurrence_installed_or_receiving_passes(self) -> None:
        """test_assembly_operations.py:307 test_every_occurrence_installed_or_receiving_passes."""
        report = self.check([self.SEAT, self.COVER])
        assert report.findings == ()
        assert {row["obligation"] for row in report.outcomes} == {
            "assembly.order@op:seat-bearing",
            "assembly.order@op:fit-cover",
            "assembly.order@product",
        }
        assert report.outcome("assembly.order@product")["outcome"] == "pass"

    def test_each_missing_installer_is_named(self) -> None:
        """test_assembly_operations.py:314 test_each_missing_installer_is_named."""
        report = self.check([self.SEAT], pns=(*self.PNS, "TST-0104"))
        assert sorted(f["subject"]["PN"] for f in report.findings) == ["TST-0103", "TST-0104"]

    def test_a_receiver_nobody_installs_is_a_second_base(self) -> None:
        """test_assembly_operations.py:318 test_a_receiver_nobody_installs_is_a_second_base. The screw fastens
        into the cover; the bearing presses into the housing; nothing installs either receiver. The sequence
        names the housing first, so the housing is the base and the cover floats."""
        screw = {**self.SEAT, "id": "fasten-cover", "kind": "fasten", "part": "TST-0104", "into": "TST-0103"}
        report = self.check([self.SEAT, screw], pns=(*self.PNS, "TST-0104"))
        [finding] = report.findings
        assert (finding["code"], finding["subject"]) == ("assembly.never_installed", {"PN": "TST-0103"})
        assert "TST-0101" in finding["measured"]["text"], "the finding names the base it floats beside"
        assert report.outcome("assembly.order@product")["outcome"] == "fail"

    def test_a_part_only_closed_over_is_a_second_base(self) -> None:
        """test_assembly_operations.py:328 test_a_part_only_closed_over_is_a_second_base."""
        close = {
            "id": "fit-cover",
            "kind": "close",
            "part": "TST-0103",
            "into": "TST-0101",
            "closes": ["TST-0102"],
            "direction": [0, 0, -1],
        }
        report = self.check([close])
        assert [f["subject"]["PN"] for f in report.findings] == ["TST-0102"]

    def test_occurrences_whose_ids_differ_only_by_dash_or_underscore_get_distinct_finding_ids(self) -> None:
        """test_assembly_operations.py:334
        test_occurrences_whose_ids_differ_only_by_dash_or_underscore_get_distinct_finding_ids."""
        names = (("base", "TST-0101"), ("clip-a", "TST-0102"), ("clip_a", "TST-0102"), ("clip-b", "TST-0102"))
        record = {
            "occurrences": [{"id": name, "PN": pn} for name, pn in names],
            "subassemblies": [
                {"id": "main", "title": "Main", "occurrences": ["@base", "@clip-a", "@clip_a", "@clip-b"]}
            ],
        }
        join = {**self.COVER, "id": "mount-clip", "part": "@clip-b", "into": "@base"}
        report = ops.check_order(ops.normalize({"operations": [join]}), tst_inventory(record))
        ids = [f["id"] for f in report.findings]
        assert len(report.findings) == 2, ids
        assert len(set(ids)) == 2, ids
        assert report.outcome("assembly.order@product")["findings"] == ids

    def test_one_base_plus_installed_parts_is_clean(self) -> None:
        """test_assembly_operations.py:347 test_one_base_plus_installed_parts_is_clean."""
        chain = {**self.SEAT, "id": "mount-cover", "part": "TST-0103", "into": "TST-0102"}
        assert self.check([self.SEAT, chain]).findings == ()

    def test_an_empty_known_sequence_over_two_parts_leaves_one_floating(self) -> None:
        """test_assembly_operations.py:351 test_an_empty_known_sequence_over_two_parts_leaves_one_floating."""
        report = self.check([], pns=("TST-0101", "TST-0102"))
        [finding] = report.findings
        assert finding["code"] == "assembly.never_installed"
        assert report.outcome("assembly.order@product")["outcome"] == "fail"

    def test_an_empty_known_sequence_over_one_part_is_its_base(self) -> None:
        """test_assembly_operations.py:357 test_an_empty_known_sequence_over_one_part_is_its_base."""
        report = self.check([], pns=("TST-0101",))
        assert report.findings == ()
        assert report.outcome("assembly.order@product")["outcome"] == "pass"

    def test_without_an_inventory_there_is_no_occurrence_to_miss(self) -> None:
        """test_assembly_operations.py:362 test_without_an_inventory_there_is_no_occurrence_to_miss."""
        assert self.check([self.SEAT], with_inventory=False).findings == ()


# The packet cases' parts, in lamp-arm part numbers: TST-0101, TST-0102 and TST-0103.
HOUSING, BEARING, COVER_PART = "LMP-0001", "LMP-0008", "LMP-0002"
LMP = {"TST-0101": HOUSING, "TST-0102": BEARING, "TST-0103": COVER_PART}


def in_lamp_arm(step: dict[str, Any]) -> dict[str, Any]:
    """`step` with its TST part numbers replaced by the lamp-arm ones."""
    return {**step, "part": LMP[step["part"]], "into": LMP[step["into"]]}


def check_packet(expected: list[dict[str, Any]], report: ops.OrderReport) -> dict[str, Any]:
    """The packet of `expected` from this run's outcomes and findings, as the pin's check_packet.build
    (check_packet.py:38) writes it."""
    outcomes = list(report.outcomes)
    ids = {o["id"] for o in expected}
    complete = ids <= {row["obligation"] for row in outcomes}
    states = [row["outcome"] for row in outcomes if row["obligation"] in ids]
    result = (
        "fail"
        if "fail" in states
        else "unknown"
        if ("unknown" in states or not complete)
        else "not_assessed"
        if "not_assessed" in states
        else "pass"
    )
    scope = [o["subject"] for o in expected if not o["subject"].get("product")] or [{"product": True}]
    unique_scope = [dict(s) for s in {json.dumps(s, sort_keys=True): s for s in scope}.values()]
    return {
        "schema_version": 1,
        "record_version": 3,
        "producer": "test producer",
        "scope": unique_scope,
        "expected": expected,
        "outcomes": outcomes,
        "findings": list(report.findings),
        "dependencies": {},
        "complete": complete,
        "result": result,
    }


class TestNeverInstalledPacket:
    """A missing installer reaches the user through the packet and the evidence assessment, not only check_order."""

    PNS = (HOUSING, BEARING, COVER_PART)
    SEAT = in_lamp_arm(TestNeverInstalled.SEAT)

    def assessed(
        self, root: Path, items: list[dict[str, Any]], pns: tuple[str, ...] = PNS
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """(the expected assembly.order obligations, the assessment) of the lamp-arm record reduced to `pns`
        in one subassembly with `items` as its steps, built as v1 with check_order's packet."""
        assembly = {
            "subassemblies": [{"id": "main", "title": "Main", "parts": list(pns)}],
            "joints": [],
            "operations": items,
        }
        write_yaml(root, "assembly.yaml", assembly)
        version_sha = build(root, carried=("assembly-access",))
        record = load_record(root)
        placed, _ = inventory(record.assembly, record.parts)
        report = ops.check_order(ops.normalize(as_json(record.assembly)), placed)
        obligations = required_checks(view(record)).obligations
        expected = [as_json(o) for o in obligations if o.family == "assembly.order"]
        bundle = root / ".benchhand" / "sealed" / "checks" / "v1" / "assembly-access"
        bundle.mkdir(parents=True)
        (bundle / "result.json").write_text(
            json.dumps(check_packet(expected, report), indent=1), encoding="utf-8"
        )
        seal_check(bundle, version_manifest_sha256=version_sha)
        built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
        result = assess(record, built, TODAY).model_dump(mode="json", by_alias=True, exclude_none=True)
        return expected, result

    @staticmethod
    def results(result: dict[str, Any]) -> dict[str, str]:
        return {status["obligation"]["id"]: status["result"] for status in result["statuses"]}

    def test_the_product_order_obligation_is_required_and_fails_a_missing_installer(
        self, lamp_arm: Path
    ) -> None:
        """test_assembly_operations.py:381
        test_the_product_order_obligation_is_required_and_fails_a_missing_installer."""
        expected, result = self.assessed(lamp_arm, [self.SEAT])
        assert "assembly.order@product" in {o["id"] for o in expected}
        assert self.results(result)["assembly.order@product"] == "fail"
        assert "packet.invalid" not in {f["code"] for f in result["findings"]}

    def test_removing_the_sole_installer_of_a_two_part_assembly_fails_the_product_order(
        self, tmp_path: Path, lamp_arm: Path
    ) -> None:
        """test_assembly_operations.py:387
        test_removing_the_sole_installer_of_a_two_part_assembly_fails_the_product_order. The operation is the
        sole installer, so removing it empties the list. Each run takes its own copy, as the pin's does."""
        pns = (HOUSING, BEARING)
        again = tmp_path / "again"
        shutil.copytree(lamp_arm / "design", again / "design")
        full = self.assessed(lamp_arm, [self.SEAT], pns)[1]
        assert self.results(full)["assembly.order@product"] == "pass"
        _, result = self.assessed(again, [], pns)
        assert self.results(result)["assembly.order@product"] == "fail"

    def test_a_complete_sequence_passes_the_product_order_obligation(self, lamp_arm: Path) -> None:
        """test_assembly_operations.py:395 test_a_complete_sequence_passes_the_product_order_obligation."""
        cover = in_lamp_arm(TestNeverInstalled.COVER)
        _, result = self.assessed(lamp_arm, [self.SEAT, cover])
        assert self.results(result)["assembly.order@product"] == "pass"


# A step kind the published schema has before this module knows it. None now: bhn-b120 taught `hold`, the last.
SCHEMA_ONLY_KINDS: frozenset[str] = frozenset()


class TestSchemaParity:
    """The published record/assembly schema's assembly_operation and this module describe one set of steps.
    A kind added to one without the other fails here, apart from SCHEMA_ONLY_KINDS."""

    OPERATION = schema("assembly")["$defs"]["assembly_operation"]

    def test_the_schema_kinds_are_the_modules_kinds(self) -> None:
        """test_assembly_operations.py:408 test_the_schema_kinds_are_the_modules_kinds."""
        kinds = self.OPERATION["properties"]["kind"]["enum"]
        assert SCHEMA_ONLY_KINDS <= set(kinds)
        assert SCHEMA_ONLY_KINDS.isdisjoint(ops.KINDS)
        assert tuple(kind for kind in kinds if kind not in SCHEMA_ONLY_KINDS) == ops.KINDS

    def test_the_schema_requires_per_kind_what_the_module_requires(self) -> None:
        """test_assembly_operations.py:411 test_the_schema_requires_per_kind_what_the_module_requires."""
        required: dict[str, tuple[str, ...]] = {}
        for rule in self.OPERATION["allOf"]:
            kinds = rule["if"].get("properties", {}).get("kind")
            needs = rule.get("then", {}).get("required")
            if kinds and needs:
                for kind in kinds.get("enum", [kinds.get("const")]):
                    required[kind] = tuple(needs)
        assert SCHEMA_ONLY_KINDS.isdisjoint(ops.REQUIRED)
        assert {
            kind: needs for kind, needs in required.items() if kind not in SCHEMA_ONLY_KINDS
        } == ops.REQUIRED


# The pin's kernel-free order cases outside test_assembly_operations.py: cad-motion's OrderTests
# (reference/skills/cad-motion/tests/test_access.py:69) and the cad-design corpus family assembly_operations_order
# (reference/skills/cad-design/tests/mfg_corpus/families/assembly_operations_order.py), over the access fixture's
# five parts.
ACCESS_PNS = ("TST-0101", "TST-0102", "TST-0103", "TST-0104", "TST-0105")
ACCESS_FIXTURES = REFERENCE_ROOT / "skills" / "cad-motion" / "tests" / "fixtures"


def fixture_steps(name: str, socket_sha256: str = "0" * 64) -> list[dict[str, Any]]:
    """The operations of one of cad-motion's fixture files (test_access.py:49 `operations`)."""
    text = (ACCESS_FIXTURES / name).read_text(encoding="utf-8").replace("{socket_sha256}", socket_sha256)
    return yaml.safe_load(text)["operations"]


def reordered(items: list[dict[str, Any]], *ids: str) -> list[dict[str, Any]]:
    by_id = {item["id"]: item for item in items}
    return [copy.deepcopy(by_id[ident]) for ident in ids]


def access_inventory() -> Inventory:
    return tst_inventory({"subassemblies": [{"id": "main", "title": "Main", "parts": list(ACCESS_PNS)}]})


class TestOrder:
    """The pure order and closure check: closure before install fails; a valid order passes, its scope stated."""

    def check(self, items: list[dict[str, Any]]) -> ops.OrderReport:
        return ops.check_order(ops.normalize({"operations": items}), access_inventory())

    @staticmethod
    def assert_schema_valid(report: ops.OrderReport) -> None:
        for item in report.findings:
            assert common_violations("finding", item) == [], item["id"]
        for row in report.outcomes:
            assert common_violations("obligation_outcome", row) == [], row["obligation"]

    def test_a_bearing_cannot_be_installed_after_the_cover_closes_it(self) -> None:
        """cad-motion test_access.py:83 test_a_bearing_cannot_be_installed_after_the_cover_closes_it. The
        bracket and screw complete the assembly, so the closure is the only defect."""
        rest = reordered(fixture_steps("blocked_socket.yaml"), "mount-bracket", "fasten-cover")
        report = self.check(fixture_steps("closed_bearing_install.yaml") + rest)
        self.assert_schema_valid(report)
        assert report.outcome("assembly.order@op:fit-cover")["outcome"] == "pass"
        failed = report.outcome("assembly.order@op:seat-bearing")
        assert failed["outcome"] == "fail"
        [finding] = report.findings
        assert finding["code"] == "assembly.closed_before_install"
        assert finding["severity"] == "critical"
        assert "fit-cover encloses" in finding["measured"]["text"]
        assert failed["findings"] == [finding["id"]]

    def test_a_valid_order_passes_with_its_limited_scope(self) -> None:
        """cad-motion test_access.py:96 test_a_valid_order_passes_with_its_limited_scope."""
        report = self.check(fixture_steps("blocked_socket.yaml"))
        self.assert_schema_valid(report)
        steps = ("seat-bearing", "fit-cover", "mount-bracket", "fasten-cover")
        assert {row["obligation"]: row["outcome"] for row in report.outcomes} == {
            **{f"assembly.order@op:{ident}": "pass" for ident in steps},
            "assembly.order@product": "pass",
        }
        assert report.findings == ()
        assert "part paths and tool reach are assembly.access" in report.outcomes[0]["coverage"]

    def test_a_receiving_part_installed_later_and_a_late_predecessor_fail(self) -> None:
        """cad-motion test_access.py:106 test_a_receiving_part_installed_later_and_a_late_predecessor_fail."""
        items = fixture_steps("blocked_socket.yaml")
        late_into = reordered(items, "seat-bearing", "fasten-cover", "fit-cover", "mount-bracket")
        report = self.check(late_into)
        assert report.outcome("assembly.order@op:fasten-cover")["outcome"] == "fail"
        assert "assembly.into_absent" in {f["code"] for f in report.findings}
        constrained = copy.deepcopy(items)
        constrained[0]["predecessors"] = ["fit-cover"]
        report = self.check(constrained)
        assert report.outcome("assembly.order@op:seat-bearing")["outcome"] == "fail"
        assert "assembly.order_impossible" in {f["code"] for f in report.findings}

    def test_an_enclosed_part_cannot_be_disassembled_or_adjusted(self) -> None:
        """cad-motion test_access.py:118 test_an_enclosed_part_cannot_be_disassembled_or_adjusted."""
        pull = {
            "id": "pull-bearing",
            "kind": "disassemble",
            "part": "TST-0102",
            "into": "TST-0101",
            "direction": [0, 0, 1],
        }
        report = self.check(fixture_steps("blocked_socket.yaml") + [pull])  # the full sequence, then the pull
        assert report.outcome("assembly.order@op:pull-bearing")["outcome"] == "fail"
        assert {f["code"] for f in report.findings} == {"assembly.closed_before_install"}

    def test_unknown_operations_stay_unknown(self) -> None:
        """cad-motion test_access.py:124 test_unknown_operations_stay_unknown."""
        report = ops.check_order(ops.normalize({"operations": unknown("not planned yet")}))
        assert [(row["obligation"], row["outcome"]) for row in report.outcomes] == [
            ("intent.assembly_operations@product", "unknown")
        ]

    def test_the_access_plan_lists_obstacles_and_keeps_a_named_tool_unknown(self) -> None:
        """cad-motion test_access.py:129 test_the_access_plan_lists_obstacles_and_keeps_a_named_tool_unknown."""
        items = fixture_steps("blocked_socket.yaml")
        items[3]["tools"] = ["torque driver"]
        requests = ops.access_plan(ops.normalize({"operations": items}), access_inventory())
        plan = {request.operation.id: request for request in requests}
        assert plan["seat-bearing"].path_obstacles == frozenset()  # only the receiving housing is in place
        assert plan["fit-cover"].path_obstacles == frozenset({"TST-0102"})
        assert plan["fasten-cover"].tool_obstacles == frozenset(
            {"TST-0101", "TST-0102", "TST-0103", "TST-0105"}
        )
        assert plan["fasten-cover"].frame == "TST-0103"
        assert (
            "tool 'torque driver' is a name only: its reach and envelope are unknown"
            in plan["fasten-cover"].unknown
        )

    def test_the_access_plan_has_existing_equipment_as_an_obstacle_in_every_build(self) -> None:
        """FR-007, as validate walks it: existing equipment outside a sub-build's subassembly is in place from the
        start of the sub-build too, so it is an obstacle of the sub-build's steps once the plan is given it."""
        placed = tst_inventory(
            {
                "subassemblies": [
                    {"id": "main", "title": "Main", "parts": ["TST-0101", "TST-0109"]},
                    {
                        "id": "bench_sub",
                        "title": "Bench",
                        "parent": "main",
                        "parts": ["TST-0103", "TST-0104"],
                    },
                ]
            }
        )
        seated = {"direction": [0, 0, -1], "acceptance": {"kind": "seated", "features": ["a", "b"]}}
        items = [
            {"id": "bench", "kind": "bench", "part": "TST-0103", "sub_build": "bench_sub"},
            {
                "id": "fit",
                "kind": "place",
                "part": "TST-0104",
                "into": "TST-0103",
                "sub_build": "bench_sub",
                **seated,
            },
            {"id": "mount", "kind": "place", "part": "bench_sub", "into": "TST-0101", **seated},
        ]
        operations = ops.normalize({"operations": items})
        plan = {
            r.operation.id: r.tool_obstacles
            for r in ops.access_plan(operations, placed, frozenset({"TST-0109"}))
        }
        assert plan == {
            "bench": frozenset({"TST-0109"}),
            "fit": frozenset({"TST-0103", "TST-0109"}),
            "mount": frozenset({"TST-0101", "TST-0109"}),
        }
        without = {r.operation.id: r.tool_obstacles for r in ops.access_plan(operations, placed)}
        assert without["fit"] == frozenset({"TST-0103"})

    def test_the_access_plan_names_the_moving_part_and_a_removal(self) -> None:
        """cad-motion access.py:360 and :370 at 412b5d9 read `moving` (whether a part path is planned) and
        `removal` (whether it runs away from the receiver) from each request (assembly_operations.py:589): an
        install moves its part, an inspection moves none, and a disassemble moves its part out."""
        look = {
            "id": "look-bearing",
            "kind": "inspect",
            "part": "TST-0102",
            "acceptance": {"kind": "inspected", "features": ["outer_face"]},
        }
        pull = {
            "id": "pull-bearing",
            "kind": "disassemble",
            "part": "TST-0102",
            "into": "TST-0101",
            "direction": [0, 0, 1],
        }
        items = [fixture_steps("blocked_socket.yaml")[0], look, pull]
        requests = ops.access_plan(ops.normalize({"operations": items}), access_inventory())
        plan = {request.operation.id: (request.moving, request.removal) for request in requests}
        assert plan == {
            "seat-bearing": ("TST-0102", False),
            "look-bearing": (None, False),
            "pull-bearing": ("TST-0102", True),
        }

    def test_an_unresolved_reference_keeps_its_step_unknown_and_lists_what_it_could_name(self) -> None:
        """assembly_data.py:130-146 at 412b5d9: an `@id` that names no occurrence lists the explicit ones, a PN
        with no occurrence lists every occurrence, and a PN placed twice names its occurrences. The step's order
        stays unknown with that reason (assembly_operations.py:483), and its access request keeps it."""
        record = {
            "occurrences": [{"id": "left", "PN": "TST-0102"}, {"id": "right", "PN": "TST-0102"}],
            "subassemblies": [
                {"id": "main", "title": "Main", "parts": ["TST-0101"], "occurrences": ["@left", "@right"]}
            ],
        }
        placed = tst_inventory(record)
        seat = fixture_steps("blocked_socket.yaml")[0]
        cases = {
            "@missing": "@missing names no occurrence; explicit occurrences: @left, @right",
            "TST-0109": "TST-0109 names no occurrence; occurrences: TST-0101, @left, @right",
            "TST-0102": "TST-0102 is ambiguous: it is placed 2 times; name one of @left, @right",
        }
        for ref, reason in cases.items():
            operations = ops.normalize({"operations": [{**seat, "part": ref}]})
            row = ops.check_order(operations, placed).outcome("assembly.order@op:seat-bearing")
            assert (row["outcome"], row["uncertainty"]) == ("unknown", f"seat-bearing: {reason}"), ref
            [request] = ops.access_plan(operations, placed)
            assert reason in request.unknown, ref

    def test_a_step_on_a_part_not_in_place_and_a_closure_over_a_removed_part_fail(self) -> None:
        """assembly_operations.py:521 and :526 at 412b5d9, which no pin test reaches: an adjust of a part not
        yet installed, and a close over a part a disassemble took out, each fail `assembly.part_absent`."""
        adjust = {
            "id": "tune-bracket",
            "kind": "adjust",
            "part": "TST-0105",
            "acceptance": {"kind": "adjusted", "features": ["bracket_foot"]},
        }
        items = [adjust, *fixture_steps("blocked_socket.yaml")]
        report = self.check(items)
        assert report.outcome("assembly.order@op:tune-bracket")["outcome"] == "fail"
        assert [f["code"] for f in report.findings] == ["assembly.part_absent"]
        pull = {
            "id": "pull-bearing",
            "kind": "disassemble",
            "part": "TST-0102",
            "into": "TST-0101",
            "direction": [0, 0, 1],
        }
        report = self.check([items[1], pull, items[2], items[3], items[4]])
        [finding] = report.findings
        assert (finding["code"], finding["subject"]) == (
            "assembly.part_absent",
            {"assembly_operation": "fit-cover"},
        )
        assert "encloses TST-0102" in finding["measured"]["text"]


VALID = ("seat-bearing", "fit-cover", "fasten-cover", "mount-bracket")


def valid_steps() -> list[dict[str, Any]]:
    return reordered(fixture_steps("blocked_socket.yaml"), *VALID)


def closed_before_install(mutant: bool) -> list[dict[str, Any]]:
    """The mutant closes the cover over the bearing's seat first, and the bearing goes in after."""
    order = ("fit-cover", "seat-bearing", "mount-bracket", "fasten-cover") if mutant else VALID
    return reordered(fixture_steps("blocked_socket.yaml"), *order)


def receiving_part_later(mutant: bool) -> list[dict[str, Any]]:
    order = ("seat-bearing", "fasten-cover", "fit-cover", "mount-bracket") if mutant else VALID
    return reordered(fixture_steps("blocked_socket.yaml"), *order)


def predecessor_after(mutant: bool) -> list[dict[str, Any]]:
    items = valid_steps()
    if mutant:
        items[0]["predecessors"] = ["fit-cover"]  # seat-bearing must follow the cover, which comes after it
    return items


def enclosed_part_removed(mutant: bool) -> list[dict[str, Any]]:
    items = valid_steps()
    pull = {
        "id": "pull-bearing",
        "kind": "disassemble",
        "part": "TST-0102",
        "into": "TST-0101",
        "direction": [0, 0, 1],
    }
    return [*items, pull] if mutant else items


def part_never_installed(mutant: bool) -> list[dict[str, Any]]:
    items = valid_steps()
    return [i for i in items if i["id"] != "mount-bracket"] if mutant else items


def part_installed_twice(mutant: bool) -> list[dict[str, Any]]:
    items = valid_steps()
    if mutant:
        again = copy.deepcopy(items[0])
        again["id"] = "seat-bearing-again"
        items.insert(1, again)
    return items


@pytest.mark.parametrize(
    ("pair", "code"),
    [
        (closed_before_install, "assembly.closed_before_install"),
        (receiving_part_later, "assembly.into_absent"),
        (predecessor_after, "assembly.order_impossible"),
        (enclosed_part_removed, "assembly.closed_before_install"),
        (part_never_installed, "assembly.never_installed"),
        (part_installed_twice, "assembly.installed_twice"),
    ],
)
def test_each_corpus_mutant_fails_the_order_and_its_twin_passes(pair: Any, code: str) -> None:
    """assembly_operations_order.py:72 FAMILY (cad-design mfg_corpus at 412b5d9): each mutant fails an
    assembly.order obligation and its twin, the same steps in a valid order, passes them all. The corpus reads
    the verdict through access.py's packet on built geometry; check_order is the order half of that packet."""
    twin = ops.check_order(ops.normalize({"operations": pair(False)}), access_inventory())
    assert {row["outcome"] for row in twin.outcomes} == {"pass"}
    assert twin.findings == ()
    mutant = ops.check_order(ops.normalize({"operations": pair(True)}), access_inventory())
    assert "fail" in {row["outcome"] for row in mutant.outcomes}
    assert code in {f["code"] for f in mutant.findings}


# validate: the order findings it gives (research R6; the supervisor's ruling on bhn-bwpw)


def lamp_arm_steps(root: Path, change: Any) -> None:
    """Apply `change` to the lamp-arm record's operations list in place."""
    document = read_yaml(root, "assembly.yaml")
    change(document["operations"])
    write_yaml(root, "assembly.yaml", document)


def test_the_lamp_arm_order_report_keeps_its_never_installed_findings_and_validate_leaves_them_out(
    lamp_arm: Path,
) -> None:
    """The pin's check_order on the lamp-arm record: LMP-0002, LMP-0003 and LMP-0004 float beside the base
    LMP-0001, as assembly_operations.py:548 finds them at 412b5d9. Validate gives no finding for them: a
    product-level finding has no step, and it reaches the user through a packet (NeverInstalledPacketTests)."""
    record = load_record(lamp_arm)
    placed, _ = inventory(record.assembly, record.parts)
    report = ops.check_order(ops.normalize(as_json(record.assembly)), placed)
    floating = [(f["code"], f["subject"]["PN"]) for f in report.findings]
    assert floating == [("assembly.never_installed", pn) for pn in ("LMP-0002", "LMP-0003", "LMP-0004")]
    assert report.outcome("assembly.order@product")["outcome"] == "fail"
    assert {row["outcome"] for row in report.outcomes if row["obligation"] != "assembly.order@product"} == {
        "pass"
    }
    assert validate(lamp_arm) == []


def swap_ring_base_before_its_pin(steps: list[dict[str, Any]]) -> None:
    steps[3], steps[4] = steps[4], steps[3]


def unknown_predecessor(steps: list[dict[str, Any]]) -> None:
    steps[0]["predecessors"] = ["nope"]


@pytest.mark.parametrize(
    ("change", "code", "step"),
    [
        (
            swap_ring_base_before_its_pin,
            "assembly.into_absent",
            ("ring_base", 3, "the step's receiving part isn't in place"),
        ),
        (
            unknown_predecessor,
            "assembly.predecessor_unknown",
            ("heat_set_base_bushing", 0, "a predecessor of the step names no operation"),
        ),
    ],
)
def test_validate_gives_a_step_finding_as_an_error_at_the_step(
    lamp_arm: Path, change: Any, code: str, step: tuple[str, int, str]
) -> None:
    """A producer finding about a step, critical (into_absent) or major (predecessor_unknown), is a validator
    error at assembly.yaml and the step's pointer, with the step as its subject and the remedy as its action.
    `step` is the step's id, its index and how the message starts."""
    ident, index, message = step
    lamp_arm_steps(lamp_arm, change)
    [finding] = validate(lamp_arm)
    assert (finding.code, finding.path, finding.pointer, finding.subject) == (
        code,
        ASSEMBLY_YAML,
        f"/operations/{index}",
        ident,
    )
    assert finding.severity.value == "error"
    assert finding.message.startswith(message)
    assert finding.action


def zero_direction(steps: list[dict[str, Any]]) -> None:
    steps[0]["direction"] = [0, 0, 0]


def seated_with_one_feature(steps: list[dict[str, Any]]) -> None:
    steps[3]["acceptance"] = {"kind": "seated", "features": ["a"]}


def repeated_id(steps: list[dict[str, Any]]) -> None:
    steps.append(copy.deepcopy(steps[0]))


def zero_tool_approach(steps: list[dict[str, Any]]) -> None:
    steps[0]["tool_access"] = [{"tool": "press", "approach": [0, 0, 0]}]


def last_leg_across(steps: list[dict[str, Any]]) -> None:
    steps[0]["path"] = {"start": [10, 0, 30]}


def last_leg_against(steps: list[dict[str, Any]]) -> None:
    steps[0]["path"] = {"start": [0, 0, -5]}


def zero_length_leg(steps: list[dict[str, Any]]) -> None:
    steps[0]["path"] = {"start": [0, 0, 30], "via": [[0, 0, 30]]}


def blank_tool_name(steps: list[dict[str, Any]]) -> None:
    steps[0]["tools"] = ["  "]


def blank_consumable(steps: list[dict[str, Any]]) -> None:
    steps[0]["consumables"] = [" "]


def blank_tool_access_tool(steps: list[dict[str, Any]]) -> None:
    steps[0]["tool_access"] = [{"tool": "   "}]


def blank_inspection(steps: list[dict[str, Any]]) -> None:
    steps[0]["inspection"] = "\t"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (zero_direction, "operations/0/direction must not be zero"),
        (seated_with_one_feature, "operations/3/acceptance seated names 2 feature(s)"),
        (repeated_id, "operations: an operation id repeats"),
        (zero_tool_approach, "operations/0/tool_access/0/approach must not be zero"),
        (last_leg_across, "operations/0/path: the last leg must arrive along direction"),
        (last_leg_against, "operations/0/path: the last leg must arrive along direction"),
        (zero_length_leg, "operations/0/path: leg 1 has zero length"),
        (blank_tool_name, "operations/0/tools must be a non-empty string"),
        (blank_consumable, "operations/0/consumables must be a non-empty string"),
        (blank_tool_access_tool, "operations/0/tool_access/0/tool must be a non-empty string"),
        (blank_inspection, "operations/0/inspection must be a non-empty string"),
    ],
)
def test_steps_the_contract_admits_but_normalize_refuses_are_one_validate_error(
    lamp_arm: Path, change: Any, message: str
) -> None:
    """Each OperationsError a contract-valid assembly.yaml can raise (assembly_operations.py:185-340) is one
    intent.schema error at assembly.yaml: validate doesn't raise, and runs no order check on those steps. A
    whitespace-only text is one: the contract admits it, and the pin's `_text` strips it (:229)."""
    lamp_arm_steps(lamp_arm, change)
    assert violations(ASSEMBLY_SCHEMA, read_yaml(lamp_arm, "assembly.yaml")) == []
    [finding] = validate(lamp_arm)
    assert (finding.code, finding.path, finding.pointer, finding.message) == (
        "intent.schema",
        ASSEMBLY_YAML,
        None,
        message,
    )
    assert finding.severity.value == "error"
