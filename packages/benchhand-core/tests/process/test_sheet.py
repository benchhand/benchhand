# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet plugin through the core's run: its seven checks, its DXF and bend document, its BOM columns and its
press-brake rules (design-v8.7 §6 Sheet metal, §14 M3.25; O22, C-11). Each case runs the production plugin through
``run_processes`` on a fixture part, with the reply flatmat gave to the request the plugin made
(``sheet_support.py``)."""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping, Sequence
from importlib import resources
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.sheet_schema import SheetBend, SheetMachine
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_core.checks.expected import ExpectedSet, Record, expected_set
from benchhand_core.checks.matching import match
from benchhand_core.checks.outputs import outputs_present
from benchhand_core.process.plugin import MeasureRequest, OutputRequest, Part, PartMeasurements
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.process.run import (
    BuildContext,
    DispatchPlan,
    ProcessRun,
    planned_outputs,
    plugin_outputs,
    run_processes,
)
from benchhand_core.process.sheet import SheetPlugin
from benchhand_core.process.sheet.unfold import KChoice, arguments
from benchhand_core.project.checks.requirements import requirement_issues
from checks_support import build_list, fresh_tree
from pydantic import ValidationError

from process import sheet_support
from process.sheet_support import (
    CASES,
    machine_of,
    material_of,
    measure_with,
    part_of,
    probe_reply,
    reply_of,
    row,
)

CHECKS = ["unfold", "k_factor", "min_flange", "hole_to_bend", "bend_relief", "bend_sequence", "other_rules"]


def produce(part: Part, request: OutputRequest) -> bytes:
    return json.dumps(
        {"operation": request.operation, "provider": request.provider, **request.arguments}
    ).encode()


def context(case: str, measure: Any = None, machine: SheetMachine | None = None) -> BuildContext:
    found = CASES[case]
    return BuildContext(
        measure or measure_with(case),
        produce,
        machines={"sheet": machine or machine_of(found)},
        materials={part_of(found.fixture).pn: material_of(found.fixture)},
    )


def expect(case: str, plugin: SheetPlugin) -> ExpectedSet:
    part = part_of(CASES[case].fixture)
    registry = ProcessRegistry.of(plugin)
    checks = registry.check_registry({part.pn: material_of(CASES[case].fixture)})
    return expected_set(checks, Record({part.pn: part.file}, None), build_list("sheet.*"))


def ran(
    case: str,
    root: Path,
    measure: Any = None,
    machine: SheetMachine | None = None,
    part: Part | None = None,
) -> tuple[dict[str, CheckResult], ProcessRun, DispatchPlan]:
    """The plugin run over the case's part, or ``part``, in a fresh build tree at ``root``: its results by check, the
    run and the plan."""
    plugin = SheetPlugin()
    part = part or part_of(CASES[case].fixture)
    parts = {part.pn: part.file}
    registry = ProcessRegistry.of(plugin)
    plan = DispatchPlan(expect(case, plugin), planned_outputs(registry, parts))
    done = run_processes(registry, parts, context(case, measure, machine), fresh_tree(root), plan)
    assert done.findings == ()
    return {each.check.split(".")[1]: each for each in done.results}, done, plan


def results(case: str, tmp_path: Path, **kwargs: Any) -> dict[str, CheckResult]:
    return ran(case, tmp_path, **kwargs)[0]


def altered(case: str, change: Any) -> Any:
    """A ``measure`` that gives the case's recorded replies, the second unfold's changed by ``change``."""
    inner = measure_with(case)

    def measure(part: Part, requests: Sequence[MeasureRequest]) -> PartMeasurements:
        found = copy.deepcopy(dict(inner(part, requests)))
        if "unfold" in found:
            change(found["unfold"])
        return found

    return measure


def states(found: Mapping[str, CheckResult], names: Sequence[str] = CHECKS) -> list[tuple[str, str | None]]:
    return [(found[name].status.value, found[name].reason) for name in names]


def test_sheet_bracket_gets_one_result_per_expected_pair(tmp_path: Path) -> None:
    plugin = SheetPlugin()
    found, done, _ = ran("bracket-coupon", tmp_path)
    expected = expect("bracket-coupon", plugin)
    held = sorted((each.check, each.subject) for each in done.results)
    assert held == sorted(pair.key for pair in expected.pairs if pair.check.startswith("sheet."))
    assert held == sorted(("sheet." + name, "BRK-0001") for name in CHECKS)
    settled = match(expected, done.results)
    assert settled.unexpected == ()
    assert sorted(each.check for each in settled.results if each.check.startswith("sheet.")) == sorted(
        "sheet." + name for name in CHECKS
    )
    assert set(found) == set(CHECKS)


def test_the_bracket_unfolds_and_its_bend_order_is_a_proposal_never_a_pass(tmp_path: Path) -> None:
    found = results("bracket-coupon", tmp_path)
    assert states(found, ["unfold"]) == [("pass", None)]
    assert found["unfold"].message == (
        "BRK-0001 unfolds to 72.9221 x 30 mm, 2027.62 mm2, from 2 mm sheet with 2 bends; its DXF reads back as the "
        "flat pattern"
    )
    sequence = found["bend_sequence"]
    assert (sequence.status.value, sequence.reason) == ("unknown", "bend.sequence_unproven")
    assert sequence.report is not None
    assert (sequence.report["order"], sequence.report["nodes"]) == ([1, 2], 2)
    assert sequence.report["steps"] == [
        {"bend": 1, "flip": False, "turned": False},
        {"bend": 2, "flip": False, "turned": False},
    ]
    assert sequence.message.startswith("flatmat proposes the bend order 1, 2 (2 nodes)")


def test_with_no_matching_bend_row_the_unfold_uses_din_6935_and_k_factor_is_unknown_generic(
    tmp_path: Path,
) -> None:
    found = results("bracket-din", tmp_path)
    assert states(found, ["unfold", "k_factor"]) == [("pass", None), ("unknown", "bend.k_missing")]
    assert found["k_factor"].basis is not None and found["k_factor"].basis.value == "generic"
    assert found["k_factor"].message == (
        "BRK-0001 was unfolded with DIN 6935, not a measured K: no single row of the bend table is for dc01, "
        "2 mm, straight-88 and v12"
    )
    assert found["k_factor"].report == {
        "k": "DIN 6935",
        "row": "no single row of the bend table is for dc01, 2 mm, straight-88 and v12",
        "convention": "din6935",
        "source": "DIN 6935, generic",
    }


def test_with_the_coupon_row_k_factor_passes_with_the_calibrated_basis(tmp_path: Path) -> None:
    found = results("bracket-coupon", tmp_path)
    assert (found["k_factor"].status.value, found["k_factor"].reason) == ("pass", None)
    assert found["k_factor"].basis is not None and found["k_factor"].basis.value == "calibrated"
    assert found["k_factor"].message == (
        "K 0.42 from the bend table's row stating din, coupon three 90° coupons of 2026-12-20"
    )


@pytest.mark.parametrize(
    ("case", "check", "bends"),
    [
        ("bracket-flange4", "min_flange", [1, 2]),
        ("bracket-hole1", "hole_to_bend", [1]),
        ("bracket-norelief", "bend_relief", [1, 2]),
    ],
)
def test_a_flange_a_hole_or_a_missing_relief_fails_its_check_naming_the_bend(
    tmp_path: Path, case: str, check: str, bends: list[int]
) -> None:
    found = results(case, tmp_path)
    failed = found[check]
    assert failed.status.value == "fail"
    assert failed.report is not None
    assert sorted({each["bend"] for each in failed.report["findings"]}) == bends
    assert all(f"bend {bend}" in failed.message for bend in bends)
    others = [name for name in ("min_flange", "hole_to_bend", "bend_relief") if name != check]
    assert [found[name].status.value for name in others] == ["pass", "pass"]


def test_the_failures_message_is_flatmats_own_wording_with_the_bend_and_the_figures(tmp_path: Path) -> None:
    assert results("bracket-flange4", tmp_path)["min_flange"].message == (
        "bend 1: flange 4.00 mm < 8.40 mm (V=12); bend 2: flange 4.00 mm < 8.40 mm (V=12)"
    )
    assert results("bracket-hole1", tmp_path)["hole_to_bend"].message == (
        "hole 1.01 mm from the tangent line of bend 1; needs 7.00"
    )


def test_a_box_no_bend_order_clears_fails_bend_sequence_naming_each_collision(tmp_path: Path) -> None:
    sequence = results("box", tmp_path)["bend_sequence"]
    assert (sequence.status.value, sequence.reason) == ("fail", "bend.no_order")
    assert sequence.message == (
        "no bend order clears the tools: bend 1 meets the punch at 90 degrees after bends 2, 3 are made; "
        "bend 2 meets the punch at 90 degrees after bends 1, 3 are made; "
        "bend 3 meets the punch at 90 degrees after bends 1, 2 are made"
    )
    assert sequence.report is not None
    assert [(c["bend"], c["tool"]) for c in sequence.report["collisions"]] == [
        (1, "punch"),
        (2, "punch"),
        (3, "punch"),
    ]


def test_a_search_flatmat_cut_short_at_its_node_limit_is_unknown_with_bend_search_limit(
    tmp_path: Path,
) -> None:
    """The zigzag's reply is flatmat's real search, recorded through the provider, which ran to its fixed 2,000 nodes
    and placed no order; the plugin judges it by that limit, which the hook doesn't take, so it offers no other one
    that would read a capped search as exhausted or a finished one as capped."""
    with pytest.raises(TypeError):
        SheetPlugin(node_limit=1)  # type: ignore[call-arg]
    sequence = results("zigzag", tmp_path)["bend_sequence"]
    assert (sequence.status.value, sequence.reason) == ("unknown", "bend.search_limit")
    assert sequence.report is not None and sequence.report["nodes"] == 2000
    assert sequence.message == (
        "flatmat's bend-order search stopped after 2000 steps without finding an order, so an order may still exist"
    )
    assert results("box", tmp_path)["bend_sequence"].report["nodes"] == 3  # type: ignore[index]


def test_a_sharp_bend_with_an_assumed_radius_makes_the_unfold_and_every_bend_check_unknown(
    tmp_path: Path,
) -> None:
    found = results("bracket-sharp", tmp_path)
    assert states(found) == [("unknown", "unfold.unproven")] * 7
    assert found["unfold"].message == (
        "BRK-0001's unfold isn't verified (status unknown; flatmat's warnings: SHARP_BEND_ASSUMED_RADIUS)"
    )
    assert "pass" not in {each.status.value for each in found.values()}


def test_a_pass_with_a_warning_or_a_disagreeing_readback_is_not_a_pass(tmp_path: Path) -> None:
    def warn(unfolded: dict[str, Any]) -> None:
        unfolded["output"]["warnings"] = [{"code": "K_EXTRAPOLATED", "message": "r/t is off the table"}]

    def disagree(unfolded: dict[str, Any]) -> None:
        unfolded["output"]["readback"] = {"agrees": False, "problems": [{"code": "x", "message": "y"}]}

    def unread(unfolded: dict[str, Any]) -> None:
        del unfolded["output"]["readback"]

    for change in (warn, disagree, unread):
        found = results("bracket-coupon", tmp_path, measure=altered("bracket-coupon", change))
        assert states(found) == [("unknown", "unfold.unproven")] * 7


def test_a_result_the_plugin_can_not_read_is_unknown_never_a_pass(tmp_path: Path) -> None:
    def malformed(unfolded: dict[str, Any]) -> None:
        unfolded["output"]["thickness"] = float("nan")

    found = results("bracket-coupon", tmp_path, measure=altered("bracket-coupon", malformed))
    assert states(found) == [("unknown", "measurement.missing")] * 7


def test_flatmats_refusal_is_a_fail_and_the_bend_checks_are_unknown(tmp_path: Path) -> None:
    def refuse(unfolded: dict[str, Any]) -> None:
        unfolded["coverage"] = {"status": "fail", "reason": "NO_THICKNESS: not a sheet"}
        del unfolded["output"]

    found = results("bracket-coupon", tmp_path, measure=altered("bracket-coupon", refuse))
    assert states(found) == [("fail", None)] + [("unknown", "unfold.unproven")] * 6
    assert found["unfold"].message == "BRK-0001 doesn't unfold: NO_THICKNESS: not a sheet"


def test_an_old_provider_leaves_the_unfold_unknown_naming_why(tmp_path: Path) -> None:
    def outdated(unfolded: dict[str, Any]) -> None:
        unfolded["coverage"] = {"status": "unknown", "reason": "sheet.provider_outdated"}
        del unfolded["output"]

    found = results("bracket-coupon", tmp_path, measure=altered("bracket-coupon", outdated))
    assert states(found, ["unfold"]) == [("unknown", "sheet.provider_outdated")]


def test_a_requirement_bound_to_sheet_unfold_is_a_check_mismatch() -> None:
    requirements = RequirementsFile.model_validate(
        {
            "REQ-001": {
                "text": "The bracket unfolds",
                "priority": "must",
                "quantity": "mass",
                "limit": {"max": 50, "unit": "g"},
                "verified_by": [{"check": "sheet.unfold", "subject": "BRK-0001"}],
            }
        }
    )
    found = requirement_issues(requirements, {})
    assert [(each.status.value, each.finding.code) for each in found if "mismatch" in each.finding.code] == [
        ("fail", "requirement.check_mismatch")
    ]


def test_the_bom_row_holds_the_sheet_the_blank_the_bends_k_and_the_press_brake(tmp_path: Path) -> None:
    _, done, _ = ran("bracket-coupon", tmp_path)
    assert done.bom == {
        "BRK-0001": {
            "process": "sheet",
            "material": "dc01",
            "thickness_mm": 2.0,
            "blank_mm": "72.9 x 30.0",
            "area_mm2": 2027.622991,
            "bends": 2.0,
            "k_factor": 0.42,
            "k_convention": "din",
            "k_source": "coupon: three 90° coupons, 2026-12-20",
            "press_brake": "straight-88 / v12",
            "max_force_kn": 400.0,
        }
    }
    _, generic, _ = ran("bracket-din", tmp_path / "din")
    assert generic.bom["BRK-0001"]["k_convention"] == "din6935"
    assert generic.bom["BRK-0001"]["k_source"] == "DIN 6935, generic"


def test_the_run_writes_the_dxf_and_the_bend_document_it_planned(tmp_path: Path) -> None:
    _, done, plan = ran("bracket-coupon", tmp_path)
    assert [output.role for output in plan.outputs if output.process == "sheet"] == [
        "cut/BRK-0001.dxf",
        "cut/BRK-0001.bends.json",
    ]
    assert [(output.role, output.process) for output in done.outputs] == [
        ("cut/BRK-0001.dxf", "sheet"),
        ("cut/BRK-0001.bends.json", "sheet"),
    ]
    assert done.unplanned == ()
    written = json.loads((tmp_path / "cut/BRK-0001.dxf").read_text())
    assert written == {
        "operation": "unfold",
        "provider": "sheet-flatmat",
        "artifact": "dxf",
        "measurement": "unfold",
    }
    bends = json.loads((tmp_path / "cut/BRK-0001.bends.json").read_text())
    assert (bends["part"], bends["thickness_mm"], bends["flat_size_mm"], bends["flat_area_mm2"]) == (
        "BRK-0001",
        2.0,
        {"x": 72.922123, "y": 30.0},
        2027.622991,
    )
    assert bends["k"] == {
        "model": "K=0.42",
        "convention": "din",
        "source": "coupon: three 90° coupons, 2026-12-20",
    }
    assert [(each["id"], each["kind"], each["angle"], each["innerRadius"]) for each in bends["bends"]] == [
        (1, "bend", 90.0, 2.0),
        (2, "bend", 90.0, 2.0),
    ]


def test_a_build_whose_dxf_is_removed_fails_outputs_present_with_output_missing(tmp_path: Path) -> None:
    _, _, plan = ran("bracket-coupon", tmp_path)
    sheet = tuple(output for output in plan.outputs if output.process == "sheet")
    assert outputs_present(sheet, tmp_path).status.value == "pass"
    (tmp_path / "cut/BRK-0001.dxf").unlink()
    checked = outputs_present(sheet, tmp_path)
    assert (checked.status.value, checked.reason, checked.report) == (
        "fail",
        "output.missing",
        {"missing": ["cut/BRK-0001.dxf"]},
    )


def test_a_part_whose_unfold_gave_nothing_plans_its_files_and_writes_none(tmp_path: Path) -> None:
    def refuse(unfolded: dict[str, Any]) -> None:
        unfolded["coverage"] = {"status": "fail"}
        del unfolded["output"]

    _, done, plan = ran("bracket-coupon", tmp_path, measure=altered("bracket-coupon", refuse))
    assert [output.role for output in plan.outputs if output.process == "sheet"] == [
        "cut/BRK-0001.dxf",
        "cut/BRK-0001.bends.json",
    ]
    assert done.outputs == ()
    sheet = tuple(output for output in plan.outputs if output.process == "sheet")
    assert outputs_present(sheet, tmp_path).reason == "output.missing"


def test_the_tonnage_rule_of_a_brake_with_a_capacity_gets_its_result(tmp_path: Path) -> None:
    found = results("bracket-coupon", tmp_path)["other_rules"]
    assert (found.status.value, found.reason) == ("pass", None)
    assert found.message == (
        "the largest bend force is 5.2398 kN of the press brake's 400 kN; every bend line fits the press brake's "
        "1250 mm bed; flatmat's other rules find no fault"
    )
    assert found.basis is not None and found.basis.value == "machine"


@pytest.mark.parametrize(
    ("force", "status"),
    [
        pytest.param(401.0, "fail", id="over the capacity"),
        pytest.param(400.0000004, "pass", id="within the wire's rounding"),
        pytest.param(400.000001, "fail", id="a full rounding increment over"),
    ],
)
def test_a_force_over_the_brakes_capacity_fails_other_rules_whatever_flatmat_lists(
    tmp_path: Path, force: float, status: str
) -> None:
    """``bracket-coupon``'s press brake, with flatmat's catalogue die, holds 400 kN. A reply whose first bend needs
    401 kN and that lists no ``DFM_TONNAGE`` still fails ``sheet.other_rules``: the force it reports is over the
    capacity. One over it by no more than half the output's 6-decimal rounding increment isn't; one a whole
    increment over is, since the provider's rounding can't lift a force that far."""

    def heavy(unfolded: dict[str, Any]) -> None:
        unfolded["output"]["check"]["bends"][0]["forceKn"] = force

    found = results("bracket-coupon", tmp_path, measure=altered("bracket-coupon", heavy))["other_rules"]
    assert found.status.value == status
    if status == "fail":
        assert f"BRK-0001 is {force:.6f}".rstrip("0").rstrip(".") in found.message
        assert "kN, over the press brake's 400 kN, though flatmat didn't flag it" in found.message


def test_a_check_block_of_another_material_than_the_one_asked_credits_no_sheet_check(tmp_path: Path) -> None:
    """The request's check block names ``dc01``. A reply whose block judged by ``aluminum`` instead contradicts the
    request, so its unfold isn't verified and no sheet check passes, ``sheet.bend_relief`` among them, which the
    reply's silence would otherwise pass."""
    assert results("bracket-coupon", tmp_path / "asked")["bend_relief"].status.value == "pass"

    def aluminum(unfolded: dict[str, Any]) -> None:
        unfolded["output"]["check"]["material"] = "aluminum"

    found = results("bracket-coupon", tmp_path / "other", measure=altered("bracket-coupon", aluminum))
    assert {each.status.value for each in found.values()} == {"unknown"}
    assert (found["unfold"].reason, found["bend_relief"].reason) == ("unfold.unproven", "unfold.unproven")
    assert "judges by aluminum, not the dc01 the request named" in found["unfold"].message


