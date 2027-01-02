# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's stage clock writes its log lines to the log the job service opened, never to the log's path again
(bead bhn-u5t3d; PR #1805 review r1)."""

from __future__ import annotations

import os
from pathlib import Path

from benchhand_core.jobs.provisional import MAX_FINDINGS, Provisional
from benchhand_core.kernel.stage_times import BUILD_STAGES, StageClock
from benchhand_core.record.finding import error, warning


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


def test_each_stage_s_findings_go_out_as_it_ends_and_an_error_says_the_build_will_fail(
    tmp_path: Path,
) -> None:
    """bhn-8uino: the findings the build holds as a top-level stage ends are that stage's, sent at once: to the job's
    log, one line each and one that the build will fail, to ``found`` and in the progress, with the stages still to
    run; a later stage adds only what is new (on main nothing left the build before its final result)."""
    log = tmp_path / "job.log"
    findings = [warning("fcstd.freecad_missing", "freecad", "no FreeCAD", subject="project")]
    kept: list[Provisional] = []
    reported: list[tuple[float | None, str | None]] = []
    with open(log, "ab") as opened:
        clock = StageClock(
            os.dup(opened.fileno()),
            max_bytes=10_000,
            progress=lambda fraction, message: reported.append((fraction, message)),
            found=kept.append,
        )
    clock.watch(lambda: findings)
    with clock.stage("parts"):
        findings.append(
            error("kernel.model_failed", "kernel", "LMP-0001: its model\nraised", subject="LMP-0001")
        )
    done_parts = reported[-1]
    with clock.stage("process"):
        pass
    clock.close()

    last = kept[-1]
    lines = [line.split(" ", 1)[1] for line in log.read_text(encoding="utf-8").splitlines()]
    assert [(each.stage, each.finding.code) for each in last.findings] == [
        ("parts", "fcstd.freecad_missing"),
        ("parts", "kernel.model_failed"),
    ]
    assert (last.fails, last.done, last.left) == (True, ("parts", "process"), BUILD_STAGES[2:])
    assert done_parts == (
        0.1,
        "parts done; so far 1 error, 1 warning (provisional): the build will fail, still to run: "
        + ", ".join(BUILD_STAGES[1:]),
    )
    assert reported[-1][1] == (
        "process running; so far 1 error, 1 warning (provisional): the build will fail, still to run: "
        + ", ".join(BUILD_STAGES[2:])
    )
    assert [line for line in lines if not line.startswith("stage ")] == [
        "finding parts warning fcstd.freecad_missing project: no FreeCAD (provisional)",
        "finding parts error kernel.model_failed LMP-0001: LMP-0001: its model raised (provisional)",
        f"build will fail: still to run: {', '.join(BUILD_STAGES[1:])} (provisional)",
    ]
    assert lines.index("stage process start") == 5


def test_past_the_bound_the_errors_are_kept_first_and_the_rest_counted() -> None:
    """bhn-8uino: a stage with more findings than ``jobs.status`` lists keeps its errors, in their order, and counts
    the findings it leaves out."""
    found = [warning("check.note", "checks", f"note {n}", subject="project") for n in range(MAX_FINDINGS)]
    found.append(error("kernel.model_failed", "kernel", "raised", subject="LMP-0009"))
    kept: list[Provisional] = []
    clock = StageClock(found=kept.append)
    clock.watch(lambda: found)
    with clock.stage("checks"):
        pass

    wire = kept[-1].to_wire()
    assert (len(wire["findings"]), wire["left_out"], wire["fails"]) == (MAX_FINDINGS, 1, True)
    assert wire["findings"][-1]["finding"]["code"] == "kernel.model_failed"


def test_findings_that_can_t_be_taken_never_fail_the_stage() -> None:
    """bhn-8uino: a source of findings that raises leaves the stage's own outcome alone: the stage ends as it would,
    its time kept."""

    def broken() -> list[object]:
        raise RuntimeError("a bug in the build's findings")

    clock = StageClock(found=lambda _found: None)
    clock.watch(broken)  # type: ignore[arg-type]
    with clock.stage("parts"):
        pass

    assert [each.stage for each in clock.times()] == ["parts"]
