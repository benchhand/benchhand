# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``print/hints.json``: what the person who slices needs to know about each FDM part (design-v8.7 §6 Outputs; design-v4
§6 FDM; C-38, C-43).

The build plans the file once and each FDM part contributes its row, so the plugin gives rows and the document of
them, and plans no role of its own for it. A row holds the machine's slicer profile, the part's nozzle, layer height,
walls, infill, supports and orientation, the nozzle, bed and chamber temperatures (the middle of the material's range,
capped by the machine's maximum), the calibrated hole and shaft offsets as slicer compensation advice, and the
``[hints.fdm]`` ``protect`` list and ``note`` as ``instructions``. The instructions are for a person; besides them,
``fdm.protect_supports`` judges the hinted orientation against ``protect``. A part with a converged load case that a
requirement's limit judges also holds its ``infill_suggestion`` (:mod:`benchhand_core.process.fdm.infill`), labelled
"suggestion; unvalidated scaling"; no check reads it. No slicer runs and no G-code is written."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from benchhand_contracts.models.process.fdm_schema import (
    FdmCelsius,
    FdmHints,
    FdmInfillSuggestion,
    FdmMachine,
    FdmMaterial,
)
from benchhand_contracts.models.project.shared_schema import ProjectRotation

__all__ = ["hints_document", "hints_row", "orientation_of"]


def orientation_of(orientation: str | ProjectRotation | None) -> str | dict[str, Any]:
    """The orientation as it is written into a request and a row: ``as-modelled``, or the rotation."""
    if isinstance(orientation, ProjectRotation):
        return {"axis": list(orientation.axis), "deg": orientation.deg}
    return "as-modelled"


def _temperature(wanted: Sequence[FdmCelsius], highest: float | None) -> float | None:
    """The middle of ``wanted``, capped by the machine's ``highest``, None when the cap leaves it under the minimum so
    that no temperature lies in both ranges."""
    low, high = wanted[0].root, wanted[1].root
    middle = (low + high) / 2
    capped = middle if highest is None else min(middle, highest)
    return capped if capped >= low else None


def _temperatures(material: FdmMaterial | None, machine: FdmMachine | None) -> dict[str, float]:
    if material is None or machine is None:
        return {}
    found: dict[str, float | None] = {
        "nozzle": _temperature(material.nozzle_c, machine.hotend_max_c),
        "bed": _temperature(material.bed_c, machine.bed_max_c),
    }
    if material.chamber_c is not None and machine.chamber_max_c is not None:
        found["chamber"] = _temperature(material.chamber_c, machine.chamber_max_c)
    return {name: value for name, value in found.items() if value is not None}


def _compensation(machine: FdmMachine | None) -> dict[str, float]:
    calibrated = machine.calibrated if machine is not None else None
    if calibrated is None:
        return {}
    found = {"hole_offset": calibrated.hole_offset_mm, "shaft_offset": calibrated.shaft_offset_mm}
    return {name: value for name, value in found.items() if value is not None}


def _instructions(hints: FdmHints | None) -> dict[str, Any]:
    if hints is None:
        return {}
    found: dict[str, Any] = {"protect": list(hints.protect) if hints.protect else None, "note": hints.note}
    return {name: value for name, value in found.items() if value is not None}


def hints_row(
    hints: FdmHints | None,
    material: FdmMaterial | None,
    machine: FdmMachine | None,
    infill: FdmInfillSuggestion | None = None,
) -> dict[str, Any]:
    """One FDM part's row of ``print/hints.json``: only what is known. ``infill`` is the part's infill suggestion,
    labelled so, which no check reads."""
    stated = hints.model_dump(mode="json", exclude_none=True) if hints is not None else {}
    for each in ("protect", "note", "orientation"):
        stated.pop(each, None)
    row: dict[str, Any] = {
        "slicer_profile": machine.slicer_profile if machine is not None else None,
        **stated,
        "orientation": orientation_of(hints.orientation if hints is not None else None),
        "temperatures_c": _temperatures(material, machine),
        "compensation_mm": _compensation(machine),
        "instructions": _instructions(hints),
        "infill_suggestion": infill.model_dump(mode="json", exclude_none=True)
        if infill is not None
        else None,
    }
    return {name: value for name, value in row.items() if value not in (None, {})}


def hints_document(rows: Mapping[str, Mapping[str, Any]]) -> bytes:
    """The bytes of ``print/hints.json`` over the rows of the FDM parts, by part number."""
    document = {"parts": {pn: dict(row) for pn, row in sorted(rows.items())}}
    return (json.dumps(document, indent=2, sort_keys=True) + "\n").encode("utf-8")