def test_a_check_block_the_request_didn_t_ask_for_credits_no_sheet_check() -> None:
    """A part with no sheet material is sent no check block. A reply that holds one anyway isn't the answer to that
    request, so no sheet check passes on it."""
    held = sheet_support.recorded()
    part = part_of("sheet-bracket")
    measured = {
        "probe": reply_of(held["probes"]["BRK-0001.step"]),
        "unfold": reply_of(held["unfolds"]["bracket-coupon"]),
    }
    found = SheetPlugin().check(part, None, machine_of(CASES["bracket-coupon"]), measured)
    assert {each.status.value for each in found} == {"unknown"}
    (unfold,) = [each for each in found if each.check == "sheet.unfold"]
    assert "but the request asked for no check" in (unfold.message or "")


def test_a_brake_without_max_force_kn_leaves_other_rules_unknown_naming_the_field(tmp_path: Path) -> None:
    found = results("bracket-no-force", tmp_path)["other_rules"]
    assert (found.status.value, found.reason) == ("unknown", "limit.missing")
    assert found.message == (
        "DFM_TONNAGE didn't run: it needs max_force_kn; every bend line fits the press brake's 1250 mm bed"
    )


def test_a_part_that_exceeds_the_brakes_capacity_fails_other_rules(tmp_path: Path) -> None:
    found = results("bracket-weak-brake", tmp_path)["other_rules"]
    assert (found.status.value, found.reason) == ("fail", None)
    assert found.message == (
        "bend 1: 5 kN > machine 2 kN; bend 2: 5 kN > machine 2 kN; every bend line fits the press brake's 1250 mm bed"
    )


