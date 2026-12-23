# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FDM process plugin (design-v8.7 §6 FDM, §14 M3.6; ADR-0032 37).

It expects the six checks of the machine, the material, the measured bounds and the sampled wall, plans a 3MF and an
STL per part, asks the core for the part's bounds, wall thickness and mass, and gives BOM columns and a report
section. ``fdm.print_readback`` (:mod:`benchhand_core.process.fdm.readback`, M3.20a) joins its expected checks in
M3.20, once a build makes the print files. ``print/hints.json`` belongs to the build, which asks
:meth:`FdmPlugin.hints_row` for each FDM part's row (C-43)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.process.fdm_schema import FdmHints, FdmMachine, FdmMaterial
from pydantic import BaseModel

from benchhand_core.process.fdm import checks, feature, measured
from benchhand_core.process.fdm.hints import hints_row, orientation_of
from benchhand_core.process.fdm.inputs import Inputs
from benchhand_core.process.fdm.materials import BUILTIN_MATERIALS
from benchhand_core.process.plugin import MeasureRequest, OutputRequest, Part, PartMeasurements

__all__ = ["FdmPlugin"]

_CHECKS = (
    (checks.FITS_BUILD_VOLUME, checks.fits_build_volume),
    (checks.MATERIAL_SUPPORTED, checks.material_supported),
    (checks.TEMPERATURES, checks.temperatures),
    (checks.ENCLOSURE, checks.enclosure),
    (feature.MIN_FEATURE, feature.min_feature),
    (feature.NOZZLE_LAYER, feature.nozzle_layer),
)
_FORMATS = ("3mf", "stl")


def _typed[T](found: BaseModel | None, model: type[T]) -> T | None:
    """``found`` when it is of ``model``; the run has already refused one of another model."""
    return found if isinstance(found, model) else None


@dataclass
class FdmPlugin:
    """The ``fdm`` process plugin."""

    id: str = "fdm"
    version: str = "0.1.0"
    machine_model: type[BaseModel] = FdmMachine
    material_model: type[BaseModel] = FdmMaterial
    hints_model: type[BaseModel] = FdmHints
    builtin_materials: Mapping[str, BaseModel] = field(default_factory=lambda: dict(BUILTIN_MATERIALS))
    establishes: Mapping[str, Sequence[str]] = field(
        default_factory=lambda: {checks.FITS_BUILD_VOLUME: ["print_volume"]}
    )

    def expected(self, part: Part) -> Sequence[str]:
        return [name for name, _ in _CHECKS]

    def inapplicable(self, part: Part, material: BaseModel | None) -> Mapping[str, str]:
        """``fdm.enclosure`` for a part whose resolved material needs no enclosure; nothing else, and nothing for a
        part whose material isn't resolved."""
        found = _typed(material, FdmMaterial)
        if found is None or checks.enclosure_applies(found):
            return {}
        return {checks.ENCLOSURE: checks.ENCLOSURE_NOT_REQUIRED}

    def required_outputs(self, part: Part, hints: BaseModel | None) -> Sequence[str]:
        return [f"print/{part.pn}.{each}" for each in _FORMATS]

    def measurements(self, part: Part, hints: BaseModel | None) -> Sequence[MeasureRequest]:
        return measured.REQUESTS

    def check(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Sequence[CheckResult]:
        inputs = Inputs(part, _typed(material, FdmMaterial), _typed(machine, FdmMachine), measured)
        return [run(inputs) for _, run in _CHECKS]

    def outputs(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Sequence[OutputRequest]:
        hints = (
            _typed(getattr(part.file.hints, "fdm", None), FdmHints) if part.file.hints is not None else None
        )
        orientation = orientation_of(hints.orientation if hints is not None else None)
        return [
            OutputRequest(
                f"print/{part.pn}.{each}",
                "export",
                {"format": each, "orientation": orientation, "state": "manufactured"},
            )
            for each in _FORMATS
        ]

    def bom_columns(
        self, part: Part, material: BaseModel | None, machine: BaseModel | None, measured: PartMeasurements
    ) -> Mapping[str, str | float]:
        inputs = Inputs(part, _typed(material, FdmMaterial), _typed(machine, FdmMachine), measured)
        hints = inputs.hints
        found: dict[str, str | float | None] = {
            "process": self.id,
            "material": part.file.material,
            "machine": inputs.machine.slicer_profile if inputs.machine is not None else None,
            "nozzle_mm": hints.nozzle_mm if hints is not None else None,
            "layer_height_mm": hints.layer_height_mm if hints is not None else None,
            "filament_g_max": measured_mass(measured),
        }
        return {name: value for name, value in found.items() if value is not None}

    def hints_row(self, part: Part, material: BaseModel | None, machine: BaseModel | None) -> dict[str, Any]:
        """The part's row of ``print/hints.json``."""
        inputs = Inputs(part, _typed(material, FdmMaterial), _typed(machine, FdmMachine), {})
        return hints_row(inputs.hints, inputs.material, inputs.machine)

    def report_section(
        self, parts: Sequence[Part], machine: BaseModel | None, results: Sequence[CheckResult]
    ) -> Mapping[str, Any]:
        used = _typed(machine, FdmMachine)
        table = {part.pn: [_row(each) for each in results if each.subject == part.pn] for part in parts}
        hints = {
            part.pn: inputs.hints.model_dump(mode="json", exclude_none=True)
            for part in parts
            if (inputs := Inputs(part, None, None, {})).hints is not None
        }
        return {
            "machine": used.model_dump(mode="json", exclude_none=True) if used is not None else None,
            "calibrated": used is not None and used.calibrated is not None,
            "checks": table,
            "hints": hints,
        }


def measured_mass(found: PartMeasurements) -> float | None:
    """The part's nominal solid mass in grams, the most filament it can take."""
    return measured.mass_g(found)


def _row(found: CheckResult) -> dict[str, Any]:
    return {
        "check": found.check,
        "status": found.status.value,
        "basis": found.basis.value if found.basis is not None else None,
        "message": found.message,
    }
