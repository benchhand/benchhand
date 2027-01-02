# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The findings check of a release (bead bhn-q0dy6; PR #1820 review, P1 false credit) on a committed tree of decision
files: :func:`~benchhand_core.release.findings.open_findings` over the tree a version pins, with no build.

Each case commits ``decisions/DR-*.md`` files rendered as ``record.write_decision`` writes them, with an approval of
the digest ``record.approve_decision`` binds where the case says the user accepted one. A finding is answered only by
one disposition, or several that agree, of a decision the user accepted."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pygit2
import pytest
from benchhand_core.project.decisions import decision_digest, render
from benchhand_core.release.findings import FINDINGS_OPEN, open_findings

VERSION = "0.1.0"


@dataclass(frozen=True)
class Given:
    """One decision file: its number, status, lists and whether the user's approval of its content is in it."""

    number: int
    status: str = "proposed"
    findings: tuple[str, ...] = ()
    dispositions: tuple[tuple[str, str], ...] = ()
    supersedes: tuple[int, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)
    stale: bool = False  # approved, then its dispositions edited after the approval


def _document(given: Given) -> tuple[dict[str, Any], str]:
    body = "Why.\n"
    document: dict[str, Any] = {
        "id": f"DR-{given.number:03d}",
        "title": f"Decision {given.number}",
        "status": given.status,
        "date": "2027-01-01",
    }
    if given.supersedes:
        document["supersedes"] = [f"DR-{each:03d}" for each in given.supersedes]
    if given.findings:
        document["findings"] = list(given.findings)
    if given.dispositions:
        document["dispositions"] = [
            {"finding": finding, "disposition": kind, **given.extra} for finding, kind in given.dispositions
        ]
    if given.status != "proposed":
        digest = decision_digest(document, body)
        document["approval"] = {
            "by": "The owner",
            "channel": "chat",
            "quote": "Yes",
            "at": "2027-01-01T00:00:00Z",
            "status": given.status,
            "decision_sha256": digest,
        }
        if given.stale:
            document["dispositions"] = [{"finding": "M-01", "disposition": "resolved"}]
    return document, body


def _tree(tmp_path: Path, decisions: list[Given]) -> pygit2.Tree:
    repo = pygit2.init_repository(str(tmp_path / "repo"), bare=True)
    folder = repo.TreeBuilder()
    for given in decisions:
        document, body = _document(given)
        folder.insert(
            f"{document['id']}-d.md", repo.create_blob(render(document, body)), pygit2.GIT_FILEMODE_BLOB
        )
    root = repo.TreeBuilder()
    root.insert("decisions", folder.write(), pygit2.GIT_FILEMODE_TREE)
    tree = repo[root.write()]
    assert isinstance(tree, pygit2.Tree)
    return tree


def _open(tmp_path: Path, decisions: list[Given]) -> str | None:
    found = open_findings(_tree(tmp_path, decisions), VERSION)
    if found is None:
        return None
    assert found.code == FINDINGS_OPEN
    return found.message


REVIEW = Given(1, findings=("M-01",))

OPEN_CASES = {
    "a proposed resolve": [REVIEW, Given(2, dispositions=(("M-01", "resolved"),))],
    "a proposed decline": [REVIEW, Given(2, dispositions=(("M-01", "declined"),))],
    "a proposed risk beside an unrelated accepted decision": [
        REVIEW,
        Given(2, dispositions=(("M-01", "accepted_risk"),)),
        Given(3, status="accepted"),
    ],
    # The reference to another decision is gone from the contract, so a file that names one doesn't load.
    "a risk that names an unrelated accepted decision": [
        REVIEW,
        Given(2, dispositions=(("M-01", "accepted_risk"),), extra={"decision": "DR-003"}),
        Given(3, status="accepted"),
    ],
    "an accepted resolve beside a proposed risk": [
        REVIEW,
        Given(2, status="accepted", dispositions=(("M-01", "resolved"),)),
        Given(3, dispositions=(("M-01", "accepted_risk"),)),
    ],
    "two accepted dispositions that differ": [
        REVIEW,
        Given(2, status="accepted", dispositions=(("M-01", "declined"),)),
        Given(3, status="accepted", dispositions=(("M-01", "accepted_risk"),)),
    ],
    "a proposed supersession of the review": [REVIEW, Given(2, supersedes=(1,))],
    "an approval of content edited since": [
        REVIEW,
        Given(2, status="accepted", dispositions=(("M-01", "accepted_risk"),), stale=True),
    ],
    "a rejected disposition": [REVIEW, Given(2, status="rejected", dispositions=(("M-01", "declined"),))],
    "an accepted disposition an accepted decision supersedes": [
        REVIEW,
        Given(2, status="accepted", dispositions=(("M-01", "resolved"),)),
        Given(3, status="accepted", supersedes=(2,)),
    ],
}


@pytest.mark.parametrize("decisions", OPEN_CASES.values(), ids=OPEN_CASES.keys())
def test_a_finding_without_one_answer_the_user_accepted_stays_open(
    tmp_path: Path, decisions: list[Given]
) -> None:
    message = _open(tmp_path, decisions)

    assert message is not None
    assert "M-01" in message or "decisions/DR-002-d.md doesn't load" in message


def test_the_refusal_says_why_each_finding_is_open(tmp_path: Path) -> None:
    message = _open(
        tmp_path,
        [
            Given(1, findings=("M-01", "M-02", "M-03")),
            Given(2, dispositions=(("M-01", "accepted_risk"),)),
            Given(3, status="accepted", dispositions=(("M-02", "resolved"),)),
            Given(4, dispositions=(("M-02", "declined"),)),
        ],
    )

    assert message is not None
    assert "M-01 (DR-001) is accepted as a risk in DR-002, which the user hasn't accepted" in message
    assert "M-02 (DR-001) has dispositions that differ: resolved in DR-003, declined in DR-004" in message
    assert "M-03 (DR-001) has no disposition" in message


ANSWERED_CASES = {
    "an accepted resolve": [REVIEW, Given(2, status="accepted", dispositions=(("M-01", "resolved"),))],
    "an accepted decline": [REVIEW, Given(2, status="accepted", dispositions=(("M-01", "declined"),))],
    "an accepted risk": [REVIEW, Given(2, status="accepted", dispositions=(("M-01", "accepted_risk"),))],
    "an accepted answer beside a proposed one that agrees": [
        REVIEW,
        Given(2, status="accepted", dispositions=(("M-01", "resolved"),)),
        Given(3, dispositions=(("M-01", "resolved"),)),
    ],
    "an accepted supersession of a conflicting answer": [
        REVIEW,
        Given(2, dispositions=(("M-01", "accepted_risk"),)),
        Given(3, status="accepted", supersedes=(2,), dispositions=(("M-01", "resolved"),)),
    ],
}


@pytest.mark.parametrize("decisions", ANSWERED_CASES.values(), ids=ANSWERED_CASES.keys())
def test_a_finding_the_user_accepted_one_answer_of_is_answered(
    tmp_path: Path, decisions: list[Given]
) -> None:
    assert _open(tmp_path, decisions) is None