def test_a_tool_flatmat_lacks_gets_no_bend_order_and_no_tool_rules(tmp_path: Path) -> None:
    machine = machine_of(CASES["bracket-coupon"]).model_copy(deep=True)
    machine.punches[0] = machine.punches[0].model_copy(update={"tip_radius_mm": 1.0})
    part, plugin = part_of("sheet-bracket"), SheetPlugin()
    probe = probe_reply(2.0)
    (second,) = plugin.measurements_after(part, None, material_of("sheet-bracket"), machine, {"probe": probe})
    check = second.arguments["check"]
    assert "tooling" not in check and "sequence" not in check
    assert check["maxForceKn"] == 400.0

    def lacking(unfolded: dict[str, Any]) -> None:
        block = unfolded["output"]["check"]
        del block["sequence"]
        block["notRun"] += [
            {"code": "DFM_TONNAGE", "needs": "check.tooling"},
            {"code": "DFM_TOOL_COLLISION", "needs": "check.tooling"},
        ]

    found = results("bracket-coupon", tmp_path, measure=altered("bracket-coupon", lacking))
    assert (found["bend_sequence"].status.value, found["bend_sequence"].reason) == (
        "unknown",
        "bend.tooling_missing",
    )
    assert found["other_rules"].reason == "bend.tooling_missing"


