# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The recheck stamp, run with real git in temporary repositories (spec 013 B6: FR-032, FR-033, FR-045, FR-047,
FR-048, FR-061, FR-062, FR-064, FR-071 to FR-073, FR-079).

The project is a synthetic rebuild of the prototype's ``fixtures/verify-project``
(reference/skills/cad-recheck/tests): a converted record_version 3 record whose stage advanced to ``detail``, with
the approved ``parts`` gate decision of that advance beside it. The packet is a fixture evidence assessment, the
published example of ``record/evidence-assessment``, that the decision approved by its digest; each FR-033 case
changes one field of it. The stamp cases of ``test_recheck.py`` are ported here, and every refusal asserts that
no stamp was written."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import EvidenceAssessment, Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.record.evidence_assessment_schema import AcceptedRow
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.env.probe import ProbeLimits, ProbeResult
from benchhand_core.env.probe import run_probe as real_run_probe
from benchhand_core.middleware import (
    CallContext,
    CallState,
    ChainSlots,
    Envelope,
    JobServicePort,
    NoJobService,
    OneShotSession,
    ProjectSession,
    Surface,
    ToolBody,
    ToolRegistry,
    build_chain,
)
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.registry import REGISTRY_FOLDER
from benchhand_core.recheck import git as recheck_git
from benchhand_core.recheck import limits
from benchhand_core.recheck import stamp as recheck_stamp
from benchhand_core.recheck.git import GIT_UNAVAILABLE, READ_LIMIT, SNAPSHOT_MOVED, SNAPSHOT_UNAVAILABLE
from benchhand_core.recheck.stamp import (
    DECISION_NOT_STAGED,
    PACKET_REFUSED,
    STAMP_PATH,
    STRAY_FILE,
    PinnedRecord,
    RecheckStamp,
    assessment_sha256,
    stamp,
)
from benchhand_core.record import documents
from benchhand_core.record import store as record_store
from benchhand_core.record.store import save_decision
from benchhand_core.storage import atomic
from benchhand_core.storage.lock import LOCK_PATH, ProjectLock
from benchhand_core.tools import recheck_stamp as recheck_stamp_tool
from benchhand_core.tools.recheck_stamp import TOOL, recheck_stamp_body
from recheck_support import (
    APPROVED,
    SEALED_ASSESSMENT_SHA256,
    Assessor,
)
from recheck_support import (
    APPROVING as _APPROVING,
)
from recheck_support import (
    DAY as _DAY,
)
from recheck_support import (
    FLAGS_FILE as _FLAGS_FILE,
)
from recheck_support import (
    GIT_SECONDS as _GIT_SECONDS,
)
from recheck_support import (
    decision as _decision,
)
from recheck_support import (
    digest as _digest,
)
from recheck_support import (
    fixture_assessment as _fixture_assessment,
)
from recheck_support import (
    git as _git,
)
from recheck_support import (
    init as _init,
)
from recheck_support import (
    make_project as _project,
)
from recheck_support import (
    make_sealed_project as _make_sealed_project,
)
from recheck_support import (
    returning as _returning,
)
from recheck_support import (
    set_stage as _set_stage,
)

_NEXT_DAY = date(2026, 12, 11)
_OBLIGATION = "cad.readback@TST-0001"


def _stamp(root: Path, assessor: Assessor = _APPROVING, today: date = _DAY) -> RecheckStamp | Finding:
    with ProjectLock.hold(root) as lock:
        return stamp(root, lock, assessor=assessor, today=today)


def _stamped(root: Path, **options: Any) -> RecheckStamp:
    result = _stamp(root, **options)
    assert isinstance(result, RecheckStamp), result
    return result


def _refused(root: Path, code: str, **options: Any) -> Finding:
    result = _stamp(root, **options)
    assert isinstance(result, Finding), result
    assert result.code == code, result
    assert not (root / STAMP_PATH).exists()
    return result


def _written(root: Path) -> dict[str, Any]:
    return json.loads((root / STAMP_PATH).read_text())


def _index_blob(root: Path, path: str) -> str:
    return _git(root, "rev-parse", f":{path}")


def _index_bytes(root: Path, path: str) -> bytes:
    done = subprocess.run(
        ["git", "-C", str(root), "cat-file", "blob", _index_blob(root, path)],
        capture_output=True,
        check=True,
        timeout=_GIT_SECONDS,
    )
    return done.stdout


def _staged_paths(root: Path) -> list[str]:
    return sorted(_git(root, "ls-files", "--", documents.DESIGN).splitlines())


_SEALED_MANIFEST = "hw/versions/v1/manifest.json"
_SEALED_PRODUCT = "hw/versions/v1/record/product.yaml"


@pytest.fixture
def sealed_project(tmp_path: Path, template_design: Path) -> Path:
    """The template record committed at ground, then staged: the advance to intent with the use case confirmed
    and no open question material, v1 built under hw/, and the approved ground gate decision of v1's default
    assessment."""
    return _make_sealed_project(tmp_path, template_design)


def _default_stamp(root: Path) -> RecheckStamp | Finding:
    with ProjectLock.hold(root) as lock:
        return stamp(root, lock, today=_DAY)


