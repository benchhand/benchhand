# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether a gate re-hashes the sealed inputs it cites at decision time, or trusts a digest stored earlier (audit
bhn-wg954; ADR-0026's threat model: an agent that cuts corners, not an attacker).

Each case edits a sealed file after its check ran, or writes a result file by hand, on a copy of the lamp-arm
record, and reads the gate again through the production path: `read_built_version` and `gate_context` for a staged
gate's full check, `current_evidence_binding` for an approval's evidence digest. A refusal is asserted by its literal
code. A case the gate wrongly accepts is a strict xfail whose reason names the gap, so closing the gap turns it into a
failure that removes the marker."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow.definition import LoadedFlow
from benchhand_core.flow.evidence_binding import BindingState, current_evidence_binding
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.transition import stage_findings, unapproved_edges
from benchhand_core.record.evidence.reader import read_built_version
from record.evidence.conftest import build, seal

from .test_approval_scope import _approve_intent
from .test_transition import _at, _bundle, _decide, _derive, _gates, _packet, _record
from .test_transition import flow as flow  # noqa: F401 - the fixture
from .test_transition import intent_flow as intent_flow  # noqa: F401 - the fixture

FULL = "hw/checks/v1/full"
CAD = "hw/checks/v1/cad"
SNAPSHOT_REQUIREMENTS = "hw/versions/v1/record/requirements.yaml"

NO_HOST_RECORD = (
    "gap: a check bundle counts when its own manifest binds it to the version; no host-written record "
    "(the version manifest's `carried` list, or the job that ran the check) is consulted, so a hand-written, "
    "self-sealed result counts"
)
SNAPSHOT_UNHASHED = (
    "gap: the acceptance digest covers bundle manifests and cited files, not the sealed snapshot's files, and no "
    "reader re-hashes hw/versions/<V>/ against its manifest at gate time (version.verify alone does)"
)


def _packet_codes(root: Path) -> list[str]:
    built = read_built_version(root, _record(root), "v1", shipped_guidelines=None, legacy_record=True)
    return [finding.code for finding in built.packet_findings]


def _rewrite_result(root: Path, bundle: str, result: str) -> None:
    """Rewrite the bundle's result.json with `result`, leaving manifest.json as the seal wrote it."""
    path = root / bundle / "result.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["result"] = result
    data["outcomes"][0]["outcome"] = result
    path.write_text(json.dumps(data), encoding="utf-8")


def _flip_a_byte(path: Path) -> None:
    data = path.read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))


# --- a staged gate's full check -----------------------------------------------------------------------------------


def test_a_hand_written_full_check_with_no_seal_is_refused_as_packet_invalid(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), None)

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


def test_a_full_check_sealed_for_an_earlier_build_of_the_version_is_refused_as_packet_invalid(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    earlier = build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), earlier)
    requirements = lamp_arm / "design/requirements.yaml"
    requirements.write_text(requirements.read_text(encoding="utf-8") + "# rebuilt\n", encoding="utf-8")
    assert build(lamp_arm) != earlier  # v1 built again: the old check result is reused, not re-run

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


def test_a_full_check_whose_manifest_was_resealed_by_hand_for_another_build_is_refused_as_packet_invalid(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), "0" * 64)

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


def test_a_failing_full_check_edited_to_pass_after_it_ran_is_refused_as_packet_invalid(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    sha = build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "void"

    _rewrite_result(lamp_arm, FULL, "pass")

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state != "full_passed"


def _layout_freeze_blocker(root: Path, flow: LoadedFlow) -> tuple[str, str | None, list[tuple[str, str]]]:
    """layout_freeze's state and decision, and the stage-order findings at `parts` on layout_freeze."""
    gates = _derive(root, flow, NoLateFacts(), "v1").gates
    gate = next(gate for gate in gates if gate.id == "layout_freeze")
    found = stage_findings(unapproved_edges(flow, gates, Stage.parts))
    return gate.state, gate.decision, [(f.code, f.subject) for f in found if f.subject == "layout_freeze"]


def test_a_failing_full_check_edited_to_pass_at_an_approved_gate_keeps_its_void_and_the_stage_blocker(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """The refused packet never reads as absent: the edit neither restores the approval nor clears the
    stage-order blocker the pending VOID raised (review r1 of bhn-8zr4a, P1)."""
    sha = build(lamp_arm)
    _at(lamp_arm, "parts")
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    assert _layout_freeze_blocker(lamp_arm, flow) == ("approved", "DR-011", [])
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    blocked = ("void", None, [("flow.stage.unapproved", "layout_freeze")])
    assert _layout_freeze_blocker(lamp_arm, flow) == blocked

    _rewrite_result(lamp_arm, FULL, "pass")

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _layout_freeze_blocker(lamp_arm, flow) == blocked


@pytest.mark.xfail(strict=True, reason=NO_HOST_RECORD)
def test_a_hand_written_full_check_sealed_by_its_writer_is_refused_as_packet_invalid(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """The writer computes every digest itself: result.json's sha256 in `files` and the version digest in
    `version_manifest_sha256`. Only a record the host wrote when it ran the check tells this bundle apart."""
    sha = build(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    bundle = lamp_arm / FULL
    bundle.mkdir(parents=True)
    (bundle / "result.json").write_text(json.dumps(_packet(_record(lamp_arm), "pass")), encoding="utf-8")
    seal(bundle, version_manifest_sha256=sha)

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


# --- an approval's evidence digest ----------------------------------------------------------------------------------


def _approved_with_a_check(root: Path, flow: LoadedFlow) -> None:
    """The intent gate's approval on v1 built, with a passing cad check sealed to v1 before the approval."""
    _at(root, "intent")
    sha = build(root)
    _bundle(root, "v1", "cad", _packet(_record(root), "pass"), sha)
    assert _approve_intent(root, flow).decision_id == "DR-011"
    assert current_evidence_binding(root, _record(root), legacy_record=True).state is BindingState.matched


def _binding_codes(root: Path) -> tuple[BindingState, bool, list[str]]:
    found = current_evidence_binding(root, _record(root), legacy_record=True)
    return found.state, found.authorises, [finding.code for finding in found.findings]


def test_a_check_manifest_edited_after_the_approval_is_refused_as_evidence_changed(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _approved_with_a_check(lamp_arm, intent_flow)

    manifest = lamp_arm / CAD / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["files"]["result.json"] = "f" * 64
    manifest.write_text(json.dumps(data), encoding="utf-8")

    assert _binding_codes(lamp_arm) == (BindingState.changed, False, ["approval.evidence_changed"])


def test_a_version_manifest_edited_after_the_approval_is_refused_as_evidence_changed(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _approved_with_a_check(lamp_arm, intent_flow)

    _flip_a_byte(lamp_arm / "hw/versions/v1/manifest.json")

    assert _binding_codes(lamp_arm) == (BindingState.changed, False, ["approval.evidence_changed"])


def test_a_check_result_edited_after_the_approval_is_refused_as_evidence_changed(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _approved_with_a_check(lamp_arm, intent_flow)

    _rewrite_result(lamp_arm, CAD, "fail")

    assert _binding_codes(lamp_arm) == (BindingState.changed, False, ["approval.evidence_changed"])


@pytest.mark.xfail(strict=True, reason=SNAPSHOT_UNHASHED)
def test_a_sealed_snapshot_file_edited_after_the_approval_is_refused_as_evidence_changed(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _approved_with_a_check(lamp_arm, intent_flow)

    _flip_a_byte(lamp_arm / SNAPSHOT_REQUIREMENTS)

    assert _binding_codes(lamp_arm) == (BindingState.changed, False, ["approval.evidence_changed"])
