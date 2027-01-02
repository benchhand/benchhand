# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build's stage clock writes its log lines to the log the job service opened, never to the log's path again
(bead bhn-u5t3d; PR #1805 review r1)."""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest
from benchhand_core.jobs.provisional import MAX_FINDINGS, MAX_FINDINGS_BYTES, MAX_TEXT, Provisional
from benchhand_core.kernel.stage_times import BUILD_STAGES, StageClock
from benchhand_core.record.finding import error, warning
from pydantic_core import to_json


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


def test_each_stage_s_findings_go_out_as_it_ends_and_only_a_recorded_failure_says_the_build_will_fail(
    tmp_path: Path,
) -> None:
    """bhn-8uino: the findings the build holds as a top-level stage ends are that stage's, sent at once: to the job's
    log, one line each, to ``found`` with the progress reported with them, and in the progress. An error alone says
    only that errors were found so far (PR #1858 review, P2: a build can hold one and succeed); once the build
    records a condition that fails it, the clock says the build will fail, with the stages still to run. A later
    stage adds only what is new."""
    log = tmp_path / "job.log"
    findings = [warning("fcstd.freecad_missing", "freecad", "no FreeCAD", subject="project")]
    failed = [False]
    kept: list[Provisional] = []
    reported: list[tuple[float | None, str | None]] = []
    with open(log, "ab") as opened:
        clock = StageClock(
            os.dup(opened.fileno()),
            max_bytes=10_000,
            progress=lambda fraction, message: reported.append((fraction, message)),
            found=kept.append,
        )
    clock.watch(lambda: findings, lambda: failed[0])
    with clock.stage("parts"):
        findings.append(
            error(
                "kernel.model_failed", "kernel", "LMP-0001: its model\nraised\u2028here", subject="LMP-0001"
            )
        )
    done_parts = reported[-1]
    parts_kept = kept[-1]
    with clock.stage("process"):
        failed[0] = True
    clock.close()

    last = kept[-1]
    lines = [line.split(" ", 1)[1] for line in log.read_text(encoding="utf-8").splitlines()]
    assert [(each.stage, each.finding.code) for each in last.findings] == [
        ("parts", "fcstd.freecad_missing"),
        ("parts", "kernel.model_failed"),
    ]
    assert (parts_kept.fails, last.fails, last.done, last.left) == (
        False,
        True,
        ("parts", "process"),
        BUILD_STAGES[2:],
    )
    assert done_parts == (0.1, "parts done; so far 1 error, 1 warning (provisional): errors found so far")
    assert reported[-1] == (
        0.2,
        "process done; so far 1 error, 1 warning (provisional): the build will fail, still to run: "
        + ", ".join(BUILD_STAGES[2:]),
    )
    assert [(each.fraction, each.message) for each in (parts_kept, last)] == [done_parts, reported[-1]]
    found_lines = [line for line in lines if not line.startswith("stage ")]
    assert found_lines == [
        "finding parts warning fcstd.freecad_missing project: no FreeCAD (provisional)",
        "finding parts error kernel.model_failed LMP-0001: LMP-0001: its model raised here (provisional)",
        f"build will fail: still to run: {', '.join(BUILD_STAGES[2:])} (provisional)",
    ]
    assert lines.index(found_lines[1]) < lines.index("stage process start")


def test_past_the_bound_the_errors_are_kept_first_and_the_rest_counted() -> None:
    """bhn-8uino: a stage with more findings than ``jobs.status`` lists keeps its errors, in their order, and counts
    the findings it leaves out; an error alone never says the build fails."""
    found = [warning("check.note", "checks", f"note {n}", subject="project") for n in range(MAX_FINDINGS)]
    found.append(error("kernel.model_failed", "kernel", "raised", subject="LMP-0009"))
    kept: list[Provisional] = []
    clock = StageClock(found=kept.append)
    clock.watch(lambda: found)
    with clock.stage("checks"):
        pass

    wire = kept[-1].to_wire()
    assert (len(wire["findings"]), wire["left_out"], wire["fails"]) == (MAX_FINDINGS, 1, False)
    assert wire["findings"][-1]["finding"]["code"] == "kernel.model_failed"


def test_long_findings_are_cut_and_bounded_in_bytes_before_they_are_sent() -> None:
    """bhn-8uino (PR #1858 review, P2): each listed message and action is cut to ``MAX_TEXT`` characters, and the
    findings that don't fit ``MAX_FINDINGS_BYTES`` are left out and counted, the errors kept first, so a status is
    never cut for its findings."""
    long = "x" * 5_000
    found = [
        warning("check.note", "checks", f"{n} {long}", subject="project", action=long) for n in range(40)
    ]
    found.append(error("kernel.model_failed", "kernel", long, subject="LMP-0009"))
    kept: list[Provisional] = []
    clock = StageClock(found=kept.append)
    clock.watch(lambda: found)
    with clock.stage("checks"):
        pass

    wire = kept[-1].to_wire()
    listed = [each["finding"] for each in wire["findings"]]
    assert len(to_json(wire["findings"])) <= MAX_FINDINGS_BYTES
    assert wire["left_out"] == len(found) - len(listed) > 0
    assert "kernel.model_failed" in [each["code"] for each in listed]
    assert all(len(each["message"]) == MAX_TEXT for each in listed)
    assert all(len(each["action"]) == MAX_TEXT for each in listed if "action" in each)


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


WAIT_S = 30.0
"""The longest a thread here waits for another: far past any run, so only a broken clock reaches it."""


class _Contended:
    """A lock that says when a second thread waits for it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.contended = threading.Event()

    def __enter__(self) -> None:
        if not self._lock.acquire(blocking=False):
            self.contended.set()
            self._lock.acquire()

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self._lock.release()


def _run_stage(clock: StageClock, name: str) -> None:
    with clock.stage(name):
        pass


def test_stages_that_end_side_by_side_report_their_progress_in_the_order_they_read_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PR #1922 review r1 (P2): the drawings end on their own thread beside the checks (bead bhn-tpykt). The
    drawings' report has read its snapshot and is still sending it when the checks run and end on another thread:
    their reports wait for it, so the older snapshot never goes out after a newer one and the progress never goes
    back."""
    found = [error("drawing.sheet_too_small", "draw_sheet", "no sheet size holds it", subject="LMP-0001")]
    reported: list[tuple[float | None, str | None]] = []
    sending, go = threading.Event(), threading.Event()

    def keep(provisional: Provisional) -> None:
        if provisional.message is not None and provisional.message.startswith("drawings done"):
            sending.set()
            assert go.wait(WAIT_S), "the test never let the drawings' report go on"

    clock = StageClock(progress=lambda fraction, message: reported.append((fraction, message)), found=keep)
    clock.watch(lambda: found)
    publishing = _Contended()
    monkeypatch.setattr(
        clock, "_publishing", publishing
    )  # the one seam that shows a report waiting for another
    drawings = threading.Thread(target=_run_stage, args=(clock, "drawings"))
    checks = threading.Thread(target=_run_stage, args=(clock, "checks"))
    try:
        drawings.start()
        assert sending.wait(WAIT_S)
        checks.start()
        assert publishing.contended.wait(WAIT_S)  # the checks' report waits for the drawings' to go out
    finally:
        go.set()
        drawings.join(WAIT_S)
        checks.join(WAIT_S)

    messages = [message or "" for _fraction, message in reported]
    done = [index for index, message in enumerate(messages) if message.startswith("drawings done")]
    assert done and all(not each.startswith("checks") for each in messages[: done[0]])
    fractions = [fraction or 0.0 for fraction, _message in reported]
    assert fractions == sorted(fractions)  # the progress never goes back