# --- a stamp, and what it binds (FR-032, FR-048, FR-064, FR-079) -----------------------------------------------


def test_an_unset_causes_field_is_no_part_of_the_approved_digest() -> None:
    """An approval written before `causes` existed must still match: the digest is the hash of the dump without
    a `causes` nobody set, and a `waiver: null` stays in it. A set `causes` is part of the digest."""
    wire = APPROVED.model_dump(mode="json")
    assert wire["statuses"][0]["causes"] is None
    assert wire["statuses"][0]["waiver"] is None
    before_the_field = json.loads(json.dumps(wire))
    del before_the_field["statuses"][0]["causes"]
    assert wire["accepted_not_verified"] is None
    del before_the_field["accepted_not_verified"]
    canonical = json.dumps(before_the_field, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    assert assessment_sha256(APPROVED) == hashlib.sha256(canonical.encode()).hexdigest()
    assert '"causes"' not in canonical
    assert '"accepted_not_verified"' not in canonical
    assert '"waiver":null' in canonical

    caused = _fixture_assessment(
        status={"causes": [{"code": "joint.retention_unsourced", "subject": "ring"}]}
    )
    assert assessment_sha256(caused) != assessment_sha256(APPROVED)

    row = AcceptedRow(bundle=".benchhand/sealed/checks/v1/cad", obligation="cad.readback@LMP-0001")
    accepted = APPROVED.model_copy(update={"accepted_not_verified": [row]})
    assert assessment_sha256(accepted) != assessment_sha256(APPROVED)


def test_a_staged_record_with_its_decision_stamps_each_file_by_blob_and_sha256(project: Path) -> None:
    """Ported from test_matching_passing_stamp_is_accepted."""
    written = _stamped(project)

    wire = _written(project)
    assert wire == written.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert set(wire) == {
        "stage", "gate", "decision", "transition", "version", "manifest_sha256", "manifest", "expected_sha256",
        "assessment_sha256"
    }  # fmt: skip
    assert (wire["stage"], wire["gate"], wire["decision"], wire["version"]) == (
        "detail",
        "parts",
        "DR-001",
        "v1",
    )
    assert wire["manifest_sha256"] == "759ad3cc219f1dc44435e2e13506b3727a25b9bfa50c235c430dde684602a740"
    assert wire["expected_sha256"] == "b" * 64
    assert wire["assessment_sha256"] == _digest(APPROVED)
    assert sorted(wire["manifest"]) == _staged_paths(project)
    for path, entry in wire["manifest"].items():
        assert entry == {
            "blob": _index_blob(project, path),
            "sha256": hashlib.sha256(_index_bytes(project, path)).hexdigest(),
        }, path
    assert "record_sha256" not in wire


def test_the_stamp_carries_the_transition_of_its_decision(project: Path) -> None:
    """FR-032: the stamp binds the transition the staged gate decision states, copied from it."""
    written = _stamped(project)

    assert _written(project)["transition"] == {"from": "parts", "to": "detail"}
    assert (written.transition.from_.value, written.transition.to.value) == ("parts", "detail")


def test_each_manifest_entry_holds_the_blob_id_of_a_sha256_repository(
    tmp_path: Path, template_design: Path
) -> None:
    root = _project(tmp_path, template_design, object_format="sha256")

    written = _stamped(root)

    product = written.manifest[documents.PRODUCT.path]
    assert len(product.blob) == 64
    assert product.blob == _index_blob(root, documents.PRODUCT.path)
    assert product.sha256 == hashlib.sha256(_index_bytes(root, documents.PRODUCT.path)).hexdigest()


def test_each_manifest_entry_holds_the_blob_id_of_a_sha1_repository(project: Path) -> None:
    written = _stamped(project)

    product = written.manifest[documents.PRODUCT.path]
    assert len(product.blob) == 40
    assert product.blob == _index_blob(project, documents.PRODUCT.path)


def test_a_stamp_holds_no_date_and_is_the_same_on_either_side_of_midnight(project: Path) -> None:
    """FR-032, FR-047: a stamp made at 23:59 still holds at 00:01 against the unchanged staged tree. The assessor
    sees the day; the stamp holds none of it."""
    days: list[date] = []

    def assessor(_pinned: PinnedRecord, today: date) -> EvidenceAssessment:
        days.append(today)
        return APPROVED

    _stamped(project, assessor=assessor, today=_DAY)
    before_midnight = (project / STAMP_PATH).read_bytes()
    _stamped(project, assessor=assessor, today=_NEXT_DAY)

    assert days == [_DAY, _NEXT_DAY]
    assert (project / STAMP_PATH).read_bytes() == before_midnight
    text = before_midnight.decode()
    assert "2026-12-1" not in text and "date" not in _written(project)


def test_a_second_stamp_replaces_the_first_whole(project: Path) -> None:
    """FR-045: a later advance with its own decision stamps again, and only the second stamp is left."""
    _stamped(project)
    second = _fixture_assessment(version="v2")
    save_decision(project, _decision("DR-002", version="v2", evidence_sha256=_digest(second)))
    _git(project, "add", documents.DESIGN)

    written = _stamped(project, assessor=_returning(second))

    wire = _written(project)
    assert wire == written.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert (wire["decision"], wire["version"]) == ("DR-002", "v2")
    assert "design/decisions/DR-002-parts-gate.md" in wire["manifest"]


# --- the staged decision (FR-047) ----------------------------------------------------------------------------


def test_a_stamp_waits_for_both_the_decision_and_the_advance_to_be_staged(
    tmp_path: Path, template_design: Path
) -> None:
    """A decision file written and not staged is untracked, so it refuses as a stray file first (FR-060)."""
    root = tmp_path / "project"
    _init(root)
    shutil.copytree(template_design, root / documents.DESIGN)
    _git(root, "add", documents.DESIGN)
    _git(root, "commit", "-q", "-m", "the record at ground")
    _set_stage(root, "detail")

    _refused(root, DECISION_NOT_STAGED)  # the advance in the working tree only, and no decision
    _git(root, "add", documents.PRODUCT.path)
    _refused(root, DECISION_NOT_STAGED)  # the advance staged, and no decision
    save_decision(root, _decision())
    _refused(root, STRAY_FILE)  # the decision written and not staged
    _git(root, "reset", "-q", "--", documents.PRODUCT.path)
    _git(root, "add", documents.DECISIONS_DIR)
    _refused(root, DECISION_NOT_STAGED)  # the decision staged, and the advance not
    _git(root, "add", documents.PRODUCT.path)

    assert _stamped(root).decision == "DR-001"


@pytest.mark.parametrize(
    "front",
    [
        pytest.param({"status": "provisional"}, id="a provisional decision"),
        pytest.param({"transition": {"from": "detail", "to": "bom"}}, id="a transition to another stage"),
        pytest.param({"transition": None}, id="no transition"),
    ],
)
def test_a_decision_that_doesnt_approve_the_staged_stage_refuses(
    project: Path, front: dict[str, Any]
) -> None:
    save_decision(project, _decision(**front))
    _git(project, "add", documents.DESIGN)

    refusal = _refused(project, DECISION_NOT_STAGED)

    assert refusal.path == documents.PRODUCT.path


def test_a_staged_decision_that_records_no_version_refuses_the_packet(project: Path) -> None:
    """The version isn't a selection criterion: the highest-id approving decision is selected, and its missing
    version refuses the packet."""
    save_decision(project, _decision("DR-002", version=None))
    _git(project, "add", documents.DESIGN)

    refusal = _refused(project, PACKET_REFUSED)

    assert (refusal.subject, refusal.message) == ("version", "the staged decision DR-002 records no version")


def test_of_several_staged_decisions_the_highest_id_is_bound(project: Path) -> None:
    save_decision(project, _decision("DR-002"))
    _git(project, "add", documents.DESIGN)

    assert _stamped(project).decision == "DR-002"


def test_a_record_of_an_unsupported_version_is_refused_by_the_loader(project: Path) -> None:
    """Ported from test_a_record_without_the_current_version_is_neither_stamped_nor_committed_at_the_threshold."""
    product = project / documents.PRODUCT.path
    product.write_text(product.read_text().replace("record_version: 3", "record_version: 2", 1))
    _git(project, "add", documents.PRODUCT.path)

    refusal = _refused(project, "record.version_unsupported")

    assert refusal.path == documents.PRODUCT.path


# --- the packet (FR-033, FR-062) ------------------------------------------------------------------------------


def _approving(project: Path, packet: EvidenceAssessment) -> None:
    """Stage a decision DR-002 that approved ``packet``, so only the FR-033 rule can refuse it."""
    save_decision(project, _decision("DR-002", evidence_sha256=_digest(packet)))
    _git(project, "add", documents.DESIGN)


@pytest.mark.parametrize(
    ("changes", "subject", "message"),
    [
        pytest.param(
            {"status": {"result": "unknown"}},
            _OBLIGATION,
            f"obligation {_OBLIGATION} is due and its result is unknown",
            id="a due unknown check",
        ),
        pytest.param(
            {"status": {"result": "not_assessed"}},
            _OBLIGATION,
            f"obligation {_OBLIGATION} is due and its result is not_assessed",
            id="a due not-assessed check",
        ),
        pytest.param(
            {"status": {"result": "planned"}, "obligation": {"stage": "detail"}},
            _OBLIGATION,
            f"obligation {_OBLIGATION} is due and its result is planned",
            id="a planned check due at the stamped stage",
        ),
        pytest.param(
            {"status": {"result": "stale"}},
            _OBLIGATION,
            f"obligation {_OBLIGATION} is due and its result is stale",
            id="a due stale check",
        ),
        pytest.param(
            {"complete": False},
            "complete",
            "the packet is a partial check (complete: false); run the full check",
            id="a partial changed-only check",
        ),
        pytest.param(
            {"status": {"result": "fail"}},
            _OBLIGATION,
            f"obligation {_OBLIGATION} is due and its result is fail",
            id="a blocking result",
        ),
        pytest.param(
            {"critical": [{"finding": "thin_wall", "bundle": "hw/checks/v1/cad"}]},
            "critical",
            "the packet holds an unresolved critical finding",
            id="a critical finding",
        ),
        pytest.param(
            {"build_staleness": "not_computed"},
            "build_staleness",
            "the packet's build staleness wasn't computed",
            id="build staleness not computed",
        ),
    ],
)
def test_a_packet_that_fr_033_forbids_refuses_and_writes_no_stamp(
    project: Path, changes: dict[str, Any], subject: str, message: str
) -> None:
    """Ported from test_a_due_unknown_check_cannot_be_stamped_passed and
    test_stamp_refuses_a_partial_changed_only_check, with the other FR-062 terms."""
    packet = _fixture_assessment(**changes)
    _approving(project, packet)

    refusal = _refused(project, PACKET_REFUSED, assessor=_returning(packet))

    assert (refusal.subject, refusal.message) == (subject, message)


def test_an_unknown_check_due_only_after_the_stamped_stage_stamps(project: Path) -> None:
    packet = _fixture_assessment(status={"result": "unknown"}, obligation={"stage": "release"})
    _approving(project, packet)

    assert _stamped(project, assessor=_returning(packet)).decision == "DR-002"


def test_a_packet_of_another_version_at_the_same_stage_refuses(project: Path) -> None:
    """Ported from test_a_packet_of_another_record_or_stage_cannot_stamp: the decision approved v1."""
    other = _fixture_assessment(version="v2")

    refusal = _refused(project, PACKET_REFUSED, assessor=_returning(other))

    assert refusal.subject == "version"


def test_a_packet_of_an_earlier_snapshot_refuses(project: Path) -> None:
    """An assessment that isn't the one the decision approved, as one of an earlier record, is refused by its
    digest."""
    earlier = _fixture_assessment(status={"reasons": ["an earlier readback"]})

    refusal = _refused(project, PACKET_REFUSED, assessor=_returning(earlier))

    assert refusal.subject == "evidence_sha256"


def test_a_decision_without_an_evidence_digest_refuses(project: Path) -> None:
    save_decision(project, _decision("DR-002", evidence_sha256=None))
    _git(project, "add", documents.DESIGN)

    assert _refused(project, PACKET_REFUSED).subject == "evidence_sha256"


_APPROVAL = {"channel": "chat", "by": "The owner", "quote": "Approve the parts gate."}


def test_a_packet_whose_manifest_hash_isnt_the_approved_one_refuses(project: Path) -> None:
    """The packet's digest matches the decision; the manifest hash the approver saw doesn't."""
    save_decision(project, _decision("DR-002", approval={**_APPROVAL, "manifest_sha256": "c" * 64}))
    _git(project, "add", documents.DESIGN)

    refusal = _refused(project, PACKET_REFUSED)

    assert refusal.subject == "manifest_sha256"


def test_a_packet_whose_manifest_hash_is_the_approved_one_stamps(project: Path) -> None:
    save_decision(
        project,
        _decision(
            "DR-002",
            approval={
                **_APPROVAL,
                "manifest_sha256": "759ad3cc219f1dc44435e2e13506b3727a25b9bfa50c235c430dde684602a740",
            },
        ),
    )
    _git(project, "add", documents.DESIGN)

    assert _stamped(project).decision == "DR-002"


def test_an_assessment_that_fails_refuses_closed(project: Path) -> None:
    def failing(_pinned: PinnedRecord, _today: date) -> EvidenceAssessment:
        raise OSError("the built version can't be read")

    refusal = _refused(project, PACKET_REFUSED, assessor=failing)

    assert refusal.subject == "assessment"


def test_an_assessment_that_returns_nothing_refuses_closed(project: Path) -> None:
    def empty(_pinned: PinnedRecord, _today: date) -> Any:
        return None

    refusal = _refused(project, PACKET_REFUSED, assessor=empty)

    assert refusal.subject == "assessment"


def test_an_obligation_with_a_stage_outside_the_flow_refuses_closed(project: Path) -> None:
    status = APPROVED.statuses[0]
    obligation = status.obligation.model_copy(update={"stage": "nowhere"})
    packet = APPROVED.model_copy(update={"statuses": [status.model_copy(update={"obligation": obligation})]})

    # The packet's digest dumps a stage the model doesn't know, which pydantic warns of.
    with pytest.warns(UserWarning, match="serialized value may not be as expected"):
        _approving(project, packet)
        refusal = _refused(project, PACKET_REFUSED, assessor=_returning(packet))

    assert refusal.subject == _OBLIGATION
    assert refusal.message == f"obligation {_OBLIGATION} names no stage of the flow"


def test_a_scratch_write_that_fails_refuses_closed(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def failing(_scratch: Path, _blobs: object) -> None:
        raise OSError("no space left on device")

    monkeypatch.setattr(recheck_stamp, "_materialise", failing)

    refusal = _refused(project, PACKET_REFUSED)

    assert refusal.subject == "assessment"


def test_a_scratch_read_that_fails_refuses_closed(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def failing(_root: Path, _path: str, _at: str | None = None) -> bytes:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(record_store, "_read_bytes", failing)

    refusal = _refused(project, PACKET_REFUSED)

    assert refusal.subject == "assessment"


def test_the_default_assessment_stamps_the_sealed_version_the_staged_decision_names(
    sealed_project: Path,
) -> None:
    """FR-071: the entry point's own assessor reads v1 from the pinned blobs below design/ and hw/. The manifest
    lists the record files below design/ only."""
    written = _default_stamp(sealed_project)

    assert isinstance(written, RecheckStamp), written
    wire = _written(sealed_project)
    assert (wire["stage"], wire["gate"], wire["decision"], wire["version"]) == (
        "intent",
        "ground",
        "DR-001",
        "v1",
    )
    assert wire["assessment_sha256"] == SEALED_ASSESSMENT_SHA256
    assert wire["manifest_sha256"] == "45884857af757773996a7f659b0a162c7b14b327b487a737e6bca9820770081f"
    assert wire["expected_sha256"] == "e3efb56e2891c75acca3c8eda10b01b97a72a13028e041f6bb2228717448fa93"
    assert sorted(wire["manifest"]) == _staged_paths(sealed_project)
    assert not any(path.startswith("hw/") for path in wire["manifest"])


def test_an_edit_to_the_working_tree_after_staging_changes_neither_the_stamp_nor_its_verdict(
    sealed_project: Path,
) -> None:
    _default_stamp(sealed_project)
    first = (sealed_project / STAMP_PATH).read_bytes()
    (sealed_project / _SEALED_MANIFEST).write_text("not a manifest")
    (sealed_project / _SEALED_PRODUCT).write_text("an unstaged edit\n")
    requirements = sealed_project / documents.DESIGN / "requirements.yaml"
    requirements.write_text(requirements.read_text() + "# an unstaged edit\n")

    again = _default_stamp(sealed_project)

    assert isinstance(again, RecheckStamp), again
    assert (sealed_project / STAMP_PATH).read_bytes() == first


def _other_metadata(manifest: bytes) -> bytes:
    """The version manifest with its file inventory as sealed and only its metadata changed: its parts."""
    return json.dumps({**json.loads(manifest), "parts": {}}, sort_keys=True).encode()


@pytest.mark.parametrize(
    ("path", "staged", "subject"),
    [
        pytest.param(_SEALED_MANIFEST, lambda _: b"{", "assessment", id="a manifest that does not read"),
        pytest.param(
            _SEALED_MANIFEST,
            _other_metadata,
            "evidence_sha256",
            id="a manifest other than the one the decision approved",
        ),
        pytest.param(
            _SEALED_PRODUCT,
            lambda _: b"an edit after the build\n",
            "assessment",
            id="a sealed file that fails its seal",
        ),
    ],
)
def test_a_pinned_sealed_blob_that_doesnt_read_or_isnt_the_approved_one_refuses_the_packet(
    sealed_project: Path, path: str, staged: Callable[[bytes], bytes], subject: str
) -> None:
    """The stamp written before stays as it is. A manifest whose file inventory still matches the folder but isn't
    the approved one refuses at the approval's binding; a sealed file that fails its seal refuses as the version
    folder is re-hashed, before the assessment is formed (ADR-0026, amendment of 2026-12-16)."""
    _default_stamp(sealed_project)
    first = (sealed_project / STAMP_PATH).read_bytes()
    (sealed_project / path).write_bytes(staged((sealed_project / path).read_bytes()))
    _git(sealed_project, "add", path)

    refusal = _default_stamp(sealed_project)

    assert isinstance(refusal, Finding), refusal
    assert (refusal.code, refusal.subject) == ("recheck.packet_refused", subject)
    assert (sealed_project / STAMP_PATH).read_bytes() == first


@pytest.mark.parametrize(
    ("path", "code"),
    [
        pytest.param(_SEALED_MANIFEST, "recheck.packet_refused", id="a sealed blob"),
        pytest.param("design/verification.csv", "recheck.snapshot_unavailable", id="a record blob"),
    ],
)
@pytest.mark.parametrize("failure", ["fails", "short"])
def test_a_pinned_blob_git_cant_read_refuses_and_writes_no_stamp(
    sealed_project: Path, monkeypatch: pytest.MonkeyPatch, path: str, code: str, failure: str
) -> None:
    """``git cat-file`` of the blob exits non-zero, or gives fewer bytes than Git listed. Below hw/ the packet
    can't be formed; below design/ the snapshot is unavailable. The stamp written before stays as it is, and
    with none before, none is written."""
    _default_stamp(sealed_project)
    first = (sealed_project / STAMP_PATH).read_bytes()
    blob = _index_blob(sealed_project, path)

    def unreadable(
        command: Sequence[str], probe_limits: ProbeLimits, environment: dict[str, str]
    ) -> ProbeResult:
        result = real_run_probe(command, probe_limits, environment)
        if "cat-file" not in command or blob not in command:
            return result
        return (
            replace(result, returncode=128)
            if failure == "fails"
            else replace(result, output=result.output[:-1])
        )

    monkeypatch.setattr(recheck_git, "run_probe", unreadable)

    refusal = _default_stamp(sealed_project)

    assert isinstance(refusal, Finding), refusal
    assert refusal.code == code
    assert (sealed_project / STAMP_PATH).read_bytes() == first
    (sealed_project / STAMP_PATH).unlink()
    assert _default_stamp(sealed_project) == refusal
    assert not (sealed_project / STAMP_PATH).exists()


@pytest.mark.parametrize("bound", ["RECHECK_MAX_MANIFEST_ENTRIES", "RECHECK_MAX_READ_BYTES"])
def test_the_read_bounds_count_the_pinned_sealed_files_too(
    sealed_project: Path, monkeypatch: pytest.MonkeyPatch, bound: str
) -> None:
    """FR-061, FR-072: the record files below design/ fit the bound, and with the sealed files under hw/ the
    pinned set doesn't."""
    record = _staged_paths(sealed_project)
    fitting = {
        "RECHECK_MAX_MANIFEST_ENTRIES": len(record),
        "RECHECK_MAX_READ_BYTES": sum(len(_index_bytes(sealed_project, path)) for path in record),
    }
    monkeypatch.setattr(limits, bound, fitting[bound])

    refusal = _default_stamp(sealed_project)

    assert isinstance(refusal, Finding), refusal
    assert refusal.code == "recheck.read_limit"
    assert bound in refusal.message
    assert not (sealed_project / STAMP_PATH).exists()


# --- the pinned snapshot (FR-060, FR-061, FR-071, FR-072, FR-073) ---------------------------------------------


def test_the_assessment_reads_the_pinned_blobs_not_the_working_tree(project: Path) -> None:
    requirements = "design/requirements.yaml"
    staged = _index_bytes(project, requirements)
    (project / requirements).write_bytes(staged + b"# an unstaged edit\n")
    seen: dict[str, bytes] = {}

    def assessor(pinned: PinnedRecord, _today: date) -> EvidenceAssessment:
        seen["requirements"] = (pinned.root / requirements).read_bytes()
        assert pinned.root != project
        return APPROVED

    written = _stamped(project, assessor=assessor)

    assert seen["requirements"] == staged
    assert written.manifest[requirements].sha256 == hashlib.sha256(staged).hexdigest()


def test_an_unstaged_edit_doesnt_change_what_is_stamped(project: Path) -> None:
    _stamped(project)
    before = (project / STAMP_PATH).read_bytes()
    product = project / documents.PRODUCT.path
    product.write_text(product.read_text() + "# an unstaged edit\n")

    _stamped(project)

    assert (project / STAMP_PATH).read_bytes() == before


def test_an_edit_made_and_undone_during_the_assessment_leaves_the_result_unchanged(project: Path) -> None:
    """FR-071: the assessment stages an edit and undoes it while it runs; it reads the pinned blobs throughout."""
    _stamped(project)
    before = (project / STAMP_PATH).read_bytes()
    requirements = "design/requirements.yaml"
    staged = _index_bytes(project, requirements)
    seen: list[bytes] = []

    def editing(pinned: PinnedRecord, _today: date) -> EvidenceAssessment:
        (project / requirements).write_bytes(staged + b"# edited during the assessment\n")
        _git(project, "add", requirements)
        seen.append((pinned.root / requirements).read_bytes())
        (project / requirements).write_bytes(staged)
        _git(project, "add", requirements)
        return APPROVED

    _stamped(project, assessor=editing)

    assert seen == [staged]
    assert (project / STAMP_PATH).read_bytes() == before


def test_an_untracked_file_under_the_record_folder_refuses_with_stray_file(project: Path) -> None:
    """Ported from test_stamp_refuses_staged_stray_before_recording: here the stray is untracked (FR-060)."""
    stray = project / "design" / "parts" / ".cad-work" / "generated.step"
    stray.parent.mkdir(parents=True)
    stray.write_bytes(b"hidden generated payload")

    refusal = _refused(project, STRAY_FILE)

    assert "design/parts/.cad-work/generated.step" in refusal.message


def test_an_ignored_file_under_the_record_folder_isnt_stray(project: Path) -> None:
    (project / "design" / "versions").mkdir()
    (project / "design" / "versions" / "v1.step").write_bytes(b"ignored by design/.gitignore")

    assert _stamped(project).decision == "DR-001"


def test_a_tree_past_the_manifest_bound_refuses_with_read_limit(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(limits, "RECHECK_MAX_MANIFEST_ENTRIES", len(_staged_paths(project)) - 1)

    refusal = _refused(project, READ_LIMIT)

    assert "RECHECK_MAX_MANIFEST_ENTRIES" in refusal.message


def test_a_file_past_the_file_bound_refuses_with_read_limit(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    largest = max(len(_index_bytes(project, path)) for path in _staged_paths(project))
    monkeypatch.setattr(limits, "RECHECK_MAX_FILE_BYTES", largest - 1)

    refusal = _refused(project, READ_LIMIT)

    assert "RECHECK_MAX_FILE_BYTES" in refusal.message


_YAML_LIMIT = 1_048_576  # record.yaml_max_bytes by default


def test_a_staged_record_yaml_past_the_record_yaml_limit_refuses_with_read_limit_unread(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record YAML blobs are bounded by `record.yaml_max_bytes` at the Git read, as verify's are: the staged
    product is neither fetched nor written to scratch (bead bhn-kbhak)."""
    product = project / documents.PRODUCT.path
    text = product.read_text()
    product.write_text(text + "#" + "x" * (_YAML_LIMIT - len(text.encode()) - 1) + "\n")
    _git(project, "add", documents.PRODUCT.path)
    assert len(_index_bytes(project, documents.PRODUCT.path)) == _YAML_LIMIT + 1
    fetched: list[str] = []
    real_read = recheck_git.RecheckGit.read

    def read(self: recheck_git.RecheckGit, file: recheck_git.TrackedFile, **bound: Any) -> object:
        data = real_read(self, file, **bound)
        if isinstance(data, bytes):
            fetched.append(file.path)
        return data

    def materialise(_scratch: Path, _blobs: object) -> None:
        pytest.fail("a blob was written to scratch")

    monkeypatch.setattr(recheck_git.RecheckGit, "read", read)
    monkeypatch.setattr(recheck_stamp, "_materialise", materialise)

    refusal = _refused(project, READ_LIMIT)

    assert "record.yaml_max_bytes" in refusal.message
    assert documents.PRODUCT.path not in fetched


def test_a_supporting_yaml_file_past_the_record_yaml_limit_is_stamped_and_hashed(project: Path) -> None:
    """`record.yaml_max_bytes` bounds the YAML files the record loader parses. A supporting file the artifact
    contract allows, such as a supplier export under `design/manufacturing/sources/`, is hashed and never parsed,
    so it keeps the Git read's own bounds and doesn't block a stamp (bead bhn-kbhak)."""
    export = f"{documents.MANUFACTURING_DIR}/sources/supplier-export.yaml"
    (project / export).parent.mkdir(parents=True, exist_ok=True)
    payload = b"quotes: [" + b"1, " * (_YAML_LIMIT // 3) + b"2]\n"
    (project / export).write_bytes(payload)
    _git(project, "add", export)
    assert len(payload) > _YAML_LIMIT

    written = _stamped(project)

    assert written.manifest[export].sha256 == hashlib.sha256(payload).hexdigest()


def test_a_record_document_past_the_record_yaml_limit_is_still_refused(project: Path) -> None:
    """Each record document keeps the bound, as the loader's own read applies it."""
    interfaces = project / documents.INTERFACES.path
    interfaces.write_bytes(interfaces.read_bytes() + b"#" + b"x" * _YAML_LIMIT + b"\n")
    _git(project, "add", documents.INTERFACES.path)

    refusal = _refused(project, READ_LIMIT)

    assert "record.yaml_max_bytes" in refusal.message


def test_a_branch_switch_during_capture_refuses_with_snapshot_moved(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _git(project, "stash", "-q")
    _git(project, "checkout", "-q", "-b", "other")
    _git(project, "commit", "-q", "--allow-empty", "-m", "other")
    _git(project, "checkout", "-q", "main")
    _git(project, "stash", "pop", "-q", "--index")

    def switching(
        command: Sequence[str], probe_limits: ProbeLimits, environment: dict[str, str]
    ) -> ProbeResult:
        result = real_run_probe(command, probe_limits, environment)
        if "write-tree" in command:
            _git(project, "symbolic-ref", "HEAD", "refs/heads/other")
        return result

    monkeypatch.setattr(recheck_git, "run_probe", switching)

    _refused(project, SNAPSHOT_MOVED)


# --- the write (FR-045) ---------------------------------------------------------------------------------------


def test_the_stamp_is_written_only_while_the_project_lock_is_held(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held: list[bool] = []
    real_write = recheck_stamp.write_atomic

    def checking(path: Path, data: bytes) -> None:
        fd = os.open(project / LOCK_PATH, os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            held.append(True)
        else:
            held.append(False)
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)
        real_write(path, data)

    monkeypatch.setattr(recheck_stamp, "write_atomic", checking)

    _stamped(project)

    assert held == [True]


def test_a_lock_that_isnt_held_is_refused_before_anything_is_read(project: Path) -> None:
    with ProjectLock.hold(project) as lock:
        pass

    with pytest.raises(ValueError, match="only while its holder holds it"):
        stamp(project, lock, assessor=_returning(APPROVED), today=_DAY)
    assert not (project / STAMP_PATH).exists()


def test_a_reader_during_the_write_sees_the_old_or_the_new_stamp_whole(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stamped(project)
    old = (project / STAMP_PATH).read_bytes()
    second = _fixture_assessment(version="v2")
    save_decision(project, _decision("DR-002", version="v2", evidence_sha256=_digest(second)))
    _git(project, "add", documents.DESIGN)
    seen: list[tuple[str, bytes]] = []
    real_replace = os.replace

    def observing(source: str | Path, target: str | Path) -> None:
        source, target = Path(source), Path(target)
        seen.append((source.name, target.read_bytes()))
        assert source.parent == target.parent == (project / STAMP_PATH).parent
        real_replace(source, target)
        seen.append((target.name, target.read_bytes()))

    monkeypatch.setattr(atomic.os, "replace", observing)

    _stamped(project, assessor=_returning(second))

    new = (project / STAMP_PATH).read_bytes()
    [(temporary, before), (name, after)] = seen
    assert temporary != "recheck.json" and name == "recheck.json"
    assert (before, after) == (old, new)
    assert json.loads(old)["decision"] == "DR-001" and json.loads(new)["decision"] == "DR-002"


# --- the tool (FR-064) ----------------------------------------------------------------------------------------


def _stand_in(_call: object) -> Envelope:
    raise AssertionError("only recheck.stamp runs in these tests")


def _call(root: Path | None, body: ToolBody) -> Envelope:
    shipped = json.loads((REGISTRY_FOLDER / "registry.json").read_text())["tools"]
    bodies = {**{entry["descriptor"]["name"]: _stand_in for entry in shipped}, TOOL: body}
    registry = ToolRegistry.load(bodies, defined_flags=defined_flags(_FLAGS_FILE), enabled_flags=frozenset())
    context = CallContext(
        project_root=root,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )
    return registry.chain(ChainSlots()).call(TOOL, b"{}", context)


def test_the_tool_returns_the_written_stamp_as_its_payload(project: Path) -> None:
    shown = _call(project, recheck_stamp_body(_returning(APPROVED), lambda: _DAY))

    assert shown.status is EnvelopeStatus.ok
    assert shown.model_dump(mode="json")["payload"] == _written(project)
    assert shown.findings == [] and shown.next_actions == []


def test_the_tool_gives_a_refusal_as_status_refused_with_its_one_finding(project: Path) -> None:
    packet = _fixture_assessment(status={"result": "fail"})

    shown = _call(project, recheck_stamp_body(_returning(packet), lambda: _DAY))

    assert shown.status is EnvelopeStatus.refused
    assert [(finding.code, finding.subject) for finding in shown.findings] == [
        (PACKET_REFUSED, "evidence_sha256")
    ]
    [again] = shown.next_actions
    assert again.tool == TOOL and not again.needs_user
    assert not (project / STAMP_PATH).exists()


def test_the_tool_gives_git_that_cant_run_as_an_error(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(project / "no-git-here"))

    shown = _call(project, recheck_stamp_body(_returning(APPROVED), lambda: _DAY))

    assert shown.status is EnvelopeStatus.error
    assert [finding.code for finding in shown.findings] == [GIT_UNAVAILABLE]
    assert not (project / STAMP_PATH).exists()


@pytest.mark.parametrize(
    ("code", "status"),
    [
        pytest.param(READ_LIMIT, EnvelopeStatus.error, id="a read limit"),
        pytest.param(SNAPSHOT_UNAVAILABLE, EnvelopeStatus.error, id="an unavailable snapshot"),
        pytest.param(GIT_UNAVAILABLE, EnvelopeStatus.error, id="git unavailable"),
        pytest.param(PACKET_REFUSED, EnvelopeStatus.refused, id="a refused packet"),
        pytest.param(DECISION_NOT_STAGED, EnvelopeStatus.refused, id="no staged decision"),
        pytest.param(SNAPSHOT_MOVED, EnvelopeStatus.refused, id="a moved snapshot"),
        pytest.param(STRAY_FILE, EnvelopeStatus.refused, id="a stray file"),
    ],
)
def test_the_tool_gives_each_refusal_the_status_fr_064_names(
    project: Path, monkeypatch: pytest.MonkeyPatch, code: str, status: EnvelopeStatus
) -> None:
    """FR-064: a read limit, an unavailable snapshot and missing Git are errors with one finding, no payload and
    no retry; the other refusals are refused, with a retry."""
    finding = Finding.model_validate(
        {"code": code, "severity": "error", "message": "the stamp is refused", "subject": "recheck"}
    )
    monkeypatch.setattr(recheck_stamp_tool, "stamp", lambda *_args, **_options: finding)

    shown = _call(project, recheck_stamp_body(_returning(APPROVED), lambda: _DAY))

    assert shown.status is status
    assert [found.code for found in shown.findings] == [code]
    assert shown.payload is None
    if status is EnvelopeStatus.error:
        assert shown.next_actions == []
    else:
        [again] = shown.next_actions
        assert again.tool == TOOL and not again.needs_user


@dataclass(frozen=True)
class _RunInputs:
    """A run's inputs as the shipped wiring sees them, with no configuration file."""

    project_root: Path | None
    config_files: tuple[ConfigRead, ...] = ()
    yaml_max_bytes: int | None = None
    session: ProjectSession = field(default_factory=lambda: OneShotSession(None))
    jobs: JobServicePort = field(default_factory=NoJobService)
    home: Path | None = None
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


def test_the_shipped_tool_stamps_the_sealed_version_with_its_default_assessment(sealed_project: Path) -> None:
    """The shipped registry and wiring, with no test body: the default assessor on the day of the clock."""
    _registry, chain = build_chain(
        _RunInputs(sealed_project), defined_flags=defined_flags(_FLAGS_FILE), enabled_flags=()
    )
    context = CallContext(
        project_root=sealed_project,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.mcp,
    )

    shown = chain.call(TOOL, b"{}", context)

    assert shown.status is EnvelopeStatus.ok, shown.findings
    assert shown.findings == []
    assert _written(sealed_project)["assessment_sha256"] == SEALED_ASSESSMENT_SHA256
