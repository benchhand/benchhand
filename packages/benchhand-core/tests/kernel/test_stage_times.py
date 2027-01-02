# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's stage clock writes its log lines to the log the job service opened, never to the log's path again
(bead bhn-u5t3d; PR #1805 review r1)."""

from __future__ import annotations

import os
from pathlib import Path

from benchhand_core.kernel.stage_times import BUILD_STAGES, StageClock


def test_a_log_path_replaced_by_a_link_between_stages_is_never_written_through(tmp_path: Path) -> None:
    """PR #1805 review r1 (P1): once the log's path names a link to another file, the next stage's lines go to the
    log the job opened, and the link's target stays byte-identical (at ed83b73ee each line reopened the path and
    appended through the link)."""
    log = tmp_path / "job.log"
    target = tmp_path / "users-file.txt"
    target.write_bytes(b"the user's file\n")
    with open(log, "ab") as opened:
        clock = StageClock(os.dup(opened.fileno()), max_bytes=10_000)
    moved = tmp_path / "job.log.moved"
    with clock.stage("parts"):
        log.rename(moved)
        log.symlink_to(target)
    with clock.stage("assemble"):
        pass
    clock.close()

    written = moved.read_text(encoding="utf-8")
    assert target.read_bytes() == b"the user's file\n"
    assert [line.split(" ")[1:4] for line in written.splitlines()] == [
        ["stage", "parts", "start"],
        ["stage", "parts", "end"],
        ["stage", "assemble", "start"],
        ["stage", "assemble", "end"],
    ]


def test_the_attach_stage_is_reported_as_the_progress_while_it_runs_and_the_last_one_done() -> None:
    """PR #1805 review r1 (P2): while the attach runs, the job's progress names it, after the nine stages of the
    build itself, and once it ends every top-level stage is done (at ed83b73ee the progress read "finish running"
    through the attach)."""
    reported: list[tuple[float | None, str | None]] = []
    clock = StageClock(progress=lambda fraction, message: reported.append((fraction, message)))
    for name in BUILD_STAGES:
        with clock.stage(name):
            pass

    assert reported[-1] == (0.9, "attach running")
    assert [each.stage for each in clock.times()] == list(BUILD_STAGES)


def test_a_stage_its_block_skips_is_left_out_of_the_times_and_its_log_says_skipped(tmp_path: Path) -> None:
    """PR #1859 review r1 (P1): a stage that had nothing to do, such as export with no document, is never listed as
    run: the payload's times leave it out and its log line says so (at 464d0d6c every wrapper was listed)."""
    log = tmp_path / "job.log"
    with open(log, "ab") as opened:
        clock = StageClock(os.dup(opened.fileno()), max_bytes=10_000)
    with clock.stage("parts"):
        pass
    with clock.stage("export") as timed:
        timed.skip()
    clock.close()

    assert [each.stage for each in clock.times()] == ["parts"]
    assert [line.split(" ")[2:4] for line in log.read_text(encoding="utf-8").splitlines()][-1] == [
        "export",
        "skipped",
    ]
