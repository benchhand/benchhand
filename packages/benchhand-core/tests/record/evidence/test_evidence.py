# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The evidence service on a built lamp-arm version (record_version 3, converted from the prototype).

Each test cites the prototype rule it ports: skills/cad-record/scripts/evidence.py, impact.py,
manufacturing_intent.py or assembly_operations.py at release.toml reference_commit 412b5d9, and the
prototype test (reference/skills/cad-record/tests/test_evidence.py) it is ported from.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import shutil
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand_core.record.errors import RecordSchemaError
from benchhand_core.record.evidence import fingerprints as fp
from benchhand_core.record.evidence.assess import assess
from benchhand_core.record.evidence.built import DigestRefusal, NotComputed
from benchhand_core.record.evidence.digest import acceptance_inventory
from benchhand_core.record.evidence.guidelines import with_guideline_digests
from benchhand_core.record.evidence.obligations import required_checks
from benchhand_core.record.evidence.paths import SEALED_ROOT
from benchhand_core.record.evidence.reader import read_built_version, version_digest
from benchhand_core.record.evidence.source import WorkingTree
from benchhand_core.record.evidence.view import view
from benchhand_core.record.model import as_json
from benchhand_core.record.rules.assembly import inventory
from benchhand_core.record.store import load_record
from benchhand_core.storage.inside import PathOutsideRootError

from .conftest import (
    WritePacket,
    build,
    build_legacy,
    host_seal,
    seal,
    seal_check,
    sealed_root_of,
    sha256,
    stage_results,
    write_yaml,
)

TODAY = date(2026, 6, 1)
READBACK = "cad.readback@LMP-0001"
ROUTE = "route.consistency@LMP-0001"
TRIAL = "process.fdm.trial@LMP-0001/print"
JOINT = "assembly.joint@op:heat_set_base_bushing"
APPROVED = "DR-005"
EVIDENCE = Path("design/manufacturing/evidence.yaml")


def run(root: Path, today: date = TODAY, shipped: Path | None = None) -> dict[str, Any]:
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=shipped, legacy_record=True)
    return assess(record, built, today).model_dump(mode="json", by_alias=True, exclude_none=True)


def inventory_of(root: Path) -> dict[str, str] | None:
    """The acceptance inventory of v1 as `assess` would form it, refused packets or not: what the digest covers."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True)
    record_view = fp.with_cited_files(with_guideline_digests(view(record), built.guidelines), built.files)
    found, _ = acceptance_inventory(
        record_view, built.bound_bundles, built.files, label=built.label, from_legacy=built.from_legacy
    )
    return found


def refused_for(result: dict[str, Any], path: str) -> bool:
    """Whether the acceptance is refused, with no digest or inventory, for a finding on `path`."""
    acceptance = result["acceptance"]
    return (
        acceptance["status"] == "refused"
        and set(acceptance) == {"status", "reason"}
        and path in acceptance["reason"]
    )


def statuses(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {status["obligation"]["id"]: status for status in result["statuses"]}


def codes(result: dict[str, Any]) -> set[str]:
    return {finding["code"] for finding in result["findings"]}


def expected(root: Path) -> dict[str, dict[str, Any]]:
    return {o.id: as_json(o) for o in required_checks(view(load_record(root))).obligations}


def packet(
    root: Path, outcomes: dict[str, str], *, level: str | None = None, **fields: Any
) -> dict[str, Any]:
    """A manufacturing-check-result for `outcomes` (obligation -> outcome) of the record at `root`."""
    known = expected(root)
    rows = []
    for ident, outcome in outcomes.items():
        row = {"obligation": ident, "outcome": outcome, "method": "TST", "coverage": "the sealed STEP only"}
        if level is not None:
            row["level"] = level
        if outcome == "not_assessed":
            row["reason"] = "calibration_off"
        rows.append(row)
    shown = {row["outcome"] for row in rows}
    result = next((r for r in ("fail", "unknown", "not_assessed") if r in shown), "pass")
    data = {
        "schema_version": 1,
        "record_version": 3,
        "producer": "TST producer 1.0",
        "scope": [{"PN": "LMP-0001"}],
        "expected": [known[ident] for ident in outcomes],
        "outcomes": rows,
        "findings": [],
        "dependencies": {"geometry": "a" * 64},
        "complete": True,
        "result": result,
    }
    return {**data, **fields}


def current_fingerprints(
    root: Path, subject: dict[str, Any], shipped: Path | None = None, family: str | None = None
) -> dict[str, str]:
    """The fingerprints of `subject` now; with `family`, those a producer of that family records."""
    record = load_record(root)
    built = read_built_version(root, record, "v1", shipped_guidelines=shipped, legacy_record=True)
    placed, _ = inventory(record.assembly, record.parts)
    return fp.fingerprints(
        with_guideline_digests(view(record), built.guidelines),
        placed,
        subject,
        built.current_geometry,
        family,
    )


def ledger_entry(root: Path, manifest_sha: str, **fields: Any) -> dict[str, Any]:
    """A qualified pass of cad.readback@LMP-0001 on v1, citing design/docs/readback.txt, with every
    fingerprint of its subject as it stands now."""
    report = root / "design" / "docs" / "readback.txt"
    report.parent.mkdir(parents=True, exist_ok=True)
    if not report.exists():
        report.write_text("readback ok\n", encoding="utf-8")
    subject = {"PN": "LMP-0001"}
    entry = {
        "id": "EV-001",
        "obligation": READBACK,
        "subject": subject,
        "level": "cad_valid",
        "result": "pass",
        "method": "TST readback",
        "criterion": {
            "property": "readback",
            "operator": "equals",
            "value": True,
            "source": {
                "kind": "test",
                "reference": "TST",
                "url": "https://example.org/tst",
                "accessed": "2026-05-01",
            },
        },
        "configuration": {"version": "v1", "manifest_sha256": manifest_sha, "rev": "X1"},
        "fingerprints": current_fingerprints(root, subject),
        "artifacts": [{"path": "design/docs/readback.txt", "sha256": sha256(report)}],
    }
    return {**entry, **fields}


def write_ledger(root: Path, *entries: dict[str, Any]) -> None:
    write_yaml(root / EVIDENCE, {"entries": list(entries)})


def waiver(**fields: Any) -> dict[str, Any]:
    data = {
        "decision": APPROVED,
        "subject": {"PN": "LMP-0001"},
        "criterion": "TST",
        "operating_envelope": "TST",
        "valid_until": "2026-12-31",
        "reason": "TST",
        "consequence": "TST",
        "authority": "the owner",
    }
    return {**data, **fields}


def waived_entry(root: Path, manifest_sha: str, target: str, **waiver_fields: Any) -> dict[str, Any]:
    return {
        "id": "EV-002",
        "obligation": target,
        "subject": {"PN": "LMP-0001", **({"operation": "print"} if "/print" in target else {})},
        "level": expected(root)[target]["level"],
        "result": "waived",
        "method": "TST",
        "waiver": waiver(**waiver_fields),
    }


# Obligations and the three sources


def test_lamp_arm_obligations_match_the_prototype(lamp_arm: Path) -> None:
    """manufacturing_intent.py:2642 required_checks, on the same record before and after conversion. The
    one difference is v3's heat-set key rename (hole_d -> hole_diameter_mm) in the basis text.

    The golden holds one row the 412b5d9 prototype lacks: cad.product_exports@product (cad_valid, release),
    added for prototype #337 (2e840b64) and spec 006 FR-049, research R17. Nothing else differs."""
    golden = json.loads((Path(__file__).parent / "lamp_arm_obligations.412b5d9.json").read_text())
    ours = [as_json(o) for o in required_checks(view(load_record(lamp_arm))).obligations]
    theirs = [
        {**o, "basis": o["basis"].replace("declared hole_d ", "declared hole_diameter_mm ")}
        for o in golden["obligations"]
    ]
    assert ours == theirs


def test_every_obligation_gets_exactly_one_status(built: tuple[Path, str]) -> None:
    """evidence.py:835: one status per expected obligation, none invented."""
    root, _ = built
    result = run(root)
    ids = [status["obligation"]["id"] for status in result["statuses"]]
    assert ids == sorted(expected(root))
    assert len(ids) == len(set(ids))


EXPECTED_JOINT_REASONS = {
    "heat": [
        "retention of the joint is not a sourced fact",
        "the joint records no edge distance",
        "the use-case temperature is unknown",
    ],
    "press": [
        "retention of the joint is not a sourced fact",
        "the host is unknown: its part has no resolved material profile",
    ],
    "ring": ["retention of the joint is not a sourced fact"],
}


def test_record_obligations_come_from_the_record(built: tuple[Path, str]) -> None:
    """evidence.py:739-750: intent.* stays unknown and assembly.joint is judged from declared joint facts
    (evidence.py:859, assembly_operations.py:633), as the prototype judges the same record."""
    root, _ = built
    golden = json.loads((Path(__file__).parent / "lamp_arm_joints.412b5d9.json").read_text())["joints"]
    found = statuses(run(root))
    assert found["intent.use_case@product"]["sources"] == ["record"]
    assert found["intent.use_case@product"]["result"] == "unknown"
    joints = {i: s for i, s in found.items() if i.startswith("assembly.joint")}
    assert {i: [s["result"]] for i, s in joints.items()} == {i: golden[i][:1] for i in golden}
    # the texts are fixed: they name no operation, part or value, which the prototype's golden texts do
    assert {i: s["reasons"][0] for i, s in joints.items()} == {
        i: "; ".join(EXPECTED_JOINT_REASONS[i.split(":")[1].split("_")[0]]) for i in golden
    }
    assert found[JOINT]["sources"] == ["record"]


def test_nothing_shown_is_unknown(built: tuple[Path, str]) -> None:
    """test_evidence.py:228 nothing_shown_is_unknown: no evidence at all is unknown, never pass."""
    root, _ = built
    found = statuses(run(root))
    assert found[READBACK] == {
        "obligation": expected(root)[READBACK],
        "result": "unknown",
        "sources": [],
        "reasons": [],
    }


# Producer packets


def test_a_sealed_packet_pass_counts(lamp_arm: Path, write_packet: WritePacket) -> None:
    """evidence.py:752-790: a sealed packet bound to the build shows its outcome."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    write_packet(root, "cad", packet(root, {READBACK: "pass"}), version_sha)
    found = statuses(run(root))
    assert found[READBACK]["result"] == "pass"
    assert found[READBACK]["sources"] == [".benchhand/sealed/checks/v1/cad"]


def test_a_producer_cannot_physically_validate(lamp_arm: Path, write_packet: WritePacket) -> None:
    """test_evidence.py:238: software evidence never shows physical validation (evidence.py:775)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("process",))
    write_packet(root, "process", packet(root, {TRIAL: "pass"}), version_sha)
    result = run(root)
    assert statuses(result)[TRIAL]["result"] == "unknown"
    assert "evidence.physical_claim" in codes(result)


def test_an_outcome_at_another_level_does_not_count(lamp_arm: Path, write_packet: WritePacket) -> None:
    """test_evidence.py:255 (evidence.py:770)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    write_packet(root, "cad", packet(root, {READBACK: "pass"}, level="process_planned"), version_sha)
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "packet.unexpected" in codes(result)


def test_a_packet_contradicting_itself_is_refused(lamp_arm: Path, write_packet: WritePacket) -> None:
    """test_evidence.py:554 (evidence.py:876): a result its outcomes do not show voids the packet."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    write_packet(root, "cad", packet(root, {READBACK: "fail"}, result="pass"), version_sha)
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "packet.invalid" in codes(result)
    assert result["complete"] is False
    # a carried packet the assessment refuses refuses the acceptance: no digest stands over it (bhn-f9nh r1, P1)
    assert refused_for(result, f"{SEALED_ROOT}/checks/v1/cad/result.json")


@pytest.mark.parametrize(
    "measured",
    [{"PN": "LMP-0002"}, {"PN": "LMP-0001", "feature": "bore", "region": "gasket"}],
    ids=["another part", "a region it does not name"],
)
def test_a_packet_for_another_subject_is_not_credited(
    lamp_arm: Path, write_packet: WritePacket, measured: dict[str, str]
) -> None:
    """bhn-e0q (prototype bead benchhand-x6ql, lead ruling): evidence binds to the subject it measured. A
    packet whose expected check names another subject than the record's obligation of that id is refused
    whole, as a level, stage or family mismatch is (evidence.py:876)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    data = packet(root, {READBACK: "pass"})
    data["expected"] = [{**data["expected"][0], "subject": measured}]
    write_packet(root, "cad", data, version_sha)
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    [finding] = [f for f in result["findings"] if f["code"] == "packet.invalid"]
    assert f"it expects {READBACK} for another subject than the record" in finding["message"]
    assert "LMP-0002" not in finding["message"] and "gasket" not in finding["message"]  # FR-040
    assert result["complete"] is False
    assert refused_for(result, finding["path"])


@pytest.mark.parametrize("subject", [None, {}, "LMP-0001"], ids=["missing", "empty", "not a subject"])
def test_a_packet_whose_subject_cannot_be_judged_is_not_credited(
    lamp_arm: Path, write_packet: WritePacket, subject: object
) -> None:
    """bhn-e0q fails closed: an expected check without a usable subject measured nothing the record can judge."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    data = packet(root, {READBACK: "pass"})
    item = {k: v for k, v in data["expected"][0].items() if k != "subject"}
    data["expected"] = [item if subject is None else {**item, "subject": subject}]
    write_packet(root, "cad", data, version_sha)
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "packet.invalid" in codes(result)


def test_a_packet_subject_differing_only_in_requirements_counts(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """bhn-e0q: requirements do not move a subject (ledger.credit's location rule), so the packet still
    measured the obligation's own subject."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    data = packet(root, {READBACK: "pass"})
    first = data["expected"][0]
    data["expected"] = [{**first, "subject": {**first["subject"], "requirements": ["REQ-001"]}}]
    write_packet(root, "cad", data, version_sha)
    assert statuses(run(root))[READBACK]["result"] == "pass"


@pytest.mark.parametrize("matching_last", [True, False], ids=["matching last", "matching first"])
def test_a_packet_repeating_an_expected_id_is_not_credited(
    lamp_arm: Path, write_packet: WritePacket, matching_last: bool
) -> None:
    """bhn-e0q review round 1: two expected checks with one id, one about the obligation's subject and one
    about another part, must not let the matching one hide the other, in either order. The packet is refused
    whole."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    data = packet(root, {READBACK: "pass"})
    first = data["expected"][0]
    pair = [{**first, "subject": {"PN": "LMP-0002"}}, first]
    data["expected"] = pair if matching_last else pair[::-1]
    write_packet(root, "cad", data, version_sha)
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert statuses(result)[READBACK]["sources"] == []
    [finding] = [f for f in result["findings"] if f["code"] == "packet.invalid"]
    assert f"it expects {READBACK} twice" in finding["message"]
    assert "LMP-0002" not in finding["message"]  # FR-040
    assert result["complete"] is False


def test_a_packet_bound_to_another_build_counts_as_nothing(lamp_arm: Path, write_packet: WritePacket) -> None:
    """test_evidence.py:547 (evidence.py:1200): the version_manifest_sha256 binding."""
    root, _ = lamp_arm, build(lamp_arm, carried=("cad",))
    write_packet(root, "cad", packet(root, {READBACK: "pass"}), "f" * 64)
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert any("bound to another build" in f["message"] for f in result["findings"])


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("changed", "stale: note.txt changed after it was sealed"),
        ("missing", "stale: note.txt is listed but missing"),
    ],
)
def test_a_sealed_packet_with_a_changed_or_missing_member_is_stale_and_never_collected(
    lamp_arm: Path, write_packet: WritePacket, change: str, reason: str
) -> None:
    """test_evidence.py:603 (evidence.py:1185-1204), audit bhn-wg954 G1: each file the bundle manifest lists is
    re-hashed when the packet is read."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    bundle = write_packet(root, "cad", packet(root, {READBACK: "pass"}), version_sha)
    (bundle / "note.txt").write_text("sealed\n", encoding="utf-8")
    seal_check(bundle, version_manifest_sha256=version_sha)
    if change == "changed":
        (bundle / "note.txt").write_text("edited\n", encoding="utf-8")
    else:
        (bundle / "note.txt").unlink()
    built_version = read_built_version(
        root, load_record(root), "v1", shipped_guidelines=None, legacy_record=True
    )
    assert built_version.packets == ()
    assert [(f.code, f.path, f.message) for f in built_version.packet_findings] == [
        (
            "packet.invalid",
            f"{SEALED_ROOT}/checks/v1/cad/result.json",
            f"{SEALED_ROOT}/checks/v1/cad: {reason}",
        )
    ]
    assert version_digest(root, load_record(root), "v1", legacy_record=True).refusal is DigestRefusal.UNSEALED


def test_a_sealed_packet_whose_manifest_does_not_list_its_result_is_never_collected(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """Audit bhn-wg954 G1: a result.json its manifest doesn't list is not sealed, so it counts for nothing."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    bundle = write_packet(root, "cad", packet(root, {READBACK: "pass"}), version_sha)
    manifest = bundle / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["files"] = {}
    manifest.write_text(json.dumps(data), encoding="utf-8")
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert [(f["code"], f["message"]) for f in result["findings"] if f["code"] == "packet.invalid"] == [
        ("packet.invalid", f"{SEALED_ROOT}/checks/v1/cad: stale: result.json is not listed in manifest.json")
    ]


