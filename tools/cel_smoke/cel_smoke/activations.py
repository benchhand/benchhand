# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The activation of the rule-list scope the smoke loads, built from a validated record.

benchhand's one shipped list is ``fidelity`` (design-v8.7 section 5); ``rigor``, ``dispatch`` and
``checks-by-iteration`` retired in M2.14. Its scope reads the record's stage and the shipped flow's stage order."""

from __future__ import annotations

from collections.abc import Mapping
from importlib.resources import files
from typing import Any

from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_core.record.formats import parse_yaml
from benchhand_core.record.model import Record

Activation = dict[str, Any]


def shipped_flow() -> Mapping[str, Any]:
    """The stages of the shipped flow, which the old record's ``flow.stage`` names (the gate machinery's flow.yaml)."""
    text = files("benchhand_core.flow").joinpath("data", "flow.yaml").read_text(encoding="utf-8")
    document = parse_yaml(text)
    if not isinstance(document, dict):
        raise ValueError("the shipped flow.yaml isn't a mapping")
    return document


def stage_order(flow: Mapping[str, Any]) -> Activation:
    """The shipped flow's stages in order, as `StageOrderEntries`."""
    return {"entries": {stage: index for index, stage in enumerate(flow["stages"])}}


def record_activations(record: Record) -> dict[RuleListKind, list[Activation]]:
    """The activations of each shipped rule-list kind for `record`: one for fidelity."""
    stage = record.product.flow.stage.value
    return {RuleListKind.fidelity: [{"stage": stage, "stage_order": stage_order(shipped_flow())}]}
