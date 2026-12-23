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
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_core.flow import activation
from benchhand_core.flow.evidence_binding import BindingState, current_evidence_binding
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.snapshot import Sealed, sealed_snapshot
from benchhand_core.flow.transition import stage_findings, unapproved_edges
from benchhand_core.gateflow.definition import LoadedFlow
from benchhand_core.record.evidence.built import BuiltVersion, BundleKind
from benchhand_core.record.evidence.reader import BuiltVersionManifestError, read_built_version
from benchhand_core.record.formats import MAX_TEXT_BYTES
from record.evidence.conftest import build, build_legacy, host_seal, seal, seal_check

from .test_approval_scope import _approve_intent
from .transition_support import _at, _bundle, _decide, _derive, _gates, _packet, _record
from .transition_support import flow as flow  # noqa: F401 - the fixture
from .transition_support import intent_flow as intent_flow  # noqa: F401 - the fixture

FULL = ".benchhand/sealed/checks/v1/full"
CAD = ".benchhand/sealed/checks/v1/build"
SNAPSHOT_REQUIREMENTS = ".benchhand/sealed/versions/v1/record/requirements.yaml"


def _packet_codes(root: Path) -> list[str]:
    built = read_built_version(root, _record(root), "v1", shipped_guidelines=None, legacy_record=True)
    return [finding.code for finding in built.packet_findings]


def _stale_bundles(root: Path) -> list[tuple[str, BundleKind]]:
    built = read_built_version(root, _record(root), "v1", shipped_guidelines=None, legacy_record=True)
    return [(stale.path, stale.kind) for stale in built.stale_bundles]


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


def test_a_full_check_sealed_for_an_earlier_build_of_the_version_is_stale_and_a_pending_void(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """A bundle under .benchhand/sealed/checks/<V> with a manifest of another build can't be confirmed for this one:
    it is stale, never absent (review delta1 of bhn-8zr4a)."""
    earlier = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), earlier)
    requirements = lamp_arm / "design/requirements.yaml"
    requirements.write_text(requirements.read_text(encoding="utf-8") + "# rebuilt\n", encoding="utf-8")
    assert (
        build(lamp_arm, carried=("full",)) != earlier
    )  # v1 built again: the old check result is reused, not re-run

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "void"


def test_a_full_check_whose_manifest_was_resealed_by_hand_for_another_build_is_stale_and_a_pending_void(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), "0" * 64)

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "void"


