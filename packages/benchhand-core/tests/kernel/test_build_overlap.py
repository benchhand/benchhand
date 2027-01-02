# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build's work side by side (beads bhn-tpykt, bhn-qtk93): the sheets drawn beside the checks, the FEA and the
document, and the process plugins' parts sent at once. A build that overlaps them gives the very files a build in turn
gives, but for its stage times, whichever side ends first; a cancel while a check's request and a sheet's are both
in flight stops both; and a failure of either side halts the other. The stand-in kernel's gates are events each side sets as its request
arrives and waits on for the other's, so nothing here sleeps or reads a clock."""

from __future__ import annotations

import json
import shutil
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.provider.protocol_schema import KernelDrawSheetInput, KernelJointSweepInput
from benchhand_core.jobs.provisional import Provisional
from benchhand_core.kernel import build_job, process_stage
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.overlap import halted, wait_halted
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.kernel.sheet_stage import KernelSheet, Sheets
from benchhand_core.kernel.stage_times import StageClock
from benchhand_core.kernel.sweep_stage import KernelSweep
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from benchhand_core.record.finding import error
from project.save_support import World, saved, world

from kernel.test_build_sheets import FIXTURES, _lamp_fitted, _LampDrawing

GATE_S = 60.0
"""The longest a gated side waits for the other's request: far past any run, so only a broken overlap reaches it."""
_TIMING_KEYS = frozenset({"stages", "seconds", "offset_s", "started_at", "finished_at", "elapsed_s"})
"""The timing fields a job's files may hold, the one part of them an overlap changes."""


def _project(tmp_path: Path, fixture: str) -> tuple[World, str]:
    folder = tmp_path / "source"
    shutil.copytree(FIXTURES / fixture, folder, ignore=shutil.ignore_patterns("__pycache__"))
    project = world(tmp_path, source=folder)
    return project, saved(project.save(f"the {fixture}")).version


def _build(
    project: World,
    version: str,
    kernel: _LampDrawing,
    cancelled: Callable[[], bool] = lambda: False,
    stages: StageClock | None = None,
) -> Any:
    """Build ``version`` on ``kernel``, timed on ``stages``; a cancel the job accepted also closes its commit gate,
    as a job's does."""
    call = BuildCall(
        version,
        new_ulid(),
        None,
        cancelled,
        settle=lambda: not cancelled(),
        processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel),
        sheets=Sheets(kernel),
        stages=stages or StageClock(),
    )
    return build_version(project.open(), kernel, call, None)


@contextmanager
def _after(work: Callable[[], None], name: str = "") -> Iterator[None]:
    """The sheets as a build drew them before bead bhn-tpykt: after the block, on the build's own thread."""
    yield
    work()


@contextmanager
def _before(work: Callable[[], None], name: str = "") -> Iterator[None]:
    """The sheets done before the checks start: the reverse of the order a build in turn ends them in."""
    work()
    yield


def _in_turn(works: Sequence[Callable[[], None]]) -> None:
    for work in works:
        work()


def _in_reverse(works: Sequence[Callable[[], None]]) -> None:
    """The parts' work, the last part's first: the reverse of the order a build in turn ends them in."""
    for work in reversed(works):
        work()


def _keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value).union(*(_keys(each) for each in value.values()))
    if isinstance(value, list):
        return set().union(*(_keys(each) for each in value))
    return set()


def _without_timing(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _without_timing(each) for key, each in value.items() if key not in _TIMING_KEYS}
    if isinstance(value, list):
        return [_without_timing(each) for each in value]
    return value


def _files(done: BuildDone) -> dict[str, bytes]:
    """Every file of the job's folder by its path in it, as its bytes; the job's own id, which names its folder, is
    replaced. A JSON file that holds a timing field is its JSON without those fields, written again in its own key
    order, so only the named fields are left out of the comparison."""
    found: dict[str, bytes] = {}
    for path in sorted(done.job.folder.rglob("*")):
        if not path.is_file():
            continue
        data = path.read_bytes().replace(done.job.folder.name.removeprefix("job-").encode(), b"<job>")
        if path.suffix == ".json" and _TIMING_KEYS & _keys(parsed := json.loads(data)):
            data = json.dumps(_without_timing(parsed)).encode()
        found[path.relative_to(done.job.folder).as_posix()] = data
    return found


