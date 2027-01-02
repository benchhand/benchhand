# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FDM plugin through the core's run: the checks it expects, its 3MF and STL, ``print/hints.json``, its BOM
columns, and the limit source and hints rules ported from the prototype (design-v8.7 §6 FDM, §14 M3.6; INV-6, INV-7;
C-16, C-38). Each case runs the production plugin through ``run_processes`` with the measurements a build hands it."""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.common.quantity_schema import Quantity, Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultBasis,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.process.fdm_schema import FdmMachine, FdmMaterial
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_contracts.models.project.shared_schema import ProjectRotation
from benchhand_contracts.models.provider.protocol_schema import KernelInspectInput
from benchhand_core.checks.expected import ExpectedSet, Parts, Record, expected_set
from benchhand_core.checks.mass import mass_target
from benchhand_core.checks.matching import match
from benchhand_core.process.fdm import FdmPlugin, hints_document, supports
from benchhand_core.process.fdm.inputs import Inputs
from benchhand_core.process.fdm.judge import Limit, mm, standing
from benchhand_core.process.fdm.orientation import oriented_extent
from benchhand_core.process.plugin import MeasureRequest, OutputRequest, Part, PartMeasurements
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.process.run import BuildContext, DispatchPlan, planned_outputs, run_processes
from benchhand_core.record.units import UNIT_INCOMPARABLE, Unknown
from checks_support import build_list, fresh_tree, lamp_flow, lamp_parts
from pydantic import BaseModel

PLUGIN = FdmPlugin()
PN = "LMP-0004"
MACHINE_FIELDS: dict[str, Any] = {
    "process": "fdm",
    "build_volume_mm": [256, 256, 256],
    "nozzle_mm": [0.4],
    "hotend_max_c": 300,
    "bed_max_c": 110,
    "enclosed": True,
    "layer_min_mm": 0.08,
    "layer_max_mm": 0.3,
}
BOX = {"bounds_mm": {"min": [0, 0, 0], "max": [100, 50, 30]}}
SAMPLED_BOX_WALL = {"status": "sampled", "sampled_min_mm": 2.4, "samples": 500, "coverage": 0.99}


def machine(**fields: Any) -> FdmMachine:
    return FdmMachine.model_validate({**MACHINE_FIELDS, **fields})


def part_file(material: str = "petg", **hints: Any) -> PartFile:
    document: dict[str, Any] = {"title": "Head", "supply": "make", "material": material, "process": "fdm"}
    if hints:
        document["hints"] = {"fdm": hints}
    return PartFile.model_validate(document)


def measured(
    wall: Mapping[str, Any] | None = None, box: Mapping[str, Any] | None = None, mass_g: float | None = 62.0
) -> dict[str, Any]:
    found: dict[str, Any] = {"bounds": box or BOX, "wall": wall or SAMPLED_BOX_WALL}
    if mass_g is not None:
        found["mass"] = {"mass_g": mass_g}
    return found


def thin(sampled_min_mm: float) -> dict[str, Any]:
    return {"status": "sampled", "sampled_min_mm": sampled_min_mm, "samples": 500, "coverage": 0.99}


def build_context(found: PartMeasurements, using: FdmMachine | None) -> BuildContext:
    def measure(part: Part, requests: Sequence[MeasureRequest]) -> PartMeasurements:
        return {request.key: found[request.key] for request in requests if request.key in found}

    def produce(part: Part, request: OutputRequest) -> bytes:
        return json.dumps({"operation": request.operation, **request.arguments}).encode()

    return BuildContext(measure, produce, machines={"fdm": using} if using is not None else {})


def expect(parts: Parts, materials: Mapping[str, BaseModel] | None = None) -> ExpectedSet:
    """The expected set of ``parts`` under ``fdm.*``, with the resolved ``materials`` the build gives the run."""
    registry = ProcessRegistry.of(PLUGIN)
    checks = registry.check_registry(materials) if materials else registry.check_registry()
    return expected_set(checks, Record(parts, None), build_list("fdm.*"))


def ran(
    parts: Parts,
    found: PartMeasurements,
    using: FdmMachine | None,
    root: Path,
    materials: Mapping[str, BaseModel] | None = None,
) -> tuple[dict[tuple[str, str], CheckResult], Any]:
    """The plugin run over ``parts`` as a build does: the results by (check, subject), and the run."""
    registry = ProcessRegistry.of(PLUGIN)
    expected = expect(parts, materials)
    plan = DispatchPlan(expected, planned_outputs(registry, parts))
    context = build_context(found, using)
    if materials:
        context = BuildContext(context.measure, context.produce, context.machines, materials)
    done = run_processes(registry, parts, context, fresh_tree(root), plan)
    assert done.findings == ()
    return {(each.check, each.subject): each for each in done.results}, done


def matched(
    parts: Parts,
    found: PartMeasurements,
    using: FdmMachine | None,
    root: Path,
    materials: Mapping[str, BaseModel] | None = None,
) -> dict[tuple[str, str], CheckResult]:
    """The run's results matched against its expected set, one per pair, by (check, subject)."""
    _, done = ran(parts, found, using, root, materials)
    settled = match(expect(parts, materials), done.results)
    assert settled.unexpected == ()
    return {(each.check, each.subject): each for each in settled.results}


def one(
    tmp_path: Path, file: PartFile, found: PartMeasurements, using: FdmMachine | None = None
) -> dict[str, CheckResult]:
    """The FDM results of one part ``PN``, by check."""
    results, _ = ran({PN: file}, found, using or machine(), tmp_path)
    return {check: each for (check, _), each in results.items()}


def test_lamp_fdm_gets_one_result_per_expected_pair(tmp_path: Path) -> None:
    parts = lamp_parts()
    registry = ProcessRegistry.of(PLUGIN)
    expected = expected_set(registry.check_registry(), Record(parts, None), lamp_flow())
    results, done = ran(parts, measured(), machine(), tmp_path)
    names = [
        "fits_build_volume",
        "material_supported",
        "temperatures",
        "enclosure",
        "min_feature",
        "nozzle_layer",
        "protect_supports",
        "print_readback",
    ]
    assert sorted(results) == sorted((f"fdm.{name}", pn) for pn in ("LMP-0001", PN) for name in names)
    assert sorted(results) == sorted(pair.key for pair in expected.pairs if pair.check.startswith("fdm."))
    assert sorted(done.bom) == ["LMP-0001", PN]
    settled = matched(parts, measured(), machine(), tmp_path)
    assert [settled[("fdm.enclosure", pn)].status.value for pn in ("LMP-0001", PN)] == ["not_applicable"] * 2
    assert [settled[("fdm.protect_supports", pn)].reason for pn in ("LMP-0001", PN)] == ["protect.none"] * 2


