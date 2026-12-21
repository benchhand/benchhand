# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An approval on a version the prototype sealed is refused, not upgraded (owner, 2026-12-21; bead bhn-g4zs0).

The reader once upgraded a prototype snapshot (record_version 2) in memory, so an approval could bind it (px53.3 G3,
bead bhn-zvp10). It no longer does: the approval refuses with `approval.evidence_unavailable`, then the
`evidence.prototype_sealed` finding that names the version's snapshot. Each case builds v1 of the lamp-arm record under
hw/versions/, as the prototype sealed it, and puts its snapshot at record_version 2."""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.transition import transition
from record.evidence.conftest import build_legacy, seal

from .test_transition import (
    POLICY_FILE,
    _approval_request,
    _approve,
    _at,
    _project,
    _stage_of,
    _state,
)
from .test_transition import intent_flow as intent_flow  # noqa: F401 - the fixture

VERSION = "hw/versions/v1"
# The refusal of an approval whose version's snapshot doesn't upgrade (`transition._NOT_UPGRADED`).
NOT_UPGRADED = (
    "an approval needs the evidence digest of a built version, and the record snapshot of the version the call "
    "names doesn't upgrade to the current record version, so it forms none; the findings after this one name "
    "each upgrade gap"
)


def _built_as_prototype(root: Path) -> None:
    """Build v1 under hw/versions/ at stage intent, and put its snapshot at record_version 2, sealed again."""
    _at(root, "intent")
    build_legacy(root)
    product = root / VERSION / "record" / "product.yaml"
    text = product.read_text(encoding="utf-8")
    assert text.count("record_version: 3") == 1
    product.write_text(text.replace("record_version: 3", "record_version: 2"), encoding="utf-8")
    folder = root / VERSION
    fields = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    del fields["files"]
    seal(folder, **fields)


def _auto_intent(root: Path) -> None:
    """The shipped intent gate under a cited auto mode, so its step records an auto approval with no person's."""
    policy = {"policy_version": 1, "gates": {"intent": {"mode": "auto", "decision": "DR-010"}}}
    (root / POLICY_FILE).write_text(yaml.safe_dump(policy), encoding="utf-8")


EXPECTED_FINDINGS = [
    ("approval.evidence_unavailable", "design/decisions", "/version"),
    ("evidence.prototype_sealed", "hw/versions/v1/record/product.yaml", "/record_version"),
]


def test_an_approval_on_a_prototype_sealed_version_is_refused_naming_the_gap(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _built_as_prototype(lamp_arm)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.path, f.pointer) for f in result.findings] == EXPECTED_FINDINGS
    assert result.findings[0].message == NOT_UPGRADED
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "intent"


def test_an_auto_approval_on_a_prototype_sealed_version_is_refused_naming_the_gap(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _built_as_prototype(lamp_arm)
    _auto_intent(lamp_arm)
    before = _project(lamp_arm)

    result = transition(_state(lamp_arm, intent_flow), to=Stage.specify, version="v1")

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.path, f.pointer) for f in result.findings] == EXPECTED_FINDINGS
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "intent"
