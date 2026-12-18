# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Whether recheck verify, the commit-time gate, re-forms what the stamp claims or trusts the stamp's stored digests
(audit bhn-wg954; ADR-0026's threat model: an agent that cuts corners, not an attacker).

The stamp records a version digest (`manifest_sha256`) and an assessment digest (`assessment_sha256`) beside the
blob of each record file under design/. Each case changes what a stamp claims after `stamp` wrote it and runs
`verify` on the staged tree. A case verify wrongly accepts is a strict xfail whose reason names the gap."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from benchhand_contracts.models.recheck.verify_schema import RecheckMode, RecheckVerdict
from benchhand_core.recheck.stamp import STAMP_PATH, RecheckStamp, stamp
from benchhand_core.recheck.verify import STAMP_STALE, verify
from benchhand_core.record import documents
from benchhand_core.storage.lock import ProjectLock
from recheck_support import APPROVING, DAY, git, make_sealed_project

_INTERFACES = f"{documents.DESIGN}/interfaces.yaml"
_SEALED_MANIFEST = "hw/versions/v1/manifest.json"

STAMP_TRUSTED = (
    "gap: verify never re-forms the evidence assessment; a stamp whose manifest was rewritten by hand for an "
    "edited record passes without the assessment `stamp` runs"
)


def _verdict(root: Path, mode: RecheckMode = RecheckMode.staged) -> RecheckVerdict:
    result = verify(root, mode)
    assert isinstance(result, RecheckVerdict), result
    return result


def _outcome_in(root: Path, mode: RecheckMode) -> tuple[str, list[str]]:
    verdict = _verdict(root, mode)
    return verdict.status.value, [finding.code for finding in verdict.findings]


def _outcome(root: Path) -> tuple[str, list[str]]:
    return _outcome_in(root, RecheckMode.staged)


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
    assert _outcome(project) == ("pass", [])
    assert _verdict(project).required
    return project


def test_a_record_file_edited_after_the_stamp_is_refused_as_stamp_stale(stamped: Path) -> None:
    with (stamped / _INTERFACES).open("a") as file:
        file.write("# edited\n")
    git(stamped, "add", _INTERFACES)

    assert _outcome(stamped) == ("fail", [STAMP_STALE])


@pytest.mark.xfail(strict=True, reason=STAMP_TRUSTED)
def test_a_stamp_rewritten_by_hand_for_an_edited_record_is_refused_as_stamp_stale(stamped: Path) -> None:
    with (stamped / _INTERFACES).open("a") as file:
        file.write("# edited\n")
    git(stamped, "add", _INTERFACES)
    wire = json.loads((stamped / STAMP_PATH).read_text())
    wire["manifest"][_INTERFACES] = {
        "blob": git(stamped, "rev-parse", f":{_INTERFACES}").strip(),
        "sha256": hashlib.sha256((stamped / _INTERFACES).read_bytes()).hexdigest(),
    }
    (stamped / STAMP_PATH).write_text(json.dumps(wire))

    assert _outcome(stamped) == ("fail", [STAMP_STALE])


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
