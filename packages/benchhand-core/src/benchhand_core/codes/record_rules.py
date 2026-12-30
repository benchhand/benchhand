# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of annotations, calibration, drawing, existing, interface, interfaces, product, requirements, trial, verification: the record's rules.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "calibration.ambiguous": "calibrations of one tier and one date tie, so none is selected",
    "calibration.not_measured": "a calibration is estimated or calculated, so it is not a measured figure and isn't selected",
    "existing.base": "a bench step names existing equipment as its sub-build's base",
    "existing.equipment_operated": "a step names existing equipment as its part, which the build can't act on",
    "existing.installed": "a step joins, encloses or benches existing equipment, which only a place or a disassemble may move",
    "existing.interface_missing": "existing equipment has no interface joining it to a product part",
    "existing.sub_build_member": "a step of a sub-build names existing equipment",
    "interface.pair": "an interface's ends are one occurrence, or its pair already has a clearance",
    "interface.reference": "an interface end names an occurrence that doesn't resolve",
}