def test_the_brakes_rule_overrides_are_asked_of_flatmat_and_make_the_basis_machine() -> None:
    machine = SheetMachine.model_validate(
        {
            **machine_of(CASES["bracket-coupon"]).model_dump(mode="json", exclude_none=True),
            "rules": {
                "min_flange_v": 0.3,
                "source": {"kind": "shop", "ref": "the shop's rules", "date": "2026-12-20"},
            },
        }
    )
    part, plugin = part_of("sheet-bracket"), SheetPlugin()
    probe = probe_reply(2.0)
    (second,) = plugin.measurements_after(part, None, material_of("sheet-bracket"), machine, {"probe": probe})
    assert second.arguments["check"]["ruleOverrides"] == {"minFlangeV": 0.3}


def test_the_plugins_files_are_planned_before_dispatch_with_no_measurement() -> None:
    part = part_of("sheet-bracket")
    plan = plugin_outputs(ProcessRegistry.of(SheetPlugin()), {part.pn: part.file})
    assert [(output.role, output.subject, output.process) for output in plan] == [
        ("cut/BRK-0001.dxf", "BRK-0001", "sheet"),
        ("cut/BRK-0001.bends.json", "BRK-0001", "sheet"),
    ]


def test_the_recorded_replies_are_the_ones_the_cases_read() -> None:
    document = sheet_support.recorded()
    assert sorted(document["unfolds"]) == sorted(CASES)
    assert reply_of(document["unfolds"]["bracket-coupon"])["output"]["kModel"] == "K=0.42"
    assert row().k == 0.84