def test_a_lamp_fdm_run_names_no_provider_so_it_leases_no_sheet_flatmat(tmp_path: Path) -> None:
    """M3.24: the host builds a provider's environment only when a lease starts it, and a run leases the provider a
    request names, else the kernel provider. Every measure and output request of lamp-fdm's FDM parts names none, so
    a plain lamp-fdm build never creates a sheet-flatmat environment."""
    named: list[str | None] = []
    found = measured()

    def measure(part: Part, requests: Sequence[MeasureRequest]) -> PartMeasurements:
        named.extend(request.provider for request in requests)
        return {request.key: found[request.key] for request in requests if request.key in found}

    def produce(part: Part, request: OutputRequest) -> bytes:
        named.append(request.provider)
        return json.dumps({"operation": request.operation, **request.arguments}).encode()

    parts = lamp_parts()
    registry = ProcessRegistry.of(PLUGIN)
    plan = DispatchPlan(expect(parts), planned_outputs(registry, parts))
    done = run_processes(registry, parts, BuildContext(measure, produce, {"fdm": machine()}), tmp_path, plan)
    assert sorted(done.bom) == ["LMP-0001", PN]
    assert named
    assert set(named) == {None}


def test_an_asa_part_on_an_open_machine_fails_fdm_enclosure(tmp_path: Path) -> None:
    found = one(tmp_path, part_file("asa"), measured(), machine(enclosed=False))
    assert (found["fdm.enclosure"].status.value, found["fdm.enclosure"].message) == (
        "fail",
        "the material needs an enclosure, and the machine is neither enclosed nor vented",
    )
    assert one(tmp_path, part_file("asa"), measured(), machine())["fdm.enclosure"].status.value == "pass"


def test_a_400_mm_part_fails_fdm_fits_build_volume(tmp_path: Path) -> None:
    big = {"bounds_mm": {"min": [0, 0, 0], "max": [400, 50, 30]}}
    found = one(tmp_path, part_file(), measured(box=big))["fdm.fits_build_volume"]
    assert (found.status.value, found.message) == (
        "fail",
        "LMP-0004 is 400 x 50 x 30 mm and exceeds the build volume: x 400 mm over 256 mm",
    )
    assert one(tmp_path, part_file(), measured())["fdm.fits_build_volume"].status.value == "pass"


def test_a_quarter_turn_lays_a_long_part_along_another_axis(tmp_path: Path) -> None:
    long_z = {"bounds_mm": {"min": [0, 0, 0], "max": [10, 10, 300]}}
    standing_up = one(tmp_path, part_file(), measured(box=long_z))["fdm.fits_build_volume"]
    assert standing_up.status.value == "fail"
    turned = part_file(orientation={"axis": [1, 0, 0], "deg": 90})
    lying = one(tmp_path, turned, measured(box=long_z))["fdm.fits_build_volume"]
    assert (lying.status.value, lying.message) == (
        "fail",
        "LMP-0004 is 10 x 300 x 10 mm and exceeds the build volume: y 300 mm over 256 mm",
    )


def test_a_rotation_that_is_no_quarter_turn_never_fails_a_part_on_a_bound_alone(tmp_path: Path) -> None:
    box = {"bounds_mm": {"min": [0, 0, 0], "max": [200, 200, 10]}}
    tilted = part_file(orientation={"axis": [0, 0, 1], "deg": 45})
    found = one(tmp_path, tilted, measured(box=box))["fdm.fits_build_volume"]
    assert (found.status.value, found.reason) == ("unknown", "orientation.unexact")


@pytest.mark.parametrize("axis", [[0, 0, 1e-200], [0, 0, 0]], ids=["tiny-axis", "zero-axis"])
def test_a_tiny_or_zero_axis_never_passes_a_tilted_box_that_is_too_wide(
    tmp_path: Path, axis: list[float]
) -> None:
    box = {"bounds_mm": {"min": [0, 0, 0], "max": [200, 200, 10]}}
    tilted = part_file(orientation={"axis": axis, "deg": 45})
    found = one(tmp_path, tilted, measured(box=box))["fdm.fits_build_volume"]
    assert (found.status.value, found.reason) == ("unknown", "orientation.unexact")


@pytest.mark.parametrize(
    "rotation",
    [{"axis": [1e-12, 0, 1], "deg": 90}, {"axis": [0, 0, 1], "deg": 90.0000000001}],
    ids=["near-axis", "near-quarter"],
)
def test_a_rotation_near_a_quarter_turn_is_no_exact_turn_and_cannot_fail_a_part(
    tmp_path: Path, rotation: dict[str, Any]
) -> None:
    box = {"bounds_mm": {"min": [0, 0, 0], "max": [300, 10, 10]}}
    found = one(tmp_path, part_file(orientation=rotation), measured(box=box))["fdm.fits_build_volume"]
    assert (found.status.value, found.reason) == ("unknown", "orientation.unexact")


def test_a_tilted_part_whose_rotated_box_fits_passes_on_the_upper_bound(tmp_path: Path) -> None:
    tilted = part_file(orientation={"axis": [0, 0, 1], "deg": 45})
    assert one(tmp_path, tilted, measured())["fdm.fits_build_volume"].status.value == "pass"


def test_a_narrow_part_tilted_about_a_tiny_axis_fits_on_its_rotated_box(tmp_path: Path) -> None:
    """A 300 x 1 x 10 mm part turned 45 degrees about ``[0, 0, 1e-200]`` spans about 213 mm on x and y, inside the
    256 mm machine: a tiny axis is still an axis."""
    box = {"bounds_mm": {"min": [0, 0, 0], "max": [300, 1, 10]}}
    tilted = part_file(orientation={"axis": [0, 0, 1e-200], "deg": 45})
    assert one(tmp_path, tilted, measured(box=box))["fdm.fits_build_volume"].status.value == "pass"


def test_a_box_far_from_the_origin_keeps_its_rotated_spans() -> None:
    """The rotated extent comes from the box's sides, not its coordinates: at x = 2**62 a double's spacing is 512 mm,
    which would round the 936 mm spans of this box turned 45 degrees down to 768 mm."""
    box = ((2.0**62, 0.0, 0.0), (2.0**62 + 1024, 300.0, 10.0))
    rotation = ProjectRotation.model_validate({"axis": [0, 0, 1e-200], "deg": 45})
    extent = oriented_extent(box, rotation)
    assert extent is not None and not extent.exact
    expected = (1024 + 300) / math.sqrt(2)
    assert extent.mm[0] == pytest.approx(expected) and extent.mm[1] == pytest.approx(expected)


def test_an_axis_with_a_small_off_axis_component_is_no_exact_quarter_turn(tmp_path: Path) -> None:
    box = {"bounds_mm": {"min": [0, 0, 0], "max": [300, 10, 10]}}
    rotation = {"axis": [1e-200, 0, 1e200], "deg": 90}
    found = one(tmp_path, part_file(orientation=rotation), measured(box=box))["fdm.fits_build_volume"]
    assert (found.status.value, found.reason) == ("unknown", "orientation.unexact")


