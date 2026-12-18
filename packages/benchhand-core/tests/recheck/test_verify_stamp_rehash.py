# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether recheck verify, the commit-time gate, re-forms what the stamp claims or trusts the stamp's stored digests
(audit bhn-wg954; ADR-0026's threat model: an agent that cuts corners, not an attacker).

The stamp records a version digest (`manifest_sha256`) and an assessment digest (`assessment_sha256`) beside the
blob of each record file under design/. Each case changes what a stamp claims after `stamp` wrote it and runs
`verify` on the staged tree. Verify re-forms the evidence assessment and never trusts the stamp's claim that it
ran (owner, 2026-12-16; audit G5), so a project stamped by a fixture assessor is verified with the same one."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import EvidenceAssessment
from benchhand_contracts.models.recheck.verify_schema import RecheckMode, RecheckVerdict
from benchhand_core.recheck.stamp import (
    STAMP_PATH,
    Assessor,
    PinnedRecord,
    RecheckStamp,
    pinned_assessment,
    stamp,
)
from benchhand_core.recheck.verify import verify
from benchhand_core.record import documents
from benchhand_core.storage.lock import ProjectLock
from recheck_support import APPROVING, DAY, SEALED_ASSESSMENT_SHA256, git, make_sealed_project

_INTERFACES = f"{documents.DESIGN}/interfaces.yaml"
_REQUIREMENTS = f"{documents.DESIGN}/requirements.yaml"
_SEALED_MANIFEST = "hw/versions/v1/manifest.json"
STAMP_STALE = "recheck.stamp_stale"

# The default assessment of v1 in the sealed project on DAY once its requirements are made safety relevant again.
_SAFETY_RELEVANT_ASSESSMENT_SHA256 = "fd5fc02504d63adf51b142ee5ce1df4786304b98673ba79982533b82bfd328ed"


def _verdict(
    root: Path, mode: RecheckMode = RecheckMode.staged, assessor: Assessor = pinned_assessment
) -> RecheckVerdict:
    result = verify(root, mode, assessor=assessor, today=DAY)
    assert isinstance(result, RecheckVerdict), result
    return result


def _outcome_in(
    root: Path, mode: RecheckMode, assessor: Assessor = pinned_assessment
) -> tuple[str, list[str]]:
    verdict = _verdict(root, mode, assessor)
    return verdict.status.value, [finding.code for finding in verdict.findings]


def _outcome(root: Path, assessor: Assessor = pinned_assessment) -> tuple[str, list[str]]:
    return _outcome_in(root, RecheckMode.staged, assessor)


@pytest.fixture
def sealed(tmp_path: Path, template_design: Path) -> Path:
    """The sealed project of recheck_support, stamped by its default assessment, whose stamp verifies."""
    root = make_sealed_project(tmp_path, template_design)
    with ProjectLock.hold(root) as lock:
        assert isinstance(stamp(root, lock, today=DAY), RecheckStamp)
    assert _outcome(root) == ("pass", [])
    assert _verdict(root).required
    return root


@pytest.fixture
def stamped(project: Path) -> Path:
    with ProjectLock.hold(project) as lock:
        assert isinstance(stamp(project, lock, assessor=APPROVING, today=DAY), RecheckStamp)
    assert _outcome(project, APPROVING) == ("pass", [])
    assert _verdict(project, assessor=APPROVING).required
    return project


def _rewrite_stamp_by_hand(root: Path, path: str, **fields: Any) -> None:
    """Patch the stamp's manifest entry of ``path`` to the staged file, and set ``fields``, without the
    assessment ``stamp`` runs."""
    wire = json.loads((root / STAMP_PATH).read_text())
    wire["manifest"][path] = {
        "blob": git(root, "rev-parse", f":{path}").strip(),
        "sha256": hashlib.sha256((root / path).read_bytes()).hexdigest(),
    }
    (root / STAMP_PATH).write_text(json.dumps(wire | fields))


def _make_safety_relevant(root: Path) -> None:
    """Make the first requirement safety relevant again, a staged edit that changes the assessment."""
    requirements = root / _REQUIREMENTS
    text = requirements.read_text()
    requirements.write_text(text.replace("safety_relevant: false", "safety_relevant: true", 1))
    git(root, "add", _REQUIREMENTS)


def test_a_record_file_edited_after_the_stamp_is_refused_as_stamp_stale(stamped: Path) -> None:
    with (stamped / _INTERFACES).open("a") as file:
        file.write("# edited\n")
    git(stamped, "add", _INTERFACES)

    assert _outcome(stamped, APPROVING) == ("fail", [STAMP_STALE])


def test_a_stamp_rewritten_by_hand_for_an_edited_record_is_refused_as_stamp_stale(sealed: Path) -> None:
    _make_safety_relevant(sealed)
    _rewrite_stamp_by_hand(sealed, _REQUIREMENTS)

    verdict = _verdict(sealed)
    assert verdict.changed_inputs == []  # the hand-written manifest matches the tree
    assert _outcome(sealed) == ("fail", ["recheck.stamp_stale"])
    assert verdict.findings[0].message == (
        "the evidence assessment of the judged record isn't the one the recheck stamp records"
    )


def _seal_v2(root: Path) -> str:
    """Build v2 beside v1 as a copy of v1's files with its own manifest, staged; the sha256 of v2's manifest."""
    for source in sorted((root / "hw/versions/v1").rglob("*")):
        if source.is_file():
            target = root / "hw/versions/v2" / source.relative_to(root / "hw/versions/v1")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read_bytes())
    manifest = root / "hw/versions/v2/manifest.json"
    manifest.write_text(manifest.read_text().replace('"version": "v1"', '"version": "v2"'))
    git(root, "add", "hw/versions/v2")
    return hashlib.sha256(manifest.read_bytes()).hexdigest()