def test_other_rules_cannot_pass_without_bed_length_evidence(tmp_path: Path) -> None:
    """C-11: flatmat runs no rule against the press brake's bed, so a bed that is missing, or shorter than the longest
    bend line the flat pattern can hold, leaves ``sheet.other_rules`` unknown, the tonnage still in its message."""
    machine = machine_of(CASES["bracket-coupon"])
    omitted = results(
        "bracket-coupon", tmp_path / "omitted", machine=machine.model_copy(update={"bed_length_mm": None})
    )
    found = omitted["other_rules"]
    assert (found.status.value, found.reason) == ("unknown", "limit.missing")
    assert found.message == (
        "the bend-length rule didn't run on BRK-0001: it needs bed_length_mm; the largest bend force is 5.2398 kN of "
        "the press brake's 400 kN"
    )
    short = results(
        "bracket-coupon", tmp_path / "short", machine=machine.model_copy(update={"bed_length_mm": 1.0})
    )
    found = short["other_rules"]
    assert (found.status.value, found.reason) == ("unknown", "measurement.missing")
    assert found.message.startswith(
        "the press brake's 1 mm bed is shorter than BRK-0001's 78.9 mm flat diagonal"
    )


def _wider_die(machine: SheetMachine) -> SheetMachine:
    """``machine`` with its v12 swapped for a wider die of the same name that matches no catalogue die."""
    wider = machine.dies[0].model_copy(update={"v_mm": 16.0, "shoulder_radius_mm": 1.5})
    return machine.model_copy(update={"dies": [wider]})


@pytest.mark.parametrize("brake", ["fixture", "wider"])
def test_unmatched_die_cannot_credit_a_rule_using_its_v(tmp_path: Path, brake: str) -> None:
    """The fixture's own brake, \u00a77's v12 with its 1.5 mm shoulder, and a wider die flatmat lacks both reach flatmat
    with no tooling, which then takes V from the thickness. The reply is flatmat's real one to that request; the V it
    judged by is no evidence about the die, so the two V-dependent checks and the tonnage stay unknown, naming the
    mismatch."""
    machine = machine_of(CASES["bracket-fixture-brake"])
    if brake == "wider":
        machine = _wider_die(machine)
    found = results("bracket-fixture-brake", tmp_path, machine=machine)
    for name in ("min_flange", "hole_to_bend"):
        assert (found[name].status.value, found[name].reason) == ("unknown", "bend.tooling_missing")
    shown = (
        "V 12 mm, 88\u00b0, shoulder radius 1.5 mm"
        if brake == "fixture"
        else "V 16 mm, 88\u00b0, shoulder radius 1.5 mm"
    )
    assert f"the die v12 ({shown}) is no tool of flatmat's catalogue" in found["min_flange"].message
    other = found["other_rules"]
    assert other.status.value == "unknown"
    assert "DFM_TONNAGE doesn't settle the press brake's 400 kN" in other.message
    assert "largest bend force" not in other.message
    assert (found["bend_sequence"].status.value, found["bend_sequence"].reason) == (
        "unknown",
        "bend.tooling_missing",
    )
    assert found["bend_relief"].status.value == "pass"


def test_the_catalogue_die_is_a_case_of_its_own_that_reaches_flatmat_as_its_tools() -> None:
    """The positive case beside the fixture's own brake: with the 1.2 mm shoulder of flatmat's V12, the tools go."""
    plugin, document = SheetPlugin(), sheet_support.recorded()
    assert document["unfolds"]["bracket-coupon"]["input"]["check"]["tooling"] == {
        "punch": "straight_88",
        "die": "V12",
    }
    assert "tooling" not in document["unfolds"]["bracket-fixture-brake"]["input"]["check"]
    _, second = sheet_support.requests_of(plugin, "bracket-fixture-brake")
    assert "tooling" not in second["check"]