def test_the_0_3_mm_fin_fails_fdm_min_feature(tmp_path: Path) -> None:
    found = one(tmp_path, part_file(), measured(wall=thin(0.3)))["fdm.min_feature"]
    assert (found.status.value, found.basis.value if found.basis else None) == ("fail", "machine")
    assert (
        found.message
        == "a wall measures 0.3 mm, under the 0.4 mm set as the least feature this machine prints"
    )


def test_the_2_4_mm_box_is_unknown_with_wall_sampled_and_never_pass(tmp_path: Path) -> None:
    found = one(tmp_path, part_file(), measured())["fdm.min_feature"]
    assert (found.status.value, found.reason) == ("unknown", "wall.sampled")
    assert found.report == {"sampled_min_mm": 2.4, "samples": 500, "coverage": 0.99, "sampled": True}


def test_an_indeterminate_wall_with_no_thin_sample_is_unknown(tmp_path: Path) -> None:
    wall = {"status": "indeterminate", "sampled_min_mm": 2.4, "samples": 500, "coverage": 0.5}
    found = one(tmp_path, part_file(), measured(wall=wall))["fdm.min_feature"]
    assert (found.status.value, found.reason) == ("unknown", "wall.indeterminate")


def test_a_thin_sample_of_an_indeterminate_wall_is_unknown_and_kept_in_the_report(tmp_path: Path) -> None:
    wall = {"status": "indeterminate", "sampled_min_mm": 0.3, "samples": 500, "coverage": 0.97}
    found = one(tmp_path, part_file(), measured(wall=wall))["fdm.min_feature"]
    assert (found.status.value, found.reason) == ("unknown", "wall.indeterminate")
    assert found.report == {"sampled_min_mm": 0.3, "samples": 500, "coverage": 0.97, "sampled": False}


def test_a_calibrated_min_feature_fails_a_0_42_mm_wall_where_the_machine_alone_only_warns(
    tmp_path: Path,
) -> None:
    calibrated = machine(calibrated={"min_feature_mm": 0.45})
    failed = one(tmp_path, part_file(), measured(wall=thin(0.42)), calibrated)["fdm.min_feature"]
    assert (failed.status.value, failed.basis.value if failed.basis else None) == ("fail", "calibrated")
    warned = one(tmp_path, part_file(), measured(wall=thin(0.42)))["fdm.min_feature"]
    assert (warned.status.value, warned.basis.value if warned.basis else None) == ("warn", "machine")


CHECK_RESULT = "https://benchhand.dev/contracts/process/check-result.schema.json"


def typed(found: CheckResult) -> tuple[Any, Any]:
    """``found``'s measured value and limit as checks.json writes them, after the published schema accepts it."""
    document = found.model_dump(mode="json", exclude_none=True)
    assert violations(CHECK_RESULT, document) == []
    return document.get("measured"), document.get("limit")


@pytest.mark.parametrize(
    ("wall_mm", "calibrated", "status", "limit_mm"),
    [
        (0.3, None, "fail", 0.4),  # under one nozzle
        (0.42, None, "warn", 0.8),  # under two nozzles
        (0.42, 0.45, "fail", 0.45),  # under the calibrated min_feature_mm
        (2.4, None, "unknown", 0.8),  # clears both, and a sample still bounds nothing
    ],
)
def test_fdm_min_feature_types_the_sampled_minimum_and_the_wall_limit_it_was_judged_by(
    tmp_path: Path, wall_mm: float, calibrated: float | None, status: str, limit_mm: float
) -> None:
    """bhn-5p7ka: measured is the sampled minimum, and limit is the one the wall is under, else the last it cleared."""
    using = machine(calibrated={"min_feature_mm": calibrated}) if calibrated is not None else None
    found = one(tmp_path, part_file(), measured(wall=thin(wall_mm)), using)["fdm.min_feature"]

    assert found.status.value == status
    assert typed(found) == (
        {"quantity": "wall_thickness", "value": wall_mm, "unit": "mm"},
        {"quantity": "wall_thickness", "comparison": "at_least", "value": limit_mm, "unit": "mm"},
    )


def test_an_indeterminate_wall_or_one_with_no_limit_gives_fdm_min_feature_no_typed_limit(
    tmp_path: Path,
) -> None:
    wall = {"status": "indeterminate", "sampled_min_mm": 0.3, "samples": 500, "coverage": 0.97}
    indeterminate = one(tmp_path, part_file(), measured(wall=wall))["fdm.min_feature"]
    assert (indeterminate.status.value, typed(indeterminate)) == ("unknown", (None, None))

    nozzles = machine(nozzle_mm=[0.4, 0.6])  # no hint picks one, and no calibration gives a limit
    unlimited = one(tmp_path / "nozzles", part_file(), measured(wall=thin(0.3)), nozzles)["fdm.min_feature"]
    assert (unlimited.status.value, unlimited.reason) == ("unknown", "limit.missing")
    assert typed(unlimited) == ({"quantity": "wall_thickness", "value": 0.3, "unit": "mm"}, None)


def listed(sampled_min_mm: float, *thickness_mm: float) -> dict[str, Any]:
    """A sampled wall whose kernel listed horizontal skins of ``thickness_mm``, each with its two faces."""
    skins = [
        {"lower_face": 2 * n, "upper_face": 2 * n + 1, "thickness_mm": each}
        for n, each in enumerate(thickness_mm)
    ]
    return {**thin(sampled_min_mm), "skins": skins}


def skinned(
    sampled_min_mm: float,
    *thickness_mm: float,
    unskinned: float | None = 20.0,
    across: int = 0,
    up: int = 0,
) -> dict[str, Any]:
    """A wall row of ``listed`` skins with the kernel's information on the rays apart from them: the shortest other
    ray ``unskinned``, and the rays outside every skin, ``across`` and ``up``. No verdict reads either."""
    row = {**listed(sampled_min_mm, *thickness_mm), "rays_outside_skins": {"across": across, "up": up}}
    return row if unskinned is None else {**row, "unskinned_min_mm": unskinned}


def judged(
    tmp_path: Path, wall: Mapping[str, Any], using: FdmMachine | None = None, layer: float = 0.2
) -> CheckResult:
    return one(tmp_path, part_file(layer_height_mm=layer), measured(wall=wall), using)["fdm.min_feature"]


def statuses(found: CheckResult) -> tuple[str, str | None, str | None]:
    return found.status.value, found.basis.value if found.basis else None, found.reason


def test_a_0_4_mm_floor_at_a_0_2_mm_layer_fails_naming_2_layers_against_3(tmp_path: Path) -> None:
    found = judged(tmp_path, skinned(0.4, 0.4))
    assert statuses(found) == ("fail", "generic", None)
    assert found.message.startswith(
        "the thinnest horizontal skin is 0.4 mm, 2 layers of 0.2 mm, fewer than the 3 layers set as the least a skin needs to print solid; "
    )
    assert found.report is not None and found.report["skins"] == {"count": 1, "thinnest_mm": 0.4}


