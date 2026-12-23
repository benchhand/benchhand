# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A two-path write plan killed after each row of design-v8.7 §5's kill table, then replayed with ``--resume`` in one
copy and ``--abort`` in another (bead bhn-gp6tx.2) [K-2].

Each row kills a real process with ``SIGKILL`` at the row's pause point and opens fresh copies. No row reports a
conflict, every path ends at the replay's goal, and every displaced file is still under ``recovered/``, holding the
bytes it held as its start. Once the result exists, ``--abort`` is refused with ``write.result_recorded`` and changes
nothing [C-18]."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.plan import ABORT, RESUME, Replayed, replay
from git_support import plain_git, snapshot

from .plan_support import (
    EA,
    EB,
    TA,
    TB,
    A,
    B,
    TwoPaths,
    codes,
    copy,
    files,
    git_locks,
    head,
    intent_exists,
    killed_at,
    site_at,
    slots,
    two_paths,
)

pytestmark = pytest.mark.usefixtures(plain_git.__name__)

_START = {A: EA, B: EB}
_TARGET = {A: TA, B: TB}
_ROWS = [
    "plan.begin",
    "intent.created",
    f"displaced({A})",
    f"installed({A})",
    f"displaced({B})",
    f"installed({B})",
    "result.created",
    "head.moved",
]
_RECORDED = {"result.created", "head.moved"}


def _displaced_files_kept(folder: Path) -> None:
    """Every slot holds the file it took, whose bytes are its recorded start."""
    starts = {A: {EA, TA}, B: {EB, TB}}
    for entry in slots(folder):
        assert entry.file.read_bytes() in starts[entry.record.path]
        assert entry.check is not None and entry.check.equals_start


def _opened(folder: Path) -> Opened:
    opened = open_project(folder)
    assert isinstance(opened, Opened), opened
    return opened


@pytest.mark.parametrize("point", _ROWS)
def test_a_two_path_plan_killed_after_each_row_is_finished_by_resume_and_by_abort_with_no_conflict(
    tmp_path: Path, point: str
) -> None:
    fixture = two_paths(tmp_path)
    killed_at(fixture, point)
    resumed, aborted = copy(fixture.folder, "resume"), copy(fixture.folder, "abort")
    pending = point != "plan.begin"
    for folder in (resumed, aborted):
        assert [finding.code for finding in _opened(folder).findings] == (
            ["write.interrupted"] if pending else []
        )

    resume = replay(site_at(resumed), RESUME)
    abort = replay(site_at(aborted), ABORT)

    if not pending:
        assert codes(resume) == codes(abort) == [("write.not_interrupted", None)]
        assert files(resumed) == files(aborted) == _START
        return
    assert isinstance(resume, Replayed) and resume.finished and resume.findings == ()
    assert (files(resumed), head(resumed), intent_exists(resumed)) == (_TARGET, str(fixture.t), False)
    if point in _RECORDED:
        assert codes(abort) == [("write.result_recorded", None)]
        assert (files(aborted), intent_exists(aborted)) == (_TARGET, True)
    else:
        assert isinstance(abort, Replayed) and abort.finished and abort.findings == ()
        assert (files(aborted), head(aborted), intent_exists(aborted)) == (_START, str(fixture.d), False)
    for folder in (resumed, aborted):
        _displaced_files_kept(folder)
        assert git_locks(folder) == []


def test_an_abort_refused_after_the_result_changes_nothing(tmp_path: Path) -> None:
    fixture: TwoPaths = two_paths(tmp_path)
    killed_at(fixture, "result.created")
    before = snapshot(fixture.folder)

    refused = replay(site_at(fixture.folder), ABORT)

    assert codes(refused) == [("write.result_recorded", None)]
    assert snapshot(fixture.folder) == before