def test_a_build_whose_side_by_side_work_ends_in_reverse_writes_what_a_build_in_turn_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``lamp-fdm-full`` built twice from one saved version, with no environment keys, so the second reuses none of
    the first's parts: once in turn, the sheets after the document and each part's process work after the one before,
    as before beads bhn-tpykt and bhn-qtk93, and once with each side-by-side piece ending in the reverse order, the
    sheets before the checks and the last part's process work first. The build merges their results in its own
    order, not the order they end in: every file each job wrote, ``checks.json``, the receipt, the sheets and the
    print files among them, holds the same bytes but for the named timing fields, and so do the build's own checks
    and findings. Over 1 s: two lamp builds. PR-justified: it is the guard that running the stages side by side
    changes no result, and a reordered finding or file reaching a release is worse than a slow PR."""
    project, version = _project(tmp_path, "lamp-fdm-full")
    with monkeypatch.context() as patched:
        patched.setattr(build_job, "alongside", _after)
        patched.setattr(process_stage, "_at_once", _in_turn)
        serial = _build(project, version, _LampDrawing(answer=_lamp_fitted))
    with monkeypatch.context() as patched:
        patched.setattr(build_job, "alongside", _before)
        patched.setattr(process_stage, "_at_once", _in_reverse)
        reversed_ = _build(project, version, _LampDrawing(answer=_lamp_fitted))

    assert isinstance(serial, BuildDone) and isinstance(reversed_, BuildDone)
    assert (reversed_.job.folder / "receipt.json").is_file()
    before, after = _files(serial), _files(reversed_)
    assert any(path.startswith("drawings/") for path in after)
    assert any(path.startswith("print/") for path in after)
    assert sorted(before) == sorted(after)
    assert [path for path in before if before[path] != after[path]] == []
    assert [each.model_dump(mode="json") for each in reversed_.checks] == [
        each.model_dump(mode="json") for each in serial.checks
    ]
    assert [each.model_dump(mode="json") for each in reversed_.findings] == [
        each.model_dump(mode="json") for each in serial.findings
    ]


@dataclass
class _Gated(_LampDrawing):
    """The lamp's stand-in whose first joint sweep and first sheet each wait for the other's request to arrive, so
    the test acts while both are in flight: ``at_overlap`` runs on the sweep's side and ``at_sheet`` on the sheet's
    once both are, then ``sweeping`` raises or not for the sweep's and ``drawing`` answers or raises for the
    sheet's. With ``cancel``, each reply waits for it, and ``late`` names each request that arrived once it was set."""

    at_overlap: Callable[[], None] = lambda: None
    at_sheet: Callable[[], None] = lambda: None
    sweeping: Callable[[], None] = lambda: None
    drawing: Callable[[KernelDrawSheetInput], KernelSheet] = _lamp_fitted
    cancel: threading.Event | None = None
    sweep_in: threading.Event = field(default_factory=threading.Event)
    sheet_in: threading.Event = field(default_factory=threading.Event)
    halted_seen: list[bool] = field(default_factory=list)
    late: list[str] = field(default_factory=list)

    def _arrived(self, what: str) -> None:
        if self.cancel is not None and self.cancel.is_set():
            self.late.append(what)

    def _held(self) -> None:
        if self.cancel is not None:
            assert self.cancel.wait(GATE_S), "the job was never cancelled while both requests were in flight"

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> Any:
        self._arrived(f"{name} {hook}")
        return super().request(name, out_dir, stage, hook)

    def sweep(self, out_dir: Path, request: KernelJointSweepInput) -> KernelSweep:
        self._arrived("sweep")
        if not self.sweep_in.is_set():
            self.sweep_in.set()
            assert self.sheet_in.wait(GATE_S), "no sheet's request arrived while the sweep's was in flight"
            self.at_overlap()
            self._held()
            self.sweeping()
        return super().sweep(out_dir, request)

    def draw_sheet(self, out_dir: Path, request: KernelDrawSheetInput) -> KernelSheet:
        self._arrived("sheet")
        if not self.sheet_in.is_set():
            self.sheet_in.set()
            assert self.sweep_in.wait(GATE_S), "no sweep's request arrived while the sheet's was in flight"
            self.at_sheet()
            self._held()
            self.answer = self.drawing
        return super().draw_sheet(out_dir, request)