def test_a_0_6_mm_floor_at_a_0_2_mm_layer_adds_no_fail_and_reads_the_wall_rule(tmp_path: Path) -> None:
    """The exact boundary: 0.6 mm is 3 layers of 0.2 mm, so the skin adds nothing, and the wall rule's warning under
    two nozzles stands. A skin never passes a wall."""
    found = judged(tmp_path, skinned(0.6, 0.6))
    assert statuses(found) == ("warn", "machine", None)
    assert (
        found.message
        == "a wall measures 0.6 mm, under 0.8 mm (two nozzle widths), so it may print with fewer than two perimeters"
    )


def test_a_calibrated_min_skin_layers_of_4_fails_the_0_6_mm_floor_with_the_calibrated_basis(
    tmp_path: Path,
) -> None:
    found = judged(tmp_path, skinned(0.6, 0.6), machine(calibrated={"min_skin_layers": 4}))
    assert statuses(found) == ("fail", "calibrated", None)
    assert (
        "3 layers of 0.2 mm, fewer than the 4 layers set as the least a skin needs to print solid"
        in found.message
    )


def test_a_skin_short_of_three_layers_by_any_amount_fails(tmp_path: Path) -> None:
    """PR #1311 review 1: 0.749999875 mm is 2.9999995 layers of 0.25 mm."""
    found = judged(tmp_path, skinned(0.749999875, 0.749999875), layer=0.25)
    assert statuses(found) == ("fail", "generic", None)
    assert "0.749999875 mm, 2 layers of 0.25 mm, fewer than the 3 layers" in found.message


def test_a_skin_with_enough_layers_adds_nothing_to_the_wall_rule(tmp_path: Path) -> None:
    found = judged(tmp_path, skinned(0.4, 20.0, unskinned=0.4, across=50))
    assert statuses(found) == ("warn", "machine", None)
    assert (
        found.message
        == "a wall measures 0.4 mm, under 0.8 mm (two nozzle widths), so it may print with fewer than two perimeters"
    )


def test_a_thin_upright_wall_beside_a_passing_floor_is_judged_as_a_wall(tmp_path: Path) -> None:
    """PR #1311 review 1: a 0.65 mm floor earns three layers, but the sample beside it fails the calibrated 0.75 mm,
    and without it warns under two nozzles."""
    wall = skinned(0.65, 0.65, 20.0, unskinned=0.7, across=50)
    failed = judged(tmp_path, wall, machine(calibrated={"min_feature_mm": 0.75}))
    assert statuses(failed) == ("fail", "calibrated", None)
    assert (
        "a wall measures 0.65 mm, under the 0.75 mm set as the least feature this machine prints"
        in failed.message
    )
    assert statuses(judged(tmp_path, wall)) == ("warn", "machine", None)


def test_an_upright_wall_a_hair_under_the_nozzle_beside_a_passing_skin_fails(tmp_path: Path) -> None:
    found = judged(tmp_path, skinned(0.39995, 0.4, unskinned=0.39995, across=50), layer=0.125)
    assert statuses(found) == ("fail", "machine", None)


def test_a_thin_wall_beside_a_passing_skin_is_still_judged_as_a_wall(tmp_path: Path) -> None:
    found = judged(tmp_path, skinned(0.3, 0.6, unskinned=0.3, across=50))
    assert found.status.value == "fail"
    assert (
        "a wall measures 0.3 mm, under the 0.4 mm set as the least feature this machine prints"
        in found.message
    )


def test_a_skin_without_a_layer_height_is_counted_in_the_machine_s_largest_layer(tmp_path: Path) -> None:
    found = one(tmp_path, part_file(), measured(wall=skinned(0.6, 0.6)))["fdm.min_feature"]
    assert statuses(found) == ("fail", "generic", None)
    assert (
        "0.6 mm, 2 layers of the machine's largest layer of 0.3 mm, fewer than the 3 layers" in found.message
    )


def test_a_skin_with_no_layer_height_anywhere_adds_nothing_to_the_wall_rule(tmp_path: Path) -> None:
    unranged = FdmMachine.model_validate({k: v for k, v in MACHINE_FIELDS.items() if k != "layer_max_mm"})
    found = one(tmp_path, part_file(), measured(wall=skinned(1.2, 0.4)), unranged)["fdm.min_feature"]
    assert statuses(found) == ("unknown", None, "wall.sampled")


@pytest.mark.parametrize(
    ("wall", "expected"),
    [
        (skinned(0.6, 0.6, up=40), ("warn", "machine", None)),
        (skinned(1.2, unskinned=1.2, across=10, up=40), ("unknown", None, "wall.sampled")),
        (skinned(1.2, 1.2), ("unknown", None, "wall.sampled")),
        (listed(1.2, 1.2), ("unknown", None, "wall.sampled")),
        ({**skinned(1.2, 1.2), "unskinned_min_mm": 1.0}, ("unknown", None, "wall.sampled")),
        (
            {**skinned(1.2, 1.2), "rays_outside_skins": {"across": True, "up": 0}},
            ("unknown", None, "wall.sampled"),
        ),
        (
            {**skinned(1.2, 0.6), "skins": [{"thickness_mm": 0.6}, {"thickness_mm": "thick"}]},
            ("unknown", None, "wall.sampled"),
        ),
    ],
    ids=[
        "dome-beside-a-floor",
        "dome",
        "no-ray-outside",
        "not-apart",
        "shorter-other-ray",
        "bool-count",
        "unread-list",
    ],
)
def test_the_rays_apart_from_the_skins_are_information_and_the_wall_rule_reads_every_ray(
    tmp_path: Path, wall: dict[str, Any], expected: tuple[str, str | None, str | None]
) -> None:
    assert statuses(judged(tmp_path, wall)) == expected


def test_a_passing_floor_with_rays_that_missed_never_passes(tmp_path: Path) -> None:
    """PR #1311 review 2: the 0.6 mm floor with 149 of its 150 rays hit, and none outside a skin."""
    wall = {**skinned(0.6, 0.6), "samples": 150, "coverage": 149 / 150}
    found = judged(tmp_path, wall)
    assert found.status.value != "pass"
    assert statuses(found) == ("warn", "machine", None)


def test_a_reply_that_claims_the_thinnest_ray_is_a_skin_s_still_fails_the_calibrated_wall(
    tmp_path: Path,
) -> None:
    """PR #1311 review 2: a schema-valid row whose 0.7 mm thinnest ray is claimed by a 0.6 mm skin; the wall is judged
    on the sampled 0.7 mm against the calibrated 0.75 mm."""
    wall = {**skinned(0.7, 0.6, unskinned=None), "at": [0, 0, 0], "samples": 150, "coverage": 1}
    found = judged(tmp_path, wall, machine(calibrated={"min_feature_mm": 0.75}))
    assert found.status.value != "pass"
    assert statuses(found) == ("fail", "calibrated", None)
    assert (
        found.message
        == "a wall measures 0.7 mm, under the 0.75 mm set as the least feature this machine prints"
    )


