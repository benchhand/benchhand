# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""An approval's scope against the sealed snapshot of the version it names (spec 012, FR-024; bead `bhn-3jiwa`).

Each case seals v1 as the host does (`host_seal`: spec 003's seal, whose record snapshot holds every file of
design/, decisions and product.yaml among them), then runs `transition` on the lamp-arm record. An approval whose
record, in a file its scope relies on, reads otherwise than v1's snapshot holds it is refused with
`approval.scope_version_mismatch`, naming each such path and writing nothing. The approval's own decision and stage
move are not among those files, so a second approval on the same version passes.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import yaml
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.transition import transition
from record.evidence.conftest import host_seal
from record.selection.test_confirm import confirm, publish
from record.selection.test_confirm import ready as ready  # noqa: F401 - the fixture

from .test_transition import (
    POLICY_FILE,
    PRODUCT,
    _answer_storage,
    _approval_request,
    _approve,
    _at,
    _decision,
    _project,
    _stage_of,
    _state,
    _Synthetic,
    _walk_to,
)
from .test_transition import intent_flow as intent_flow  # noqa: F401 - the fixture
from .test_transition import shipped_flow as shipped_flow  # noqa: F401 - the fixture

INTERFACES = "design/interfaces.yaml"
# A file part LMP-0010's record cites as an artifact, which v1's snapshot holds.
INSERT = "design/parts/LMP-0010/sources/lampholder-insert-requirement.md"
MODEL = "design/parts/LMP-0010/model.py"
MANIFEST = ".benchhand/sealed/versions/v1/manifest.json"


def _edit_description(root: Path) -> None:
    """Edit the first interface's description, as a person could after v1 was sealed."""
    path = root / INTERFACES
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    data["interfaces"][0]["description"] = "Edited after v1 was sealed."
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")


def _sealed_files(root: Path) -> dict[str, str]:
    files: dict[str, str] = json.loads((root / MANIFEST).read_text(encoding="utf-8"))["files"]
    return files


def test_an_approval_after_an_interface_description_edit_on_the_sealed_version_is_refused(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """Build and seal v1, edit an interface description, approve v1: the approval is refused."""
    _at(lamp_arm, "intent")
    host_seal(lamp_arm, {})
    _edit_description(lamp_arm)
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.path, f.pointer) for f in result.findings] == [
        ("approval.scope_version_mismatch", "design/decisions", "/version"),
        ("approval.scope_version_mismatch", INTERFACES, None),
    ]
    assert _project(lamp_arm) == before
    assert _stage_of(lamp_arm) == "intent"


def test_the_refusal_names_each_differing_path_the_scope_relies_on_and_writes_nothing(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """A document whose value differs, a part's model source and a cited file the snapshot holds, each edited after
    the seal, are each named, in path order. An edit of a file the scope doesn't rely on, a note no record document
    cites, is not named."""
    _at(lamp_arm, "intent")
    host_seal(lamp_arm, {})
    assert f"record/{INSERT.removeprefix('design/')}" in _sealed_files(lamp_arm)
    _edit_description(lamp_arm)
    (lamp_arm / MODEL).write_text("# the part edited after the seal\n", encoding="utf-8")
    (lamp_arm / INSERT).write_text("The insert requirement, edited after the seal.\n", encoding="utf-8")
    (lamp_arm / "design/notes.md").write_text("A note no record document cites.\n", encoding="utf-8")
    before = _project(lamp_arm)

    result = _approve(_state(lamp_arm, intent_flow), version="v1", request=_approval_request())

    assert (result.status, result.decision_id) == (EnvelopeStatus.refused, None)
    assert [(f.code, f.path) for f in result.findings[1:]] == [
        ("approval.scope_version_mismatch", INTERFACES),
        ("approval.scope_version_mismatch", MODEL),
        ("approval.scope_version_mismatch", INSERT),
    ]
    assert result.findings[1].message == (
        "the sealed record snapshot of the approval's version holds this file otherwise or not at all, and the "
        "approval's scope relies on it"
    )
    assert result.next_actions
    assert _project(lamp_arm) == before
    assert not list((lamp_arm / "design/decisions").glob("DR-011-*"))


def test_a_second_approval_on_the_same_version_is_not_refused_for_the_first_ones_decision_or_stage_move(
    ready: Path, shipped_flow: LoadedFlow
) -> None:
    """The shipped flow on the lamp-arm record with a confirmed selection, sealed as v1 at ground: the intent gate's
    approval on v1 writes its decision and moves the stage, both in files v1's snapshot holds, and the variant gate's
    approval on the same v1 then passes."""
    assert publish(ready, confirm(ready)).decision_id == "DR-011"
    (ready / POLICY_FILE).write_text(yaml.safe_dump({"policy_version": 1}), encoding="utf-8")
    _answer_storage(ready)
    _walk_to(ready, "ground")
    host_seal(ready, {})
    held = _sealed_files(ready).keys()
    assert "record/product.yaml" in held
    assert [key for key in held if key.startswith("record/decisions/DR-011-")]
    state = replace(_state(ready, shipped_flow), facts=_Synthetic())
    assert transition(state).stage is Stage.intent

    intent = _approve(state, version="v1", request=_approval_request())
    assert (intent.status, intent.stage, intent.decision_id) == (EnvelopeStatus.ok, Stage.specify, "DR-012")
    assert transition(state).stage is Stage.concept
    variant = _approve(state, version="v1", request=_approval_request())

    assert (variant.status, variant.reason, variant.stage) == (EnvelopeStatus.ok, None, Stage.layout)
    assert variant.decision_id == "DR-013"
    assert [
        (_decision(ready, ident).gate, _decision(ready, ident).version) for ident in ("DR-012", "DR-013")
    ] == [
        ("intent", "v1"),
        ("variant", "v1"),
    ]
    assert yaml.safe_load((ready / PRODUCT).read_text(encoding="utf-8"))["flow"]["stage"] == "layout"
