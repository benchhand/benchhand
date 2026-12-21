# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The diff's budget, with no kernel (spec 016, FR-040, FR-041; research R13; bead bhn-8llvk).

Each case runs ``benchhand_kernel.diff.serve_diff``, the provider's own path, with its pool's work function swapped
for ``fixtures/diff_work.py``'s fake exact operation, so a part can block past the budget and the pool's kill is
what stops it. The kernel suite's ``test_diff.py`` runs the real partition."""

from __future__ import annotations

import errno
import os
import signal
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.models.provider.protocol_schema import KernelDiffInput, KernelIdentity
from benchhand_contracts.validation import ContractViolation, validate
from benchhand_kernel import pool
from benchhand_kernel.diff import serve_diff
from benchhand_kernel.pool import PartFailure, PartJob, Pool, usable_cpus
from benchhand_provider import Context, HookParamsBase, HookResultBase
from benchhand_provider.context import Request

FIXTURES = Path(__file__).resolve().parent / "fixtures"
DIFF_RESULT = "https://benchhand.github.io/benchhand/contracts/model/diff.schema.json"
KERNEL = KernelIdentity.model_validate({"name": "cadquery", "version": "2.8.0"})


def _geometry(folder: Path, pn: str, side: str) -> dict[str, Any]:
    def ref(suffix: str) -> dict[str, str]:
        return {"path": str(folder / f"{pn}-{side}.{suffix}"), "sha256": "0" * 64}

    return {"pn": pn, "step": ref("step"), "glb": ref("glb"), "source": "built"}


def _pair(folder: Path, pn: str, sides: str = "ab") -> dict[str, Any]:
    return {"pn": pn, **{side: _geometry(folder, pn, side) for side in sides}}


def _serve(base: Path, pairs: list[dict[str, Any]], budget_s: float) -> tuple[HookResultBase, float]:
    """The provider's answer to a diff of ``pairs`` under ``budget_s``, and the seconds it took from the read."""
    out = base / "out"
    out.mkdir()
    request = KernelDiffInput.model_validate({"operation": "diff", "budget_s": budget_s, "pairs": pairs})
    params = HookParamsBase.model_validate({"projectRoot": str(base), "outDir": str(out), "input": {}})
    ctx = Context(Request(1, out, frozenset(), threading.Event()), lambda *_: None)
    started = time.monotonic()
    result = serve_diff(
        request, params, ctx, KERNEL, started, work="diff_work:compare", sys_path=[str(FIXTURES)]
    )
    return result, time.monotonic() - started


def _gone(pid: int, within_s: float = 5.0) -> bool:
    """Whether the process ``pid`` is gone, or a zombie no one has reaped yet, within ``within_s``."""
    end = time.monotonic() + within_s
    while time.monotonic() < end:
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            # ENOENT: already gone. ESRCH: it exited between the open and the read.
            return True
        if state == "Z":
            return True
        time.sleep(0.05)
    return False


def _signals_sent(monkeypatch: pytest.MonkeyPatch) -> dict[int, list[signal.Signals]]:
    """Record every signal the pool sends to a worker's group, by group, and still send it."""
    sent: dict[int, list[signal.Signals]] = {}
    send = pool._signal_group  # noqa: SLF001 - observed, not replaced: the pool's own call still runs

    def record(pgid: int, which: signal.Signals) -> None:
        sent.setdefault(pgid, []).append(which)
        send(pgid, which)

    monkeypatch.setattr(pool, "_signal_group", record)
    return sent