def test_the_wall_request_carries_the_hinted_rotation_and_none_as_modelled() -> None:
    turned = Part(PN, part_file(orientation={"axis": [1, 0, 0], "deg": 90}))
    flat = Part(PN, part_file())
    walls = {
        each: next(r for r in PLUGIN.measurements(part, None) if r.key == "wall").arguments
        for each, part in (("turned", turned), ("flat", flat))
    }
    assert walls == {"turned": {"rotation": {"axis": [1, 0, 0], "deg": 90}}, "flat": {}}
    geometry = {
        "pn": PN,
        "step": {"path": "/x.step", "sha256": "0" * 64},
        "glb": {"path": "/x.glb", "sha256": "0" * 64},
        "source": "built",
    }
    for arguments in walls.values():
        asked = {**arguments, "operation": "wall_thickness", "geometry": [geometry], "parts": [PN]}
        assert KernelInspectInput.model_validate(asked).root.operation == "wall_thickness"


def test_a_machine_without_a_layer_range_gives_nozzle_layer_the_generic_basis(tmp_path: Path) -> None:
    file = part_file(nozzle_mm=0.4, layer_height_mm=0.2)
    ranged = one(tmp_path, file, measured())["fdm.nozzle_layer"]
    assert (ranged.status.value, ranged.basis.value if ranged.basis else None) == ("pass", "machine")
    open_range = machine(layer_min_mm=None, layer_max_mm=None)
    found = one(tmp_path, file, measured(), open_range)["fdm.nozzle_layer"]
    assert (found.status.value, found.basis.value if found.basis else None) == ("pass", "generic")


def test_a_nozzle_the_machine_lacks_or_a_layer_outside_its_range_fails_nozzle_layer(tmp_path: Path) -> None:
    lacking = one(tmp_path, part_file(nozzle_mm=0.6), measured())["fdm.nozzle_layer"]
    assert (lacking.status.value, lacking.message) == (
        "fail",
        "the machine has no 0.6 mm nozzle",
    )
    thick = one(tmp_path, part_file(nozzle_mm=0.4, layer_height_mm=0.35), measured())["fdm.nozzle_layer"]
    assert thick.status.value == "fail" and "above the 0.3 mm layer_max_mm" in thick.message


def test_a_layer_over_three_quarters_of_the_nozzle_warns_inside_a_machine_range(tmp_path: Path) -> None:
    wide = machine(layer_max_mm=0.4)
    found = one(tmp_path, part_file(nozzle_mm=0.4, layer_height_mm=0.35), measured(), wide)[
        "fdm.nozzle_layer"
    ]
    assert (found.status.value, found.basis.value if found.basis else None) == ("warn", "generic")


def test_a_layer_hint_on_a_machine_of_several_nozzles_is_unknown_against_the_nozzle_share(
    tmp_path: Path,
) -> None:
    two = machine(nozzle_mm=[0.2, 0.4], layer_max_mm=0.35)
    found = one(tmp_path, part_file(layer_height_mm=0.29), measured(), two)["fdm.nozzle_layer"]
    assert (found.status.value, found.reason) == ("unknown", "limit.missing")
    thick = one(tmp_path, part_file(layer_height_mm=0.4), measured(), two)["fdm.nozzle_layer"]
    assert (thick.status.value, thick.basis.value if thick.basis else None) == ("fail", "machine")


def test_a_part_with_no_nozzle_or_layer_hint_is_unknown_for_nozzle_layer(tmp_path: Path) -> None:
    found = one(tmp_path, part_file(), measured())["fdm.nozzle_layer"]
    assert (found.status.value, found.reason) == ("unknown", "hint.missing")


def test_a_limit_with_no_source_is_unknown_never_a_pass(tmp_path: Path) -> None:
    figure = Quantity(value=0.3, units=Units.mm)
    missing = standing(figure, None)
    assert isinstance(missing, Unknown) and missing.code == "limit.missing"
    without_machine, _ = ran({PN: part_file()}, measured(wall=thin(0.3)), None, tmp_path)
    found = without_machine[("fdm.min_feature", PN)]
    assert (found.status.value, found.reason) == ("unknown", "limit.missing")
    assert without_machine[("fdm.fits_build_volume", PN)].reason == "machine.missing"


def test_a_figure_of_another_dimension_than_its_limit_is_unknown_not_fail() -> None:
    mass = Quantity(value=1.0, units=Units.g)
    found = standing(mass, Limit(mm(0.4), CheckResultBasis.machine))
    assert isinstance(found, Unknown) and found.code == UNIT_INCOMPARABLE


@pytest.mark.parametrize(
    ("fields", "status"),
    [
        ({}, "pass"),
        ({"hotend_max_c": 220}, "fail"),
        ({"bed_max_c": 60}, "fail"),
        ({"hotend_max_c": 235}, "warn"),
        ({"bed_max_c": None}, "unknown"),
    ],
)
def test_temperatures_judge_the_materials_ranges_against_the_machines_maxima(
    tmp_path: Path, fields: dict[str, Any], status: str
) -> None:
    found = one(tmp_path, part_file(), measured(), machine(**fields))["fdm.temperatures"]
    assert found.status.value == status


def test_a_material_range_under_10_c_wide_warns_even_inside_the_machines(tmp_path: Path) -> None:
    narrow = FdmMaterial.model_validate({"nozzle_c": [230, 235], "bed_c": [70, 90], "enclosure": "none"})
    results, _ = ran({PN: part_file()}, measured(), machine(), tmp_path, {PN: narrow})
    assert results[("fdm.temperatures", PN)].status.value == "warn"


def test_a_declared_chamber_range_is_judged_when_the_machine_omits_its_chamber_maximum(
    tmp_path: Path,
) -> None:
    fields = {"nozzle_c": [240, 260], "bed_c": [90, 110], "chamber_c": [60, 80], "enclosure": "heated"}
    heated = FdmMaterial.model_validate(fields)
    results, _ = ran({PN: part_file("pc")}, measured(), machine(heated_chamber=True), tmp_path, {PN: heated})
    found = results[("fdm.temperatures", PN)]
    assert (found.status.value, found.reason) == ("unknown", "limit.missing")


def test_fdm_enclosure_is_not_applicable_for_a_material_that_needs_none_with_or_without_a_machine(
    tmp_path: Path,
) -> None:
    for using in (machine(), None):
        found = matched({PN: part_file()}, measured(), using, tmp_path)[("fdm.enclosure", PN)]
        assert (found.status.value, found.reason) == ("not_applicable", "enclosure.not_required")
    expected = expect({PN: part_file()})
    synthesized = {(each.check, each.subject): each for each in match(expected, []).results}
    assert synthesized[("fdm.enclosure", PN)].status.value == "not_applicable"


