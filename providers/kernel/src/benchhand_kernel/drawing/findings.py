# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A finding of a part sheet: a stable code and a message that names the annotation, and the refusal that carries
the findings of a sheet that is never drawn (design-v8.7 §10 Part sheets)."""

from __future__ import annotations

from dataclasses import dataclass

FEATURE_UNKNOWN = "drawing.feature_unknown"
UNSUPPORTED = "drawing.unsupported"
"""What the layer doesn't draw yet: the one refusal a release may waive."""
TABLE_INVALID = "drawing.table_invalid"
"""A table that contradicts itself or the part, which no layer could draw: never waived as unsupported."""
RENDER_FAILED = "drawing.render_failed"
"""The renderer gave a view whose SVG lacks what the sheet reads: a fault, never waived as unsupported."""
TOLERANCE_INVALID = "drawing.tolerance_invalid"
POLICY = "drawing.policy"
LAYOUT_UNPLACED = "drawing.layout_unplaced"
SHEET_TOO_SMALL = "drawing.sheet_too_small"
CHARACTERISTIC_MISSING = "drawing.characteristic_missing"
COUNT_UNEQUAL = "drawing.count_unequal"
DEPTH_NOT_PARALLEL = "drawing.depth_not_parallel"
FIT_MISMATCH = "drawing.fit_mismatch"
LOCATION_UNDEFINED = "frame.location_undefined"
OVER_BUDGET = "drawing.over_budget"
DETAIL_BOUNDARY = "detail.boundary"
DETAIL_LABEL = "detail.label"
SECTION_UNDEFINED = "drawing.section_undefined"
NO_MATERIAL = "section.no_material"
SECTION_HATCH = "section.hatch"
PLANE_MARKED = "section.plane_marked"


@dataclass(frozen=True)
class Finding:
    code: str
    message: str


class DrawingRefused(Exception):
    """The sheet failed a stage or a fatal check; nothing is drawn."""

    def __init__(self, findings: list[Finding]) -> None:
        self.findings = findings
        super().__init__("; ".join(f"{f.code}: {f.message}" for f in findings))


def refused(code: str, message: str) -> DrawingRefused:
    """A refusal with one finding."""
    return DrawingRefused([Finding(code, message)])
