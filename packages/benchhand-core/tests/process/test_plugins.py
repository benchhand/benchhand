# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A process plugin through the core: the registry, the expected set, required outputs, the run of its measurements,
checks, outputs and BOM columns, and the receipt's processes (design-v8.7 §6 Contract and Boundary, §2 Required
outputs, §14 M3.5; C-43). The plugin is a stub defined here, so each case also shows the core needs no change to
take a plugin."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.process.fdm_schema import FdmHints, FdmMachine, FdmMaterial
from benchhand_contracts.models.project.part_schema import PartFile
from benchhand_core.checks.expected import Parts, Record, expected_set
from benchhand_core.checks.matching import match
from benchhand_core.checks.outputs import core_outputs, outputs_present
from benchhand_core.process.plugin import MeasureRequest, OutputRequest, Part, PartMeasurements
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.process.run import BuildContext, DispatchPlan, ProcessRun, planned_outputs, run_processes
from benchhand_core.project.load import load_flow, load_part
from checks_support import LAMP_FDM, PARTS, build_list, lamp_parts, lamp_record
from pydantic import BaseModel

LAMP_CNC_LINK = LAMP_FDM.parent / "lamp-cnc-link"
PETG = FdmMaterial.model_validate({"nozzle_c": [230, 250], "bed_c": [70, 90], "enclosure": "none"})


