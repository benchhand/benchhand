# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet-metal process plugin (design-v8.7 §6 Sheet metal, §14 M3.25; ADR-0032 37).

It expects the seven ``sheet.*`` checks of every sheet part, plans ``cut/<PN>.dxf`` and ``cut/<PN>.bends.json``
before dispatch, and measures through the ``sheet-flatmat`` provider in two rounds (:mod:`benchhand_core.process.sheet.unfold`):
a DIN 6935 unfold for the thickness, then the unfold with the bend table's K, the tools and the rules. It gives the
DXF as the ``dxf`` artifact of that second unfold, which the provider's host verified, named by its measurement key;
it writes the bend document itself from what the unfold measured, and gives BOM columns and a report section. Neither
file comes from an unfold that isn't a verified pass. No check of the plugin establishes a quantity, so a requirement
that names one of them has no quantity to be verified by (:mod:`benchhand_core.project.checks.requirements`).

The bend-order search's node limit is flatmat's own, 2,000 nodes, which the hook doesn't take: a search that ends at
it was cut short."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.process.sheet_schema import SheetHints, SheetMachine, SheetMaterial
from pydantic import BaseModel

from benchhand_core.process.outcome import finish, unknown
from benchhand_core.process.plugin import MeasureRequest, OutputRequest, Part, PartMeasurements
from benchhand_core.process.sheet import checks
from benchhand_core.process.sheet import unfold as flat
from benchhand_core.process.sheet.materials import BUILTIN_MATERIALS
from benchhand_core.process.sheet.unfold import KChoice

__all__ = ["CHECKS", "CUT_MISSING", "SheetPlugin", "bends_role", "cut_roles", "dxf_role", "held"]

CUT_MISSING = "unfold.cut_missing"

_CHECKS = (
    (checks.UNFOLD, checks.unfold_check),
    (checks.K_FACTOR, checks.k_factor),
    (checks.MIN_FLANGE, checks.min_flange),
    (checks.HOLE_TO_BEND, checks.hole_to_bend),
    (checks.BEND_RELIEF, checks.bend_relief),
    (checks.BEND_SEQUENCE, checks.bend_sequence),
    (checks.OTHER_RULES, checks.other_rules),
)
CHECKS = tuple(name for name, _ in _CHECKS)
"""The sheet plugin's checks, each judged from the part's unfold of its verified STEP."""


def _typed[T](found: BaseModel | None, model: type[T]) -> T | None:
    """``found`` when it is of ``model``; the run has already refused one of another model."""
    return found if isinstance(found, model) else None


def _hints(part: Part) -> SheetHints | None:
    found = getattr(part.file.hints, "sheet", None) if part.file.hints is not None else None
    return _typed(found, SheetHints)


def dxf_role(pn: str) -> str:
    return f"cut/{pn}.dxf"


def bends_role(pn: str) -> str:
    return f"cut/{pn}.bends.json"


def cut_roles(pn: str) -> tuple[str, str]:
    """The roles of the cut files of ``pn``, both from its verified unfold: the DXF and the bend table."""
    return dxf_role(pn), bends_role(pn)


def held(found: CheckResult, roles: Collection[str]) -> CheckResult:
    """``found``, but a ``sheet.unfold`` pass whose part's cut files aren't both among ``roles``, the roles that hold
    the bytes the build published, is ``unknown`` with ``unfold.cut_missing``: it vouches for a flat pattern the
    build doesn't hold."""
    if found.check != checks.UNFOLD or found.status is not CheckResultStatus.pass_:
        return found
    if all(role in roles for role in cut_roles(found.subject)):
        return found
    step = unknown(
        "the cut files of the unfold aren't both the bytes the build published at their roles", CUT_MISSING
    )
    return finish(found.subject, checks.UNFOLD, [step], found.report)