def _disk_full_for(monkeypatch: pytest.MonkeyPatch, pn: str, after: Path) -> None:
    """Make the making of ``pn``'s scratch folder fail with ENOSPC once ``after`` exists, the mark a finished part
    leaves, so the failure comes after that part's comparison is complete."""
    make = Path.mkdir

    def mkdir(self: Path, *args: Any, **kwargs: Any) -> None:
        if self.name == pn and self.parent.name == pool.SCRATCH:
            end = time.monotonic() + 10.0
            while not after.exists() and time.monotonic() < end:
                time.sleep(0.02)
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(self))
        make(self, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", mkdir)


def _exact(pn: str, number: int) -> dict[str, Any]:
    return {
        "pn": pn,
        "state": "changed",
        "method": "exact",
        "shared_mm3": 100.0 * number,
        "a_only_mm3": 10.0 * number,
        "b_only_mm3": float(number),
    }


def _budget_row(pn: str) -> dict[str, Any]:
    return {"pn": pn, "state": "unknown", "method": "unknown", "reason": "budget"}


def test_a_running_operation_is_killed_at_the_deadline_and_completed_rows_are_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fast parts come first in the request, so they run before the slow one even with a single worker. The
    slow part's worker group gets SIGKILL and no signal before it: its work ignores SIGTERM and records it, so a
    pool that sent SIGTERM first and waited would show it."""
    sent = _signals_sent(monkeypatch)
    pairs = [_pair(tmp_path, pn) for pn in ("FST-0001", "FST-0003", "SLW-0002")]
    result, seconds = _serve(tmp_path, pairs, 1.0)
    assert seconds < 2.0
    assert result.output == {
        "operation": "diff",
        "kernel": {"name": "cadquery", "version": "2.8.0"},
        "rows": [_exact("FST-0001", 1), _exact("FST-0003", 3), _budget_row("SLW-0002")],
    }
    assert result.coverage.model_dump(mode="json", exclude_none=True) == {
        "status": "unknown",
        "reason": "1 of 3 parts have no comparison: SLW-0002",
    }
    pid, group = (int(each) for each in (tmp_path / "SLW-0002.pid").read_text().split())
    assert _gone(pid)
    assert sent[group][0] == signal.SIGKILL
    assert not (tmp_path / "SLW-0002.signals").exists()
    assert list((tmp_path / "out").iterdir()) == []


def test_a_part_no_worker_reached_by_the_deadline_is_unknown_and_never_runs(tmp_path: Path) -> None:
    """Six blocking parts and at most four workers: the two no worker took are unknown with the reason budget, and
    never start."""
    names = [f"SLW-000{number}" for number in range(1, 7)]
    result, seconds = _serve(tmp_path, [_pair(tmp_path, pn) for pn in names], 1.0)
    assert seconds < 2.0
    assert result.output is not None
    assert result.output["rows"] == [_budget_row(pn) for pn in names]
    started = sorted(path.stem for path in tmp_path.glob("*.pid"))
    assert 1 <= len(started) <= min(4, usable_cpus())
    assert all(_gone(int((tmp_path / f"{pn}.pid").read_text().split()[0])) for pn in started)


def test_a_failure_on_one_part_is_an_error_row_and_the_diff_goes_on(tmp_path: Path) -> None:
    pairs = [_pair(tmp_path, pn) for pn in ("ERR-0001", "FST-0002", "FST-0003")]
    result, _ = _serve(tmp_path, pairs, 30.0)
    assert result.output is not None
    assert result.output["rows"] == [
        {"pn": "ERR-0001", "state": "error", "method": "exact", "message": "Opaque"},
        _exact("FST-0002", 2),
        _exact("FST-0003", 3),
    ]


def test_a_part_only_one_version_has_is_added_or_removed_and_nothing_runs(tmp_path: Path) -> None:
    pairs = [_pair(tmp_path, "SLW-0002", "b"), _pair(tmp_path, "SLW-0001", "a")]
    result, seconds = _serve(tmp_path, pairs, 30.0)
    assert seconds < 1.0
    assert result.output is not None
    assert result.output["rows"] == [
        {"pn": "SLW-0001", "state": "removed"},
        {"pn": "SLW-0002", "state": "added"},
    ]
    assert result.coverage.model_dump(mode="json", exclude_none=True) == {"status": "pass"}
    assert list(tmp_path.glob("*.pid")) == []


def test_a_diff_that_names_a_part_twice_is_refused(tmp_path: Path) -> None:
    result, _ = _serve(tmp_path, [_pair(tmp_path, "FST-0001"), _pair(tmp_path, "FST-0001")], 30.0)
    assert result.output is not None
    assert result.output["invalid"] == {
        "code": "kernel.query_invalid",
        "message": "the pairs name a part number twice",
    }


def test_an_error_row_makes_the_result_incomplete(tmp_path: Path) -> None:
    """The provider's rows with an error among them answer unknown, and the version diff the host builds from
    them validates only with ``complete`` false."""
    pairs = [_pair(tmp_path, pn) for pn in ("ERR-0001", "FST-0002")]
    result, _ = _serve(tmp_path, pairs, 30.0)
    assert result.coverage.model_dump(mode="json", exclude_none=True) == {
        "status": "unknown",
        "reason": "1 of 2 parts have no comparison: ERR-0001",
    }
    assert result.output is not None
    diff = {"a": "v1", "b": "v2", "parts": result.output["rows"], "budget_s": 30.0, "complete": False}
    validate(DIFF_RESULT, diff)
    with pytest.raises(ContractViolation):
        validate(DIFF_RESULT, {**diff, "complete": True})


def test_a_scratch_folder_that_cant_be_made_is_an_error_row_and_the_completed_rows_are_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk fills after FST-0001's comparison is complete: NSP-0002's scratch folder fails with ENOSPC, its row
    is an error, and both FST-0001's finished row and FST-0003's, which runs after, are kept (FR-041)."""
    _disk_full_for(monkeypatch, "NSP-0002", tmp_path / "FST-0001.done")
    pairs = [_pair(tmp_path, pn) for pn in ("FST-0001", "NSP-0002", "FST-0003")]
    result, _ = _serve(tmp_path, pairs, 30.0)
    assert result.output is not None
    assert result.output["rows"] == [
        _exact("FST-0001", 1),
        _exact("FST-0003", 3),
        {
            "pn": "NSP-0002",
            "state": "error",
            "method": "exact",
            "message": "the scratch folder of NSP-0002 couldn't be made: No space left on device",
        },
    ]
    assert result.coverage.model_dump(mode="json", exclude_none=True) == {
        "status": "unknown",
        "reason": "1 of 3 parts have no comparison: NSP-0002",
    }
    assert list((tmp_path / "out").iterdir()) == []


def test_a_scratch_folder_that_cant_be_made_fails_its_part_alone_and_the_slot_keeps_its_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One worker: the part whose scratch folder fails with ENOSPC never runs, and the next part runs on the worker
    that ran the one before."""
    _disk_full_for(monkeypatch, "NSP-0002", tmp_path / "FST-0001.done")
    out = tmp_path / "out"
    out.mkdir()
    jobs = [
        PartJob(pn, {"pn": pn, "a": {"path": str(tmp_path / f"{pn}-a.step")}})
        for pn in ("FST-0001", "NSP-0002", "FST-0003")
    ]
    first, failed, last = Pool(out, "diff_work:compare", workers=1, sys_path=[str(FIXTURES)]).run(jobs)
    assert (first.pn, first.ok, last.pn, last.ok) == ("FST-0001", True, "FST-0003", True)
    assert first.pid is not None
    assert last.pid == first.pid
    assert (failed.pn, failed.ok, failed.error, failed.pid) == (
        "NSP-0002",
        False,
        PartFailure(
            "kernel.scratch_failed",
            "OSError",
            "the scratch folder of NSP-0002 couldn't be made: No space left on device",
            "",
        ),
        first.pid,
    )
    assert not (tmp_path / "NSP-0002.done").exists()
    assert list(out.iterdir()) == []