@dataclass
class StubFdm:
    """A plugin for ``fdm`` with one check, two planned roles per part, and the outputs ``give`` names: ``planned``
    for the roles it planned, or any role it lists."""

    version: str = "1.0.0"
    give: Sequence[str] = ("planned",)
    seen_hints: dict[str, BaseModel | None] = field(default_factory=dict)
    id: str = "fdm"
    machine_model: type[BaseModel] = FdmMachine
    material_model: type[BaseModel] = FdmMaterial
    hints_model: type[BaseModel] = FdmHints
    builtin_materials: Mapping[str, BaseModel] = field(default_factory=lambda: {"petg": PETG})
    establishes: Mapping[str, Sequence[str]] = field(default_factory=lambda: {"fdm.stub_wall": ["wall"]})

    def expected(self, part: Part) -> Sequence[str]:
        return ["fdm.stub_wall"]

    def inapplicable(self, part: Part, material: BaseModel | None) -> Mapping[str, str]:
        return {}

    def required_outputs(self, part: Part, hints: BaseModel | None) -> Sequence[str]:
        self.seen_hints[part.pn] = hints
        return [f"print/{part.pn}.3mf", f"print/{part.pn}.stl"]

    def measurements(self, part: Part, hints: BaseModel | None) -> Sequence[MeasureRequest]:
        return [MeasureRequest("wall", "wall_thickness", {"samples": 64})]

    def check(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Sequence[CheckResult]:
        return [
            CheckResult(
                milestone=CheckResultMilestone.build,
                check="fdm.stub_wall",
                subject=part.pn,
                status=CheckResultStatus.pass_,
                message=f"sampled {measured['wall']['sampled_min_mm']} mm",
            )
        ]

    def outputs(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Sequence[OutputRequest]:
        roles = [f"print/{part.pn}.3mf", f"print/{part.pn}.stl"] if "planned" in self.give else []
        roles += [role.format(pn=part.pn) for role in self.give if role != "planned"]
        return [OutputRequest(role, "mesh", {"orientation": "as-modelled"}) for role in roles]

    def bom_columns(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Mapping[str, str | float]:
        chosen = "built-in" if material is PETG else type(material).__name__
        return {
            "machine": type(machine).__name__,
            "material": chosen,
            "wall_mm": measured["wall"]["sampled_min_mm"],
        }

    def report_section(
        self, parts: Sequence[Part], machine: BaseModel | None, results: Sequence[CheckResult]
    ) -> Mapping[str, Any]:
        return {"parts": [part.pn for part in parts], "results": len(results)}


MACHINE = FdmMachine.model_validate(
    {"process": "fdm", "build_volume_mm": [256, 256, 256], "nozzle_mm": [0.4], "hotend_max_c": 300}
)


@dataclass
class Kernel:
    """The build's dispatch in these tests: it records each request and answers with fixed bytes."""

    measured: list[tuple[str, str]] = field(default_factory=list)

    def measure(self, part: Part, requests: Sequence[MeasureRequest]) -> PartMeasurements:
        self.measured.extend((part.pn, request.operation) for request in requests)
        return {request.key: {"sampled_min_mm": 2.4} for request in requests}

    def produce(self, part: Part, request: OutputRequest) -> bytes:
        return f"{request.operation} of {part.pn}".encode()

    def context(self) -> BuildContext:
        return BuildContext(self.measure, self.produce, machines={"fdm": MACHINE})


def write_core(root: Path, parts: Mapping[str, PartFile]) -> None:
    for output in core_outputs(parts):
        target = root / output.role
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(f"bytes of {output.role}".encode())


@dataclass(frozen=True)
class Dispatched:
    """A build's pre-dispatch plan and the run made against it."""

    plan: DispatchPlan
    run: ProcessRun


def dispatch(
    registry: ProcessRegistry, parts: Parts, root: Path, context: BuildContext | None = None
) -> Dispatched:
    """Plans ``parts`` before dispatch, as a build does, then runs the plugins against that plan."""
    expected = expected_set(registry.check_registry(), Record(parts, None), build_list("readback", "fdm.*"))
    plan = DispatchPlan(expected, planned_outputs(registry, parts))
    root.mkdir(parents=True, exist_ok=True)
    run = run_processes(registry, parts, context or Kernel().context(), root, plan)
    return Dispatched(plan, run)


def cnc_link_parts() -> dict[str, PartFile]:
    loaded = {pn: load_part(LAMP_CNC_LINK, pn).model for pn in PARTS}
    assert all(model is not None for model in loaded.values())
    return {pn: model for pn, model in loaded.items() if model is not None}


def test_a_stub_plugin_runs_through_expected_required_outputs_check_outputs_and_bom(tmp_path: Path) -> None:
    stub, kernel = StubFdm(), Kernel()
    registry = ProcessRegistry.of(stub)
    parts = lamp_parts()
    expected = expected_set(registry.check_registry(), lamp_record(), build_list("readback", "fdm.*"))
    stub_pairs = [pair.key for pair in expected.to_dispatch if pair.check.startswith("fdm.")]
    assert stub_pairs == [("fdm.stub_wall", "LMP-0001"), ("fdm.stub_wall", "LMP-0004")]

    plan = planned_outputs(registry, parts)
    assert [(each.role, each.subject) for each in plan if each.role.endswith((".3mf", ".stl"))] == [
        ("print/LMP-0001.3mf", "LMP-0001"),
        ("print/LMP-0001.stl", "LMP-0001"),
        ("print/LMP-0004.3mf", "LMP-0004"),
        ("print/LMP-0004.stl", "LMP-0004"),
    ]
    assert stub.seen_hints["LMP-0001"] == FdmHints.model_validate({"orientation": "as-modelled"})

    write_core(tmp_path, parts)
    run = run_processes(registry, parts, kernel.context(), tmp_path, DispatchPlan(expected, plan))
    assert run.findings == ()
    assert kernel.measured == [("LMP-0001", "wall_thickness"), ("LMP-0004", "wall_thickness")]
    assert (tmp_path / "print/LMP-0004.stl").read_bytes() == b"mesh of LMP-0004"
    assert run.unplanned == ()
    assert run.bom == {
        "LMP-0001": {"machine": "FdmMachine", "material": "built-in", "wall_mm": 2.4},
        "LMP-0004": {"machine": "FdmMachine", "material": "built-in", "wall_mm": 2.4},
    }
    assert run.reports == {"fdm": {"parts": ["LMP-0001", "LMP-0004"], "results": 2}}

    present = outputs_present(plan, tmp_path, run.unplanned)
    assert (present.status.value, present.reason) == ("pass", None)
    settled = {(each.check, each.subject): each for each in match(expected, [*run.results, present]).results}
    walls = [settled[key] for key in stub_pairs]
    assert [(each.status.value, each.message) for each in walls] == [("pass", "sampled 2.4 mm")] * 2
    assert registry.establishes("fdm.stub_wall") == ("wall",)


def test_a_stub_that_plans_a_3mf_and_returns_no_output_fails_outputs_present_with_output_missing(
    tmp_path: Path,
) -> None:
    registry = ProcessRegistry.of(StubFdm(give=()))
    parts = lamp_parts()
    write_core(tmp_path, parts)
    done = dispatch(registry, parts, tmp_path)
    present = outputs_present(done.plan.outputs, tmp_path, done.run.unplanned)
    assert (present.status.value, present.reason) == ("fail", "output.missing")
    assert present.report == {
        "missing": [
            "print/LMP-0001.3mf",
            "print/LMP-0001.stl",
            "print/LMP-0004.3mf",
            "print/LMP-0004.stl",
        ]
    }


def test_a_stub_that_returns_an_unplanned_role_fails_outputs_present_with_output_unplanned_and_writes_nothing_there(
    tmp_path: Path,
) -> None:
    registry = ProcessRegistry.of(StubFdm(give=("planned", "print/{pn}.gcode")))
    parts = lamp_parts()
    write_core(tmp_path, parts)
    done = dispatch(registry, parts, tmp_path)
    present = outputs_present(done.plan.outputs, tmp_path, done.run.unplanned)
    assert (present.status.value, present.reason) == ("fail", "output.unplanned")
    assert present.report == {"unplanned": ["print/LMP-0001.gcode", "print/LMP-0004.gcode"], "missing": []}
    assert not (tmp_path / "print/LMP-0001.gcode").exists()


def test_a_second_output_for_one_planned_role_is_unplanned(tmp_path: Path) -> None:
    registry = ProcessRegistry.of(StubFdm(give=("planned", "print/{pn}.3mf")))
    run = dispatch(registry, lamp_parts(), tmp_path).run
    assert [(each.role, each.subject) for each in run.unplanned] == [
        ("print/LMP-0001.3mf", "LMP-0001"),
        ("print/LMP-0004.3mf", "LMP-0004"),
    ]


@dataclass
class Overreaching(StubFdm):
    """A stub that also returns a result for a core check on its part, and for the pair of a process with no
    plugin."""

    def check(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Sequence[CheckResult]:
        own = list(super().check(part, material, machine, measured))
        stray = [("readback", part.pn), ("cnc", "LMP-0003")]
        return own + [
            CheckResult(
                milestone=CheckResultMilestone.build,
                check=check,
                subject=subject,
                status=CheckResultStatus.pass_,
                message="the stub says so",
            )
            for check, subject in stray
        ]


def test_a_plugin_s_result_for_a_check_it_does_not_own_is_dropped_and_credits_nothing(tmp_path: Path) -> None:
    registry = ProcessRegistry.of(Overreaching())
    parts = cnc_link_parts()
    done = dispatch(registry, parts, tmp_path)
    assert [(each.check, each.subject) for each in done.run.results] == [
        ("fdm.stub_wall", "LMP-0001"),
        ("fdm.stub_wall", "LMP-0004"),
    ]
    assert [(each.code, each.subject) for each in done.run.findings] == [
        ("process.result_unexpected", "LMP-0001"),
        ("process.result_unexpected", "LMP-0001"),
        ("process.result_unexpected", "LMP-0004"),
        ("process.result_unexpected", "LMP-0004"),
    ]
    assert done.run.reports == {"fdm": {"parts": ["LMP-0001", "LMP-0004"], "results": 2}}

    settled = {
        (each.check, each.subject): each for each in match(done.plan.expected, done.run.results).results
    }
    assert (settled[("readback", "LMP-0001")].status.value, settled[("readback", "LMP-0001")].reason) == (
        "unknown",
        "check.not_run",
    )
    assert (settled[("cnc", "LMP-0003")].status.value, settled[("cnc", "LMP-0003")].reason) == (
        "unknown",
        "process.unsupported",
    )


@dataclass
class Growing(StubFdm):
    """A stub that plans one more role each time it is asked, and returns an output for every role it planned."""

    asked: int = 0

    def required_outputs(self, part: Part, hints: BaseModel | None) -> Sequence[str]:
        self.asked += 1
        return [
            *super().required_outputs(part, hints),
            *(f"print/{part.pn}.{n}.gcode" for n in range(self.asked - 2)),
        ]

    def outputs(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Sequence[OutputRequest]:
        return [OutputRequest(role, "mesh") for role in self.required_outputs(part, None)]


def test_a_role_a_plugin_adds_after_the_plan_is_unplanned_and_not_written(tmp_path: Path) -> None:
    parts = lamp_parts()
    write_core(tmp_path, parts)
    done = dispatch(ProcessRegistry.of(Growing()), parts, tmp_path)
    assert not any(each.role.endswith(".gcode") for each in done.plan.outputs)
    assert [each.role for each in done.run.unplanned] == [
        "print/LMP-0001.0.gcode",
        "print/LMP-0004.0.gcode",
        "print/LMP-0004.1.gcode",
    ]
    assert not list(tmp_path.glob("print/*.gcode"))
    present = outputs_present(done.plan.outputs, tmp_path, done.run.unplanned)
    assert (present.status.value, present.reason) == ("fail", "output.unplanned")


@dataclass
class ClaimingStep(StubFdm):
    """A stub that plans its part's core STEP role as its own and returns an output for it."""

    def required_outputs(self, part: Part, hints: BaseModel | None) -> Sequence[str]:
        return [*super().required_outputs(part, hints), f"step/{part.pn}.step"]

    def outputs(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Sequence[OutputRequest]:
        return [
            *super().outputs(part, material, machine, measured),
            OutputRequest(f"step/{part.pn}.step", "mesh"),
        ]


def test_a_plugin_that_claims_a_core_step_role_is_refused_before_dispatch(tmp_path: Path) -> None:
    registry = ProcessRegistry.of(ClaimingStep())
    with pytest.raises(ValueError, match="claim core outputs: fdm planned step/LMP-0001.step"):
        planned_outputs(registry, lamp_parts())


def test_a_run_never_writes_a_plugin_s_output_over_a_core_role_of_the_plan(tmp_path: Path) -> None:
    parts = lamp_parts()
    write_core(tmp_path, parts)
    honest = ProcessRegistry.of(StubFdm())
    plan = DispatchPlan(
        expected_set(honest.check_registry(), Record(parts, None), None), planned_outputs(honest, parts)
    )
    run = run_processes(ProcessRegistry.of(ClaimingStep()), parts, Kernel().context(), tmp_path, plan)
    assert (tmp_path / "step/LMP-0001.step").read_bytes() == b"bytes of step/LMP-0001.step"
    assert [each.role for each in run.unplanned] == ["step/LMP-0001.step", "step/LMP-0004.step"]


def test_a_plugin_version_bump_changes_the_receipt_s_processes(tmp_path: Path) -> None:
    def processes(version: str) -> Mapping[str, str]:
        registry = ProcessRegistry.of(StubFdm(version=version))
        return dispatch(registry, lamp_parts(), tmp_path / version).run.processes

    assert processes("1.0.0") == {"fdm": "1.0.0"}
    assert processes("1.1.0") == {"fdm": "1.1.0"}


def test_print_hints_json_is_planned_once_per_build_with_one_row_per_fdm_part() -> None:
    plan = planned_outputs(ProcessRegistry.of(StubFdm()), lamp_parts())
    hints = [each for each in plan if each.role == "print/hints.json"]
    assert [(each.subject, each.rows) for each in hints] == [("project", ("LMP-0001", "LMP-0004"))]


def test_a_build_with_no_fdm_part_plans_no_print_hints_json() -> None:
    parts = {pn: part for pn, part in cnc_link_parts().items() if part.process != "fdm"}
    assert sorted(pn for pn, part in parts.items() if part.process == "cnc") == ["LMP-0003"]
    assert all(
        each.role != "print/hints.json" for each in planned_outputs(ProcessRegistry.of(StubFdm()), parts)
    )


def test_lamp_cnc_link_s_cnc_part_with_only_fdm_registered_is_unknown_with_process_unsupported(
    tmp_path: Path,
) -> None:
    registry = ProcessRegistry.of(StubFdm())
    parts = cnc_link_parts()
    flow = load_flow(LAMP_CNC_LINK).model
    assert flow is not None and flow.build is not None
    assert not any(entry.startswith("cnc.") for entry in flow.build.checks)
    expected = expected_set(registry.check_registry(), Record(parts, None), flow)
    plan = DispatchPlan(expected, planned_outputs(registry, parts))
    run = run_processes(registry, parts, Kernel().context(), tmp_path, plan)
    settled = {(each.check, each.subject): each for each in match(expected, run.results).results}
    process_pairs = {
        key: (each.status.value, each.reason)
        for key, each in settled.items()
        if key[0] == "cnc" or key[0].startswith("fdm")
    }
    assert process_pairs == {
        ("cnc", "LMP-0003"): ("unknown", "process.unsupported"),
        ("fdm.stub_wall", "LMP-0001"): ("pass", None),
        ("fdm.stub_wall", "LMP-0004"): ("pass", None),
    }
    assert run.processes == {"fdm": "1.0.0"}


@dataclass
class Foreign(StubFdm):
    """A stub whose check ids aren't all of its family."""

    def expected(self, part: Part) -> Sequence[str]:
        return ["readback"]


def test_a_plugin_that_expects_a_check_outside_its_family_is_refused() -> None:
    registry = ProcessRegistry.of(Foreign())
    with pytest.raises(ValueError, match="isn't of its family fdm"):
        expected_set(registry.check_registry(), lamp_record(), build_list("fdm.*"))


@dataclass
class StrayExemption(StubFdm):
    """A stub that declares a check it doesn't expect inapplicable."""

    def inapplicable(self, part: Part, material: BaseModel | None) -> Mapping[str, str]:
        return {"fdm.enclosure": "enclosure.not_required"}


def test_a_plugin_that_exempts_a_check_it_does_not_expect_is_refused() -> None:
    registry = ProcessRegistry.of(StrayExemption())
    with pytest.raises(
        ValueError, match="declares fdm.enclosure inapplicable to LMP-0001, which it doesn't expect"
    ):
        expected_set(registry.check_registry(), lamp_record(), build_list("fdm.*"))


def test_two_plugins_with_one_id_are_refused() -> None:
    with pytest.raises(ValueError, match="registered twice: fdm"):
        ProcessRegistry.of(StubFdm(), StubFdm(version="2"))


@pytest.mark.parametrize("role", ["../escape.3mf", "/abs.3mf", "print//x.3mf", "print\\x.3mf", ""])
def test_a_planned_role_outside_the_build_tree_is_refused(role: str) -> None:
    @dataclass
    class Escaping(StubFdm):
        def required_outputs(self, part: Part, hints: BaseModel | None) -> Sequence[str]:
            return [role]

    with pytest.raises(ValueError, match="isn't a path inside the build tree"):
        planned_outputs(ProcessRegistry.of(Escaping()), lamp_parts())


def test_a_part_s_resolved_material_comes_before_the_plugin_s_built_in(tmp_path: Path) -> None:
    kernel = Kernel()
    own = PETG.model_copy(update={"enclosure": "recommended"})
    context = BuildContext(kernel.measure, kernel.produce, {"fdm": MACHINE}, {"LMP-0004": own})
    run = dispatch(ProcessRegistry.of(StubFdm()), lamp_parts(), tmp_path, context).run
    assert {pn: columns["material"] for pn, columns in run.bom.items()} == {
        "LMP-0001": "built-in",
        "LMP-0004": "FdmMaterial",
    }


def test_a_machine_of_another_model_than_the_plugin_s_is_refused(tmp_path: Path) -> None:
    kernel = Kernel()
    context = BuildContext(kernel.measure, kernel.produce, {"fdm": PETG})
    with pytest.raises(ValueError, match="takes its machine as FdmMachine, not FdmMaterial"):
        dispatch(ProcessRegistry.of(StubFdm()), lamp_parts(), tmp_path, context)