@dataclass
class SheetPlugin:
    """The ``sheet`` process plugin."""

    id: str = "sheet"
    version: str = "0.1.0"
    machine_model: type[BaseModel] = SheetMachine
    material_model: type[BaseModel] = SheetMaterial
    hints_model: type[BaseModel] = SheetHints
    builtin_materials: Mapping[str, BaseModel] = field(default_factory=lambda: dict(BUILTIN_MATERIALS))
    establishes: Mapping[str, Sequence[str]] = field(default_factory=dict)

    def expected(self, part: Part) -> Sequence[str]:
        return [name for name, _ in _CHECKS]

    def inapplicable(self, part: Part, material: BaseModel | None) -> Mapping[str, str]:
        return {}

    def required_outputs(self, part: Part, hints: BaseModel | None) -> Sequence[str]:
        return [dxf_role(part.pn), bends_role(part.pn)]

    def measurements(self, part: Part, hints: BaseModel | None) -> Sequence[MeasureRequest]:
        return [flat.probe_request()]

    def measurements_after(
        self,
        part: Part,
        hints: BaseModel | None,
        material: BaseModel | None,
        machine: BaseModel | None,
        measured: PartMeasurements,
    ) -> Sequence[MeasureRequest]:
        """The second unfold, once the probe has measured the part's thickness; none when it gave no output."""
        probe = flat.read(measured, flat.PROBE)
        if probe is None or probe.output is None:
            return []
        choice = self._choice(part, machine, probe.output["thickness"])
        found = flat.arguments(
            part, _typed(material, SheetMaterial), _typed(machine, SheetMachine), _hints(part), choice
        )
        return [flat.request(found)]

    def _choice(self, part: Part, machine: BaseModel | None, thickness: float) -> KChoice:
        return flat.k_choice(_typed(machine, SheetMachine), _hints(part), part.file.material, thickness)

    def _inputs(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> checks.Inputs:
        unfolded = flat.final(measured)
        probe = flat.read(measured, flat.PROBE)
        probed = probe.output if probe is not None else None
        choice = None if probed is None else self._choice(part, machine, probed["thickness"])
        if unfolded is not None and probed is not None and choice is not None:
            asked = flat.material_name(part) if _typed(material, SheetMaterial) is not None else None
            unfolded = flat.judged(unfolded, probed, choice, asked)
        return checks.Inputs(
            part,
            _typed(material, SheetMaterial),
            _typed(machine, SheetMachine),
            _hints(part),
            unfolded,
            choice,
        )

    def check(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Sequence[CheckResult]:
        inputs = self._inputs(part, material, machine, measured)
        return [run(inputs) for _, run in _CHECKS]

    def outputs(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Sequence[OutputRequest]:
        """The cut pair, only from a verified second unfold: its DXF is that call's own ``dxf`` artifact, which the
        request names by the measurement's key, never a new call's, and the bend document is written from that
        call's bends. An unfold that isn't a pass, such as one whose readback failed and that kept its DXF for
        diagnosis, gives neither, so ``outputs_present`` reports both missing."""
        inputs = self._inputs(part, material, machine, measured)
        unfolded = inputs.unfold
        if unfolded is None or unfolded.output is None or not unfolded.passed or inputs.choice is None:
            return []
        return [
            OutputRequest(
                dxf_role(part.pn),
                flat.OPERATION,
                {"artifact": "dxf", "measurement": flat.UNFOLD},
                flat.PROVIDER,
            ),
            OutputRequest(
                bends_role(part.pn),
                flat.OPERATION,
                {"artifact": "bends"},
                flat.PROVIDER,
                flat.document(bends_document(part.pn, unfolded.output, inputs.choice)),
            ),
        ]

    def bom_columns(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Mapping[str, str | float]:
        inputs = self._inputs(part, material, machine, measured)
        found: dict[str, str | float | None] = {"process": self.id, "material": part.file.material}
        output = inputs.unfold.output if inputs.unfold is not None else None
        if output is not None:
            found.update(unfold_columns(output, inputs.choice))
        found.update(brake_columns(inputs.machine, inputs.hints))
        return {name: value for name, value in found.items() if value is not None}

    def report_section(
        self, parts: Sequence[Part], machine: BaseModel | None, results: Sequence[CheckResult]
    ) -> Mapping[str, Any]:
        used = _typed(machine, SheetMachine)
        table = {part.pn: [_row(each) for each in results if each.subject == part.pn] for part in parts}
        return {
            "machine": used.model_dump(mode="json", exclude_none=True) if used is not None else None,
            "checks": table,
        }


def _row(found: CheckResult) -> dict[str, Any]:
    return {
        "check": found.check,
        "status": found.status.value,
        "basis": found.basis.value if found.basis is not None else None,
        "message": found.message,
        "report": found.report,
    }


def k_values(bends: Sequence[Mapping[str, Any]]) -> str | float | None:
    """The K the bends were developed with: one figure, or its range."""
    ks = sorted({round(float(each["kFactor"]), 6) for each in bends})
    if not ks:
        return None
    return ks[0] if len(ks) == 1 else f"{ks[0]:g} to {ks[-1]:g}"


def k_source(choice: KChoice | None) -> tuple[str, str]:
    """The convention and the source of the K the unfold used."""
    if choice is None or choice.row is None:
        return "din6935", "DIN 6935, generic"
    source = choice.row.source
    return choice.row.convention.value, f"{source.kind.value}: {source.ref}, {source.date}"


def unfold_columns(output: Mapping[str, Any], choice: KChoice | None) -> dict[str, str | float | None]:
    """The BOM columns of the flat pattern: thickness, blank size, area, bend count and K with its convention and
    source."""
    size = output["flatSize"]
    convention, source = k_source(choice)
    return {
        "thickness_mm": output["thickness"],
        "blank_mm": f"{size['x']:.1f} x {size['y']:.1f}",
        "area_mm2": output["flatArea"],
        "bends": float(len(output["bends"])),
        "k_factor": k_values(output["bends"]),
        "k_convention": convention,
        "k_source": source,
    }


def brake_columns(machine: SheetMachine | None, hints: SheetHints | None) -> dict[str, str | float | None]:
    """The press brake's BOM columns: its tools for the part, and its force."""
    if machine is None:
        return {}
    tools = f"{hints.punch} / {hints.die}" if hints is not None else None
    return {"press_brake": tools, "max_force_kn": machine.max_force_kn}


def bends_document(pn: str, output: Mapping[str, Any], choice: KChoice) -> dict[str, Any]:
    """``cut/<PN>.bends.json``: the bend table of the flat pattern the DXF holds, with the K it was developed with."""
    convention, source = k_source(choice)
    return {
        "part": pn,
        "thickness_mm": output["thickness"],
        "flat_size_mm": output["flatSize"],
        "flat_area_mm2": output["flatArea"],
        "k": {"model": output.get("kModel"), "convention": convention, "source": source},
        "bends": output["bends"],
    }
