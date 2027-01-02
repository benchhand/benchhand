# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build's work side by side (beads bhn-tpykt, bhn-qtk93): the sheets drawn beside the checks, the FEA and the
document, and the process plugins' parts sent at once. A build that overlaps them gives the very files a build in turn
gives, but for its stage times; a cancel while a check's request and a sheet's are both in flight stops both; and a
sheet that fails halts the check beside it. The stand-in kernel's gates are events each side sets as its request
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
from benchhand_core.kernel import build_job, process_stage
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.overlap import halted, wait_halted
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.kernel.sheet_stage import KernelSheet, Sheets
from benchhand_core.kernel.sweep_stage import KernelSweep
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from project.save_support import World, saved, world

from kernel.test_build_reuse import Accessor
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
    keys: Accessor | None = None,
) -> Any:
    """Build ``version`` on ``kernel``; a cancel the job accepted also closes its commit gate, as a job's does."""
    call = BuildCall(
        version,
        new_ulid(),
        None,
        cancelled,
        settle=lambda: not cancelled(),
        processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel),
        sheets=Sheets(kernel),
    )
    return build_version(project.open(), kernel, call, keys)


@contextmanager
def _after(work: Callable[[], None], name: str = "") -> Iterator[None]:
    """The sheets as a build drew them before bead bhn-tpykt: after the block, on the build's own thread."""
    yield
    work()


def _in_turn(works: Sequence[Callable[[], None]]) -> None:
    for work in works:
        work()


def _without_timing(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _without_timing(each) for key, each in value.items() if key not in _TIMING_KEYS}
    if isinstance(value, list):
        return [_without_timing(each) for each in value]
    return value


def _files(done: BuildDone) -> dict[str, Any]:
    """Every file of the job's folder by its path in it, its bytes, or its JSON with no timing field; the job's
    own id, which names its folder, is replaced."""
    found: dict[str, Any] = {}
    for path in sorted(done.job.folder.rglob("*")):
        if not path.is_file():
            continue
        data = path.read_bytes().replace(done.job.folder.name.removeprefix("job-").encode(), b"<job>")
        found[path.relative_to(done.job.folder).as_posix()] = (
            _without_timing(json.loads(data)) if path.suffix == ".json" else data
        )
    return found


@pytest.mark.parametrize("fixture", ["lamp-fdm-sheets", "lamp-fdm-full"])
def test_a_build_that_overlaps_its_work_writes_what_a_build_in_turn_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fixture: str
) -> None:
    """Each fixture built twice from one saved version, with no environment keys, so the second reuses none of
    the first's parts: once in turn, the sheets after the document and each part's process work after the one before, as
    before beads bhn-tpykt and bhn-qtk93, and once side by side. Every file each job wrote, ``checks.json``, the
    receipt, the sheets and the print files among them, is the same but for the timing fields, and so are the
    build's own checks and findings. Over 1 s: two lamp builds. PR-justified: it is the guard that running the
    stages side by side changes no result, and a reordered finding or file reaching a release is worse than a slow PR."""
    project, version = _project(tmp_path, fixture)
    with monkeypatch.context() as patched:
        patched.setattr(build_job, "alongside", _after)
        patched.setattr(process_stage, "_at_once", _in_turn)
        serial = _build(project, version, _LampDrawing(answer=_lamp_fitted))
    overlapped = _build(project, version, _LampDrawing(answer=_lamp_fitted))

    assert isinstance(serial, BuildDone) and isinstance(overlapped, BuildDone)
    assert (overlapped.job.folder / "receipt.json").is_file()
    assert any(path.startswith("drawings/") for path in _files(overlapped))
    assert any(path.startswith("print/") for path in _files(overlapped))
    before, after = _files(serial), _files(overlapped)
    assert sorted(before) == sorted(after)
    assert [path for path in before if before[path] != after[path]] == []
    assert [each.model_dump(mode="json") for each in overlapped.checks] == [
        each.model_dump(mode="json") for each in serial.checks
    ]
    assert [each.model_dump(mode="json") for each in overlapped.findings] == [
        each.model_dump(mode="json") for each in serial.findings
    ]


@dataclass
class _Gated(_LampDrawing):
    """The lamp's stand-in whose first joint sweep and first sheet each wait for the other's request to arrive, so
    the test acts while both are in flight: ``at_overlap`` runs on the sweep's side once both are, and ``drawing``
    answers or raises for the sheet's."""

    at_overlap: Callable[[], None] = lambda: None
    drawing: Callable[[KernelDrawSheetInput], KernelSheet] = _lamp_fitted
    sweep_in: threading.Event = field(default_factory=threading.Event)
    sheet_in: threading.Event = field(default_factory=threading.Event)
    halted_seen: list[bool] = field(default_factory=list)

    def sweep(self, out_dir: Path, request: KernelJointSweepInput) -> KernelSweep:
        if not self.sweep_in.is_set():
            self.sweep_in.set()
            assert self.sheet_in.wait(GATE_S), "no sheet's request arrived while the sweep's was in flight"
            self.at_overlap()
        return super().sweep(out_dir, request)

    def draw_sheet(self, out_dir: Path, request: KernelDrawSheetInput) -> KernelSheet:
        if not self.sheet_in.is_set():
            self.sheet_in.set()
            assert self.sweep_in.wait(GATE_S), "no sweep's request arrived while the sheet's was in flight"
            self.answer = self.drawing
        return super().draw_sheet(out_dir, request)


def test_a_cancel_while_a_check_and_a_sheet_are_in_flight_stops_both_and_writes_no_receipt(
    tmp_path: Path,
) -> None:
    """The job is cancelled while the joint sweep's request and LMP-0001's sheet's are both in flight: the sheet
    after it is never sent, its ``drawing.sheet`` reads the cancel, and the build writes no receipt. Over 1 s: a lamp
    build. PR-justified: a cancel that misses one side of the overlap leaves a job running past its stop."""
    project, version = _project(tmp_path, "lamp-fdm-sheets")
    cancel = threading.Event()
    kernel = _Gated(at_overlap=cancel.set)

    done = _build(project, version, kernel, cancel.is_set)

    assert kernel.sweep_in.is_set() and kernel.sheet_in.is_set()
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