def test_a_sealed_packet_whose_listed_binary_this_clone_lacks_still_counts(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """A key of the manifest's `binaries` is bytes a clone may lack, which no gate reads: its absence leaves the
    packet counted, as `version.verify` reports it not assessed rather than changed."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    bundle = write_packet(root, "cad", packet(root, {READBACK: "pass"}), version_sha)
    (bundle / "shot.png").write_bytes(b"\x89PNG")
    seal_check(bundle, version_manifest_sha256=version_sha, binaries=["shot.png"])
    (bundle / "shot.png").unlink()
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "pass"
    assert "packet.invalid" not in codes(result)


def test_a_listed_binary_that_is_a_dangling_link_is_no_absent_binary_and_makes_its_packet_stale(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """Review delta3 of #562, P1: only a binary that is not there is skipped. One replaced by a link to a missing
    file is a link, which sealing never writes: the packet is stale, and a row citing the bundle credits nothing."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    bundle = write_packet(root, "cad", packet(root, {READBACK: "pass"}), version_sha)
    (bundle / "shot.png").write_bytes(b"\x89PNG")
    manifest_sha256 = seal_check(bundle, version_manifest_sha256=version_sha, binaries=["shot.png"])
    (bundle / "shot.png").unlink()
    (bundle / "shot.png").symlink_to("missing.png")
    citation = {"path": f"{SEALED_ROOT}/checks/v1/cad", "manifest_sha256": manifest_sha256}
    write_ledger(root, carried_entry(root, version_sha, citation))
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    [invalid] = [f["message"] for f in result["findings"] if f["code"] == "packet.invalid"]
    assert (
        invalid
        == f"{SEALED_ROOT}/checks/v1/cad: stale: {SEALED_ROOT}/checks/v1/cad/shot.png goes through a link"
    )
    [refused] = [f["message"] for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert refused == f"EV-001 cites {SEALED_ROOT}/checks/v1/cad, whose sealed content can't be confirmed"


def test_a_sealed_packet_whose_present_binary_was_edited_is_stale_and_never_collected(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """ADR-0026 (amendment of 2026-12-16), FR-039: only a listed binary the clone lacks is skipped; one that is
    there is hashed like any other listed file."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    bundle = write_packet(root, "cad", packet(root, {READBACK: "pass"}), version_sha)
    (bundle / "shot.png").write_bytes(b"\x89PNG")
    seal_check(bundle, version_manifest_sha256=version_sha, binaries=["shot.png"])
    (bundle / "shot.png").write_bytes(b"\x89PNG edited")
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert [(f["code"], f["message"]) for f in result["findings"] if f["code"] == "packet.invalid"] == [
        ("packet.invalid", f"{SEALED_ROOT}/checks/v1/cad: stale: shot.png changed after it was sealed")
    ]


def test_a_sealed_packet_with_a_sidecar_past_the_text_cap_still_counts(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """FR-039: only the manifest and the packet collection parses take the text cap; a listed sidecar, even one
    named result.json, is streamed into its hash whatever its size."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    bundle = write_packet(root, "cad", packet(root, {READBACK: "pass"}), version_sha)
    (bundle / "evidence").mkdir()
    (bundle / "evidence/result.json").write_bytes(b"x" * (5 * 1024 * 1024))
    seal_check(bundle, version_manifest_sha256=version_sha)
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "pass"
    assert "packet.invalid" not in codes(result)
    assert version_digest(root, load_record(root), "v1", legacy_record=True).refusal is None


def test_a_packet_whose_manifest_has_a_null_version_binding_reads_and_counts_as_nothing(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """bhn-ypzt: the prototype's publisher writes version_manifest_sha256 null for a bundle bound to no version.
    The manifest reads under record/bundle-manifest 2.0.0; the bundle is bound to no build, so it counts for none."""
    root, _ = lamp_arm, build(lamp_arm, carried=("cad",))
    bundle = write_packet(root, "cad", packet(root, {READBACK: "pass"}), None)
    seal(
        bundle, version_manifest_sha256=None
    )  # as the prototype's publisher wrote it: no kind, path or version
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    messages = [f["message"] for f in result["findings"]]
    assert any("bound to another build" in message for message in messages)
    assert not any("breaks its contract" in message for message in messages)


def test_a_packet_whose_manifest_names_its_kind_and_has_a_null_version_binding_breaks_its_contract(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """bhn-ypzt: record/bundle-manifest 2.0.0 accepts a null version binding only on a manifest without kind."""
    root, _ = lamp_arm, build(lamp_arm, carried=("cad",))
    bundle = write_packet(root, "cad", packet(root, {READBACK: "pass"}), None)
    seal(bundle, kind="checks", path=".benchhand/sealed/checks/v1/cad", version_manifest_sha256=None)
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert any("breaks its contract at /version_manifest_sha256" in f["message"] for f in result["findings"])


def test_an_outcome_whose_inputs_changed_since_the_build_is_stale(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """test_evidence.py:430 (evidence.py:782, impact.py:535): a changed model source makes cad.* stale."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    write_packet(root, "cad", packet(root, {READBACK: "pass"}), version_sha)
    model = root / "design/parts/LMP-0001/model.py"
    model.write_text(model.read_text() + "\n# changed\n", encoding="utf-8")
    result = run(root)
    assert result["build_staleness"] == "computed"
    assert statuses(result)[READBACK]["result"] == "stale"
    assert "geometry" in statuses(result)[READBACK]["reasons"][0]


def test_uncomputed_build_staleness_never_counts_as_pass(lamp_arm: Path, write_packet: WritePacket) -> None:
    """Supervisor condition 2: without build staleness a producer outcome counts as not_computed, never pass,
    and the result says staleness was not computed."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    write_packet(root, "cad", packet(root, {READBACK: "pass"}), version_sha)
    record = load_record(root)
    built_version = replace(
        read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True),
        staleness=NotComputed("TST"),
    )
    result = assess(record, built_version, TODAY).model_dump(mode="json", exclude_none=True)
    assert result["build_staleness"] == "not_computed"
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert statuses(result)[READBACK]["reasons"][0].startswith("not_computed:")
    assert "evidence.staleness_not_computed" in codes(result)


def test_a_snapshot_that_does_not_read_leaves_staleness_not_computed(built: tuple[Path, str]) -> None:
    """evidence.py:1695: staleness compares the built snapshot; one that does not read is not computed."""
    root, _ = built
    (root / ".benchhand/sealed/versions/v1/record/product.yaml").write_text(
        "record_version: 2\n", encoding="utf-8"
    )
    seal(root / ".benchhand/sealed/versions/v1", version="v1")
    built_version = read_built_version(
        root, load_record(root), "v1", shipped_guidelines=None, legacy_record=True
    )
    assert isinstance(built_version.staleness, NotComputed)


# Seals


def test_a_bundle_without_its_result_is_packet_invalid(lamp_arm: Path, write_packet: WritePacket) -> None:
    """A damaged packet cannot disappear: a check bundle without result.json is packet.invalid and the
    assessment is incomplete (the prototype skips it, evidence.py:1219)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    bundle = write_packet(root, "cad", packet(root, {READBACK: "pass"}), version_sha)
    (bundle / "result.json").unlink()
    result = run(root)
    assert any(
        "has no result.json" in f["message"] for f in result["findings"] if f["code"] == "packet.invalid"
    )
    assert result["complete"] is False


# Fingerprints: guideline sets and the model frame

SHIPPED = Path(__file__).parents[5] / "reference/skills/cad-record/assets/manufacturing/guidelines"
MOUNTING = "purchase.mounting@LMP-0011/buy"


def shipped_copy(tmp_path: Path) -> Path:
    shipped = tmp_path / "shipped"
    shutil.copytree(SHIPPED, shipped)
    return shipped


def test_a_changed_guideline_set_makes_the_evidence_stale(
    lamp_arm: Path, write_packet: WritePacket, tmp_path: Path
) -> None:
    """impact.py:343-351: the `source` fingerprint holds every guideline set a part's capability profile
    resolves through. With the build otherwise unchanged, a changed set makes the route outcome stale."""
    shipped = shipped_copy(tmp_path)
    version_sha = build(lamp_arm, shipped=shipped, carried=("process",))
    write_packet(lamp_arm, "process", packet(lamp_arm, {ROUTE: "pass"}), version_sha)
    assert statuses(run(lamp_arm, shipped=shipped))[ROUTE]["result"] == "pass"
    generic = shipped / "fdm.generic.yaml"
    generic.write_text(generic.read_text(encoding="utf-8") + "\n# revised\n", encoding="utf-8")
    found = statuses(run(lamp_arm, shipped=shipped))[ROUTE]
    assert found["result"] == "stale"
    assert "source" in found["reasons"][0]


def test_a_build_whose_shipped_sets_are_not_read_now_is_stale(
    lamp_arm: Path, write_packet: WritePacket, tmp_path: Path
) -> None:
    """A build that copied shipped sets, read without a shipped catalog, is stale with
    guideline.catalog_missing, never unchanged."""
    version_sha = build(lamp_arm, shipped=shipped_copy(tmp_path), carried=("process",))
    write_packet(lamp_arm, "process", packet(lamp_arm, {ROUTE: "pass"}), version_sha)
    found = statuses(run(lamp_arm, shipped=None))[ROUTE]
    assert found["result"] == "stale"
    assert found["reasons"][0].startswith("guideline.catalog_missing:")


def test_a_missing_shipped_catalog_is_stale_even_when_project_copies_match(
    lamp_arm: Path, write_packet: WritePacket, tmp_path: Path
) -> None:
    """The shipped sets copied byte for byte into the project after the build give the same digests, but
    without the shipped catalog the build's sets cannot be shown: packet and ledger evidence of the part are
    stale with guideline.catalog_missing."""
    shipped = shipped_copy(tmp_path)
    version_sha = build(lamp_arm, shipped=shipped, carried=("process",))
    write_packet(lamp_arm, "process", packet(lamp_arm, {ROUTE: "pass"}), version_sha)
    entry = ledger_entry(lamp_arm, version_sha, id="EV-002", obligation=ROUTE, level="process_planned")
    entry["fingerprints"] = current_fingerprints(lamp_arm, entry["subject"], shipped=shipped)
    write_ledger(lamp_arm, entry)
    assert statuses(run(lamp_arm, shipped=shipped))[ROUTE]["result"] == "pass"
    shutil.copytree(shipped, lamp_arm / "design/manufacturing/guidelines")
    found = statuses(run(lamp_arm, shipped=None))[ROUTE]
    assert found["result"] == "stale"
    assert len(found["reasons"]) == 2
    assert all("guideline.catalog_missing" in reason for reason in found["reasons"])


def test_a_shipped_catalog_shadowed_by_project_copies_keeps_the_evidence_current(
    lamp_arm: Path, write_packet: WritePacket, tmp_path: Path
) -> None:
    """The shipped catalog is read even when byte-identical project copies win every id: the digests match,
    so packet and ledger evidence of the part stay current, with no guideline.catalog_missing."""
    shipped = shipped_copy(tmp_path)
    version_sha = build(lamp_arm, shipped=shipped, carried=("process",))
    write_packet(lamp_arm, "process", packet(lamp_arm, {ROUTE: "pass"}), version_sha)
    entry = ledger_entry(lamp_arm, version_sha, id="EV-002", obligation=ROUTE, level="process_planned")
    entry["fingerprints"] = current_fingerprints(lamp_arm, entry["subject"], shipped=shipped)
    write_ledger(lamp_arm, entry)
    shutil.copytree(shipped, lamp_arm / "design/manufacturing/guidelines")
    result = run(lamp_arm, shipped=shipped)
    assert statuses(result)[ROUTE]["result"] == "pass"
    assert not any("guideline.catalog_missing" in json.dumps(f) for f in result["findings"])


def test_a_guideline_with_an_unreadable_quantity_is_refused(
    lamp_arm: Path, write_packet: WritePacket, tmp_path: Path
) -> None:
    """guidelines.py:186-200, 242-246: a set whose nozzle interval is reversed passes the schema but is
    refused at discovery. It never enters resolution, so it stales nothing, and it gets a finding."""
    shipped = shipped_copy(tmp_path)
    version_sha = build(lamp_arm, shipped=shipped, carried=("process",))
    write_packet(lamp_arm, "process", packet(lamp_arm, {ROUTE: "pass"}), version_sha)
    bad = yaml.safe_load((shipped / "fdm.nozzle.d0_4.yaml").read_text(encoding="utf-8"))
    bad["id"] = "fdm.nozzle.reversed"
    bad["scope"]["nozzle_diameter"] = {"lower": 0.6, "upper": 0.4, "units": "mm"}
    bad.pop("extends", None)
    write_yaml(lamp_arm / "design/manufacturing/guidelines/fdm.nozzle.reversed.yaml", bad)
    record = load_record(lamp_arm)
    built_version = read_built_version(lamp_arm, record, "v1", shipped_guidelines=shipped, legacy_record=True)
    assert "fdm.nozzle.reversed" not in built_version.guidelines.sets
    assert "fdm.nozzle.reversed" in built_version.guidelines.blocked
    result = assess(record, built_version, TODAY).model_dump(mode="json", exclude_none=True)
    assert statuses(result)[ROUTE]["result"] == "pass"
    [finding] = [f for f in result["findings"] if f["code"] == "intent.guideline"]
    assert finding["path"] == "design/manufacturing/guidelines/fdm.nozzle.reversed.yaml"
    assert "reversed" in finding["message"]


def test_a_guideline_with_a_factor_too_large_for_a_float_is_refused(
    lamp_arm: Path, write_packet: WritePacket, tmp_path: Path
) -> None:
    """A 401-digit relative factor passes the schema, but no float holds it: the set is refused at discovery
    with the not-finite finding, and assessment goes on."""
    shipped = shipped_copy(tmp_path)
    version_sha = build(lamp_arm, shipped=shipped, carried=("process",))
    write_packet(lamp_arm, "process", packet(lamp_arm, {ROUTE: "pass"}), version_sha)
    bad = yaml.safe_load((shipped / "fdm.nozzle.d0_6.yaml").read_text(encoding="utf-8"))
    bad["id"] = "fdm.nozzle.huge"
    [relative] = [limit["relative"] for limit in bad["limits"] if "relative" in limit]
    relative["factor"] = int("9" * 401)
    write_yaml(shipped / "fdm.nozzle.huge.yaml", bad)
    record = load_record(lamp_arm)
    built_version = read_built_version(lamp_arm, record, "v1", shipped_guidelines=shipped, legacy_record=True)
    assert "fdm.nozzle.huge" in built_version.guidelines.blocked
    result = assess(record, built_version, TODAY).model_dump(mode="json", exclude_none=True)
    [finding] = [f for f in result["findings"] if f["code"] == "intent.guideline"]
    assert "relative/factor" in finding["message"] and "is not finite" in finding["message"]


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        ("&loop [{zz_private_key: *loop}]", "cannot read the file: is past its max_depth bound"),
        (
            "zz_private_key: 1",
            "/: this value breaks record/manufacturing-guideline.schema.json#/additionalProperties",
        ),
    ],
    ids=["cycle-under-a-key", "undeclared-key"],
)
def test_a_guideline_refused_by_its_contract_names_no_key_of_the_file(
    lamp_arm: Path, tmp_path: Path, text: str, rule: str
) -> None:
    """A guideline file that breaks its contract, or whose alias loops back to its own root, is refused with the
    redacted pointer and the rule, or the loader's fixed bound, never the validator's message or the raw pointer,
    which hold the file's own keys: the finding must not quote one.
    The project's own guideline files meet the record loader first, so this one is in the shipped catalog."""
    shipped = shipped_copy(tmp_path)
    build(lamp_arm, shipped=shipped)
    (shipped / "fdm.nozzle.private.yaml").write_text(text, encoding="utf-8")
    result = run(lamp_arm, shipped=shipped)
    [finding] = [f for f in result["findings"] if f["code"] == "intent.guideline"]
    assert finding["path"].endswith("fdm.nozzle.private.yaml")
    assert rule in finding["message"]
    assert "zz_private_key" not in json.dumps(finding)


def test_a_changed_model_frame_of_a_bought_part_makes_the_evidence_stale(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """impact.py:240-267, 357-369: a bought part's `occurrences` domain holds its model_frame, which
    purchase.* reads. With the build otherwise unchanged, a changed frame makes the outcome stale."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("purchase",))
    write_packet(root, "purchase", packet(root, {MOUNTING: "pass"}), version_sha)
    assert statuses(run(root))[MOUNTING]["result"] == "pass"
    part = root / "design/parts/LMP-0011/part.yaml"
    text = part.read_text(encoding="utf-8")
    part.write_text(text.replace("model_frame: part_local", "model_frame: assembly_zero"), encoding="utf-8")
    found = statuses(run(root))[MOUNTING]
    assert found["result"] == "stale"
    assert found["reasons"][0] == "its inputs changed since the version was built: occurrences"


# Fingerprints: the state of each cited source file (bhn-mol-592.1)

H2D_SOURCE = "parts/LMP-0001/sources/h2d-tech-specs.txt"
# lamp-arm's bought heat-set insert cites its specification by artifact; the heat-set step names the part
INSERT_SPEC = "design/parts/LMP-0010/sources/lampholder-insert-requirement.md"
IDENTITY = "purchase.identity@LMP-0010/buy"
SOCKET_ORDER = "assembly.order@op:heat_set_socket_insert"


def cite_in_the_print_profile(root: Path) -> Path:
    """Cite a file for the machine identity of the h2d capability profile, which LMP-0001's print step runs on."""
    cited = root / "design" / H2D_SOURCE
    cited.parent.mkdir(parents=True, exist_ok=True)
    cited.write_text("Bambu Lab H2D tech specs\n", encoding="utf-8")
    path = root / "design/manufacturing/capabilities.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    [h2d] = [profile for profile in document["profiles"] if profile["id"] == "h2d"]
    h2d["machine"]["identity"]["sources"] = [
        {"kind": "supplier", "reference": "H2D tech specs", "artifact": H2D_SOURCE, "sha256": sha256(cited)}
    ]
    write_yaml(path, document)
    return cited


def edit_with_no_record_edit(cited: Path, edit: str) -> None:
    if edit == "removed":
        cited.unlink()
    else:
        cited.write_text(cited.read_text(encoding="utf-8") + "revised\n", encoding="utf-8")


@pytest.mark.parametrize("edit", ["removed", "changed"])
def test_a_cited_file_of_a_designed_part_edited_alone_makes_its_outcome_stale(
    lamp_arm: Path, write_packet: WritePacket, edit: str
) -> None:
    """#191 r1 P1-b: `source` takes the file as read now, not the sha256 the record names. A file the made
    part's capability profile cites, removed or changed with no record edit, makes its sealed route pass
    stale; a removed one also refuses the acceptance inventory, as before."""
    cited = cite_in_the_print_profile(lamp_arm)
    version_sha = build(lamp_arm, carried=("process",))
    write_packet(lamp_arm, "process", packet(lamp_arm, {ROUTE: "pass"}), version_sha)
    assert statuses(run(lamp_arm))[ROUTE]["result"] == "pass"
    edit_with_no_record_edit(cited, edit)
    result = run(lamp_arm)
    found = statuses(result)[ROUTE]
    assert found["result"] == "stale"
    assert found["reasons"][0] == "its inputs changed since the version was built: source"
    assert (result["acceptance"]["status"] == "refused") is (edit == "removed")


@pytest.mark.parametrize("edit", ["removed", "changed"])
def test_a_cited_file_edited_alone_makes_the_ledger_row_relying_on_it_stale(
    lamp_arm: Path, edit: str
) -> None:
    """The ledger row's recorded `source` fingerprint was formed while the cited file read as the record names
    it; the file removed or changed with no record edit makes the row stale in `source`."""
    cited = cite_in_the_print_profile(lamp_arm)
    version_sha = build(lamp_arm)
    level = expected(lamp_arm)[ROUTE]["level"]
    write_ledger(lamp_arm, ledger_entry(lamp_arm, version_sha, obligation=ROUTE, level=level))
    assert statuses(run(lamp_arm))[ROUTE]["result"] == "pass"
    edit_with_no_record_edit(cited, edit)
    found = statuses(run(lamp_arm))[ROUTE]
    assert found["result"] == "stale"
    assert "source" in found["reasons"][0]


@pytest.mark.parametrize("edit", ["removed", "changed"])
def test_a_bought_part_s_cited_specification_edited_alone_makes_its_rows_stale(
    lamp_arm: Path, write_packet: WritePacket, edit: str
) -> None:
    """Every source domain takes the file state: the bought insert's own purchase row and the row of the
    assembly step that names it, whose `source` is its members' (impact.py:427)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("purchase",))
    outcomes = {IDENTITY: "pass", SOCKET_ORDER: "pass"}
    write_packet(root, "purchase", packet(root, outcomes, scope=[{"PN": "LMP-0010"}]), version_sha)
    assert {statuses(run(root))[i]["result"] for i in outcomes} == {"pass"}
    edit_with_no_record_edit(root / INSERT_SPEC, edit)
    result = run(root)
    for ident in outcomes:
        assert statuses(result)[ident]["result"] == "stale"
        assert (
            statuses(result)[ident]["reasons"][0] == "its inputs changed since the version was built: source"
        )
    assert (result["acceptance"]["status"] == "refused") is (edit == "removed")


# IF-004 joins no part of the record, so its acceptance row relies on its own criterion's citation alone; it is
# made critical, which an interface must be to need acceptance evidence
CLEARANCE_SOURCE = "manufacturing/sources/if-004-clearance.md"
CLEARANCE = "interface.acceptance.cad_valid@IF-004#clearance"


def cite_in_an_interface_criterion(root: Path) -> Path:
    """Give IF-004 an acceptance criterion whose source cites a file by artifact."""
    cited = root / "design" / CLEARANCE_SOURCE
    cited.parent.mkdir(parents=True, exist_ok=True)
    cited.write_text("IF-004 mounting clearance, 0.5 mm minimum\n", encoding="utf-8")
    path = root / "design/interfaces.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    [interface] = [i for i in document["interfaces"] if i["id"] == "IF-004"]
    source = {"kind": "test", "reference": "TST", "artifact": CLEARANCE_SOURCE, "sha256": sha256(cited)}
    criterion = {"id": "clearance", "property": "clearance", "operator": ">=", "value": 0.5, "units": "mm"}
    verification = {"method": "I", "evidence_required": ["cad_valid"], "stage": "layout"}
    interface["functional"]["critical"] = {
        "status": "known",
        "value": True,
        "sources": [{"kind": "user", "reference": "TST", "origin": "TST"}],
        "basis": "user_declared",
    }
    interface["functional"]["acceptance"] = [
        {"criterion": {**criterion, "source": source}, "verification": verification}
    ]
    write_yaml(path, document)
    return cited


@pytest.mark.parametrize("edit", ["removed", "changed"])
def test_a_file_an_interface_criterion_cites_edited_alone_makes_its_acceptance_row_stale(
    lamp_arm: Path, write_packet: WritePacket, edit: str
) -> None:
    """#338 r1 P0: an interface's own acceptance criterion takes its cited file as read, not the sha256 the
    record names; the file removed or changed with no record edit makes the sealed acceptance pass stale."""
    cited = cite_in_an_interface_criterion(lamp_arm)
    version_sha = build(lamp_arm, carried=("interface",))
    scope = [{"interface": "IF-004"}]
    write_packet(lamp_arm, "interface", packet(lamp_arm, {CLEARANCE: "pass"}, scope=scope), version_sha)
    assert statuses(run(lamp_arm))[CLEARANCE]["result"] == "pass"
    edit_with_no_record_edit(cited, edit)
    result = run(lamp_arm)
    assert statuses(result)[CLEARANCE]["result"] == "stale"
    assert (
        statuses(result)[CLEARANCE]["reasons"][0]
        == "its inputs changed since the version was built: interface, criterion"
    )
    assert (result["acceptance"]["status"] == "refused") is (edit == "removed")


def test_a_citation_updated_before_its_file_keeps_the_acceptance_row_stale(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """#338 r2 P0: the record's citation moves to a new sha256 while the file still reads as the sealed one.
    The declared and the read sha256 both stay in the fingerprint when they differ, so the old pass is stale."""
    cited = cite_in_an_interface_criterion(lamp_arm)
    version_sha = build(lamp_arm, carried=("interface",))
    scope = [{"interface": "IF-004"}]
    write_packet(lamp_arm, "interface", packet(lamp_arm, {CLEARANCE: "pass"}, scope=scope), version_sha)
    assert statuses(run(lamp_arm))[CLEARANCE]["result"] == "pass"
    path = lamp_arm / "design/interfaces.yaml"
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    [interface] = [i for i in document["interfaces"] if i["id"] == "IF-004"]
    interface["functional"]["acceptance"][0]["criterion"]["source"]["sha256"] = "b" * 64
    write_yaml(path, document)
    assert cited.exists()
    assert statuses(run(lamp_arm))[CLEARANCE]["result"] == "stale"


# The ledger


def test_a_bound_packet_refused_for_its_contract_refuses_the_acceptance_though_the_inventory_holds_it(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """evidence.py:1207, 1302-1303: the inventory holds every sealed packet bound to the build, also one the
    assessment refuses; here its result.json is at record_version 4, which neither the reader nor migrate
    reads. Unlike the prototype, whose digest stands over it, the refused packet refuses the acceptance (bhn-f9nh
    r1, P1)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    write_packet(root, "cad", packet(root, {READBACK: "pass"}, record_version=4), version_sha)
    result = run(root)
    assert "packet.invalid" in codes(result)
    assert refused_for(result, f"{SEALED_ROOT}/checks/v1/cad/result.json")
    found = inventory_of(root)
    assert found is not None and ".benchhand/sealed/checks/v1/cad/manifest.json" in found


def test_a_sealed_bundle_that_is_no_packet_stays_out_of_the_inventory(
    lamp_arm: Path, write_packet: WritePacket
) -> None:
    """evidence.py:1185-1228: a sealed, bound result.json without expected and outcomes is never collected,
    so it is packet.invalid and the inventory does not hold it."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    write_packet(root, "cad", {}, version_sha)
    result = run(root)
    [finding] = [f for f in result["findings"] if f["code"] == "packet.invalid"]
    assert "no expected and outcomes" in finding["message"]
    assert refused_for(result, finding["path"])
    found = inventory_of(root)
    assert found is not None and ".benchhand/sealed/checks/v1/cad/manifest.json" not in found


def test_an_artifact_a_project_guideline_cites_is_in_the_inventory(built: tuple[Path, str]) -> None:
    """manufacturing-guideline.tsp citations: a project guideline citing a file under the part's sources
    holds that file in the inventory, so changing it changes the digest."""
    root, _ = built
    cited = root / "design/parts/LMP-0001/sources/coupon.txt"
    cited.parent.mkdir(parents=True, exist_ok=True)
    cited.write_text("coupon run 1\n", encoding="utf-8")
    guideline = yaml.safe_load((SHIPPED / "fdm.nozzle.d0_4.yaml").read_text(encoding="utf-8"))
    guideline["id"] = "fdm.project.coupon"
    guideline.pop("extends", None)
    citation = {"kind": "test", "reference": "coupon", "artifact": "parts/LMP-0001/sources/coupon.txt"}
    guideline["limits"][0]["citations"] = [{**citation, "sha256": sha256(cited)}]
    write_yaml(root / "design/manufacturing/guidelines/fdm.project.coupon.yaml", guideline)
    before = run(root)["acceptance"]
    assert "design/parts/LMP-0001/sources/coupon.txt" in before["inventory"]
    cited.write_text("coupon run 2\n", encoding="utf-8")
    assert run(root)["acceptance"]["evidence_sha256"] != before["evidence_sha256"]


# The ledger


def test_current_qualified_evidence_passes(built: tuple[Path, str]) -> None:
    """test_evidence.py:324 (evidence.py:941)."""
    root, version_sha = built
    write_ledger(root, ledger_entry(root, version_sha))
    found = statuses(run(root))
    assert found[READBACK]["result"] == "pass"
    assert found[READBACK]["sources"] == ["EV-001"]


def test_a_matching_citation_never_hides_a_mismatched_one_on_the_same_path(built: tuple[Path, str]) -> None:
    """#338 r2 P3: the criterion's source names the file's sha256 and the entry's artifacts name another for the
    same path; every claim is compared, so the entry is stale."""
    root, version_sha = built
    cited = root / "design/manufacturing/sources/readback-method.md"
    cited.parent.mkdir(parents=True, exist_ok=True)
    cited.write_text("readback method\n", encoding="utf-8")
    rel = "manufacturing/sources/readback-method.md"
    entry = ledger_entry(root, version_sha)
    entry["artifacts"] = [*entry.get("artifacts", []), {"path": f"design/{rel}", "sha256": "b" * 64}]
    entry["criterion"]["source"] = {
        "kind": "test",
        "reference": "TST",
        "artifact": rel,
        "sha256": sha256(cited),
    }
    write_ledger(root, entry)
    assert statuses(run(root))[READBACK]["result"] == "stale"


@pytest.mark.parametrize("edit", ["removed", "changed"])
@pytest.mark.parametrize("holder", ["criterion", "entry"])
def test_a_file_a_ledger_source_cites_edited_alone_credits_no_pass(
    built: tuple[Path, str], holder: str, edit: str
) -> None:
    """#338 r1 P0: a qualified pass whose report and subject fingerprints are unchanged credits nothing once the
    file its criterion's source, or its own source, cites is removed or changed."""
    root, version_sha = built
    cited = root / "design/manufacturing/sources/readback-method.md"
    cited.parent.mkdir(parents=True, exist_ok=True)
    cited.write_text("readback method\n", encoding="utf-8")
    source = {
        "kind": "test",
        "reference": "TST",
        "artifact": "manufacturing/sources/readback-method.md",
        "sha256": sha256(cited),
    }
    entry = ledger_entry(root, version_sha)
    if holder == "criterion":
        entry["criterion"]["source"] = source
    else:
        entry["source"] = source
    write_ledger(root, entry)
    assert statuses(run(root))[READBACK]["result"] == "pass"
    edit_with_no_record_edit(cited, edit)
    found = statuses(run(root))[READBACK]
    assert found["result"] == "stale"
    assert found["reasons"][0] == f"stale: EV-001 cites {cited.relative_to(root).as_posix()}, which changed"


@pytest.mark.parametrize("result", ["planned", "unknown"])
def test_planned_and_unknown_evidence_never_pass(built: tuple[Path, str], result: str) -> None:
    """test_evidence.py:271 (evidence.py:964)."""
    root, _ = built
    write_ledger(
        root,
        {
            "id": "EV-001",
            "obligation": READBACK,
            "subject": {"PN": "LMP-0001"},
            "level": "cad_valid",
            "result": result,
            "method": "TST",
        },
    )
    assert statuses(run(root))[READBACK]["result"] == result


def test_evidence_of_another_version_is_stale(built: tuple[Path, str]) -> None:
    """test_evidence.py:329 (evidence.py:971)."""
    root, _ = built
    write_ledger(root, ledger_entry(root, "e" * 64))
    assert statuses(run(root))[READBACK]["result"] == "stale"


def test_a_changed_dependency_fingerprint_makes_the_evidence_stale(built: tuple[Path, str]) -> None:
    """test_evidence.py:334 (evidence.py:985, impact.py:568)."""
    root, version_sha = built
    entry = ledger_entry(root, version_sha)
    entry["fingerprints"]["geometry"] = "0" * 64
    write_ledger(root, entry)
    found = statuses(run(root))[READBACK]
    assert found["result"] == "stale"
    assert "geometry" in found["reasons"][0]


def test_evidence_without_its_required_fingerprints_is_unqualified(built: tuple[Path, str]) -> None:
    """test_evidence.py:400 (evidence.py:979, _REQUIRED_DOMAINS)."""
    root, version_sha = built
    entry = ledger_entry(root, version_sha)
    entry["fingerprints"] = {"route": entry["fingerprints"]["route"]}
    write_ledger(root, entry)
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "evidence.unqualified" in codes(result)


def test_cited_bytes_that_changed_make_the_evidence_stale(built: tuple[Path, str]) -> None:
    """test_evidence.py:413 (evidence.py:991)."""
    root, version_sha = built
    write_ledger(root, ledger_entry(root, version_sha))
    (root / "design/docs/readback.txt").write_text("edited\n", encoding="utf-8")
    assert statuses(run(root))[READBACK]["result"] == "stale"


def test_physical_evidence_covers_its_own_subject_only(built: tuple[Path, str]) -> None:
    """test_evidence.py:420 (evidence.py:947)."""
    root, version_sha = built
    write_ledger(root, ledger_entry(root, version_sha, subject={"PN": "LMP-0004"}))
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "evidence.subject" in codes(result)


# Carried check results (spec 007 FR-034 to FR-036)


def carried_check(
    root: Path,
    version_sha: str,
    outcomes: dict[str, str] | None = None,
    level: str | None = None,
    producer: str = "TST producer 1.0",
) -> dict[str, str]:
    """A route check result a seal carried into v1: a packet bound to the build, sealed at its sealed path below
    the root v1 was built under (`sealed_root_of`: `.benchhand/sealed/`, or hw/ for `build_legacy`), with
    `outcomes` (a route pass when None), each shown at `level` when one is given, produced by `producer`.
    Returns the ledger's citation of it: the sealed path and the sha256 of the bundle's manifest (FR-034)."""
    path = f"{sealed_root_of(root)}/checks/v1/route"
    bundle = root / path
    bundle.mkdir(parents=True)
    shown = {ROUTE: "pass"} if outcomes is None else outcomes
    data = packet(root, shown, level=level, producer=producer)
    (bundle / "result.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    return {"path": path, "manifest_sha256": seal_check(bundle, version_manifest_sha256=version_sha)}


def carried_entry(root: Path, version_sha: str, citation: dict[str, str]) -> dict[str, Any]:
    """The readback pass of `ledger_entry`, citing the carried bundle instead of an artifact."""
    entry = ledger_entry(root, version_sha, bundle=citation)
    del entry["artifacts"]
    return entry


def test_a_carried_check_cited_by_its_sealed_path_and_manifest_is_credited(lamp_arm: Path) -> None:
    """FR-034: the ledger cites a carried check as any sealed bundle, and the reader credits it through the
    manifest bytes it read. The row's pass is the one the packet shows (audit bhn-wg954 G6)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    write_ledger(root, carried_entry(root, version_sha, carried_check(root, version_sha, {READBACK: "pass"})))
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "pass"
    assert statuses(result)[READBACK]["sources"] == [f"{SEALED_ROOT}/checks/v1/route", "EV-001"]
    assert "EV-001 cad_valid pass" in statuses(result)[READBACK]["reasons"]
    assert "evidence.result_mismatch" not in codes(result)
    assert "evidence.hash_mismatch" not in codes(result)
    assert f"{SEALED_ROOT}/checks/v1/route/manifest.json" in result["acceptance"]["inventory"]


def test_a_carried_check_cited_with_another_manifest_sha256_is_a_hash_mismatch(
    lamp_arm: Path,
) -> None:
    """FR-034, FR-039: a citation whose manifest sha256 is not the manifest read names another bundle; the
    entry credits nothing and no acceptance digest forms. The bundle's own packet still counts."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = {**carried_check(root, version_sha), "manifest_sha256": "0" * 64}
    write_ledger(root, carried_entry(root, version_sha, citation))
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert finding["pointer"] == "/entries/0"
    assert f"{SEALED_ROOT}/checks/v1/route/manifest.json" in finding["message"]
    assert result["acceptance"]["status"] == "refused"
    assert statuses(result)[ROUTE]["result"] == "pass"


def test_a_carried_check_whose_result_was_edited_under_its_manifest_credits_nothing(
    lamp_arm: Path,
) -> None:
    """A citation that still matches the manifest of a bundle the reader refused as stale credits nothing: the
    ledger refuses it before crediting the row (review delta1 of bhn-8zr4a, P1)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {READBACK: "pass"})
    write_ledger(root, carried_entry(root, version_sha, citation))
    before = statuses(run(root))[READBACK]
    assert (before["result"], "EV-001 cad_valid pass" in before["reasons"]) == ("pass", True)
    result_json = root / citation["path"] / "result.json"
    result_json.write_text(result_json.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "packet.invalid" in codes(result)
    assert "evidence.result_mismatch" not in codes(result)
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert (finding["pointer"], citation["path"] in finding["message"]) == ("/entries/0", True)
    assert result["acceptance"]["status"] == "refused"


def foreign_check(root: Path, version_sha: str) -> dict[str, str]:
    """A route check sealed under v2, the version after the built v1, whose result.json was edited to pass
    after it was sealed, and the ledger's citation of it."""
    path = f"{sealed_root_of(root)}/checks/v2/route"
    bundle = root / path
    bundle.mkdir(parents=True)
    result_json = bundle / "result.json"
    result_json.write_text(json.dumps(packet(root, {ROUTE: "fail"}), indent=1), encoding="utf-8")
    citation = {"path": path, "manifest_sha256": seal_check(bundle, version_manifest_sha256=version_sha)}
    result_json.write_text(json.dumps(packet(root, {ROUTE: "pass"}), indent=1), encoding="utf-8")
    return citation


@pytest.mark.parametrize("cited", ["bundle", "result.json"])
def test_a_citation_of_another_versions_stale_check_bundle_credits_nothing(
    built: tuple[Path, str], cited: str
) -> None:
    """The reader re-hashes only the built version's check bundles, so another version's check bundle, cited by
    its bundle or a file below it, can't be confirmed against its seal: the entry credits nothing, even with an
    approving impact decision (ADR-0026, amendment of 2026-12-16; audit bhn-wg954 G1). A file of a bundle is cited
    in `artifacts`, which names a file inside a sealed bundle (record/common 2.0.0)."""
    root, version_sha = built
    citation = foreign_check(root, version_sha)
    entry = {**carried_entry(root, version_sha, citation), "decisions": [APPROVED]}
    shown = citation["path"]
    if cited == "result.json":
        del entry["bundle"]
        shown = f"{citation['path']}/result.json"
        entry["artifacts"] = [{"path": shown, "sha256": sha256(root / shown)}]
    write_ledger(root, entry)

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "unknown"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert finding["pointer"] == "/entries/0"
    assert finding["message"] == (
        f"EV-001 cites {shown}, a check bundle of v2: only the built v1's check bundles are re-hashed against "
        "their seal"
    )
    assert result["acceptance"] == {
        "status": "refused",
        "reason": f"EV-001 cites {shown}, a check of v2, not the built v1",
    }
    assert version_digest(root, load_record(root), "v1", legacy_record=True).refusal is DigestRefusal.UNFORMED


# A ledger pass citing a check is held to the check's packet (audit bhn-wg954 G6)


def test_a_ledger_pass_citing_a_check_whose_packet_failed_is_refused_as_a_result_mismatch(
    lamp_arm: Path,
) -> None:
    """A row claiming pass for a check whose packet failed it credits nothing and is refused with
    evidence.result_mismatch; the obligation shows the packet's fail."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {READBACK: "fail"})
    write_ledger(root, carried_entry(root, version_sha, citation))

    result = run(root)

    [finding] = [f for f in result["findings"] if f["code"] == "evidence.result_mismatch"]
    assert (finding["pointer"], finding["subject"], finding["severity"]) == ("/entries/0", READBACK, "error")
    assert (
        finding["message"]
        == f"EV-001 claims pass for {READBACK}, but {SEALED_ROOT}/checks/v1/route shows fail"
    )
    assert statuses(result)[READBACK]["result"] == "fail"
    assert "EV-001 claims a pass its check does not show" in statuses(result)[READBACK]["reasons"]


def test_a_ledger_pass_citing_a_check_that_left_the_obligation_unknown_credits_nothing(
    lamp_arm: Path,
) -> None:
    """The packet shows unknown for the obligation, so the row's pass is not credited and the obligation stays
    unknown."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {READBACK: "unknown"})
    write_ledger(root, carried_entry(root, version_sha, citation))

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "unknown"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.result_mismatch"]
    assert (
        finding["message"]
        == f"EV-001 claims pass for {READBACK}, but {SEALED_ROOT}/checks/v1/route shows unknown"
    )


def test_a_ledger_pass_citing_a_check_with_no_outcome_for_its_obligation_credits_nothing(
    lamp_arm: Path,
) -> None:
    """A check whose packet gives the row's obligation no outcome shows no pass for it: the row credits nothing,
    and the packet's own outcomes still count."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {ROUTE: "pass"})
    write_ledger(root, carried_entry(root, version_sha, citation))

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "unknown"
    assert statuses(result)[ROUTE]["result"] == "pass"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.result_mismatch"]
    assert finding["message"] == (
        f"EV-001 claims pass for {READBACK}, but {SEALED_ROOT}/checks/v1/route shows no outcome"
    )


def test_a_ledger_pass_citing_a_check_result_as_an_artifact_is_held_to_its_packet(lamp_arm: Path) -> None:
    """A row citing a file of a check bundle under .benchhand/sealed/ as an artifact cites that check too: a failed
    packet refuses its pass the same way."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {READBACK: "fail"})
    result_json = f"{citation['path']}/result.json"
    artifact = {"path": result_json, "sha256": sha256(root / result_json)}
    write_ledger(root, ledger_entry(root, version_sha, artifacts=[artifact]))

    result = run(root)

    [finding] = [f for f in result["findings"] if f["code"] == "evidence.result_mismatch"]
    assert (finding["pointer"], finding["subject"]) == ("/entries/0", READBACK)
    assert statuses(result)[READBACK]["result"] == "fail"


def test_a_ledger_pass_citing_a_legacy_check_result_as_an_artifact_credits_nothing(lamp_arm: Path) -> None:
    """A row citing a file of a check bundle as an artifact cites that check too. Built at the prototype's hw/, the
    check is one no seal carried: its packet is never read and no sealed manifest holds the file, so the row's pass
    shows nowhere and credits nothing (audit G2, bhn-nshgn).

    A deliberate diagnostic change (review of #622): the row reports `evidence.unsealed_check_file`, the citation
    rule that runs before any credit (ledger.py `_citation`), and no longer `evidence.result_mismatch` with "no packet
    of ... was read". A file no seal holds is the earlier and truer reason, and the row credits nothing either way."""
    root, version_sha = lamp_arm, build_legacy(lamp_arm)
    citation = carried_check(root, version_sha, {READBACK: "fail"})
    result_json = f"{citation['path']}/result.json"
    artifact = {"path": result_json, "sha256": sha256(root / result_json)}
    write_ledger(root, ledger_entry(root, version_sha, artifacts=[artifact]))

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "evidence.result_mismatch" not in codes(result)
    [unsealed] = [f for f in result["findings"] if f["code"] == "evidence.unsealed_check_file"]
    assert (unsealed["severity"], unsealed["pointer"]) == ("error", "/entries/0")
    assert result_json in unsealed["message"]
    [invalid] = [f for f in result["findings"] if f["code"] == "packet.invalid"]
    assert invalid["message"] == (
        "hw/checks/v1/route: the version's manifest doesn't list it as carried, so no seal carried it"
    )


@pytest.mark.parametrize("packet_shows", ["pass", "fail"])
def test_a_file_copied_into_a_check_bundle_after_sealing_earns_no_credit_and_no_digest(
    lamp_arm: Path, packet_shows: str
) -> None:
    """Review r1 of #608, P1: notes.txt copied into the sealed route bundle after sealing, and cited with its correct
    hash as the only artifact of a row. The bundle's manifest doesn't list it, so no seal holds it: the row credits
    nothing, even when the route packet passes the row's obligation, and no acceptance digest forms beside it (a
    bundle is judged by its manifest.json). The version carried the route check, so its packet is read, and its own
    outcome still counts (review of #622, P2)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {READBACK: packet_shows})
    copied = f"{citation['path']}/notes.txt"
    (root / copied).write_text("readback passed\n", encoding="utf-8")
    write_ledger(
        root, ledger_entry(root, version_sha, artifacts=[{"path": copied, "sha256": sha256(root / copied)}])
    )

    result = run(root)

    [finding] = [f for f in result["findings"] if f["code"] == "evidence.unsealed_check_file"]
    assert (finding["severity"], finding["pointer"]) == ("error", "/entries/0")
    assert copied in finding["message"]
    assert "EV-001 cites a check file no seal holds" in statuses(result)[READBACK]["reasons"]
    assert "EV-001 cad_valid pass" not in statuses(result)[READBACK]["reasons"]
    assert "packet.invalid" not in codes(result)
    assert statuses(result)[READBACK]["result"] == packet_shows
    assert statuses(result)[READBACK]["sources"] == [f"{SEALED_ROOT}/checks/v1/route", "EV-001"]
    assert result["acceptance"]["status"] == "refused"
    assert copied not in result["acceptance"].get("inventory", {})
    digest = version_digest(root, load_record(root), "v1", legacy_record=True)
    assert (digest.digest, digest.refusal) == (None, DigestRefusal.UNSEALED)


def test_a_file_its_check_manifest_lists_still_earns_credit_and_a_digest(lamp_arm: Path) -> None:
    """The same row resting on the route bundle's result.json, a member its manifest lists with matching bytes, is
    credited, and the digest forms with it."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {READBACK: "pass"})
    member = f"{citation['path']}/result.json"
    write_ledger(
        root, ledger_entry(root, version_sha, artifacts=[{"path": member, "sha256": sha256(root / member)}])
    )

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "pass"
    assert "evidence.unsealed_check_file" not in codes(result)
    assert member in result["acceptance"]["inventory"]
    assert version_digest(root, load_record(root), "v1", legacy_record=True).refusal is None


def test_a_ledger_pass_citing_a_file_of_no_check_bundle_below_the_checks_folder_credits_nothing(
    built: tuple[Path, str],
) -> None:
    """A file below .benchhand/sealed/checks/ that no check bundle holds shows no outcome the row can be held to, so
    its pass credits nothing. (Another version's check bundle is refused before, by `_foreign_check`.)"""
    root, version_sha = built
    path = f"{SEALED_ROOT}/checks/notes.txt"
    (root / path).parent.mkdir(parents=True)
    (root / path).write_text("readback passed\n", encoding="utf-8")
    write_ledger(
        root, ledger_entry(root, version_sha, artifacts=[{"path": path, "sha256": sha256(root / path)}])
    )

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "unknown"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.result_mismatch"]
    assert finding["message"] == f"EV-001 claims pass for {READBACK}, but no packet of {path} was read"


def route_result(root: Path) -> str:
    """The route check's result.json, below the root v1 was built under (`sealed_root_of`)."""
    return f"{sealed_root_of(root)}/checks/v1/route/result.json"


def cite_check_result(root: Path, entry: dict[str, Any], spelling: str, holder: str = "artifacts") -> None:
    """Make `entry` cite the route check other than by its own sealed files, in its `holder` (artifacts, source or
    criterion): by a link below design/ to the check's result.json (`link`); through a link below design/ to the
    version's checks folder (`folder`); by that path in another case (`case`, skipped on a case-sensitive
    filesystem, where it names no file); or as a folder below design/ whose manifest.json links to the check's,
    cited as the entry's bundle (`manifest`)."""
    result_json = route_result(root)
    digest = sha256(root / result_json)
    if spelling == "manifest":
        folder = root / "design/docs/route-bundle"
        folder.mkdir(parents=True)
        (folder / "manifest.json").symlink_to(
            f"../../../{sealed_root_of(root)}/checks/v1/route/manifest.json"
        )
        del entry["artifacts"]
        entry["bundle"] = {
            "path": "design/docs/route-bundle",
            "manifest_sha256": sha256(folder / "manifest.json"),
        }
        return
    if spelling == "folder":
        (root / "design/docs/checks").symlink_to(
            f"../../{sealed_root_of(root)}/checks/v1", target_is_directory=True
        )
        entry["artifacts"] = [{"path": "design/docs/checks/route/result.json", "sha256": digest}]
        return
    if spelling == "link":
        rel = "manufacturing/sources/route-result.json"
        (root / "design" / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / "design" / rel).symlink_to(f"../../../{result_json}")
    else:
        rel = result_json.replace("/checks/", "/Checks/")
        if not (root / rel).exists():
            pytest.skip("the filesystem is case-sensitive")
    if holder == "artifacts":
        entry["artifacts"] = [{"path": rel if spelling != "link" else f"design/{rel}", "sha256": digest}]
        return
    source = {"kind": "test", "reference": "TST", "artifact": rel, "sha256": digest}
    (entry["criterion"] if holder == "criterion" else entry)["source"] = source


# what a row citing the route check by `cite_check_result` is refused for, after "EV-001 cites "
REFUSED_SPELLING = {
    "link": "design/manufacturing/sources/route-result.json, which goes through a link",
    "folder": "design/docs/checks/route/result.json, which goes through a link",
    "case": f"{SEALED_ROOT}/Checks/v1/route/result.json, which is named by another spelling than its own",
    "manifest": "design/docs/route-bundle/manifest.json, which goes through a link",
}


@pytest.mark.parametrize("stale", [False, True])
@pytest.mark.parametrize(
    ("spelling", "holder"),
    [
        ("link", "artifacts"),
        ("link", "source"),
        ("link", "criterion"),
        ("folder", "artifacts"),
        ("case", "artifacts"),
        ("manifest", "bundle"),
    ],
)
def test_a_ledger_pass_citing_a_check_by_a_link_or_another_spelling_credits_nothing(
    built: tuple[Path, str], spelling: str, holder: str, stale: bool
) -> None:
    """A citation is matched to a check by its own spelling, so one through a link to a file or folder, in another
    case or of a linked manifest is refused with evidence.hash_mismatch, a source's included, whether the check
    passed or went stale (#553; reviews r1, delta1 and delta2 of #562). The check is sealed under
    .benchhand/sealed/."""
    root, version_sha = built
    carried_check(root, version_sha, {READBACK: "pass"})
    if stale:
        result_json = root / route_result(root)
        result_json.write_text(result_json.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    entry = ledger_entry(root, version_sha)
    cite_check_result(root, entry, spelling, holder)
    write_ledger(root, entry)

    result = run(root)

    assert "EV-001 cad_valid pass" not in statuses(result)[READBACK]["reasons"]
    [finding] = [f["message"] for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert finding == f"EV-001 cites {REFUSED_SPELLING[spelling]}, so what it names can't be confirmed"


@pytest.mark.parametrize("linked", ["bundle", "manifest", "member"])
def test_a_check_bundle_holding_a_link_is_stale_and_credits_no_row_citing_it(
    lamp_arm: Path, linked: str
) -> None:
    """Sealing writes only regular files and folders, so a check bundle whose folder, manifest.json or a member it
    lists is a link is stale, though every hash matches: neither its packet nor a row citing it credits a pass."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {READBACK: "pass"})
    bundle = root / citation["path"]
    (bundle / "report.csv").write_text("readback,pass\n", encoding="utf-8")
    citation["manifest_sha256"] = seal_check(bundle, version_manifest_sha256=version_sha)
    link = {"bundle": bundle, "manifest": bundle / "manifest.json", "member": bundle / "report.csv"}[linked]
    target = root / SEALED_ROOT / f"linked-{link.name}"
    shutil.move(link, target)
    link.symlink_to(os.path.relpath(target, link.parent), target_is_directory=linked == "bundle")
    write_ledger(root, carried_entry(root, version_sha, citation))

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "unknown"
    [invalid] = [f["message"] for f in result["findings"] if f["code"] == "packet.invalid"]
    assert invalid == f"{citation['path']}: stale: {link.relative_to(root).as_posix()} goes through a link"
    [refused] = [f["message"] for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert refused == f"EV-001 cites {citation['path']}, whose sealed content can't be confirmed"


@pytest.mark.parametrize("linked", ["symbolic", "hard"])
def test_a_ledger_pass_citing_a_linked_file_of_a_stale_check_credits_nothing(
    built: tuple[Path, str], write_packet: WritePacket, linked: str
) -> None:
    """Review delta2 of #562, P1: route's report.csv is a link to a file of another bundle kind (`symbolic`), or
    hard-linked from the passing check `readback` (`hard`), and route's result.json changes, so collection stops
    before it hashes the report. A row citing route's report is held to route, which its path names, and refused."""
    # A hard link is an accepted P3 gap (ADR-0026): it reads as a file of its own, so a citation of a file hard-linked
    # out of a check, below design/ say, isn't tied to that check. A citation inside a check is tied by its path.
    root, version_sha = built
    citation = carried_check(root, version_sha, {READBACK: "pass"})
    route = root / citation["path"]
    shared = root / SEALED_ROOT / "analysis/v1/shared/report.csv"
    shared.parent.mkdir(parents=True)
    shared.write_text("readback,pass\n", encoding="utf-8")
    if linked == "symbolic":
        (route / "report.csv").symlink_to(os.path.relpath(shared, route))
    else:
        shared.rename(route / "report.csv")
    seal_check(route, version_manifest_sha256=version_sha)
    result_json = route / "result.json"
    result_json.write_text(result_json.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    if linked == "hard":
        (root / SEALED_ROOT / "checks/v1/readback").mkdir()
        os.link(route / "report.csv", root / SEALED_ROOT / "checks/v1/readback/report.csv")
        write_packet(root, "readback", packet(root, {READBACK: "pass"}), version_sha)
    report = f"{citation['path']}/report.csv"
    artifact = {"path": report, "sha256": sha256(root / report)}
    write_ledger(root, ledger_entry(root, version_sha, artifacts=[artifact]))

    result = run(root)

    assert "EV-001 cad_valid pass" not in statuses(result)[READBACK]["reasons"]
    [finding] = [f["message"] for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert finding == f"EV-001 cites {citation['path']}, whose sealed content can't be confirmed"


def case_sensitive(folder: Path) -> bool:
    probe = folder / "case-probe"
    probe.write_text("", encoding="utf-8")
    try:
        return not (folder / "CASE-PROBE").exists()
    finally:
        probe.unlink()


@pytest.mark.parametrize(("upper", "lower"), [("pass", "unknown"), ("unknown", "pass")])
def test_a_ledger_pass_is_held_to_the_check_it_cites_not_one_named_in_another_case(
    lamp_arm: Path, write_packet: WritePacket, upper: str, lower: str
) -> None:
    """On a case-sensitive volume, hw/checks/v1/Route and hw/checks/v1/route are two checks. A row citing `route`
    is held to route's packet alone: neither borrowed from Route's pass nor refused by Route's unknown (review
    delta1 of #562, P1)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("Route", "route"))
    if not case_sensitive(root):
        pytest.skip("the filesystem is case-insensitive")
    write_packet(root, "Route", packet(root, {READBACK: upper}), version_sha)
    citation = carried_check(root, version_sha, {READBACK: lower})
    write_ledger(root, carried_entry(root, version_sha, citation))

    result = run(root)

    found = [f["message"] for f in result["findings"] if f["code"] == "evidence.result_mismatch"]
    shown = (
        [f"EV-001 claims pass for {READBACK}, but {citation['path']} shows unknown"]
        if lower != "pass"
        else []
    )
    assert found == shown
    assert ("EV-001 cad_valid pass" in statuses(result)[READBACK]["reasons"]) == (lower == "pass")


def test_a_ledger_pass_citing_a_check_whose_outcome_went_stale_credits_nothing(
    lamp_arm: Path,
) -> None:
    """The row is held to what the assessment credits the check, not its raw outcome: a packet pass that is stale
    since the build credits no current row's pass, so the obligation stays stale (review r1 of #562, P1)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {READBACK: "pass"})
    model = root / "design/parts/LMP-0001/model.py"
    model.write_text(model.read_text(encoding="utf-8") + "\n# changed\n", encoding="utf-8")
    write_ledger(root, carried_entry(root, version_sha, citation))

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "stale"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.result_mismatch"]
    assert finding["message"] == f"EV-001 claims pass for {READBACK}, but {citation['path']} shows stale"


def test_a_ledger_pass_citing_a_check_outcome_at_another_level_credits_nothing(
    lamp_arm: Path,
) -> None:
    """A packet outcome the packet rules drop, here one shown at another level than its obligation's, credits the
    row's pass nothing (review r1 of #562, P1)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {READBACK: "pass"}, level="process_planned")
    write_ledger(root, carried_entry(root, version_sha, citation))

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "packet.unexpected" in codes(result)
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.result_mismatch"]
    assert finding["message"] == f"EV-001 claims pass for {READBACK}, but {citation['path']} shows no outcome"


def test_a_ledger_pass_citing_a_check_that_targets_no_obligation_adds_no_requirement_pass(
    lamp_arm: Path,
) -> None:
    """A requirement-only row that matches no obligation is refused before it stands in its requirement's facet:
    no obligation ties its pass to an outcome of the check it cites (review r1 of #562, P1)."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {READBACK: "pass"})
    entry = {**carried_entry(root, version_sha, citation), "requirement": "REQ-001"}
    del entry["obligation"]
    write_ledger(root, entry)

    result = run(root)

    assert result["facets"]["REQ-001"]["cad_valid"] == "unknown"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.result_mismatch"]
    assert (finding["pointer"], "subject" in finding) == ("/entries/0", False)
    assert finding["message"] == (
        f"EV-001 claims pass citing {citation['path']}, but targets no obligation its packet could show"
    )


def captured_bundle(root: Path) -> dict[str, str]:
    """A sealed capture bundle of v1 that holds no packet, and the ledger's citation of it."""
    path = f"{SEALED_ROOT}/captures/v1/bench"
    bundle = root / path
    bundle.mkdir(parents=True)
    (bundle / "photo.txt").write_text("bench photo\n", encoding="utf-8")
    return {"path": path, "manifest_sha256": seal(bundle)}


@pytest.mark.parametrize("result", ["planned", "unknown", "waived"])
def test_a_bundle_citation_is_checked_whatever_the_entry_result(built: tuple[Path, str], result: str) -> None:
    """FR-039: the citation is checked before the entry's result is: a planned, unknown or waived entry whose
    bundle manifest reads with another sha256 is a hash mismatch too, credits nothing and forms no digest."""
    root, version_sha = built
    citation = {**captured_bundle(root), "manifest_sha256": "0" * 64}
    if result == "waived":
        entry = {**waived_entry(root, version_sha, ROUTE), "bundle": citation}
    else:
        entry = {**carried_entry(root, version_sha, citation), "result": result}
    write_ledger(root, entry)
    found = run(root)
    [finding] = [f for f in found["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert finding["pointer"] == "/entries/0"
    assert "reads as" in finding["message"]
    assert found["acceptance"]["status"] == "refused"
    if result == "waived":
        assert statuses(found)[ROUTE]["result"] == "unknown"
        assert "waiver" not in statuses(found)[ROUTE]


def test_a_repeated_id_keeps_each_row_its_own_judgement(lamp_arm: Path) -> None:
    """FR-039: the contract allows a repeated id. A mismatched EV-001 followed by a correctly cited EV-001
    leaves the first row refused: the second row's pass doesn't stand for it."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha)
    mismatched = carried_entry(root, version_sha, {**citation, "manifest_sha256": "0" * 64})
    write_ledger(root, mismatched, carried_entry(root, version_sha, citation))
    result = run(root)
    found = [f["pointer"] for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert found == ["/entries/0"]
    assert result["acceptance"]["status"] == "refused"


def test_a_manifest_read_collection_refused_is_never_read_again_for_credit(
    lamp_arm: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FR-039: when packet collection's read of a check manifest is refused, the inventory and the ledger take
    that refusal and never read the manifest again. A second read that would match the citation credits
    nothing. The refusal is forced once here; on disk it needs the path to change between the probe and the
    read."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha)
    manifest = f"{citation['path']}/manifest.json"
    write_ledger(root, carried_entry(root, version_sha, citation))
    real_read = WorkingTree.read
    refused: list[str] = []

    def read(self: WorkingTree, rel: str, cap: int) -> bytes:
        if rel == manifest and not refused:
            refused.append(rel)
            raise PathOutsideRootError(rel)
        return real_read(self, rel, cap)

    monkeypatch.setattr(WorkingTree, "read", read)
    result = run(root)
    assert refused
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert result["acceptance"]["status"] == "refused"


def test_a_check_manifest_that_does_not_parse_credits_nothing_though_its_bytes_match(
    lamp_arm: Path,
) -> None:
    """FR-039: the citation is judged against packet collection's one read of the manifest. A check manifest
    that is no JSON is refused there, so a citation of its raw bytes' sha256 credits nothing."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha)
    manifest = root / citation["path"] / "manifest.json"
    manifest.write_text("{not json", encoding="utf-8")
    write_ledger(root, carried_entry(root, version_sha, {**citation, "manifest_sha256": sha256(manifest)}))
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert "cannot be read" in finding["message"]
    assert result["acceptance"]["status"] == "refused"


def test_a_carried_check_whose_input_fingerprint_changed_is_stale(lamp_arm: Path) -> None:
    """FR-036: a changed model source changes the geometry fingerprint the carried citation recorded."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    write_ledger(root, carried_entry(root, version_sha, carried_check(root, version_sha)))
    model = root / "design/parts/LMP-0001/model.py"
    model.write_text(model.read_text() + "\n# changed\n", encoding="utf-8")
    found = statuses(run(root))[READBACK]
    assert found["result"] == "stale"
    assert "geometry" in found["reasons"][0]


def test_a_staged_check_result_cited_in_prose_earns_no_credit(built: tuple[Path, str]) -> None:
    """FR-035: an entry whose text cites a result in the staging area is `evidence.scratch_path`, though the file
    exists: it earns nothing and no acceptance digest forms. (The ledger's path fields take no `.benchhand/`
    path until spec 003's B9 widens the contract, so the citation is in the entry's note.)"""
    root, version_sha = built
    staged = root / ".benchhand/staging/job-1/checks/route/result.json"
    staged.parent.mkdir(parents=True)
    staged.write_text(json.dumps(packet(root, {ROUTE: "pass"}), indent=1), encoding="utf-8")
    note = "route passed per .benchhand/staging/job-1/checks/route/result.json"
    write_ledger(root, ledger_entry(root, version_sha, note=note))
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.scratch_path"]
    assert ".benchhand/staging/job-1/checks/route/result.json, which is scratch space" in finding["message"]
    assert result["acceptance"]["status"] == "refused"


@pytest.mark.parametrize("producer", ["TST producer 1.0", "TST producer 2.0"])
def test_a_carried_check_is_current_whichever_checker_version_produced_it(
    lamp_arm: Path, producer: str
) -> None:
    """FR-036: staleness comes from the input fingerprints alone. A packet names its checker only by the
    `producer` label, so a checker that changed version is a carried packet with another label over the same
    inputs: it reads current, with the same reason, under either label."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("route",))
    citation = carried_check(root, version_sha, {READBACK: "pass"}, producer=producer)
    write_ledger(root, carried_entry(root, version_sha, citation))
    after = statuses(run(root))[READBACK]
    assert after["result"] == "pass"
    assert after["reasons"] == ["TST", "EV-001 cad_valid pass"]


def sealed_route(root: Path, shows: dict[str, str]) -> tuple[str, str, str]:
    """The route check showing `shows`, staged beside a build and carried into v1 by the host's seal: the sealed path
    the seal answered (spec 003, FR-057), the sha256 of the sealed bundle's manifest, and the sha256 of the staged
    manifest the seal names it by (`staged_manifest_sha256`, its staged identity)."""
    sealed = host_seal(root, {"route": json.dumps(packet(root, shows), indent=1).encode()})
    [carried] = sealed.carried
    assert (carried.subject, carried.sealed_path) == ("route", f"{SEALED_ROOT}/checks/v1/route")
    manifest = sha256(root / carried.sealed_path / "manifest.json")
    return carried.sealed_path, manifest, carried.staged_manifest_sha256


def test_a_carried_check_cited_by_the_sealed_path_the_seal_gave_is_credited(lamp_arm: Path) -> None:
    """FR-034: the host's seal carries the staged route check into v1 and answers its sealed path. The ledger cites
    that path and its sealed manifest's sha256, and the reader credits the row through the bundle it verified."""
    root = lamp_arm
    path, manifest, _ = sealed_route(root, {READBACK: "pass"})
    version_sha = sha256(root / SEALED_ROOT / "versions/v1/manifest.json")
    write_ledger(root, carried_entry(root, version_sha, {"path": path, "manifest_sha256": manifest}))

    result = run(root)

    assert statuses(result)[READBACK]["result"] == "pass"
    assert statuses(result)[READBACK]["sources"] == [".benchhand/sealed/checks/v1/route", "EV-001"]
    assert "EV-001 cad_valid pass" in statuses(result)[READBACK]["reasons"]
    assert result["acceptance"]["status"] == "formed"
    assert ".benchhand/sealed/checks/v1/route/manifest.json" in result["acceptance"]["inventory"]


def test_a_carried_check_cited_by_its_staged_manifest_sha256_is_a_hash_mismatch(lamp_arm: Path) -> None:
    """FR-034: the ledger never cites a carried check's staged identity. The staged manifest's sha256, which the seal
    names the check by, is not the sealed manifest's, so the row credits nothing and no acceptance digest forms.
    The sealed packet's own outcome still counts."""
    root = lamp_arm
    path, manifest, staged = sealed_route(root, {READBACK: "pass"})
    assert staged != manifest
    version_sha = sha256(root / SEALED_ROOT / "versions/v1/manifest.json")
    write_ledger(root, carried_entry(root, version_sha, {"path": path, "manifest_sha256": staged}))

    result = run(root)

    [finding] = [f for f in result["findings"] if f["code"] == "evidence.hash_mismatch"]
    assert finding["message"] == (
        f"EV-001 cites .benchhand/sealed/checks/v1/route/manifest.json with sha256 {staged}, but it reads as "
        f"{manifest}"
    )
    assert statuses(result)[READBACK]["reasons"] == ["TST", "EV-001 cites a bundle manifest does not match"]
    assert statuses(result)[READBACK]["result"] == "pass"
    assert result["acceptance"]["status"] == "refused"


def test_a_staged_check_result_is_no_packet_before_a_seal_carries_it(lamp_arm: Path) -> None:
    """FR-035: a route result the staged-result writer wrote beside a build that no seal took is never read as a
    packet of the built v1, so the obligations it passes stay unknown."""
    root = lamp_arm
    build(root)
    stage_results(
        root, {"route": json.dumps(packet(root, {ROUTE: "pass", READBACK: "pass"}), indent=1).encode()}
    )
    assert (root / ".benchhand/staging/job-1/results/checks/route/result.json").is_file()

    result = run(root)

    assert (statuses(result)[ROUTE]["result"], statuses(result)[READBACK]["result"]) == ("unknown", "unknown")
    assert statuses(result)[ROUTE]["sources"] == []


def test_a_staged_check_result_the_writer_wrote_cited_in_prose_is_scratch(lamp_arm: Path) -> None:
    """FR-035: a ledger entry citing the result.json of a staged check, where the staged-result writer put it, is
    `evidence.scratch_path`: it earns nothing and no acceptance digest forms."""
    root = lamp_arm
    version_sha = build(root)
    stage_results(root, {"route": json.dumps(packet(root, {READBACK: "pass"}), indent=1).encode()})
    note = "readback passed per .benchhand/staging/job-1/results/checks/route/result.json"
    write_ledger(root, ledger_entry(root, version_sha, note=note))

    result = run(root)

    [finding] = [f for f in result["findings"] if f["code"] == "evidence.scratch_path"]
    assert finding["message"] == (
        "EV-001: note cites .benchhand/staging/job-1/results/checks/route/result.json, which is scratch space, not "
        "the record: cite the sealed bundle (bundle.path) or a tracked packet"
    )
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert result["acceptance"]["status"] == "refused"


@pytest.mark.parametrize(
    ("field", "rule"),
    [
        ("bundle", "/entries/0/bundle/path"),
        ("artifacts", "/entries/0/artifacts/0/path"),
    ],
)
def test_a_staged_check_cited_in_a_path_field_refuses_the_ledger(
    lamp_arm: Path, field: str, rule: str
) -> None:
    """FR-035: the ledger's path fields take a sealed path under .benchhand/sealed/ or a design/ path, never a staged
    one (manufacturing-evidence.tsp, common.tsp `file_hash`). A bundle or artifact citing the staging area is
    refused when the record loads, before any assessment could credit it."""
    root = lamp_arm
    version_sha = build(root)
    [folder] = stage_results(
        root, {"route": json.dumps(packet(root, {READBACK: "pass"}), indent=1).encode()}
    ).values()
    staged = {
        "bundle": {"bundle": {"path": folder, "manifest_sha256": sha256(root / folder / "manifest.json")}},
        "artifacts": {
            "artifacts": [{"path": f"{folder}/result.json", "sha256": sha256(root / folder / "result.json")}]
        },
    }[field]
    write_ledger(root, ledger_entry(root, version_sha, **staged))

    with pytest.raises(RecordSchemaError, match=f"{rule}: the value doesn't match the field's rule"):
        run(root)


# Path rules


def scratch_entry(root: Path, manifest_sha: str) -> dict[str, Any]:
    scratch = root / "hw/.cad/objects/readback"
    scratch.parent.mkdir(parents=True)
    scratch.write_text("readback ok\n", encoding="utf-8")
    artifacts = [{"path": "hw/.cad/objects/readback", "sha256": sha256(scratch)}]
    return ledger_entry(root, manifest_sha, artifacts=artifacts)


def test_a_scratch_artifact_earns_no_credit_and_refuses_the_digest(built: tuple[Path, str]) -> None:
    """evidence.py:947-949, evidence_paths.py:135: a correctly hashed file under hw/.cad/ is scratch, not the
    record; the entry is unknown and the acceptance inventory refuses (evidence.py:1292)."""
    root, version_sha = built
    write_ledger(root, scratch_entry(root, version_sha))
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "evidence.scratch_path" in codes(result)
    assert result["acceptance"]["status"] == "refused"


def test_a_managed_artifact_named_only_in_prose_earns_no_credit(built: tuple[Path, str]) -> None:
    """evidence_paths.py:202: prose citing a record result the entry's artifacts do not list."""
    root, version_sha = built
    photo = root / ".benchhand/sealed/captures/v1/bench/photo.png"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"png")
    write_ledger(
        root, ledger_entry(root, version_sha, note="see .benchhand/sealed/captures/v1/bench/photo.png")
    )
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert "evidence.uncited_artifact" in codes(result)
    assert result["acceptance"]["status"] == "refused"


def test_a_citation_missing_from_design_is_not_credited_from_a_stale_authored_copy_under_hw(
    built: tuple[Path, str],
) -> None:
    """FR-005: hw/ is read for sealed history only. A relative citation that design/ doesn't hold is missing, even
    when a prototype copy of an authored file lies tracked under hw/; a sealed bundle under hw/ still resolves."""
    import subprocess

    root, version_sha = built
    stale = root / "hw" / "docs" / "old-report.txt"
    stale.parent.mkdir(parents=True)
    stale.write_text("the prototype's report\n", encoding="utf-8")
    assert not (root / "design" / "docs" / "old-report.txt").exists()
    write_ledger(root, ledger_entry(root, version_sha, note="as docs/old-report.txt states"))
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "design", "hw"], check=True)
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    [finding] = [f for f in result["findings"] if f["code"] == "evidence.scratch_path"]
    assert "docs/old-report.txt, which does not exist" in finding["message"]
    assert result["acceptance"]["status"] == "refused"


def test_a_relative_citation_of_sealed_history_under_hw_still_resolves() -> None:
    """The legacy fallback keeps a sealed bundle under hw/ citable by its path below the record folder."""
    import tempfile

    from benchhand_core.record.evidence.path_judge import GitView, PathJudge
    from benchhand_core.record.evidence.paths import PathQuery

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        sealed = root / "hw" / "checks" / "v1" / "cad" / "result.json"
        sealed.parent.mkdir(parents=True)
        sealed.write_text("{}\n", encoding="utf-8")
        (root / "hw" / "docs").mkdir()
        (root / "hw" / "docs" / "old-report.txt").write_text("stale\n", encoding="utf-8")
        judge = PathJudge(root, GitView(not_worktree=True))
        found = judge.judge(PathQuery("checks/v1/cad/result.json", False))
        assert (found.rel, found.problem, found.managed) == ("hw/checks/v1/cad/result.json", None, True)
        missing = judge.judge(PathQuery("docs/old-report.txt", False))
        assert (missing.rel, missing.problem) == ("docs/old-report.txt", "does not exist")


def test_an_entry_resting_on_a_refused_entry_earns_no_credit(built: tuple[Path, str]) -> None:
    """evidence.py:801-806, evidence_paths.py:238: an entry whose prose names a refused entry is unknown."""
    root, version_sha = built
    refused = scratch_entry(root, version_sha)
    reliant = ledger_entry(root, version_sha, id="EV-002", obligation=ROUTE, note="as EV-001 measured")
    reliant["level"] = "process_planned"
    write_ledger(root, refused, reliant)
    result = run(root)
    assert statuses(result)[ROUTE]["result"] == "unknown"
    assert "EV-002 rests on refused evidence EV-001" in statuses(result)[ROUTE]["reasons"]
    assert "evidence.refused_dependency" in codes(result)


def test_an_untracked_file_of_a_git_project_earns_no_credit(built: tuple[Path, str]) -> None:
    """evidence_paths.py:157: in a git work tree a cited file outside the managed locations must be
    tracked."""
    import subprocess

    root, version_sha = built
    write_ledger(root, ledger_entry(root, version_sha))
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "design/product.yaml"], check=True)
    assert statuses(run(root))[READBACK]["result"] == "unknown"
    subprocess.run(["git", "-C", str(root), "add", "design/docs/readback.txt"], check=True)
    assert statuses(run(root))[READBACK]["result"] == "pass"


def test_a_work_tree_with_no_tracked_files_refuses_unmanaged_citations(built: tuple[Path, str]) -> None:
    """evidence_paths.py:119-159: an empty index is still a work tree, so an existing cited file outside
    the managed locations is refused, and the inventory with it."""
    import subprocess

    root, version_sha = built
    write_ledger(root, ledger_entry(root, version_sha))
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert any("is not tracked by git" in f["message"] for f in result["findings"])
    assert result["acceptance"]["status"] == "refused"


def test_a_project_outside_git_applies_only_the_layout_rules(tmp_path: Path) -> None:
    """A root git confirms is no work tree checks no tracking (evidence_paths.py:117)."""
    from benchhand_core.record.evidence.path_judge import git_view

    assert git_view(tmp_path).not_worktree is True


@pytest.mark.parametrize("failure", ["unreadable index", "no git"])
def test_git_that_cannot_be_read_refuses_unmanaged_citations(
    built: tuple[Path, str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path, failure: str
) -> None:
    """A git read failure is not proof of "no work tree" (the prototype reads it so, evidence_paths.py:
    123-127): an unmanaged citation is refused with its own reason, never let through."""
    import subprocess

    root, version_sha = built
    write_ledger(root, ledger_entry(root, version_sha))
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "design", ".benchhand"], check=True)
    if failure == "unreadable index":
        (root / ".git/index").write_bytes(b"not an index")
    else:
        monkeypatch.setenv("PATH", str(tmp_path / "no-bin"))
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert any("cannot be checked against git" in f["message"] for f in result["findings"])


def test_a_git_that_times_out_is_unavailable_and_refuses_unmanaged_citations(
    built: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """ADR-0026: git runs with a timeout, and one that does not answer counts as unavailable."""
    import subprocess

    from benchhand_core.record.evidence import path_judge

    root, version_sha = built
    write_ledger(root, ledger_entry(root, version_sha))
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "design", ".benchhand"], check=True)
    seen: list[float | None] = []

    def hang(argv: list[str], **kwargs: Any) -> Any:
        seen.append(kwargs.get("timeout"))
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(path_judge.subprocess, "run", hang)
    assert path_judge.git_view(root).unavailable is not None
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert any("cannot be checked against git" in f["message"] for f in result["findings"])
    assert seen and set(seen) == {path_judge.GIT_TIMEOUT_S}


def test_a_path_that_starts_with_a_dash_is_passed_to_git_after_the_double_dash(
    built: tuple[Path, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from benchhand_core.record.evidence import path_judge
    from benchhand_core.record.evidence.paths import PathQuery

    root, _ = built
    (root / "-notes.txt").write_text("notes\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "--", "-notes.txt"], check=True)
    real_run = subprocess.run
    argvs: list[list[str]] = []

    def recording(argv: list[str], **kwargs: Any) -> Any:
        argvs.append(list(argv))
        return real_run(argv, **kwargs)

    monkeypatch.setattr(path_judge.subprocess, "run", recording)
    verdict = path_judge.PathJudge(root, path_judge.git_view(root)).judge(PathQuery("-notes.txt", True))
    assert verdict.problem is None
    [listing] = [argv for argv in argvs if "ls-files" in argv]
    assert listing[listing.index("--") :] == ["--", "-notes.txt"]


@pytest.mark.parametrize("where", ["root", "ancestor"])
@pytest.mark.parametrize("marker_kind", ["empty .git directory", "gitfile naming no repository"])
def test_a_broken_git_marker_is_not_proof_of_no_work_tree(
    built: tuple[Path, str], where: str, marker_kind: str
) -> None:
    """git says "not a git repository" of a root under a .git that does not resolve, as of a root outside
    git: an empty .git directory, which discovery walks past, or (git 2.51 setup.c
    READ_GITFILE_ERR_NOT_A_REPO) a .git file naming a directory that is no repository. Such a .git at the
    root or above it leaves git unavailable, so a correctly hashed, untracked citation is refused instead of
    passing as outside git."""
    from benchhand_core.record.evidence.path_judge import git_view

    root, version_sha = built
    write_ledger(root, ledger_entry(root, version_sha))
    marker = root / ".git" if where == "root" else root.parent / ".git"
    if marker_kind == "empty .git directory":
        marker.mkdir()
    else:
        gone = root.parent / "removed-worktree"
        gone.mkdir()
        marker.write_text(f"gitdir: {gone}\n", encoding="utf-8")
    seen = git_view(root)
    assert seen.not_worktree is False
    assert seen.unavailable is not None
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "unknown"
    assert any("cannot be checked against git" in f["message"] for f in result["findings"])


# Ledger credit: level and subject per target


def require_cad_valid(root: Path) -> str:
    """Give REQ-001 a cad_valid evidence requirement and an approved policy asking cad_valid evidence of it
    for LMP-0001, then rebuild v1; returns the new version manifest sha256."""
    requirements = yaml.safe_load((root / "design/requirements.yaml").read_text(encoding="utf-8"))
    requirements["requirements"][0]["evidence_required"] = ["cad_valid"]
    write_yaml(root / "design/requirements.yaml", requirements)
    product = yaml.safe_load((root / "design/product.yaml").read_text(encoding="utf-8"))
    product["use_case"]["evidence_policy"] = {
        "obligations": [{"requirement": "REQ-001", "subject": {"PN": "LMP-0001"}, "level": "cad_valid"}],
        "decision": APPROVED,
    }
    write_yaml(root / "design/product.yaml", product)
    return build(root)


def requirement_entry(root: Path, manifest_sha: str, subject: dict[str, Any]) -> dict[str, Any]:
    entry = ledger_entry(root, manifest_sha, subject=subject, requirement="REQ-001")
    entry.pop("obligation")
    entry["fingerprints"] = current_fingerprints(root, subject)
    return entry


@pytest.mark.parametrize(
    ("asked", "shown"),
    [
        ({"PN": "LMP-0011", "occurrence": "@ring-base"}, {"PN": "LMP-0011", "occurrence": "@ring-elbow"}),
        (
            {"PN": "LMP-0001", "feature": "seat", "region": "upper"},
            {"PN": "LMP-0001", "feature": "seat", "region": "lower"},
        ),
    ],
)
def test_evidence_of_another_occurrence_or_region_credits_nothing(
    built: tuple[Path, str], asked: dict[str, Any], shown: dict[str, Any]
) -> None:
    """An occurrence or a region is part of where a subject is: evidence of one ring placement, or of one
    region of a feature, never passes the policy obligation of another of the same part."""
    root, _ = built
    product = yaml.safe_load((root / "design/product.yaml").read_text(encoding="utf-8"))
    product["use_case"]["evidence_policy"] = {
        "obligations": [{"subject": asked, "level": "cad_valid"}],
        "decision": APPROVED,
    }
    write_yaml(root / "design/product.yaml", product)
    version_sha = build(root)
    [target] = [i for i in expected(root) if i.startswith("policy.cad_valid@")]
    for subject, result in ((asked, "pass"), (shown, "unknown")):
        entry = ledger_entry(root, version_sha, obligation=target, subject=subject)
        entry["fingerprints"] = current_fingerprints(root, subject)
        write_ledger(root, entry)
        found = run(root)
        assert statuses(found)[target]["result"] == result, subject
    assert "evidence.subject" in codes(found)


def write_policy(root: Path, *subjects: dict[str, Any], carried: tuple[str, ...] = ()) -> str:
    """An approved evidence policy asking cad_valid evidence of each subject; returns the manifest sha256 of v1,
    rebuilt listing the checks `carried` as carried."""
    product = yaml.safe_load((root / "design/product.yaml").read_text(encoding="utf-8"))
    rows = [{"subject": subject, "level": "cad_valid"} for subject in subjects]
    product["use_case"]["evidence_policy"] = {"obligations": rows, "decision": APPROVED}
    write_yaml(root / "design/product.yaml", product)
    return build(root, carried=carried)


@pytest.mark.parametrize(
    ("first", "second", "ids"),
    [
        (
            {"PN": "LMP-0011", "occurrence": "@ring-base"},
            {"PN": "LMP-0011", "occurrence": "@ring-elbow"},
            ("policy.cad_valid@LMP-0011@ring-base", "policy.cad_valid@LMP-0011@ring-elbow"),
        ),
        (
            {"PN": "LMP-0001", "feature": "seat", "region": "upper"},
            {"PN": "LMP-0001", "feature": "seat", "region": "lower"},
            ("policy.cad_valid@LMP-0001#seat:upper", "policy.cad_valid@LMP-0001#seat:lower"),
        ),
    ],
)
def test_policy_rows_at_two_occurrences_or_regions_are_two_obligations(
    built: tuple[Path, str], first: dict[str, Any], second: dict[str, Any], ids: tuple[str, str]
) -> None:
    """Two policy rows on one part at different occurrences or regions are two obligations: evidence of
    the first passes it and leaves the second unknown. The prototype's anchor leaves both out
    (manufacturing_intent.py:2621), so it keeps the first row and drops the second."""
    root, _ = built
    version_sha = write_policy(root, first, second)
    assert {i for i in expected(root) if i.startswith("policy.cad_valid@")} == set(ids)
    entry = ledger_entry(root, version_sha, obligation=ids[0], subject=first)
    entry["fingerprints"] = current_fingerprints(root, first)
    write_ledger(root, entry)
    found = statuses(run(root))
    assert found[ids[0]]["result"] == "pass"
    assert found[ids[1]]["result"] == "unknown"


def test_an_obligation_id_naming_two_checks_credits_neither(built: tuple[Path, str]) -> None:
    """Policy rows whose subjects differ only in the requirements they serve share one id. Each check under
    it stays unknown with no credit, and a finding names the collision."""
    root, _ = built
    first = {"PN": "LMP-0001", "requirements": ["REQ-001"]}
    second = {"PN": "LMP-0001", "requirements": ["REQ-002"]}
    version_sha = write_policy(root, first, second)
    target = "policy.cad_valid@LMP-0001"
    entry = ledger_entry(root, version_sha, obligation=target, subject=first)
    entry["fingerprints"] = current_fingerprints(root, first)
    write_ledger(root, entry)
    result = run(root)
    colliding = [s for s in result["statuses"] if s["obligation"]["id"] == target]
    assert [s["obligation"]["subject"] for s in colliding] == [first, second]
    assert [s["result"] for s in colliding] == ["unknown", "unknown"]
    [finding] = [f for f in result["findings"] if f["code"] == "obligation.id_collision"]
    assert finding["subject"] == target


# A part anchor, read back by the grammar of common.tsp obligation_id.
PART_ANCHOR = re.compile(
    r"^(?P<PN>[A-Z]{2,5}-[0-9]{4})(?P<occurrence>@[a-z][a-z0-9_-]*)?(?:\.(?P<component>[a-z][a-z0-9_]*))?"
    r"(?:/(?P<operation>[a-z][a-z0-9_]*))?(?:#(?P<feature>[a-z][a-z0-9_]*)(?::(?P<region>[a-z][a-z0-9_]*))?)?$"
)


def part_subjects() -> list[dict[str, str]]:
    """Every combination of a part subject's optional segments, a region only with its feature."""
    values = {"occurrence": "@ring-base_2", "component": "hub", "operation": "print", "feature": "seat"}
    found = []
    for present in itertools.product((False, True), repeat=len(values)):
        chosen = {k: v for (k, v), on in zip(values.items(), present, strict=True) if on}
        subject = {"PN": "LMP-0011"} | chosen
        found.append(subject)
        if "feature" in subject:
            found.append(subject | {"region": "upper"})
    return found


@pytest.mark.parametrize("subject", part_subjects(), ids=lambda s: "+".join(s))
def test_a_part_anchor_reads_back_as_its_subject(subject: dict[str, str]) -> None:
    """No anchor segment's characters include a later delimiter, so the obligation id of each combination
    of a part's occurrence, component, operation, feature and region reads back as its subject."""
    from benchhand_contracts.models.record.common_schema import Obligation
    from benchhand_core.record.evidence.obligations import obligation_anchor

    anchor = obligation_anchor(subject)
    parsed = PART_ANCHOR.match(anchor)
    assert parsed is not None, anchor
    assert {k: v for k, v in parsed.groupdict().items() if v} == subject
    data = {"family": "policy.cad_valid", "subject": subject, "level": "cad_valid", "stage": "layout"}
    Obligation.model_validate(data | {"id": f"policy.cad_valid@{anchor}", "basis": "TST"})


@pytest.mark.parametrize("key", ["occurrence", "component", "operation", "feature", "region"])
def test_a_subject_name_holding_an_anchor_delimiter_is_refused(key: str) -> None:
    """A name holding a later delimiter would read back as another subject; the subject refuses it."""
    from benchhand_contracts.models.record.common_schema import Obligation
    from benchhand_core.record.evidence.obligations import obligation_anchor
    from pydantic import ValidationError

    subject = {"PN": "LMP-0011", "feature": "seat"} | {key: "@ring.base" if key == "occurrence" else "a:b"}
    data = {"family": "policy.cad_valid", "subject": subject, "level": "cad_valid", "stage": "layout"}
    ident = f"policy.cad_valid@{obligation_anchor(subject)}"
    with pytest.raises(ValidationError):
        Obligation.model_validate(data | {"id": ident, "basis": "TST"})


def test_a_policy_row_with_a_region_but_no_feature_is_refused(built: tuple[Path, str]) -> None:
    """The anchor writes a region only after its feature, so a region without one would vanish from the id.
    The record refuses such a subject (common.tsp subject dependentRequired) before any id is made."""
    root, _ = built
    write_policy(root, {"PN": "LMP-0001", "region": "upper"})
    with pytest.raises(RecordSchemaError, match="'feature' is a dependency of 'region'"):
        load_record(root)


def test_an_entry_at_another_level_credits_nothing(built: tuple[Path, str]) -> None:
    """Levels are independent facets: a cad_valid entry never passes a physically_validated obligation (a
    prototype gap, evidence.py:932-951)."""
    root, version_sha = built
    subject = {"PN": "LMP-0001", "operation": "print"}
    entry = ledger_entry(root, version_sha, obligation=TRIAL, subject=subject)
    entry["fingerprints"] = current_fingerprints(root, subject)
    write_ledger(root, entry)
    result = run(root)
    assert statuses(result)[TRIAL]["result"] == "unknown"
    assert "evidence.level" in codes(result)


def test_an_inferred_target_is_credited_only_at_its_own_location(built: tuple[Path, str]) -> None:
    """An entry for a requirement credits the requirement and policy obligations at its level only where its
    subject is the target's subject (a prototype gap, evidence.py:932-939)."""
    root, _ = built
    version_sha = require_cad_valid(root)
    write_ledger(root, requirement_entry(root, version_sha, {"PN": "LMP-0001"}))
    found = statuses(run(root))
    assert found["policy.cad_valid@LMP-0001"]["result"] == "pass"
    assert found["requirement.cad_valid@REQ-001"]["result"] == "unknown"
    write_ledger(root, requirement_entry(root, version_sha, {"PN": "LMP-0004"}))
    assert statuses(run(root))["policy.cad_valid@LMP-0001"]["result"] == "unknown"
    write_ledger(root, requirement_entry(root, version_sha, {"product": True}))
    assert statuses(run(root))["requirement.cad_valid@REQ-001"]["result"] == "pass"


def test_physical_evidence_without_its_test_credits_nothing(built: tuple[Path, str]) -> None:
    """A physically_validated pass needs the physical test fields the contract requires
    (manufacturing-evidence.tsp `physical`); an entry read leniently without them credits nothing."""
    from benchhand_core.record.evidence.ledger import EntryContext, EntryJudgement, credit

    root, _ = built
    record = load_record(root)
    expected_by_id = {o.id: o for o in required_checks(view(record)).obligations}
    placed, _ = inventory(record.assembly, record.parts)
    ctx = EntryContext(
        view(record),
        placed,
        expected_by_id,
        read_built_version(root, record, "v1", shipped_guidelines=None, legacy_record=True),
        TODAY,
        {},
    )
    entry = {"id": "EV-001", "obligation": TRIAL, "subject": {"PN": "LMP-0001", "operation": "print"}}
    entry |= {"level": "physically_validated", "result": "pass", "physical": {"specimen": "coupon 1"}}
    given = credit(entry, 0, EntryJudgement("pass", ("EV-001 pass",)), expected_by_id[TRIAL], ctx)
    assert given.result == "unknown"
    assert [f.code for f in given.findings] == ["evidence.physical_fields"]


# Route coverage


def test_an_unrecognised_route_kind_stays_unknown(lamp_arm: Path, write_packet: WritePacket) -> None:
    """contracts/record/common.tsp route_kind: a kind with no check contract reports its coverage as
    unknown, whatever a sealed packet or the ledger shows (the prototype accepts either pass)."""
    part = lamp_arm / "design/parts/LMP-0001/part.yaml"
    text = part.read_text(encoding="utf-8")
    part.write_text(text.replace("kind: drilling", "kind: boring"), encoding="utf-8")
    version_sha = build(lamp_arm, carried=("process",))
    coverage = "process.boring.coverage@LMP-0001/finish_holes"
    write_packet(lamp_arm, "process", packet(lamp_arm, {coverage: "pass"}), version_sha)
    entry = ledger_entry(lamp_arm, version_sha, obligation=coverage, level="process_planned")
    entry["subject"] = {"PN": "LMP-0001", "operation": "finish_holes"}
    entry["fingerprints"] = current_fingerprints(lamp_arm, entry["subject"])
    write_ledger(lamp_arm, entry)
    result = run(lamp_arm)
    assert statuses(result)[coverage]["result"] == "unknown"
    assert "evidence.uncovered_route" in codes(result)
    unexpected = [f["message"] for f in result["findings"] if f["code"] == "packet.unexpected"]
    assert any("no check contract" in message for message in unexpected)


@pytest.mark.parametrize("result", ["waived", "planned"])
def test_an_unrecognised_route_kind_is_neither_waived_nor_planned(lamp_arm: Path, result: str) -> None:
    """common.tsp route_kind: the final status of a coverage obligation with no check contract is unknown,
    whatever the evidence, also an approved waiver or a planned entry."""
    part = lamp_arm / "design/parts/LMP-0001/part.yaml"
    part.write_text(
        part.read_text(encoding="utf-8").replace("kind: drilling", "kind: boring"), encoding="utf-8"
    )
    version_sha = build(lamp_arm)
    coverage = "process.boring.coverage@LMP-0001/finish_holes"
    subject = {"PN": "LMP-0001", "operation": "finish_holes"}
    if result == "waived":
        entry = waived_entry(lamp_arm, version_sha, coverage, subject=subject)
        entry["subject"] = subject
    else:
        entry = ledger_entry(
            lamp_arm, version_sha, obligation=coverage, level="process_planned", subject=subject
        )
        entry["result"] = "planned"
        entry["fingerprints"] = current_fingerprints(lamp_arm, subject)
    write_ledger(lamp_arm, entry)
    found = statuses(run(lamp_arm))[coverage]
    assert found["result"] == "unknown"
    assert "waiver" not in found
    assert any("no check contract" in reason for reason in found["reasons"])


# Joint temperatures


DATASHEET = {
    "kind": "datasheet",
    "reference": "TST",
    "url": "https://example.org/tst",
    "accessed": "2026-05-01",
}


def heat_set_temperature_reason(lamp_arm: Path, temperature: dict[str, Any], limit: dict[str, Any]) -> str:
    """The reason assembly.joint@op:heat_set_base_bushing shows with this use-case temperature and a
    sourced PETG service temperature limit."""
    from benchhand_core.record.evidence.assess import _part_of as part_of
    from benchhand_core.record.evidence.joints import joint_results

    record = view(load_record(lamp_arm))
    use_case = record.use_case
    environment = {**use_case["environment"], "temperature": {"status": "known", "value": temperature}}
    known = {"status": "known", "value": limit, "basis": "measured", "sources": [DATASHEET]}
    petg = {**record.materials["petg"], "properties": [{"name": "max_service_temperature", "value": known}]}
    record = replace(
        record,
        product={**record.product, "use_case": {**use_case, "environment": environment}},
        materials={**record.materials, "petg": petg},
    )
    placed, _ = inventory(load_record(lamp_arm).assembly, load_record(lamp_arm).parts)
    return joint_results(record, part_of(placed))[JOINT].reason


@pytest.mark.parametrize(
    ("temperature", "limit", "shown"),
    [
        ({"value": 40, "units": "deg_C"}, {"value": 60, "units": "deg_C"}, None),
        ({"value": 70, "units": "deg_C"}, {"value": 60, "units": "deg_C"}, "above the host"),
        ({"value": 40, "units": "mm"}, {"value": 60, "units": "deg_C"}, "use-case temperature is unknown"),
        ({"lower": 50, "upper": 10, "units": "deg_C"}, {"value": 60, "units": "deg_C"}, "is unknown"),
        ({"value": 40, "units": "deg_C"}, {"value": 60, "units": "mm"}, "is no valid temperature"),
    ],
)
def test_a_joint_temperature_needs_a_valid_temperature(
    lamp_arm: Path, temperature: dict[str, Any], limit: dict[str, Any], shown: str | None
) -> None:
    """assembly_operations.py:752, with manufacturing_intent.py:1326-1355 and 1549-1557: a use-case
    temperature or host limit whose unit is not a temperature, or an interval with reversed ends, makes the
    joint unknown; it never judges the joint."""
    reason = heat_set_temperature_reason(lamp_arm, temperature, limit)
    if shown is None:
        assert "temperature" not in reason
    else:
        assert shown in reason


# Product exports (spec 006 FR-049)

PRODUCT_EXPORTS = "cad.product_exports@product"
# The family a producer of the product-exports verdict records fingerprints for: its export projection.
EXPORT_FAMILY = "cad.product_exports"
MOVED = ("translation_mm: [0, 0, 21.495]", "translation_mm: [5, 0, 21.495]")


def move_ring_base(root: Path) -> None:
    """Move one placed occurrence (ring-base of LMP-0011) 5 mm along x, touching no part or interface."""
    assembly = root / "design/assembly.yaml"
    text = assembly.read_text(encoding="utf-8")
    assert MOVED[0] in text
    assembly.write_text(text.replace(*MOVED), encoding="utf-8")


def test_the_product_owes_its_product_exports_at_release(lamp_arm: Path) -> None:
    """Ported from prototype #337 (merge 2e840b64) skills/cad-record/tests/test_manufacturing_intent.py
    test_a_catalogue_only_product_owes_its_product_exports: the product-level cad.product_exports row, level
    cad_valid, family and subject as there. Stage differs: #337 has `layout`; spec 006 governs with `release`
    (data-model.md "Evidence rows", FR-049). No Phase 2 producer decides it, so its status stays open."""
    owed = expected(lamp_arm)[PRODUCT_EXPORTS]
    assert (owed["family"], owed["subject"], owed["level"], owed["stage"]) == (
        "cad.product_exports",
        {"product": True},
        "cad_valid",
        "release",
    )


def test_the_product_exports_stay_open_without_a_producer(built: tuple[Path, str]) -> None:
    """Spec 006 FR-049, research R17: no Phase 2 producer decides cad.product_exports, so its status is
    open (unknown), never a pass."""
    root, _ = built
    assert statuses(run(root))[PRODUCT_EXPORTS]["result"] == "unknown"


def test_moving_a_product_occurrence_stales_the_product_exports(built: tuple[Path, str]) -> None:
    """Ported from prototype #337 (merge 2e840b64) skills/cad-record/tests/test_impact.py
    test_moving_a_delivered_occurrence_stales_the_product_exports: a placement-only edit leaves the verdict
    stale in its `occurrences` domain, though no part's model or interface changed (geometry stays)."""
    root, version_sha = built
    subject = {"product": True}
    before = current_fingerprints(root, subject, family=EXPORT_FAMILY)
    entry = ledger_entry(
        root,
        version_sha,
        obligation=PRODUCT_EXPORTS,
        subject=subject,
        fingerprints=before,
    )
    move_ring_base(root)
    after = current_fingerprints(root, subject, family=EXPORT_FAMILY)
    changed = {d for d in before if before[d] != after[d]}
    assert "occurrences" in changed
    assert "geometry" not in changed
    write_ledger(root, entry)
    found = statuses(run(root))[PRODUCT_EXPORTS]
    assert found["result"] == "stale"
    assert "occurrences" in found["reasons"][0]


def edit_assembly(root: Path, edit: Any) -> None:
    """Load hw/assembly.yaml, apply `edit` to the parsed data and write it back."""
    path = root / "design/assembly.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    edit(data)
    write_yaml(path, data)


def test_an_instructions_edit_leaves_the_product_exports_fresh(built: tuple[Path, str]) -> None:
    """Spec 006 FR-027: a change to a step's `instructions` makes only the build guide and the assembly sheets
    stale; no check's fingerprint domain changes, so a recorded cad.product_exports verdict stays fresh."""
    root, version_sha = built
    subject = {"product": True}
    before = current_fingerprints(root, subject, family=EXPORT_FAMILY)
    write_ledger(
        root,
        ledger_entry(root, version_sha, obligation=PRODUCT_EXPORTS, subject=subject, fingerprints=before),
    )
    edit_assembly(root, lambda data: data["operations"][0].update(instructions=["Seat the bushing flush."]))
    assert current_fingerprints(root, subject, family=EXPORT_FAMILY) == before
    assert statuses(run(root))[PRODUCT_EXPORTS]["result"] != "stale"


def test_editing_a_profile_named_instructions_stales_the_product_exports(built: tuple[Path, str]) -> None:
    """Spec 006 FR-027, review round 2: only an assembly operation's `instructions` field is display text. A
    profile may be named `instructions` (^[a-z][a-z0-9_-]*$), and editing it must still stale the row."""
    root, version_sha = built
    profile = {
        "input_unit": "deg",
        "output_unit": "mm",
        "period_deg": 360,
        "interpolation": "linear",
        "samples": [[0, 0], [180, 1]],
    }
    edit_assembly(root, lambda data: data.update(profiles={"instructions": profile}))
    subject = {"product": True}
    before = current_fingerprints(root, subject, family=EXPORT_FAMILY)
    write_ledger(
        root,
        ledger_entry(root, version_sha, obligation=PRODUCT_EXPORTS, subject=subject, fingerprints=before),
    )
    edit_assembly(root, lambda data: data["profiles"]["instructions"]["samples"].__setitem__(1, [180, 2]))
    assert current_fingerprints(root, subject, family=EXPORT_FAMILY) != before
    assert statuses(run(root))[PRODUCT_EXPORTS]["result"] == "stale"


def test_moving_a_context_or_tooling_occurrence_stales_the_product_exports(built: tuple[Path, str]) -> None:
    """Intentional, stated limit (spec 006 FR-027, review round 1): the product row's `occurrences` value
    covers every occurrence, not only product ones, so moving a tooling placement stales it too. That fails
    toward stale; role-aware narrowing is later work."""
    root, version_sha = built
    edit_assembly(root, lambda data: data["occurrences"][2].update(role="tooling"))
    subject = {"product": True}
    before = current_fingerprints(root, subject, family=EXPORT_FAMILY)
    write_ledger(
        root,
        ledger_entry(root, version_sha, obligation=PRODUCT_EXPORTS, subject=subject, fingerprints=before),
    )
    edit_assembly(
        root, lambda data: data["occurrences"][2]["placement"].update(translation_mm=[361, -8.505, 40])
    )
    assert current_fingerprints(root, subject, family=EXPORT_FAMILY)["occurrences"] != before["occurrences"]
    assert statuses(run(root))[PRODUCT_EXPORTS]["result"] == "stale"


# Waivers


def test_a_valid_waiver_stays_waived_never_pass(built: tuple[Path, str]) -> None:
    """test_evidence.py:446 (evidence.py:351, 262)."""
    root, version_sha = built
    write_ledger(root, waived_entry(root, version_sha, ROUTE))
    found = statuses(run(root))[ROUTE]
    assert found["result"] == "waived"
    assert found["waiver"]["decision"] == APPROVED


@pytest.mark.parametrize(
    ("fields", "code"),
    [
        ({"decision": "DR-999"}, "waiver.unapproved"),
        ({"decision": "DR-003"}, "waiver.unapproved"),
        ({"valid_until": "2026-05-31"}, "waiver.expired"),
        ({"subject": {"PN": "LMP-0004"}}, "waiver.scope"),
        ({"obligation": READBACK}, "waiver.scope"),
    ],
)
def test_an_unapproved_expired_or_misscoped_waiver_counts_as_nothing(
    built: tuple[Path, str], fields: dict[str, Any], code: str
) -> None:
    """test_evidence.py:453 (evidence.py:351-372): DR-003 exists but does not approve."""
    root, version_sha = built
    write_ledger(root, waived_entry(root, version_sha, ROUTE, **fields))
    result = run(root)
    assert statuses(result)[ROUTE]["result"] == "unknown"
    assert code in codes(result)


def test_a_waiver_is_judged_against_the_injected_today(built: tuple[Path, str]) -> None:
    """evidence.py:357: valid_until against `today`, never the clock."""
    root, version_sha = built
    write_ledger(root, waived_entry(root, version_sha, ROUTE, valid_until="2026-06-01"))
    assert statuses(run(root, today=date(2026, 6, 1)))[ROUTE]["result"] == "waived"
    assert statuses(run(root, today=date(2026, 6, 2)))[ROUTE]["result"] == "unknown"


def test_geometry_integrity_cannot_be_waived(lamp_arm: Path, write_packet: WritePacket) -> None:
    """test_evidence.py:470 (evidence.py:362): a cad.* failure stands under any waiver."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    write_packet(root, "cad", packet(root, {READBACK: "fail"}), version_sha)
    write_ledger(root, waived_entry(root, version_sha, READBACK))
    result = run(root)
    assert statuses(result)[READBACK]["result"] == "fail"
    assert "waiver.forbidden" in codes(result)


@pytest.mark.parametrize(
    "requirement",
    [
        {"waiver_policy": "forbidden"},
        {"risk": {"severity": "critical", "consequence": "TST"}},
    ],
)
def test_a_governing_requirement_cannot_be_waived(lamp_arm: Path, requirement: dict[str, Any]) -> None:
    """test_evidence.py:470 (evidence.py:340-372, `_requirement_problem`)."""
    from benchhand_core.record.evidence.waivers import WaiverScope, waiver_problem

    record = view(load_record(lamp_arm))
    governing = {"id": "REQ-901", "priority": "must", **requirement}
    record = replace(record, requirements={**record.requirements, "REQ-901": governing})
    scope = WaiverScope(
        subject={"PN": "LMP-0001"},
        obligation=ROUTE,
        family="route.consistency",
        obligation_requirements=("REQ-901",),
    )
    problem = waiver_problem(waiver(), scope, record, TODAY)
    assert problem is not None and problem.code == "waiver.forbidden"


def test_a_mandatory_requirement_of_a_safety_critical_use_case_cannot_be_waived(lamp_arm: Path) -> None:
    """evidence.py:369: under a safety_critical service class a must requirement governs."""
    from benchhand_core.record.evidence.waivers import WaiverScope, waiver_problem

    record = view(load_record(lamp_arm))
    use_case = {**record.use_case, "service_class": {"status": "known", "value": "safety_critical"}}
    record = replace(
        record,
        product={**record.product, "use_case": use_case},
        requirements={**record.requirements, "REQ-901": {"id": "REQ-901", "priority": "must"}},
    )
    scope = WaiverScope(
        subject={"PN": "LMP-0001"},
        obligation=ROUTE,
        family="route.consistency",
        obligation_requirements=("REQ-901",),
    )
    assert waiver_problem(waiver(), scope, record, TODAY).code == "waiver.forbidden"  # type: ignore[union-attr]
    critical = WaiverScope(subject={"PN": "LMP-0001"}, critical=True)
    assert waiver_problem(waiver(), critical, record, TODAY).code == "waiver.forbidden"  # type: ignore[union-attr]


def test_a_waiver_checks_the_requirements_of_its_target(built: tuple[Path, str]) -> None:
    """evidence.py:340-348: the requirements that govern a waived target come from the obligation's subject,
    not the entry's. A policy obligation for LMP-0001 under REQ-002, which forbids waivers, stays unwaived
    when the waiving entry names the part alone."""
    root, _ = built
    requirements = yaml.safe_load((root / "design/requirements.yaml").read_text(encoding="utf-8"))
    requirements["requirements"][1]["waiver_policy"] = "forbidden"
    write_yaml(root / "design/requirements.yaml", requirements)
    product = yaml.safe_load((root / "design/product.yaml").read_text(encoding="utf-8"))
    policy_subject = {"PN": "LMP-0001", "requirements": ["REQ-002"]}
    product["use_case"]["evidence_policy"] = {
        "obligations": [{"subject": policy_subject, "level": "process_planned"}],
        "decision": APPROVED,
    }
    write_yaml(root / "design/product.yaml", product)
    version_sha = build(root)
    target = "policy.process_planned@LMP-0001"
    write_ledger(root, waived_entry(root, version_sha, target))
    result = run(root)
    assert statuses(result)[target]["result"] == "unknown"
    assert "waiver.forbidden" in codes(result)


# Facets and the acceptance digest


def test_levels_are_independent_facets(lamp_arm: Path, write_packet: WritePacket) -> None:
    """evidence.py:1047: each level is its own facet; a cad_valid pass shows nothing at another level."""
    root, version_sha = lamp_arm, build(lamp_arm, carried=("cad",))
    write_packet(root, "cad", packet(root, {READBACK: "pass", ROUTE: "fail"}), version_sha)
    facet = run(root)["facets"]["LMP-0001"]
    assert facet["process_planned"] == "fail"
    assert facet["simulation_supported"] == "not_required"
    assert facet["physically_validated"] == "unknown"


def test_a_verification_csv_pass_is_not_evidence(built: tuple[Path, str]) -> None:
    """test_evidence.py:285 (evidence.py:1069): REQ-001 stated pass with no evidence behind it."""
    root, _ = built
    csv = root / "design/verification.csv"
    rows = csv.read_text(encoding="utf-8").splitlines()
    rows[1] = rows[1].replace(",planned,", ",pass,")
    csv.write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert "evidence.csv_unsupported" in codes(run(root))


def test_the_acceptance_digest_covers_the_ledger_and_its_citations(built: tuple[Path, str]) -> None:
    """evidence.py:1283-1323: the ledger, cited artifacts and sources are inventoried; a byte change of any
    changes evidence_sha256."""
    root, version_sha = built
    write_ledger(root, ledger_entry(root, version_sha))
    first = run(root)["acceptance"]
    assert first["status"] == "formed"
    assert {"design/manufacturing/evidence.yaml", "design/docs/readback.txt"} <= set(first["inventory"])
    (root / "design/docs/readback.txt").write_text("edited\n", encoding="utf-8")
    assert run(root)["acceptance"]["evidence_sha256"] != first["evidence_sha256"]


SOURCES = "design/manufacturing/sources"


@pytest.fixture
def surrogate_listing(monkeypatch: pytest.MonkeyPatch) -> Any:
    """A listing seam for names a file system will not hold: a POSIX file system decodes a name that is no
    strict UTF-8 to a lone surrogate, and macOS refuses to create that, or a U+FDD0 name. Returns what the
    sources walk lists extra: `names` and `folders` in the folder `parent` names (the sources folder itself
    when it is empty; else a folder of that name below it, which the real folder does not hold)."""
    real_walk = os.walk
    extra: dict[str, Any] = {"names": [], "folders": [], "parent": ""}

    def walk(top: Any, *args: Any, **kwargs: Any) -> Any:
        for directory, folders, names in real_walk(top, *args, **kwargs):
            if not Path(directory).as_posix().endswith(SOURCES):
                yield directory, folders, names
            elif not extra["parent"]:
                yield directory, [*folders, *extra["folders"]], [*names, *extra["names"]]
            else:
                listed = [*folders, extra["parent"]]
                yield directory, listed, names
                if extra["parent"] in listed:
                    yield f"{directory}/{extra['parent']}", list(extra["folders"]), list(extra["names"])

    monkeypatch.setattr(os, "walk", walk)
    return extra


UNSAFE_NAME_REASON = "A source file or folder has a name that is not valid UTF-8; rename it."


@pytest.mark.parametrize("parent", ["", "folder-\ufdd0"])
@pytest.mark.parametrize("kind", ["names", "folders"])
def test_a_source_name_that_is_no_strict_utf8_refuses_the_acceptance_digest_on_both_paths(
    built: tuple[Path, str], surrogate_listing: dict[str, Any], kind: str, parent: str
) -> None:
    """bhn-xot0: assess() refuses the acceptance, and version_digest refuses, instead of assess() raising
    while version_digest refuses; the refusal is the one fixed text, with no part of the file name or of the
    parent folder (a U+FDD0 folder name is no I-JSON either)."""
    root, _ = built
    (root / SOURCES).mkdir(parents=True, exist_ok=True)
    (root / SOURCES / "datasheet.pdf").write_bytes(b"datasheet")
    surrogate_listing["parent"] = parent
    surrogate_listing[kind].append("secret-\udcff.pdf")
    acceptance = run(root)["acceptance"]
    assert acceptance["status"] == "refused"
    assert acceptance["reason"] == UNSAFE_NAME_REASON
    assert version_digest(root, load_record(root), "v1", legacy_record=True).refusal is DigestRefusal.UNFORMED