def test_a_cancel_while_a_check_and_a_sheet_are_in_flight_stops_both_and_writes_no_receipt(
    tmp_path: Path,
) -> None:
    """The job is cancelled while the joint sweep's request and LMP-0001's sheet's are both in flight, and neither
    answers before the cancel is set: both sides read it once their request ends, so no request of either side
    arrives after it, the sheet after LMP-0001's among them, its ``drawing.sheet`` reads the cancel, and the build
    writes no receipt. Over 1 s: a lamp build. PR-justified: a cancel that misses one side of the overlap leaves a
    job running past its stop."""
    project, version = _project(tmp_path, "lamp-fdm-sheets")
    cancel = threading.Event()
    kernel = _Gated(at_overlap=cancel.set, cancel=cancel)

    done = _build(project, version, kernel, cancel.is_set)

    assert kernel.sweep_in.is_set() and kernel.sheet_in.is_set()
    assert kernel.late == []  # neither side sent another request once the job was cancelled
    assert kernel.drawn_parts == ["LMP-0001"]
    assert isinstance(done, BuildDone)
    assert not (done.job.folder / "receipt.json").exists()
    assert [each.code for each in done.errors] == ["build.cancelled"]
    checks = json.loads((done.job.folder / "checks.json").read_bytes())["checks"]
    sheet = [each for each in checks if each["check"] == "drawing.sheet" and each["subject"] == "LMP-0004"]
    assert [(each["status"], each["reason"]) for each in sheet] == [("unknown", "check.not_run")]


def test_a_sheet_that_fails_halts_the_check_beside_it_and_the_build_raises_its_failure(
    tmp_path: Path,
) -> None:
    """LMP-0001's sheet raises while the joint sweep's request is in flight: the sweep's side reads the halt, so
    its request stops, and the build raises the sheet's failure once the checks' side has ended. Over 1 s: a lamp
    build. PR-justified: a failure that doesn't halt the other side keeps a provider busy after the build failed."""
    project, version = _project(tmp_path, "lamp-fdm-sheets")

    def broken(_request: KernelDrawSheetInput) -> KernelSheet:
        raise RuntimeError("the painter's stand-in broke")

    kernel = _Gated(drawing=broken)
    kernel.at_overlap = lambda: kernel.halted_seen.append(wait_halted(GATE_S) and halted())

    with pytest.raises(RuntimeError, match="stand-in broke"):
        _build(project, version, kernel)

    assert kernel.halted_seen == [True]
    assert kernel.drawn_parts == ["LMP-0001"]


@dataclass
class _PartsGated(_LampDrawing):
    """The lamp's stand-in whose first process measure of each made part waits for the other part's to arrive."""

    arrived: dict[str, threading.Event] = field(
        default_factory=lambda: {pn: threading.Event() for pn in ("LMP-0001", "LMP-0004")}
    )

    def request(self, name: str, out_dir: Path, stage: Any, hook: str = "kernel/build") -> Any:
        pns = stage.get("parts") if isinstance(stage, dict) else None
        if hook == "kernel/inspect" and "process" in out_dir.parts and pns in (["LMP-0001"], ["LMP-0004"]):
            (pn,) = pns
            (other,) = [each for each in self.arrived if each != pn]
            self.arrived[pn].set()
            assert self.arrived[other].wait(GATE_S), f"{other}'s measure never went out beside {pn}'s"
        return super().request(name, out_dir, stage, hook)