def test_formed_feature_near_a_bend_fails_hole_to_bend(tmp_path: Path) -> None:
    def formed(unfolded: dict[str, Any]) -> None:
        unfolded["output"]["check"]["findings"].append(
            {
                "code": "DFM_FORM_NEAR_BEND",
                "severity": "warning",
                "message": "louver 1.20 mm from the tangent line of bend 1; needs 6.00",
                "bend": 1,
                "at": [10.0, 5.0],
            }
        )

    found = results("bracket-coupon", tmp_path, measure=altered("bracket-coupon", formed))
    assert found["hole_to_bend"].status.value == "fail"
    assert "bend 1" in found["hole_to_bend"].message
    assert found["hole_to_bend"].report == {"findings": [{"code": "DFM_FORM_NEAR_BEND", "bend": 1}]}
    assert (found["other_rules"].status.value, found["other_rules"].reason) == ("pass", None)
    assert "louver" not in found["other_rules"].message


def test_an_info_finding_of_a_claimed_rule_goes_in_the_message_and_does_not_fail(tmp_path: Path) -> None:
    def noted(unfolded: dict[str, Any]) -> None:
        unfolded["output"]["check"]["findings"].append(
            {"code": "DFM_FORM_NEAR_BEND", "severity": "info", "message": "a dimple near bend 2", "bend": 2}
        )

    found = results("bracket-coupon", tmp_path, measure=altered("bracket-coupon", noted))["hole_to_bend"]
    assert (found.status.value, found.message) == (
        "pass",
        "flatmat finds no hole to bend fault in BRK-0001; flatmat notes: a dimple near bend 2",
    )


def _thickness(unfolded: dict[str, Any]) -> None:
    unfolded["output"]["thickness"] = 1.8


def _bend_k(unfolded: dict[str, Any]) -> None:
    unfolded["output"]["bends"][0]["kFactor"] = 0.44


def _no_warnings(unfolded: dict[str, Any]) -> None:
    del unfolded["output"]["warnings"]


def _null_warnings(unfolded: dict[str, Any]) -> None:
    unfolded["output"]["warnings"] = None


def _no_bends(unfolded: dict[str, Any]) -> None:
    unfolded["output"]["bends"] = []


@pytest.mark.parametrize(
    ("change", "unfold"),
    [
        (_thickness, ("unknown", "unfold.unproven")),
        (_bend_k, ("unknown", "unfold.unproven")),
        (_no_warnings, ("unknown", "measurement.missing")),
        (_null_warnings, ("unknown", "measurement.missing")),
        (_no_bends, ("unknown", "unfold.unproven")),
    ],
)
def test_unfold_evidence_must_match_the_selected_bend_row(
    tmp_path: Path, change: Any, unfold: tuple[str, str]
) -> None:
    """The probe measured 2.0 mm and two bends and chose the coupon row's K 0.42; a second unfold of other sheet, of
    another K, with no warnings list or that lost the probe's bends earns neither a calibrated K nor a cut pair, and
    never raises."""
    found, done, plan = ran("bracket-coupon", tmp_path, measure=altered("bracket-coupon", change))
    assert states(found, ["unfold"]) == [unfold]
    assert found["k_factor"].status.value != "pass"
    assert done.outputs == ()
    sheet = tuple(output for output in plan.outputs if output.process == "sheet")
    assert outputs_present(sheet, tmp_path).report == {
        "missing": ["cut/BRK-0001.dxf", "cut/BRK-0001.bends.json"]
    }


def test_a_second_round_that_also_answers_the_probe_keeps_the_first_rounds(tmp_path: Path) -> None:
    """Round two asks only for the unfold; a reply that also gives a probe of the unfold's own 1.8 mm sheet, as if it
    had chosen the K, is no reply to it: the first probe's 2.0 mm stands, and the 1.8 mm unfold credits nothing."""
    inner = measure_with("bracket-coupon")

    def measure(part: Part, requests: Sequence[MeasureRequest]) -> PartMeasurements:
        found = copy.deepcopy(dict(inner(part, requests)))
        if "unfold" in found:
            _thickness(found["unfold"])
            found["probe"] = copy.deepcopy(
                dict(inner(part, [SheetPlugin().measurements(part, None)[0]]))["probe"]
            )
            found["probe"]["output"]["thickness"] = 1.8
        return found

    found, done, plan = ran("bracket-coupon", tmp_path, measure=measure)
    assert found["unfold"].status.value != "pass"
    assert found["k_factor"].status.value != "pass"
    assert done.outputs == ()
    sheet = tuple(output for output in plan.outputs if output.process == "sheet")
    assert outputs_present(sheet, tmp_path).report == {
        "missing": ["cut/BRK-0001.dxf", "cut/BRK-0001.bends.json"]
    }


def test_a_probe_reply_with_a_check_block_is_used_for_nothing(tmp_path: Path) -> None:
    """The probe asks for no check. A reply that holds the recorded check block anyway isn't the answer to that
    request: the plugin dispatches no second unfold, so no K is chosen, no cut file is made and no sheet check passes,
    though the second reply, had it been asked for, is the recorded one."""
    inner = measure_with("bracket-coupon")
    asked: list[str] = []

    def measure(part: Part, requests: Sequence[MeasureRequest]) -> PartMeasurements:
        asked.extend(request.key for request in requests)
        found = copy.deepcopy(dict(inner(part, requests)))
        if "probe" in found:
            found["probe"]["output"]["check"] = copy.deepcopy(
                sheet_support.recorded()["unfolds"]["bracket-coupon"]["reply"]["output"]["check"]
            )
        return found

    found, done, plan = ran("bracket-coupon", tmp_path, measure=measure)
    assert asked == ["probe"]
    assert "pass" not in {each.status.value for each in found.values()}
    assert found["unfold"].reason == "unfold.unproven"
    assert "check block, which the probe didn't ask for" in found["unfold"].message
    assert done.outputs == ()
    sheet = tuple(output for output in plan.outputs if output.process == "sheet")
    assert outputs_present(sheet, tmp_path).report == {
        "missing": ["cut/BRK-0001.dxf", "cut/BRK-0001.bends.json"]
    }