def test_a_built_in_material_overridden_to_require_an_enclosure_gets_no_exemption(tmp_path: Path) -> None:
    required = FdmMaterial.model_validate(
        {"nozzle_c": [230, 250], "bed_c": [70, 90], "enclosure": "required"}
    )
    overridden = {PN: required}
    open_machine = matched({PN: part_file()}, measured(), machine(enclosed=False), tmp_path, overridden)
    assert open_machine[("fdm.enclosure", PN)].status.value == "fail"
    enclosed = matched({PN: part_file()}, measured(), machine(), tmp_path, overridden)
    assert enclosed[("fdm.enclosure", PN)].status.value == "pass"
    claim = CheckResult(
        milestone=CheckResultMilestone.build,
        check="fdm.enclosure",
        subject=PN,
        status=CheckResultStatus.not_applicable,
        reason="enclosure.not_required",
        message="claimed",
    )
    found = match(expect({PN: part_file()}, overridden), [claim]).results
    assert [(each.status.value, each.reason) for each in found if each.check == "fdm.enclosure"] == [
        ("unknown", "check.not_applicable_undeclared")
    ]


def test_a_material_with_no_fdm_sub_table_gets_no_enclosure_exemption(tmp_path: Path) -> None:
    found = matched({PN: part_file("nylon")}, measured(), machine(), tmp_path)[("fdm.enclosure", PN)]
    assert (found.status.value, found.reason) == ("unknown", "material.missing")


@pytest.mark.parametrize(
    ("material", "fields", "status"),
    [
        ("asa", {"enclosed": False, "vented": True}, "pass"),
        ("asa", {"enclosed": None}, "unknown"),
    ],
)
def test_enclosure_follows_the_materials_need(
    tmp_path: Path, material: str, fields: dict[str, Any], status: str
) -> None:
    found = one(tmp_path, part_file(material), measured(), machine(**fields))["fdm.enclosure"]
    assert found.status.value == status


def test_a_machine_that_lists_materials_without_the_parts_fails_and_one_that_lists_none_warns(
    tmp_path: Path,
) -> None:
    listed = machine(materials=["pla"])
    assert one(tmp_path, part_file(), measured(), listed)["fdm.material_supported"].status.value == "fail"
    assert one(tmp_path, part_file(), measured())["fdm.material_supported"].status.value == "warn"
    assert (
        one(tmp_path, part_file(), measured(), machine(materials=["petg"]))[
            "fdm.material_supported"
        ].status.value
        == "pass"
    )


def test_a_project_material_sub_table_replaces_the_built_in_one(tmp_path: Path) -> None:
    hot = FdmMaterial.model_validate({"nozzle_c": [320, 340], "bed_c": [70, 90], "enclosure": "none"})
    results, _ = ran({PN: part_file()}, measured(), machine(), tmp_path, {PN: hot})
    assert results[("fdm.temperatures", PN)].status.value == "fail"


def test_the_plugin_plans_a_3mf_and_an_stl_and_asks_for_each_in_the_hinted_orientation(
    tmp_path: Path,
) -> None:
    # The bytes are the request: the kernel's export takes no orientation yet, so the oriented mesh is M3.7's.
    file = part_file(orientation={"axis": [1, 0, 0], "deg": 90})
    _, done = ran({PN: file}, measured(), machine(), tmp_path)
    assert [output.role for output in done.outputs] == [f"print/{PN}.3mf", f"print/{PN}.stl"]
    written = json.loads((tmp_path / f"print/{PN}.3mf").read_text(encoding="utf-8"))
    assert written == {
        "operation": "export",
        "format": "3mf",
        "orientation": {"axis": [1.0, 0.0, 0.0], "deg": 90.0},
        "state": "manufactured",
    }
    assert done.unplanned == ()


def test_bom_columns_hold_the_process_material_nozzle_layer_and_the_most_filament(tmp_path: Path) -> None:
    file = part_file(nozzle_mm=0.4, layer_height_mm=0.2)
    _, done = ran({PN: file}, measured(mass_g=61.5), machine(slicer_profile="h2d"), tmp_path)
    assert done.bom[PN] == {
        "process": "fdm",
        "material": "petg",
        "machine": "h2d",
        "nozzle_mm": 0.4,
        "layer_height_mm": 0.2,
        "filament_g_max": 61.5,
    }


@pytest.mark.parametrize(
    ("mass_g", "expected"),
    [
        # Within the 54 to 66 g band: the printed part weighs less, so it may lie below the band (bead bhn-b8h6v).
        (58.2, ("unknown", "mass.upper_bound")),
        (54.0, ("unknown", "mass.upper_bound")),
        # Above the band: the printed part may still lie within it.
        (70.0, ("unknown", "mass.upper_bound")),
        # Below the band: the printed part, lighter still, is below it too.
        (50.0, ("fail", None)),
    ],
)
def test_mass_target_of_an_infill_part_never_passes_on_its_upper_bound(
    mass_g: float, expected: tuple[str, str | None]
) -> None:
    infill = part_file(infill_pct=25).model_copy(update={"mass_target_g": 60.0})
    found = mass_target(PN, infill, mass_g, 10)
    assert found.measured is not None
    assert (found.measured.value, found.measured.unit.value) == (mass_g, "g")
    assert (found.status.value, found.reason) == expected
    assert "upper bound" in found.message
    solid = part_file(infill_pct=100).model_copy(update={"mass_target_g": 60.0})
    assert "upper bound" not in mass_target(PN, solid, mass_g, 10).message


def test_mass_target_types_the_band_it_judged_the_mass_by_and_gives_none_without_a_tolerance() -> None:
    file = part_file(infill_pct=100).model_copy(update={"mass_target_g": 60.0})
    band = {"quantity": "mass", "comparison": "within", "lower": 54.0, "upper": 66.0, "unit": "g"}
    for mass_g, status in ((58.2, "pass"), (70.0, "fail")):
        found = mass_target(PN, file, mass_g, 10)
        assert (found.status.value, typed(found)[1]) == (status, band)
    unjudged = mass_target(PN, file, 58.2, None)
    assert (unjudged.status.value, unjudged.reason, typed(unjudged)[1]) == ("unknown", "limit.missing", None)


def test_mass_target_fails_outside_its_tolerance_and_is_unknown_without_a_mass_or_a_tolerance() -> None:
    file = part_file(infill_pct=100).model_copy(update={"mass_target_g": 60.0})
    assert mass_target(PN, file, 70.0, 10).status.value == "fail"
    missing_mass = mass_target(PN, file, None, 10)
    assert (missing_mass.status.value, missing_mass.reason, missing_mass.measured) == (
        "unknown",
        "measurement.missing",
        None,
    )
    no_tolerance = mass_target(PN, file, 60.0, None)
    assert (no_tolerance.status.value, no_tolerance.reason) == ("unknown", "limit.missing")
    assert no_tolerance.measured is not None
    assert (no_tolerance.measured.value, no_tolerance.measured.unit.value) == (60.0, "g")