def test_the_process_stage_sends_each_part_s_measures_beside_the_other_part_s(tmp_path: Path) -> None:
    """Bead bhn-qtk93: LMP-0001's first measure is in flight when LMP-0004's goes out, and the other way round, and
    the build still passes both parts' print readback. Over 1 s: a lamp build. PR-justified: it is the only proof the
    parts' requests go out together, the stage's whole gain."""
    project, version = _project(tmp_path, "lamp-fdm-sheets")
    kernel = _PartsGated(answer=_lamp_fitted)

    done = _build(project, version, kernel)

    assert isinstance(done, BuildDone)
    assert all(each.is_set() for each in kernel.arrived.values())
    readback = {each.subject: each.status.value for each in done.checks if each.check == "fdm.print_readback"}
    assert readback == {"LMP-0001": "pass", "LMP-0004": "pass"}


def test_a_check_that_fails_halts_the_sheet_beside_it_and_the_build_raises_its_failure(
    tmp_path: Path,
) -> None:
    """The reverse of the sheet's failure: the joint sweep raises while LMP-0001's sheet's request is in flight. The
    sheet's side reads the halt, so no sheet after it is drawn, and the build raises the sweep's failure once the
    sheets' side has ended. Over 1 s: a lamp build. PR-justified: a check's failure that doesn't halt the sheets
    keeps a provider drawing after the build failed."""
    project, version = _project(tmp_path, "lamp-fdm-sheets")

    def broken() -> None:
        raise RuntimeError("the sweep's stand-in broke")

    kernel = _Gated(sweeping=broken)
    kernel.at_sheet = lambda: kernel.halted_seen.append(wait_halted(GATE_S) and halted())

    with pytest.raises(RuntimeError, match="sweep's stand-in broke"):
        _build(project, version, kernel)

    assert kernel.halted_seen == [True]
    assert kernel.drawn_parts == ["LMP-0001"]


def test_a_sheet_s_refusal_is_reported_as_the_drawings_end_while_the_check_beside_them_still_runs(
    tmp_path: Path,
) -> None:
    """Bead bhn-8uino beside bead bhn-tpykt (PR #1922 review r1, P2): every sheet is refused while the joint
    sweep's request is held. The drawings end first, and the job's provisional findings report the refusal as the
    drawings' own then, not once the checks' side ends: the sweep's side sees it while its request is still in
    flight. Over 1 s: a lamp build. PR-justified: a finding held back until the slower side ends hides a drawing's
    failure for the whole of the checks, the FEA and the export."""
    project, version = _project(tmp_path, "lamp-fdm-sheets")
    kept: list[Provisional] = []
    reported = threading.Condition()

    def keep(found: Provisional) -> None:
        with reported:
            kept.append(found)
            reported.notify_all()

    def refused(_request: KernelDrawSheetInput) -> KernelSheet:
        message = "none of the sheet sizes A4 holds the views and annotations at 2:1"
        return KernelSheet(
            "kernel-build123d",
            findings=(error("drawing.sheet_too_small", "draw_sheet", message, subject="draw_sheet"),),
            refused=True,
        )

    def drawn_refusal() -> bool:
        return any(
            (each.stage, each.finding.code) == ("drawings", "drawing.sheet_too_small")
            for found in kept
            for each in found.findings
        )

    seen: list[bool] = []

    def at_overlap() -> None:
        with reported:
            seen.append(reported.wait_for(drawn_refusal, GATE_S))

    kernel = _Gated(drawing=refused, at_overlap=at_overlap)
    done = _build(project, version, kernel, stages=StageClock(found=keep))

    assert seen == [True]  # reported while the sweep's request was held
    assert isinstance(done, BuildDone)
    assert "drawing.sheet_too_small" in [each.code for each in done.findings]