class _AsksTheProbeAgain(SheetPlugin):
    def measurements_after(self, *args: Any, **kwargs: Any) -> Sequence[MeasureRequest]:
        return [*super().measurements_after(*args, **kwargs), *self.measurements(args[0], None)]


def test_a_plugin_that_asks_a_measurement_key_twice_is_refused(tmp_path: Path) -> None:
    plugin = _AsksTheProbeAgain()
    part = part_of("sheet-bracket")
    parts = {part.pn: part.file}
    registry = ProcessRegistry.of(plugin)
    plan = DispatchPlan(expect("bracket-coupon", plugin), planned_outputs(registry, parts))
    with pytest.raises(ValueError, match="asked for the measurement keys probe twice"):
        run_processes(registry, parts, context("bracket-coupon"), fresh_tree(tmp_path), plan)


def test_a_part_with_no_bends_earns_no_calibrated_k_and_no_bend_order(tmp_path: Path) -> None:
    """A flat part: the probe and the unfold agree it has no bends, so the coupon row's K is put to no bend and no
    bend order is proven."""

    def flat(found: dict[str, Any]) -> None:
        found["output"]["bends"] = []
        if "check" in found["output"]:
            found["output"]["check"]["bends"] = []

    inner = measure_with("bracket-coupon")

    def measure(part: Part, requests: Sequence[MeasureRequest]) -> PartMeasurements:
        found = copy.deepcopy(dict(inner(part, requests)))
        for each in found.values():
            flat(each)
        return found

    found = results("bracket-coupon", tmp_path, measure=measure)
    assert found["unfold"].status.value == "pass"
    assert states(found, ["k_factor", "bend_sequence"]) == [
        ("unknown", "measurement.missing"),
        ("unknown", "measurement.missing"),
    ]


def test_the_k_row_is_chosen_by_the_measured_sheet_not_the_authored_one(tmp_path: Path) -> None:
    authored = part_of("sheet-bracket")
    parameters = {**(authored.file.parameters or {}), "thickness": 3.0}
    part = Part(authored.pn, authored.file.model_copy(update={"parameters": parameters}))
    found = results("bracket-coupon", tmp_path, part=part)
    assert (
        found["k_factor"].status.value,
        found["k_factor"].basis.value if found["k_factor"].basis else None,
    ) == (
        "pass",
        "calibrated",
    )


@pytest.mark.parametrize(("diagnostic_dxf", "contradicts"), [(True, False), (False, False), (True, True)])
def test_failed_final_dxf_readback_leaves_the_cut_pair_missing(
    tmp_path: Path, diagnostic_dxf: bool, contradicts: bool
) -> None:
    """A good probe, then a second unfold whose DXF readback failed: the provider keeps its output, and its DXF for
    diagnosis or none past its budget. Or one that says its pass's readback agrees and lists a problem, which
    contradicts itself. Neither file of the cut pair is asked for or written, and the unfold isn't a pass."""

    def failed(unfolded: dict[str, Any]) -> None:
        problem = {"code": "outline-scaled", "message": "the outline is 1.001 times the flat pattern"}
        unfolded["coverage"] = {
            "status": "fail",
            "reason": "the DXF's readback disagrees with the flat pattern",
        }
        unfolded["output"]["readback"] = {"agrees": False, "problems": [problem]}
        if contradicts:
            unfolded["coverage"] = {"status": "pass"}
            unfolded["output"]["readback"] = {"agrees": True, "problems": [problem]}
        if diagnostic_dxf:
            unfolded["artifacts"] = [{"role": "dxf", "path": "flat/part.dxf"}]

    asked: list[OutputRequest] = []

    def produce_and_note(part: Part, request: OutputRequest) -> bytes:
        asked.append(request)
        return produce(part, request)

    found = CASES["bracket-coupon"]
    part = part_of(found.fixture)
    parts = {part.pn: part.file}
    registry = ProcessRegistry.of(SheetPlugin())
    plan = DispatchPlan(expect("bracket-coupon", SheetPlugin()), planned_outputs(registry, parts))
    build = BuildContext(
        altered("bracket-coupon", failed),
        produce_and_note,
        machines={"sheet": machine_of(found)},
        materials={part.pn: material_of(found.fixture)},
    )
    done = run_processes(registry, parts, build, tmp_path, plan)
    assert (asked, done.outputs, done.findings) == ([], (), ())
    unfolded = next(each for each in done.results if each.check == "sheet.unfold")
    assert unfolded.status.value != "pass"
    sheet = tuple(output for output in plan.outputs if output.process == "sheet")
    checked = outputs_present(sheet, tmp_path)
    assert (checked.status.value, checked.report) == (
        "fail",
        {"missing": ["cut/BRK-0001.dxf", "cut/BRK-0001.bends.json"]},
    )