def test_a_protect_list_and_a_note_appear_in_hints_json_as_instructions_and_only_protect_supports_reads_protect(
    tmp_path: Path,
) -> None:
    plain = part_file(nozzle_mm=0.4, layer_height_mm=0.2)
    told = part_file(nozzle_mm=0.4, layer_height_mm=0.2, protect=["seat_bore"], note="Print the shade down")
    row = PLUGIN.hints_row(Part(PN, told), PLUGIN.builtin_materials["petg"], machine(slicer_profile="h2d"))
    document = json.loads(hints_document({PN: row}))
    assert document["parts"][PN]["instructions"] == {"protect": ["seat_bore"], "note": "Print the shade down"}
    assert document["parts"][PN]["temperatures_c"] == {"nozzle": 240.0, "bed": 80.0}
    assert document["parts"][PN]["slicer_profile"] == "h2d"
    bare = PLUGIN.hints_row(Part(PN, plain), PLUGIN.builtin_materials["petg"], machine(slicer_profile="h2d"))
    assert "instructions" not in bare
    with_hints = one(tmp_path, told, measured(wall=thin(0.3)))
    without = one(tmp_path, plain, measured(wall=thin(0.3)))
    protected, bare_result = with_hints.pop("fdm.protect_supports"), without.pop("fdm.protect_supports")
    assert with_hints == without
    assert (protected.status.value, protected.reason) == ("unknown", "measurement.missing")
    assert (bare_result.status.value, bare_result.reason) == ("not_applicable", "protect.none")


# --- fdm.protect_supports over the maps a kernel can reply (M6.5b, bead bhn-bn3w.9.16) --------------------------------
# The real provider's maps are judged in providers/kernel/tests/kernel/test_support_map.py; these cases hold the rules
# the check keeps whatever the reply says.

FLIPPED = {"axis": [1, 0, 0], "deg": 180}
SEAT = 7


def _map(orientation: Any, *, over: bool = False, area: float = 0.0, **extra: Any) -> dict[str, Any]:
    found: dict[str, Any] = {
        "orientation": orientation,
        "overhangs": [{"face": SEAT, "area_mm2": 28.3}] if over else [],
        "landings": [],
        "unclassified": [],
        "support_area_mm2": area,
    }
    return {**found, **extra}


def _row(maps: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "pn": PN,
        "status": "mapped",
        "features": [{"id": "seat_bore", "faces": [SEAT]}],
        "maps": maps,
        **extra,
    }


def _inputs(file: PartFile, row: Any, using: FdmMachine | None = None, size: float = 20.0) -> Inputs:
    found: dict[str, Any] = {"bounds": {"bounds_mm": {"min": [0, 0, 0], "max": [size, 20, 10]}}}
    if row is not None:
        found[supports.SUPPORTS] = row
    return Inputs(Part(PN, file), None, using or machine(), found)


def _asked(file: PartFile) -> list[Any]:
    return supports.orientations(_inputs(file, None))


def _clean_everywhere_but(file: PartFile, failing: set[int]) -> dict[str, Any]:
    """A row of the map the part's request asks: the orientations at ``failing`` positions put the seat under
    support, each other one leaves it clean with a support area that falls with its position."""
    asked = _asked(file)
    return _row([_map(each, over=n in failing, area=float(len(asked) - n)) for n, each in enumerate(asked)])


def test_a_part_with_no_protect_is_not_applicable_and_is_never_mapped(tmp_path: Path) -> None:
    plain = part_file(orientation=FLIPPED)
    assert PLUGIN.inapplicable(Part(PN, plain), None) == {"fdm.protect_supports": "protect.none"}
    assert PLUGIN.measurements_after(Part(PN, plain), None, None, machine(), {}) == []
    found = one(tmp_path, plain, {})["fdm.protect_supports"]
    assert (found.status.value, found.reason) == ("not_applicable", "protect.none")


def test_the_request_asks_the_hinted_orientation_first_past_the_calibrated_overhang() -> None:
    told = part_file(orientation=FLIPPED, protect=["seat_bore"])
    calibrated = machine(calibrated={"overhang_max_deg": 50})
    (asked,) = PLUGIN.measurements_after(Part(PN, told), None, None, calibrated, {})
    assert (asked.key, asked.operation, asked.provider) == ("supports", "support_map", None)
    assert asked.arguments["protect"] == ["seat_bore"]
    assert asked.arguments["overhang_max_deg"] == 50
    assert asked.arguments["orientations"][0] == FLIPPED
    assert len(asked.arguments["orientations"]) == 10, "the hint, then as modelled and the eight other turns"
    assert FLIPPED not in asked.arguments["orientations"][1:]
    row = _clean_everywhere_but(told, set())
    found = supports.protect_supports(_inputs(told, row, calibrated))
    assert (found.status.value, found.basis.value if found.basis else None) == ("pass", "calibrated")


def test_a_reply_whose_maps_are_not_the_orientations_asked_is_unknown() -> None:
    told = part_file(orientation=FLIPPED, protect=["seat_bore"])
    asked = _asked(told)
    swapped = _row([_map(each) for each in [asked[1], asked[0], *asked[2:]]])
    short = _row([_map(each) for each in asked[:-1]])
    for row in (swapped, short):
        found = supports.protect_supports(_inputs(told, row))
        assert (found.status.value, found.reason) == ("unknown", "measurement.missing")


def test_an_unmapped_part_is_unknown_with_support_unclassified() -> None:
    told = part_file(protect=["seat_bore"])
    row = {"pn": PN, "status": "unmapped", "reason": "the part holds no valid closed solid", "features": []}
    found = supports.protect_supports(_inputs(told, row))
    assert (found.status.value, found.reason) == ("unknown", "support.unclassified")


def test_a_feature_the_kernel_couldnt_resolve_is_unknown_with_support_feature_unknown() -> None:
    told = part_file(protect=["seat_bore"])
    row = _clean_everywhere_but(told, set())
    row["features"] = [{"id": "seat_bore", "unresolved": "patch 0 lies on 0 faces of the part's STEP"}]
    found = supports.protect_supports(_inputs(told, row))
    assert (found.status.value, found.reason) == ("unknown", "support.feature_unknown")


def test_the_next_action_keeps_only_clean_turns_that_fit_least_support_area_first() -> None:
    told = part_file(orientation=FLIPPED, protect=["seat_bore"])
    asked = _asked(told)
    row = _clean_everywhere_but(told, {0, 2})
    narrow = FdmMachine.model_validate({**MACHINE_FIELDS, "build_volume_mm": [30, 30, 25]})
    found = supports.protect_supports(_inputs(told, row, narrow, size=28.0))
    assert found.status.value == "fail"
    assert found.report is not None
    listed = [each["orientation"] for each in found.report["next_action"]["orientations"]]
    # The part is 28 x 20 x 10 on a 30 x 30 x 25 bed: a turn that stands its 28 mm side up doesn't fit.
    fits = [each for n, each in enumerate(asked) if n not in {0, 2} and _stands_low(each)]
    assert listed == list(reversed(fits)), "the clean turns that fit, least support area first"
    assert listed and all(_stands_low(each) for each in listed)


def _stands_low(orientation: Any) -> bool:
    """Whether the turn keeps the part's 28 mm x side level, so it fits a 25 mm high bed."""
    return orientation == "as-modelled" or orientation["axis"] != [0, 1, 0] or orientation["deg"] == 180