@pytest.mark.parametrize("mode", [RecheckMode.staged, RecheckMode.committed])
def test_a_stamp_re_pointed_at_another_sealed_version_is_refused_as_stamp_stale(
    sealed: Path, mode: RecheckMode
) -> None:
    """The decision approved v1's assessment; a stamp that claims v2, with v2's version digest, binds no
    assessment verify re-forms."""
    v2_manifest_sha256 = _seal_v2(sealed)
    git(sealed, "commit", "-q", "-m", "the record at intent, v1 and v2 built")
    assert _outcome_in(sealed, mode) == ("pass", [])
    wire = json.loads((sealed / STAMP_PATH).read_text())
    (sealed / STAMP_PATH).write_text(
        json.dumps(wire | {"version": "v2", "manifest_sha256": v2_manifest_sha256})
    )

    verdict = _verdict(sealed, mode)
    assert (verdict.status.value, [finding.code for finding in verdict.findings]) == (
        "fail",
        ["recheck.stamp_stale"],
    )
    assert verdict.findings[0].message == (
        "the evidence assessment of the judged record judges another version than the stamp's v2"
    )


def test_a_stamp_whose_assessment_digest_is_rewritten_too_is_refused_against_the_decision(
    sealed: Path,
) -> None:
    _make_safety_relevant(sealed)
    _rewrite_stamp_by_hand(sealed, _REQUIREMENTS, assessment_sha256=_SAFETY_RELEVANT_ASSESSMENT_SHA256)

    verdict = _verdict(sealed)
    assert [finding.code for finding in verdict.findings] == [STAMP_STALE]
    assert verdict.findings[0].message == (
        "the evidence assessment of the judged record isn't the one decision DR-001 approved"
    )


def test_an_edit_that_leaves_the_assessment_as_approved_verifies_once_the_stamp_lists_it(
    sealed: Path,
) -> None:
    """The re-formed assessment is the approved one, so the stamp binds the record it judges."""
    with (sealed / _INTERFACES).open("a") as file:
        file.write("# edited\n")
    git(sealed, "add", _INTERFACES)
    _rewrite_stamp_by_hand(sealed, _INTERFACES)

    assert _outcome(sealed) == ("pass", [])
    assert json.loads((sealed / STAMP_PATH).read_text())["assessment_sha256"] == SEALED_ASSESSMENT_SHA256


def _failing(_pinned: PinnedRecord, _today: date) -> EvidenceAssessment:
    raise ValueError("the assessment fails")


@pytest.mark.parametrize("mode", [RecheckMode.staged, RecheckMode.committed])
def test_a_stamp_whose_assessment_cant_be_re_formed_is_refused_as_stamp_stale(
    sealed: Path, mode: RecheckMode
) -> None:
    git(sealed, "commit", "-q", "-m", "the record at intent, v1 built")

    verdict = _verdict(sealed, mode, _failing)
    assert [finding.code for finding in verdict.findings] == [STAMP_STALE]
    assert verdict.findings[0].message == (
        "the evidence assessment of the judged record for decision DR-001 can't be formed"
    )


def test_a_sealed_version_manifest_edited_after_the_stamp_is_refused_as_stamp_stale(sealed: Path) -> None:
    with (sealed / _SEALED_MANIFEST).open("a") as file:
        file.write("\n")
    git(sealed, "add", _SEALED_MANIFEST)

    assert _outcome(sealed) == ("fail", [STAMP_STALE])


def test_the_stale_version_digest_finding_names_the_sealed_manifest_and_no_record_input(sealed: Path) -> None:
    with (sealed / _SEALED_MANIFEST).open("a") as file:
        file.write("\n")
    git(sealed, "add", _SEALED_MANIFEST)

    verdict = _verdict(sealed)
    assert [finding.path for finding in verdict.findings] == [_SEALED_MANIFEST]
    assert verdict.changed_inputs == []