def test_a_failing_full_check_edited_to_pass_after_it_ran_is_refused_as_packet_invalid(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    sha = build(lamp_arm, carried=("full",))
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
    build(lamp_arm)
    _at(lamp_arm, "parts")
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    assert _layout_freeze_blocker(lamp_arm, flow) == ("approved", "DR-011", [])
    sha = build(lamp_arm, carried=("full",))  # v1 sealed again, carrying the full check that failed
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    blocked = ("void", None, [("flow.stage.unapproved", "layout_freeze")])
    assert _layout_freeze_blocker(lamp_arm, flow) == blocked

    _rewrite_result(lamp_arm, FULL, "pass")

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _layout_freeze_blocker(lamp_arm, flow) == blocked


def _delete_the_result(bundle: Path) -> None:
    (bundle / "result.json").unlink()


def _grow_the_result_past_the_text_cap(bundle: Path) -> None:
    result = bundle / "result.json"
    result.write_bytes(result.read_bytes() + b" " * MAX_TEXT_BYTES)


def _break_the_manifest(bundle: Path) -> None:
    (bundle / "manifest.json").write_text("{not json", encoding="utf-8")


def _bind_the_manifest_to_another_build(bundle: Path) -> None:
    manifest = bundle / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["version_manifest_sha256"] = "0" * 64
    manifest.write_text(json.dumps(data), encoding="utf-8")


def _make_the_manifest_a_folder(bundle: Path) -> None:
    manifest = bundle / "manifest.json"
    manifest.unlink()
    manifest.mkdir()


def _make_the_manifest_a_pipe(bundle: Path) -> None:
    manifest = bundle / "manifest.json"
    manifest.unlink()
    os.mkfifo(manifest)


def _delete_the_manifest(bundle: Path) -> None:
    (bundle / "manifest.json").unlink()


def _delete_the_bundle(bundle: Path) -> None:
    shutil.rmtree(bundle)


@pytest.mark.parametrize(
    ("damage", "code"),
    [
        (_delete_the_result, "packet.invalid"),
        (_grow_the_result_past_the_text_cap, "packet.invalid"),
        (_break_the_manifest, "packet.invalid"),
        (_bind_the_manifest_to_another_build, "packet.invalid"),
        (_make_the_manifest_a_folder, "packet.invalid"),
        (_make_the_manifest_a_pipe, "packet.invalid"),
        (_delete_the_manifest, "packet.invalid"),
        (_delete_the_bundle, "packet.invalid"),
    ],
    ids=[
        "result-deleted",
        "result-past-the-cap",
        "manifest-not-json",
        "manifest-of-another-build",
        "manifest-a-folder",
        "manifest-a-pipe",
        "manifest-deleted",
        "bundle-deleted",
    ],
)
def test_a_failing_full_check_whose_sealed_content_cant_be_confirmed_keeps_its_void_and_the_stage_blocker(
    lamp_arm: Path, flow: LoadedFlow, damage: Callable[[Path], None], code: str
) -> None:
    """A sealed full check bundle whose content can't be confirmed is stale, never absent, whatever the damage: it
    neither restores the approval nor clears the stage-order blocker (review delta1 of bhn-8zr4a, P1). A manifest.json
    that is no regular file, a folder or a pipe, is present too (review delta2, P1). A carried bundle, or its
    manifest, deleted is stale too: the version's `carried` list names it, so it is never read as absent (bhn-nshgn,
    review r1 P1)."""
    sha = build(lamp_arm, carried=("full",))
    _at(lamp_arm, "parts")
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    blocked = ("void", None, [("flow.stage.unapproved", "layout_freeze")])
    assert _layout_freeze_blocker(lamp_arm, flow) == blocked

    damage(lamp_arm / FULL)

    assert _packet_codes(lamp_arm) == [code]
    assert _stale_bundles(lamp_arm) == [(FULL, BundleKind.full)]
    assert _layout_freeze_blocker(lamp_arm, flow) == blocked


def test_a_stale_fast_check_keeps_a_provisional_gate_from_full_passed(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """A stale fast check is refused, and the replay reads it: a passing full check alone no longer promotes the
    gate on that version (review delta1 of bhn-8zr4a, P1)."""
    sha = build(lamp_arm, carried=("build", "full"))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _bundle(lamp_arm, "v1", "build", _packet(_record(lamp_arm), "pass"), sha, check="build")
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "full_passed"

    _rewrite_result(lamp_arm, CAD, "fail")

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _stale_bundles(lamp_arm) == [(CAD, BundleKind.fast)]
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


def test_a_stale_partial_check_keeps_a_provisional_gate_from_full_passed(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """A bundle whose name is no check id is a partial check; stale, it reads as the fast one does."""
    sha = build(lamp_arm, carried=("LMP-0001", "full"))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    _bundle(lamp_arm, "v1", "LMP-0001", _packet(_record(lamp_arm), "pass"), sha)

    _rewrite_result(lamp_arm, ".benchhand/sealed/checks/v1/LMP-0001", "fail")

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _stale_bundles(lamp_arm) == [(".benchhand/sealed/checks/v1/LMP-0001", BundleKind.partial)]
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


def test_an_approval_on_a_version_with_a_stale_fast_check_is_a_pending_void(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """Any stale bundle voids an approval on its version, a staged gate's included (review delta1 of bhn-8zr4a)."""
    sha = build(lamp_arm, carried=("build",))
    _at(lamp_arm, "parts")
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _bundle(lamp_arm, "v1", "build", _packet(_record(lamp_arm), "pass"), sha, check="build")
    assert _layout_freeze_blocker(lamp_arm, flow) == ("approved", "DR-011", [])

    _rewrite_result(lamp_arm, CAD, "fail")

    assert _layout_freeze_blocker(lamp_arm, flow) == (
        "void",
        None,
        [("flow.stage.unapproved", "layout_freeze")],
    )


def test_a_release_approval_on_a_version_with_a_stale_bundle_is_a_pending_void(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """A single-human approval, with no staged gate on its version and no evidence digest to check, is disqualified
    in the replay once a bundle of its version is stale (review delta1 of bhn-8zr4a, P1)."""
    sha = build(lamp_arm, carried=("build",))
    _bundle(lamp_arm, "v1", "build", _packet(_record(lamp_arm), "pass"), sha, check="build")
    _decide(lamp_arm, 11, "release", "approved")
    release = _gates(lamp_arm, flow, None, "v1")["release"]
    assert (release.state, release.decision, release.approved) == ("approved", "DR-011", True)

    _rewrite_result(lamp_arm, CAD, "fail")

    release = _gates(lamp_arm, flow, None, "v1")["release"]
    assert (release.state, release.decision, release.approved) == ("void", None, False)


def test_a_hand_written_full_check_sealed_by_its_writer_is_refused_as_packet_invalid(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """The writer computes every digest itself: result.json's sha256 in `files` and the version digest in
    `version_manifest_sha256`. Only a record the host wrote when it sealed the version tells this bundle apart: the
    version manifest's `carried` list, which names no full check (audit G2, bhn-nshgn)."""
    sha = build(lamp_arm, carried=())
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    bundle = lamp_arm / FULL
    bundle.mkdir(parents=True)
    (bundle / "result.json").write_text(json.dumps(_packet(_record(lamp_arm), "pass")), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=sha)

    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


def test_a_passing_full_check_under_the_prototype_hw_never_satisfies_a_staged_gate(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """A version the prototype sealed under hw/ lists no carried check, so its sealed, bound, passing full check is
    refused and the gate stays provisional: no legacy concession (owner decision of 2026-12-16, bhn-nshgn)."""
    sha = build_legacy(lamp_arm)
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    bundle = lamp_arm / "hw/checks/v1/full"
    bundle.mkdir(parents=True)
    (bundle / "result.json").write_text(json.dumps(_packet(_record(lamp_arm), "pass")), encoding="utf-8")
    seal(bundle, version_manifest_sha256=sha)

    built = read_built_version(lamp_arm, _record(lamp_arm), "v1", shipped_guidelines=None, legacy_record=True)

    assert [(finding.code, finding.message) for finding in built.packet_findings] == [
        (
            "packet.invalid",
            "hw/checks/v1/full: the version's manifest doesn't list it as carried, so no seal carried it",
        )
    ]
    assert (built.packets, built.stale_bundles) == ((), ())
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "provisional"


def test_an_approval_on_a_version_holding_a_check_its_seal_did_not_carry_is_refused_as_evidence_unavailable(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """A single-human gate credits only carried checks too: a sealed, bound cad check v1's manifest doesn't list
    refuses the evidence digest the approval would bind, so nothing is recorded (audit G2, bhn-nshgn)."""
    _at(lamp_arm, "intent")
    sha = build(lamp_arm, carried=())
    _bundle(lamp_arm, "v1", "build", _packet(_record(lamp_arm), "pass"), sha, check="build")

    result = _approve_intent(lamp_arm, intent_flow)

    assert (result.decision_id, [finding.code for finding in result.findings]) == (
        None,
        ["approval.evidence_unavailable"],
    )


def test_a_failing_full_check_replaced_by_a_passing_check_copied_over_it_keeps_its_void_and_the_stage_blocker(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """Two checks the host's seal carried into v1: a failing full check and a passing cad check. The cad bundle
    copied over the full one re-hashes byte for byte and binds v1, but its manifest records the cad path: it isn't
    the full check v1's `carried` list names, so it is stale, and the approval stays void with its stage-order
    blocker (bhn-nshgn, review r1 P1)."""
    _at(lamp_arm, "parts")
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    record = _record(lamp_arm)
    fail, passing = (json.dumps(_packet(record, result)).encode() for result in ("fail", "pass"))
    host_seal(lamp_arm, {"full": fail, "build": passing})
    blocked = ("void", None, [("flow.stage.unapproved", "layout_freeze")])
    assert _layout_freeze_blocker(lamp_arm, flow) == blocked

    shutil.rmtree(lamp_arm / FULL)
    shutil.copytree(lamp_arm / CAD, lamp_arm / FULL)

    built = read_built_version(lamp_arm, _record(lamp_arm), "v1", shipped_guidelines=None, legacy_record=True)
    assert [(finding.code, finding.message) for finding in built.packet_findings] == [
        (
            "packet.invalid",
            f"{FULL}: stale: its manifest.json records another path than the carried check it stands for",
        )
    ]
    assert [packet.bundle for packet in built.packets] == [CAD]
    assert _stale_bundles(lamp_arm) == [(FULL, BundleKind.full)]
    assert _layout_freeze_blocker(lamp_arm, flow) == blocked


@pytest.mark.parametrize(
    "damage", [_delete_the_manifest, _delete_the_bundle], ids=["manifest-deleted", "bundle-deleted"]
)
def test_an_approval_on_a_version_whose_carried_check_is_gone_is_refused_as_evidence_unavailable(
    lamp_arm: Path, intent_flow: LoadedFlow, damage: Callable[[Path], None]
) -> None:
    """A carried check whose bundle or manifest is gone refuses the evidence digest a new approval would bind, so
    nothing is recorded: the version's `carried` list names it, so it can't drop out of the digest (bhn-nshgn,
    review r1 P1)."""
    _at(lamp_arm, "intent")
    sha = build(lamp_arm, carried=("build",))
    _bundle(lamp_arm, "v1", "build", _packet(_record(lamp_arm), "pass"), sha, check="build")
    damage(lamp_arm / CAD)

    result = _approve_intent(lamp_arm, intent_flow)

    assert (result.decision_id, [finding.code for finding in result.findings]) == (
        None,
        ["approval.evidence_unavailable"],
    )


# --- an approval's evidence digest ----------------------------------------------------------------------------------


def _approved_with_a_check(root: Path, flow: LoadedFlow) -> None:
    """The intent gate's approval on v1 built, with a passing cad check sealed to v1 before the approval."""
    _at(root, "intent")
    sha = build(root, carried=("build",))
    _bundle(root, "v1", "build", _packet(_record(root), "pass"), sha, check="build")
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

    _flip_a_byte(lamp_arm / ".benchhand/sealed/versions/v1/manifest.json")

    assert _binding_codes(lamp_arm) == (BindingState.changed, False, ["approval.evidence_changed"])


def test_a_check_result_edited_after_the_approval_is_refused_as_evidence_changed(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _approved_with_a_check(lamp_arm, intent_flow)

    _rewrite_result(lamp_arm, CAD, "fail")

    assert _binding_codes(lamp_arm) == (BindingState.changed, False, ["approval.evidence_changed"])


def test_a_sealed_snapshot_file_edited_after_the_approval_is_refused_as_evidence_changed(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    _approved_with_a_check(lamp_arm, intent_flow)

    _flip_a_byte(lamp_arm / SNAPSHOT_REQUIREMENTS)

    assert _binding_codes(lamp_arm) == (BindingState.changed, False, ["approval.evidence_changed"])


def test_an_approval_on_a_version_whose_snapshot_was_edited_is_a_pending_void(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """A version whose folder doesn't match its manifest never reads as not built: each of its check bundles is
    stale, so an approval on it is voided and the stage-order blocker stands (audit G3, bhn-2djw3)."""
    sha = build(lamp_arm, carried=("build",))
    _at(lamp_arm, "parts")
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _bundle(lamp_arm, "v1", "build", _packet(_record(lamp_arm), "pass"), sha, check="build")
    assert _layout_freeze_blocker(lamp_arm, flow) == ("approved", "DR-011", [])

    _flip_a_byte(lamp_arm / SNAPSHOT_REQUIREMENTS)

    assert _layout_freeze_blocker(lamp_arm, flow) == (
        "void",
        None,
        [("flow.stage.unapproved", "layout_freeze")],
    )


def test_a_passing_full_check_on_a_version_whose_snapshot_was_edited_is_a_pending_void(
    lamp_arm: Path, flow: LoadedFlow
) -> None:
    """The full check is bound to a version whose content no longer matches it: stale, never full_passed."""
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "full_passed"

    _flip_a_byte(lamp_arm / SNAPSHOT_REQUIREMENTS)

    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "void"


def test_an_approval_on_a_version_whose_snapshot_doesnt_read_is_refused_though_its_digest_forms(
    lamp_arm: Path, intent_flow: LoadedFlow
) -> None:
    """The version is sealed without its requirements.yaml, so its seal checks and its evidence digest forms, but
    the snapshot the approval binds doesn't read: no digest stands, and nothing is written (FR-066, FR-068). The
    resealed manifest keeps every field of the seal's, so spec 003's sealed-version reader accepts it."""
    _at(lamp_arm, "intent")
    build(lamp_arm)
    folder = lamp_arm / ".benchhand/sealed/versions/v1"
    published = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    (lamp_arm / SNAPSHOT_REQUIREMENTS).unlink()
    seal(folder, **{key: value for key, value in published.items() if key != "files"})

    result = _approve_intent(lamp_arm, intent_flow)

    assert (result.decision_id, [finding.code for finding in result.findings]) == (
        None,
        ["approval.evidence_unavailable"],
    )


def _opens(monkeypatch: pytest.MonkeyPatch, target: Path) -> list[str]:
    """Each time `target` is opened from now on."""
    seen: list[str] = []
    real, wanted = os.open, os.fspath(target.resolve())

    def counting(path: str | os.PathLike[str], flags: int, *args: object, **kwargs: object) -> int:
        if os.fspath(path) == wanted:
            seen.append(wanted)
        return real(path, flags, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "open", counting)
    return seen


def test_an_approval_call_reads_each_snapshot_file_of_its_version_once(
    lamp_arm: Path, intent_flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The gates, the evidence digest and the snapshot the approval binds share one check of the version folder:
    each run of the steps opens the file once. Two calls run them, the first refused as view_stale and then the
    replay, and the preflight runs them once more to judge the refusal's next action with an approval of the gate
    view it names (`vetted_gate_actions`): three in all. The version is the prototype's under hw/, which the call
    reads through the folder it checked once."""
    _at(lamp_arm, "intent")
    build_legacy(lamp_arm)
    opened = _opens(monkeypatch, lamp_arm / "hw/versions/v1/record/requirements.yaml")

    assert _approve_intent(lamp_arm, intent_flow).decision_id == "DR-011"

    assert len(opened) == 3


def test_the_sealed_snapshot_reads_each_file_once(lamp_arm: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The snapshot is the version side's: the bytes its seal check hashed, never hashed or read again."""
    build(lamp_arm)
    record = _record(lamp_arm)
    opened = _opens(monkeypatch, lamp_arm / SNAPSHOT_REQUIREMENTS)

    assert isinstance(sealed_snapshot(lamp_arm, record, "v1", legacy_record=True), Sealed)

    assert len(opened) == 1


# --- one fail-closed rule for a carried check (review delta1 of bhn-nshgn) ----------------------------------------


@pytest.mark.parametrize(
    ("check", "state"), [("full", "full_passed"), ("build", "void")], ids=["own", "another"]
)
def test_a_passing_full_check_whose_manifest_names_another_check_is_stale_and_a_pending_void(
    lamp_arm: Path, flow: LoadedFlow, check: str, state: str
) -> None:
    """A carried bundle's manifest that records the check id its run ran as must record the carried subject: a
    passing bundle at the carried full path that names another check is stale, never credited as the full check
    (review delta1 of bhn-nshgn, P1). Its own id is credited, as an absent one is."""
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    bundle = lamp_arm / FULL
    bundle.mkdir(parents=True)
    (bundle / "result.json").write_text(json.dumps(_packet(_record(lamp_arm), "pass")), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=sha, check=check)

    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == state
    assert _stale_bundles(lamp_arm) == ([] if state == "full_passed" else [(FULL, BundleKind.full)])


def test_a_passing_full_check_whose_manifest_changes_after_the_evidence_read_is_not_full_passed(
    lamp_arm: Path, flow: LoadedFlow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The full bundle's manifest is rewritten between the evidence read, which validated it, and the bundle reread
    that attributes it: the reread refuses it, so nothing on the version is credited, its full check included,
    and the provisional gate reads void, as for a stale full check (review of PR #784, P3)."""
    sha = build(lamp_arm, carried=("full",))
    _decide(lamp_arm, 11, "layout_freeze", "provisional")
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "pass"), sha)
    manifest = lamp_arm / FULL / "manifest.json"

    def read_then_rewrite(*args: Any, **kwargs: Any) -> BuiltVersion:
        found = read_built_version(*args, **kwargs)
        manifest.write_text(manifest.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        return found

    monkeypatch.setattr(activation, "read_built_version", read_then_rewrite)

    assert _gates(lamp_arm, flow, None, "v1")["layout_freeze"].state == "void"


def _resealed_as_no_packet(root: Path, bundle: Path, sha: str) -> None:
    (bundle / "result.json").write_text(json.dumps({"result": "pass"}), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=sha)


def _resealed_breaking_the_packet_contract(root: Path, bundle: Path, sha: str) -> None:
    data = _packet(_record(root), "pass")
    data["producer"] = 7
    (bundle / "result.json").write_text(json.dumps(data), encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=sha)


@pytest.mark.parametrize(
    "damage",
    [_resealed_as_no_packet, _resealed_breaking_the_packet_contract],
    ids=["no-packet", "breaks-the-contract"],
)
def test_a_failing_full_check_resealed_with_an_invalid_result_keeps_its_void_and_the_stage_blocker(
    lamp_arm: Path, flow: LoadedFlow, damage: Callable[[Path, Path, str], None]
) -> None:
    """A carried full check's result.json replaced, and the bundle sealed again so every file re-hashes, by valid
    JSON that is no packet or breaks the packet contract: the bundle is stale, never read as having no full check, so
    the approval stays void with its stage-order blocker (review delta1 of bhn-nshgn, P1)."""
    sha = build(lamp_arm, carried=("full",))
    _at(lamp_arm, "parts")
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    blocked = ("void", None, [("flow.stage.unapproved", "layout_freeze")])
    assert _layout_freeze_blocker(lamp_arm, flow) == blocked

    damage(lamp_arm, lamp_arm / FULL, sha)

    assert _layout_freeze_blocker(lamp_arm, flow) == blocked
    assert _packet_codes(lamp_arm) == ["packet.invalid"]
    assert _stale_bundles(lamp_arm) == [(FULL, BundleKind.full)]


@pytest.mark.parametrize(
    "carried",
    [[{"kind": "checks"}], "full", [{"kind": "checks", "subject": 7}]],
    ids=["entry-without-subject", "not-a-list", "subject-not-a-string"],
)
def test_a_version_manifest_with_a_malformed_carried_list_keeps_the_void_and_the_stage_blocker(
    lamp_arm: Path, flow: LoadedFlow, carried: object
) -> None:
    """A version manifest whose `carried` list breaks its contract is a version that exists, never one not built:
    each of its check bundles is stale, so the approval stays void with its stage-order blocker (review delta1 of
    bhn-nshgn, P1)."""
    sha = build(lamp_arm, carried=("full",))
    _at(lamp_arm, "parts")
    _decide(lamp_arm, 11, "layout_freeze", "approved", transition={"from": "layout", "to": "parts"})
    _bundle(lamp_arm, "v1", "full", _packet(_record(lamp_arm), "fail"), sha)
    blocked = ("void", None, [("flow.stage.unapproved", "layout_freeze")])
    assert _layout_freeze_blocker(lamp_arm, flow) == blocked

    manifest = lamp_arm / ".benchhand/sealed/versions/v1/manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["carried"] = carried
    manifest.write_text(json.dumps(data), encoding="utf-8")

    assert _layout_freeze_blocker(lamp_arm, flow) == blocked
    with pytest.raises(BuiltVersionManifestError):
        read_built_version(lamp_arm, _record(lamp_arm), "v1", shipped_guidelines=None, legacy_record=True)