@pytest.mark.parametrize("linked", ["cut", "cut/BRK-0001.bends.json"])
def test_inline_bends_output_does_not_overwrite_through_a_symlink(tmp_path: Path, linked: str) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    sentinel = b"another job's bend table\n"
    for name in ("BRK-0001.bends.json", "BRK-0001.dxf"):
        (outside / name).write_bytes(sentinel)
    root = tmp_path / "job"
    (root / "cut").mkdir(parents=True)
    if linked == "cut":
        (root / "cut").rmdir()
        (root / "cut").symlink_to(outside, target_is_directory=True)
    else:
        (root / linked).symlink_to(outside / "BRK-0001.bends.json")
    found = CASES["bracket-coupon"]
    part = part_of(found.fixture)
    parts = {part.pn: part.file}
    registry = ProcessRegistry.of(SheetPlugin())
    plan = DispatchPlan(expect("bracket-coupon", SheetPlugin()), planned_outputs(registry, parts))
    done = run_processes(registry, parts, context("bracket-coupon"), root, plan)
    assert [(outside / name).read_bytes() for name in ("BRK-0001.bends.json", "BRK-0001.dxf")] == [
        sentinel
    ] * 2
    assert "cut/BRK-0001.bends.json" not in [output.role for output in done.outputs]
    assert {each.code for each in done.findings} == {"build.path_refused"}
    sheet = tuple(output for output in plan.outputs if output.process == "sheet")
    checked = outputs_present(sheet, root)
    assert checked.status.value == "fail"
    assert checked.report is not None and "cut/BRK-0001.bends.json" in checked.report["missing"]


def test_inline_bends_output_is_not_written_through_a_job_root_that_is_a_symlink(tmp_path: Path) -> None:
    """Bead bhn-vtrqj: the root a writer publishes below is opened with no link followed, as every folder below it
    is, so a root swapped for a link to another folder gets none of the cut files and the plugin's results are
    refused."""
    real = tmp_path / "real"
    (real / "cut").mkdir(parents=True)
    root = tmp_path / "job"
    root.symlink_to(real, target_is_directory=True)
    found = CASES["bracket-coupon"]
    part = part_of(found.fixture)
    parts = {part.pn: part.file}
    registry = ProcessRegistry.of(SheetPlugin())
    plan = DispatchPlan(expect("bracket-coupon", SheetPlugin()), planned_outputs(registry, parts))

    done = run_processes(registry, parts, context("bracket-coupon"), root, plan)

    assert sorted(path.relative_to(real).as_posix() for path in real.rglob("*")) == ["cut"]
    assert done.outputs == ()
    assert {each.code for each in done.findings} == {"build.path_refused"}


def test_a_k_table_the_record_holds_is_one_the_hook_takes_whole() -> None:
    """The record's bound on a row's K table and the hook's on ``kTable`` are one figure, both generated from TypeSpec,
    so the plugin never truncates a calibration table: a 65-point row is refused, and a 64-point one goes whole."""
    schemas = resources.files("benchhand_contracts") / "schemas"
    sheet = json.loads((schemas / "process" / "sheet.schema.json").read_text(encoding="utf-8"))
    protocol = json.loads((schemas / "provider" / "protocol.schema.json").read_text(encoding="utf-8"))
    record = sheet["$defs"]["SheetBend"]["properties"]["k_by_r_over_t"]["maxItems"]
    hook = protocol["$defs"]["CadAppUnfoldInput"]["properties"]["kTable"]["maxItems"]
    assert record == hook == 64
    table = {name: value for name, value in sheet_support.COUPON.items() if name != "k"}
    with pytest.raises(ValidationError):
        SheetBend.model_validate(
            {**table, "k_by_r_over_t": [{"r_over_t": n / 8, "k": 0.8} for n in range(65)]}
        )
    whole = SheetBend.model_validate(
        {**table, "k_by_r_over_t": [{"r_over_t": n / 8, "k": 0.8} for n in range(64)]}
    )
    found = arguments(part_of("sheet-bracket"), None, None, None, KChoice(whole, "the row"))
    assert len(found["kTable"]) == 64


def _no_tonnage_not_run(unfolded: dict[str, Any]) -> None:
    check = unfolded["output"]["check"]
    check["notRun"] = [each for each in check["notRun"] if each["code"] != "DFM_TONNAGE"]


def test_a_brake_without_max_force_kn_is_unknown_even_when_flatmat_lists_no_skipped_rule(
    tmp_path: Path,
) -> None:
    """The press brake states no capacity; a reply whose ``notRun`` doesn't list the tonnage rule still gives no
    capacity to compare, so the long bed is no ground for a pass."""
    found = results("bracket-no-force", tmp_path, measure=altered("bracket-no-force", _no_tonnage_not_run))
    other = found["other_rules"]
    assert (other.status.value, other.reason) == ("unknown", "limit.missing")
    assert "max_force_kn" in (other.message or "")


def _no_bend_checks(unfolded: dict[str, Any]) -> None:
    unfolded["output"]["check"]["bends"] = []


def test_a_check_block_with_no_per_bend_figures_credits_no_flange_and_no_tonnage(tmp_path: Path) -> None:
    """The coupon's reply with its block-level V and no finding, but no per-bend figures: no bend's flange or force
    was judged, so neither rule passes."""
    found = results("bracket-coupon", tmp_path, measure=altered("bracket-coupon", _no_bend_checks))
    assert found["unfold"].status.value == "pass"
    assert (
        states(found, ["min_flange", "hole_to_bend", "other_rules"])
        == [("unknown", "measurement.missing")] * 3
    )
    assert "bends 1, 2" in (found["other_rules"].message or "")


def test_a_joggle_flatmat_does_not_judge_the_flange_of_gets_no_min_flange_pass(tmp_path: Path) -> None:
    """The provider's joggle, with the catalogue tools: flatmat judges no press-brake rule on its two bends and lists
    no rule as not run, so its silence on the flange is no pass."""
    found = results("joggle", tmp_path)
    assert found["unfold"].status.value == "pass"
    flange = found["min_flange"]
    assert (flange.status.value, flange.reason) == ("unknown", "measurement.missing")
    assert "joggle bends 1, 2" in (flange.message or "")