def test_no_call_writes_orientation_and_the_print_files_stay_in_the_hinted_one(tmp_path: Path) -> None:
    told = part_file(orientation=FLIPPED, protect=["seat_bore"])
    before = told.model_dump(mode="json")
    row = _clean_everywhere_but(told, {0})
    measured = {supports.SUPPORTS: row, "bounds": {"bounds_mm": {"min": [0, 0, 0], "max": [20, 20, 10]}}}
    found = one(tmp_path, told, measured)["fdm.protect_supports"]
    assert found.status.value == "fail"
    assert found.report is not None and found.report["next_action"]["orientations"]
    assert told.model_dump(mode="json") == before
    outputs = PLUGIN.outputs(Part(PN, told), None, machine(), measured)
    assert [each.arguments["orientation"] for each in outputs] == [FLIPPED, FLIPPED]
    assert PLUGIN.hints_row(Part(PN, told), None, machine())["orientation"] == FLIPPED


def ribbed(
    sampled_min_mm: float,
    rib_mm: float | None,
    unribbed_mm: float | None,
    rays: int = 40,
    unresolved: Sequence[str] = (),
) -> dict[str, Any]:
    """A wall row whose ``ribbed_bore`` rib rays the kernel set apart (bead bhn-gaqnh): the shortest rib ray
    ``rib_mm`` and the shortest other ray ``unribbed_mm``."""
    ribs: dict[str, Any] = {"features": ["bearing_seat"], "rays": rays}
    if rib_mm is not None:
        ribs["min_mm"] = rib_mm
    if unribbed_mm is not None:
        ribs["unribbed_min_mm"] = unribbed_mm
    if unresolved:
        ribs["unresolved"] = [
            {"feature": name, "reason": "its rib set doesn't resolve"} for name in unresolved
        ]
    return {**thin(sampled_min_mm), "at": [0.0, 0.0, 0.0], "ribs": ribs}


def test_a_declared_rib_over_three_quarters_of_the_nozzle_is_held_to_the_rib_limit_not_the_wall_limit(
    tmp_path: Path,
) -> None:
    """A 0.33 mm crush rib, under the 0.4 mm nozzle, held to 0.75 of it, 0.3 mm with basis generic, adds no fail,
    and the walls, at 2.4 mm, still bound nothing, so the check is unknown and its limit the wall's."""
    found = judged(tmp_path, ribbed(0.33, 0.33, 2.4))
    assert statuses(found) == ("unknown", None, "wall.sampled")
    assert found.report is not None
    assert found.report["ribs"] == {
        "features": ["bearing_seat"],
        "rays": 40,
        "sampled_min_mm": 0.33,
        "limit_mm": pytest.approx(0.3),
        "limit_basis": "generic",
    }
    measured_value, limit = typed(found)
    assert (measured_value["value"], limit["value"]) == (2.4, 0.8)


def test_a_declared_rib_under_the_rib_limit_still_fails_with_basis_generic(tmp_path: Path) -> None:
    found = judged(tmp_path, ribbed(0.29, 0.29, 2.4))
    assert statuses(found) == ("fail", "generic", None)
    assert found.message.startswith(
        "a crush rib measures 0.29 mm, under the 0.3 mm set as the least rib this machine prints"
    )


def test_a_calibrated_min_rib_mm_replaces_the_rib_default_with_basis_calibrated(tmp_path: Path) -> None:
    calibrated = machine(calibrated={"min_rib_mm": 0.35})
    found = judged(tmp_path, ribbed(0.33, 0.33, 2.4), calibrated)
    assert statuses(found) == ("fail", "calibrated", None)
    assert found.report is not None and found.report["ribs"]["limit_mm"] == 0.35
    assert found.report["ribs"]["limit_basis"] == "calibrated"


def test_an_undeclared_thin_wall_beside_declared_ribs_keeps_the_wall_limit(tmp_path: Path) -> None:
    """No false credit: a 0.35 mm wall outside every rib set fails under the 0.4 mm nozzle, though it clears the rib
    limit, and the ribs beside it don't change that."""
    found = judged(tmp_path, ribbed(0.32, 0.32, 0.35))
    assert statuses(found) == ("fail", "machine", None)
    assert found.message.startswith(
        "a wall measures 0.35 mm, under the 0.4 mm set as the least feature this machine prints"
    )


def test_without_rib_rays_every_ray_is_judged_as_a_wall(tmp_path: Path) -> None:
    """A ribbed bore whose rib set didn't resolve sets no ray apart: its 0.33 mm ribs are walls, and fail."""
    wall = ribbed(0.33, None, 0.33, rays=0, unresolved=["bearing_seat"])
    found = judged(tmp_path, wall)
    assert statuses(found) == ("fail", "machine", None)
    assert found.report is not None and found.report["ribs"]["unresolved"] == ["bearing_seat"]


@pytest.mark.parametrize(
    "ribs",
    [
        {"features": ["bearing_seat"], "rays": 40, "min_mm": 0.2, "unribbed_min_mm": 2.4},
        {"features": ["bearing_seat"], "rays": 40, "min_mm": 0.5, "unribbed_min_mm": 2.4},
        {"features": ["bearing_seat"], "rays": True, "min_mm": 0.33, "unribbed_min_mm": 2.4},
        {"features": "bearing_seat", "rays": 40, "min_mm": 0.33, "unribbed_min_mm": 2.4},
        {"features": ["bearing_seat"], "rays": 40, "min_mm": "0.3", "unribbed_min_mm": 2.4},
        {"features": ["bearing_seat"], "rays": 0, "min_mm": 0.33, "unribbed_min_mm": 2.4},
        {"features": [], "rays": 40, "min_mm": 0.33, "unribbed_min_mm": 2.4},
        {"features": ["bearing_seat"], "rays": 40, "unribbed_min_mm": 0.33},
    ],
    ids=["rib under the sampled minimum", "neither is the sampled minimum", "bool rays", "features not a list",
         "text figure", "rib minimum with no rib ray", "rib rays with no rib set", "rib rays with no minimum"],
)  # fmt: skip
def test_rib_rays_the_sampled_minimum_contradicts_set_no_ray_apart(
    tmp_path: Path, ribs: dict[str, Any]
) -> None:
    """A rib entry that doesn't read, that contradicts itself (F3 review on PR #1718: a rib minimum with no rib ray,
    rib rays with no rib set or with no minimum), or whose figures the kernel's own sampled minimum contradicts, is read
    as none:
    the 0.33 mm sampled minimum is judged as a wall, and fails, where the same row with its rib rays well formed sets
    them apart and is unknown."""
    well_formed = judged(tmp_path / "well-formed", ribbed(0.33, 0.33, 2.4))
    assert statuses(well_formed) == ("unknown", None, "wall.sampled")
    found = judged(tmp_path / "malformed", {**thin(0.33), "at": [0.0, 0.0, 0.0], "ribs": ribs})
    assert statuses(found) == ("fail", "machine", None)
    assert found.report is not None and "ribs" not in found.report
