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

SEALED_UNCHECKED = (
    "gap: verify compares only the blobs under design/; the stamp's `manifest_sha256` is never compared with the "
    "sealed version's manifest.json, so an edit under hw/ after the stamp passes (recheck/stamp.py: 'a sealed "
    "version doesn't change once built')"
)
STAMP_TRUSTED = (
    "gap: verify never re-forms the evidence assessment; a stamp whose manifest was rewritten by hand for an "
    "edited record passes without the assessment `stamp` runs"
)


def _verdict(root: Path) -> RecheckVerdict:
    result = verify(root, RecheckMode.staged)
    assert isinstance(result, RecheckVerdict), result
    return result


def _outcome(root: Path) -> tuple[str, list[str]]:
    verdict = _verdict(root)
    return verdict.status.value, [finding.code for finding in verdict.findings]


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


@pytest.mark.xfail(strict=True, reason=SEALED_UNCHECKED)
def test_a_sealed_version_manifest_edited_after_the_stamp_is_refused_as_stamp_stale(sealed: Path) -> None:
    with (sealed / _SEALED_MANIFEST).open("a") as file:
        file.write("\n")
    git(sealed, "add", _SEALED_MANIFEST)

    assert _outcome(sealed) == ("fail", [STAMP_STALE])