def test_a_sealed_version_manifest_edited_in_the_working_tree_only_still_verifies(sealed: Path) -> None:
    with (sealed / _SEALED_MANIFEST).open("a") as file:
        file.write("\n")

    assert _outcome(sealed) == ("pass", [])


def test_a_sealed_version_manifest_removed_from_the_index_is_refused_as_stamp_stale(sealed: Path) -> None:
    git(sealed, "rm", "--cached", "-q", _SEALED_MANIFEST)

    assert _outcome(sealed) == ("fail", [STAMP_STALE])


def _as_symlink(root: Path) -> None:
    """Re-enter the sealed manifest's own blob in the index under the symlink mode, which changes nothing else."""
    blob = git(root, "rev-parse", f":{_SEALED_MANIFEST}")
    git(root, "update-index", "--cacheinfo", f"120000,{blob},{_SEALED_MANIFEST}")


def test_a_sealed_version_manifest_staged_as_a_symlink_to_the_same_blob_is_refused_as_not_a_regular_file(
    sealed: Path,
) -> None:
    _as_symlink(sealed)

    verdict = _verdict(sealed)
    assert [finding.code for finding in verdict.findings] == [STAMP_STALE]
    assert [finding.path for finding in verdict.findings] == [_SEALED_MANIFEST]
    assert "isn't a regular file" in verdict.findings[0].message


def test_a_sealed_version_manifest_committed_as_a_symlink_to_the_same_blob_fails_the_committed_verify(
    sealed: Path,
) -> None:
    git(sealed, "commit", "-q", "-m", "the record at intent, v1 built")
    assert _outcome_in(sealed, RecheckMode.committed) == ("pass", [])
    _as_symlink(sealed)
    git(sealed, "commit", "-q", "-m", "v1's manifest made a symlink")

    verdict = _verdict(sealed, RecheckMode.committed)
    assert [finding.code for finding in verdict.findings] == [STAMP_STALE]
    assert "isn't a regular file" in verdict.findings[0].message


def test_a_sealed_version_manifest_edited_and_committed_after_the_stamp_fails_the_committed_verify(
    sealed: Path,
) -> None:
    git(sealed, "commit", "-q", "-m", "the record at intent, v1 built")
    assert _outcome_in(sealed, RecheckMode.committed) == ("pass", [])
    with (sealed / _SEALED_MANIFEST).open("a") as file:
        file.write("\n")
    git(sealed, "commit", "-q", "-am", "v1's manifest edited")

    assert _outcome_in(sealed, RecheckMode.committed) == ("fail", [STAMP_STALE])


def _stage_entry(root: Path, scratch: Path, path: str, mode: str) -> None:
    """Stage `path` as a blob of `mode` that holds a link target to nothing: a dangling symlink (120000) or a
    regular file (100644), with no file in the working tree."""
    target = scratch / "link-target"
    target.write_text("nowhere", encoding="utf-8")
    blob = git(root, "hash-object", "-w", str(target))
    git(root, "update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}")


NEW_ROOT_ENTRIES = [
    (".benchhand/sealed/versions/v1", "120000"),
    (".benchhand/sealed/versions", "120000"),
    (".benchhand/sealed", "120000"),
    (".benchhand/sealed/versions/v1", "100644"),
]


@pytest.mark.parametrize(("path", "mode"), NEW_ROOT_ENTRIES)
def test_a_link_or_file_on_the_new_roots_version_path_fails_verify_though_hw_holds_the_stamped_version(
    sealed: Path, tmp_path: Path, path: str, mode: str
) -> None:
    """Review r1 of #595, P0: a dangling symlink (or a file) staged on `.benchhand/sealed/versions/v1`'s path, with
    the stamped v1 unchanged under hw/. The reader refuses that root, so verify claims it too and fails, never
    falling back to hw/'s manifest and the old hash."""
    _stage_entry(sealed, tmp_path, path, mode)

    verdict = _verdict(sealed)

    assert [(finding.code, finding.path) for finding in verdict.findings] == [(STAMP_STALE, path)]


@pytest.mark.parametrize("path", [".benchhand/sealed/versions/v1", ".benchhand"])
def test_a_stamp_with_a_dangling_symlink_on_the_new_roots_version_path_is_refused(
    sealed: Path, tmp_path: Path, path: str
) -> None:
    """Stamping chooses the root by the same rule, probing the pinned tree: the staged link claims
    `.benchhand/sealed/`, so no stamp is written from hw/'s v1. A link at `.benchhand` itself hides nothing the
    sealed listing would show, so only the probe sees it (review delta1 of #595, P2)."""
    _stage_entry(sealed, tmp_path, path, "120000")

    with ProjectLock.hold(sealed) as lock:
        assert not isinstance(stamp(sealed, lock, today=DAY), RecheckStamp)
