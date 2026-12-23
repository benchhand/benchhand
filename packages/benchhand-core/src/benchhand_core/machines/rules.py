# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The machine sanity rules that span fields, which the machine contract can't state (design-v4 §7, Validation;
bead bhn-gp6tx.6).

``layer_min_mm < layer_max_mm <= 0.8 ×`` the largest nozzle is ``machine.layer_range``, and ``material_slots >=
hotends`` is ``machine.material_slots``. A rule judges only the fields the machine holds, so a machine without
``layer_max_mm`` passes the layer rule. Both a write's candidate and a merged machine are judged, on values that
already pass the contract. A finding names the fields and the rule, never their values."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity

from benchhand_core.machines.sheet_rules import sheet_rule_findings

__all__ = ["LAYER_RANGE", "MATERIAL_SLOTS", "rule_findings"]

LAYER_RANGE = "machine.layer_range"
MATERIAL_SLOTS = "machine.material_slots"
LAYER_SHARE = 0.8
"""The thickest layer's bound, as a share of the largest nozzle."""
_ROUNDING = 1e-9
"""Slack for the float product, so 0.28 against 0.8 × 0.35 passes."""


def _finding(code: str, machine_id: str, where: str, rule: str) -> Finding:
    return Finding(
        code=code, severity=Severity.error, subject=f"machine {machine_id}", message=f"{where}: {rule}"
    )


def rule_findings(machine_id: str, values: Mapping[str, Any], where: str) -> tuple[Finding, ...]:
    """Each sanity rule that ``values``, machine ``machine_id`` as the contract accepts it, breaks, as a finding
    whose message starts with ``where``, the file or the call. A press brake's rules are
    :func:`~benchhand_core.machines.sheet_rules.sheet_rule_findings`."""
    if values.get("process") == "sheet":
        return sheet_rule_findings(machine_id, values, where)
    found: list[Finding] = []
    low, high = values.get("layer_min_mm"), values.get("layer_max_mm")
    if low is not None and high is not None and not low < high:
        found.append(_finding(LAYER_RANGE, machine_id, where, "layer_min_mm must be below layer_max_mm"))
    nozzles = values.get("nozzle_mm") or ()
    if high is not None and nozzles and high > LAYER_SHARE * max(nozzles) + _ROUNDING:
        rule = "layer_max_mm must be at most 0.8 × the largest nozzle_mm"
        found.append(_finding(LAYER_RANGE, machine_id, where, rule))
    slots, hotends = values.get("material_slots"), values.get("hotends")
    if slots is not None and hotends is not None and slots < hotends:
        rule = "material_slots must be at least hotends"
        found.append(_finding(MATERIAL_SLOTS, machine_id, where, rule))
    return tuple(found)
