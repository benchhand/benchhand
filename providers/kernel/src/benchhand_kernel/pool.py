# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The per-part worker pool of the kernel providers (spec 016, FR-011, FR-018, FR-019, FR-066 to FR-068; research R8).

A ``Pool`` runs each part in a worker process of its own, at most ``worker_count`` of them at once: the smallest of
the workers the host granted (``kernel.build_workers``, 4 when none is given), the CPUs the provider may run on
(its affinity set, so ``taskset`` and a cpuset count) and the number of parts. Results come back in request order,
whichever part finished first.

- **Working directory.** A part's working directory is its own scratch folder, ``outDir/scratch/<pn>/``, and its
  deliverables go to ``outDir/parts/<pn>/``, which the host made. The pool removes every scratch folder before
  ``run`` returns or raises, so no scratch file reaches the host's artifact check. Nothing here refuses a write: a
  model that writes outside its folder is a mistake this contains, not abuse it stops (ADR-0026).
- **The request's own scratch.** ``request_scratch`` gives the handler a folder beside the parts' folders that
  outlives the pool's cleanup: the pinned font's one verified copy, and the assemble stage's request and result,
  are there. The handler removes it before it answers.
- **One part's failure.** A part whose model raises fails alone, with the same type, message and place a serial run
  gives. A worker that dies fails the part it was running with ``kernel.worker_died``; its queued siblings run on
  a replacement worker. A part whose scratch folder can't be made (a full disk, say) fails alone with
  ``kernel.scratch_failed`` and never runs; the slot keeps its worker for the next part.
- **Reuse.** A worker takes another part only after it has restored its working directory, the SDK's report state
  and descriptors 1 and 2 (``worker.reset``). One whose reset fails is discarded, and a replacement takes its place.
- **Process groups.** Each worker is started by a guard that leads a session and a process group of its own
  (``guard``), and the pool holds the write end of a pipe whose end-of-file ends every group. The pool ends a worker
  with SIGTERM to its group, at most ``GRACE_S`` of waiting, SIGKILL to the group and a wait, and closes its pipes.
  It does so at a discard, after a crash and on ``cancel``. A provider that is killed outright ends every worker
  through the pipe.
- **A deadline.** ``run`` may take a deadline, a ``time.monotonic()`` value. A worker that is still on a part when
  it passes is killed at once, SIGKILL to its group with no grace, and its part fails with ``kernel.part_stopped``;
  a part no worker took by then fails with ``kernel.part_unreached`` and never runs. A reply that arrived before the
  deadline is kept, even when the pool reads it after (research R13).

Nothing here imports a kernel: the work function, ``module:function``, is named by the caller and imported in each
worker. It takes the part's request, a JSON object, and returns a JSON value."""

from __future__ import annotations

import contextlib
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_kernel.frames import FrameError, read_frame, write_frame

DEFAULT_WORKERS = 4
"""The workers a request gets when it names none: the lead's ruling, 4, capped by the CPU count and the parts."""
GRACE_S = 2.0
"""How long the pool waits for a worker's group after SIGTERM before it kills the group."""
START_TIMEOUT_S = 120.0
"""The longest a worker may take to import its work function, which imports the kernel."""
POLL_S = 0.1
WORKER_DIED = "kernel.worker_died"
PART_STOPPED = "kernel.part_stopped"
"""The code of a part whose worker was still running it when the run's deadline passed."""
PART_UNREACHED = "kernel.part_unreached"
"""The code of a part no worker took before the run's deadline."""
SCRATCH_FAILED = "kernel.scratch_failed"
"""The code of a part whose scratch folder couldn't be made, so it never ran."""
PART_NUMBER = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,31}$")
SCRATCH = "scratch"
REQUEST = "request"
"""The request's own scratch folder, ``outDir/scratch/request/``, beside the parts' folders: no part number is
lower case, so none is named so."""


def usable_cpus() -> int:
    """The CPUs this process may run on: its affinity set where the platform has one (``taskset``, a cpuset), else
    the CPU count."""
    try:
        return len(os.sched_getaffinity(0)) or 1
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def worker_count(parts: int, granted: int | None = None, cpus: int | None = None) -> int:
    """The workers a run of ``parts`` parts uses: the smallest of ``granted`` (4 when None), the CPUs this process
    may use (``usable_cpus``) and ``parts``, and at least one."""
    limit = DEFAULT_WORKERS if granted is None else granted
    return max(1, min(limit, cpus if cpus is not None else usable_cpus(), parts))


@contextlib.contextmanager
def request_scratch(out_dir: Path) -> Iterator[Path]:
    """The request's own scratch folder, ``outDir/scratch/request/``, made now and removed, with ``outDir/scratch``
    when that is then empty, when the block ends. The pool's cleanup leaves it in place."""
    folder = out_dir / SCRATCH / REQUEST
    folder.mkdir(parents=True, exist_ok=True)
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        with contextlib.suppress(OSError):
            (out_dir / SCRATCH).rmdir()


class PoolCancelled(Exception):
    """The run was cancelled: every worker's group is gone and no scratch folder is left."""


class WorkerLost(Exception):
    """A worker that died, closed its pipes, or sent a frame no worker sends."""


class DeadlinePassed(Exception):
    """The run's deadline passed before the worker answered."""


@dataclass(frozen=True)
class PartJob:
    """One part: its number and the JSON request the work function takes."""

    pn: str
    request: Mapping[str, Any]


@dataclass(frozen=True)
class PartFailure:
    """Why a part failed: ``code`` is ``kernel.worker_died`` for a dead worker and None for an error the model or
    the kernel raised, whose ``type``, ``message`` and ``where`` (``file:line in function``) are the serial run's."""

    code: str | None
    type: str
    message: str
    where: str


@dataclass(frozen=True)
class PartOutcome:
    """One part's result: its JSON ``value`` when ``ok``, else its ``error``; what it wrote to standard output and
    error (``output``, bounded); the seconds it took; and the pid of the worker that ran it."""

    pn: str
    ok: bool
    value: Any = None
    error: PartFailure | None = None
    output: str = ""
    seconds: float = 0.0
    pid: int | None = None


def _signal_group(pgid: int, which: signal.Signals) -> None:
    try:
        os.killpg(pgid, which)
    except (ProcessLookupError, PermissionError):
        return


def _close(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        return


class _Worker:
    """One worker process and the pipes the pool talks to it on. ``pid`` is also its process group's id."""

    def __init__(  # noqa: PLR0913 - the pool's own inputs to one worker, the run's deadline last
        self,
        out_dir: Path,
        death_read: int,
        work: str,
        sys_path: Sequence[str],
        cancelled: Callable[[], bool],
        stop_at: float | None = None,
    ) -> None:
        self._cancelled = cancelled
        self._stop_at = stop_at
        self._ended = False
        requests_read, self._requests = os.pipe()
        self._replies, replies_write = os.pipe()
        try:
            self.process = subprocess.Popen(  # noqa: S603 - this interpreter's own guard module
                [
                    sys.executable,
                    "-I",
                    "-m",
                    "benchhand_kernel.guard",
                    str(death_read),
                    str(requests_read),
                    str(replies_write),
                ],
                pass_fds=(death_read, requests_read, replies_write),
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                cwd=out_dir,
            )
        except OSError as error:
            _close(self._requests)
            _close(self._replies)
            raise WorkerLost(f"it didn't start: {error.strerror or error}") from None
        finally:
            _close(requests_read)
            _close(replies_write)
        self.pid = self.process.pid
        self._handshake(work, sys_path)

    def _handshake(self, work: str, sys_path: Sequence[str]) -> None:
        try:
            self.send({"op": "init", "work": work, "sys_path": list(sys_path)})
            reply = self.receive(time.monotonic() + START_TIMEOUT_S)
        except BaseException:
            self.end()
            raise
        if reply.get("op") != "ready":
            self.end()
            failure = reply.get("error") or {}
            raise WorkerLost(f"it didn't start: {failure.get('type', '?')}: {failure.get('message', '')}")

    def send(self, message: dict[str, Any]) -> None:
        try:
            write_frame(self._requests, message)
        except (BrokenPipeError, OSError, ValueError) as error:
            raise WorkerLost(f"its pipe closed: {error}") from None

    def _past_stop(self) -> bool:
        return self._stop_at is not None and time.monotonic() >= self._stop_at

    def _wait_s(self) -> float:
        """How long one poll may wait: ``POLL_S``, or less when the run's deadline comes sooner."""
        if self._stop_at is None:
            return POLL_S
        return max(0.0, min(POLL_S, self._stop_at - time.monotonic()))

    def receive(self, deadline: float | None = None) -> dict[str, Any]:
        """The worker's next frame, polling for a cancel. ``WorkerLost`` when it closed its pipe, sent a bad frame
        or passed ``deadline``; ``PoolCancelled`` when the run was cancelled; ``DeadlinePassed`` when the run's
        deadline passed with no frame waiting. A frame that is waiting is read first, so a reply sent before the
        deadline is never lost to it."""
        while True:
            if self._cancelled():
                raise PoolCancelled
            if deadline is not None and time.monotonic() > deadline:
                raise WorkerLost("it took too long to start")
            ready, _, _ = select.select([self._replies], [], [], self._wait_s())
            if not ready:
                if self._past_stop():
                    raise DeadlinePassed
                continue
            try:
                message = read_frame(self._replies)
            except (FrameError, OSError) as error:
                raise WorkerLost(str(error)) from None
            if message is None:
                raise WorkerLost("it closed its pipe")
            return message

    def end(self) -> None:
        """Terminate the worker's group, wait at most ``GRACE_S``, kill it, join and close the pipes. Past the run's
        deadline the group is killed at once, with no grace. Idempotent."""
        if self._ended:
            return
        self._ended = True
        if not self._past_stop():
            _signal_group(self.pid, signal.SIGTERM)
            try:
                self.process.wait(GRACE_S)
            except subprocess.TimeoutExpired:
                pass
        _signal_group(self.pid, signal.SIGKILL)
        self.process.wait()
        _close(self._requests)
        _close(self._replies)


class _Queue:
    """The next part for whichever slot is free, and the results by request index."""

    def __init__(self, count: int) -> None:
        self.results: list[PartOutcome | None] = [None] * count
        self._next = 0
        self._lock = threading.Lock()
        self._count = count

    def take(self) -> int | None:
        with self._lock:
            if self._next >= self._count:
                return None
            self._next += 1
            return self._next - 1


def _died(pn: str, why: str, seconds: float, pid: int | None) -> PartOutcome:
    failure = PartFailure(WORKER_DIED, "WorkerDied", f"the worker running {pn} died: {why}", "")
    return PartOutcome(pn, False, error=failure, seconds=seconds, pid=pid)


def _stopped(pn: str, code: str, why: str, seconds: float = 0.0, pid: int | None = None) -> PartOutcome:
    failure = PartFailure(code, "DeadlinePassed", why, "")
    return PartOutcome(pn, False, error=failure, seconds=seconds, pid=pid)


def _outcome(pn: str, reply: Mapping[str, Any], pid: int) -> PartOutcome:
    error = reply.get("error")
    failure = PartFailure(None, error["type"], error["message"], error["where"]) if error else None
    return PartOutcome(
        pn,
        bool(reply["ok"]),
        value=reply.get("value"),
        error=failure,
        output=str(reply.get("output", "")),
        seconds=float(reply["seconds"]),
        pid=pid,
    )


class Pool:
    """Runs parts in workers, each part in its own scratch folder under ``out_dir``.

    ``work`` is ``module:function``, imported in each worker after ``sys_path`` is put first on its path.
    ``workers`` is the count the host granted, or None for the default. ``on_done``, when given, is called with each
    part's outcome as the part finishes, from the thread that ran it, which is how a part's output reaches the job's
    log while the other parts still run."""

    def __init__(
        self,
        out_dir: Path,
        work: str,
        *,
        workers: int | None = None,
        sys_path: Sequence[str | Path] = (),
        on_done: Callable[[PartOutcome], None] | None = None,
    ) -> None:
        self.out_dir = out_dir
        self.work = work
        self.workers = workers
        self._on_done = on_done
        self.sys_path = [str(each) for each in sys_path]
        self._cancel = threading.Event()
        self._death_read = -1
        self._stop_at: float | None = None

    def cancel(self) -> None:
        """End the run: ``run`` ends every worker's group, removes the scratch folders and raises
        ``PoolCancelled``."""
        self._cancel.set()

    def run(self, jobs: Sequence[PartJob], deadline: float | None = None) -> list[PartOutcome]:
        """One outcome for each of ``jobs``, in request order. Raises ``PoolCancelled`` after ``cancel``, and
        ``ValueError`` for a part number that isn't one or is repeated. Every worker is gone and no scratch folder
        is left when it returns or raises. Past ``deadline``, a ``time.monotonic()`` value, a running part is
        stopped and an unstarted one is never run (``PART_STOPPED``, ``PART_UNREACHED``)."""
        names = [job.pn for job in jobs]
        if not all(PART_NUMBER.match(each) for each in names) or len(set(names)) != len(names):
            raise ValueError("each part number must be a part number, and appear once")
        if not jobs:
            return []
        queue = _Queue(len(jobs))
        self._stop_at = deadline
        death_read, death_write = os.pipe()
        self._death_read = death_read
        try:
            count = worker_count(len(jobs), self.workers)
            with ThreadPoolExecutor(count) as slots:
                for future in [slots.submit(self._slot, jobs, queue) for _ in range(count)]:
                    future.result()
        finally:
            _close(death_write)
            _close(death_read)
            self._remove_scratch(names)
        if self._cancel.is_set():
            raise PoolCancelled
        unreached = "the deadline passed before a worker took the part"
        return [
            each if each is not None else _stopped(job.pn, PART_UNREACHED, unreached)
            for job, each in zip(jobs, queue.results, strict=True)
        ]

    def _past_stop(self) -> bool:
        return self._stop_at is not None and time.monotonic() >= self._stop_at

    def _slot(self, jobs: Sequence[PartJob], queue: _Queue) -> None:
        worker: _Worker | None = None
        try:
            while not self._cancel.is_set() and not self._past_stop() and (index := queue.take()) is not None:
                worker, outcome = self._attempt(worker, jobs[index])
                queue.results[index] = outcome
                if self._on_done is not None:
                    self._on_done(outcome)
        except PoolCancelled:
            return
        finally:
            if worker is not None:
                worker.end()

    def _attempt(self, worker: _Worker | None, job: PartJob) -> tuple[_Worker | None, PartOutcome]:
        """Run ``job`` on ``worker``, or on a new one when it is None. The worker to keep for the next part, and the
        part's outcome."""
        started = time.monotonic()
        scratch = self.out_dir / SCRATCH / job.pn
        pid = worker.pid if worker is not None else None
        try:
            scratch.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            why = f"the scratch folder of {job.pn} couldn't be made: {error.strerror or error}"
            failure = PartFailure(SCRATCH_FAILED, type(error).__name__, why, "")
            return worker, PartOutcome(
                job.pn, False, error=failure, seconds=time.monotonic() - started, pid=pid
            )
        try:
            worker = worker or _Worker(
                self.out_dir, self._death_read, self.work, self.sys_path, self._cancel.is_set, self._stop_at
            )
            pid = worker.pid
            reply = self._exchange(worker, job, scratch)
        except (WorkerLost, DeadlinePassed) as lost:
            if worker is not None:
                worker.end()
            shutil.rmtree(scratch, ignore_errors=True)
            seconds = time.monotonic() - started
            if isinstance(lost, DeadlinePassed):
                why = f"the deadline passed while {job.pn} ran, and its worker was killed"
                return None, _stopped(job.pn, PART_STOPPED, why, seconds, pid)
            return None, _died(job.pn, str(lost), seconds, pid)
        except BaseException:
            if worker is not None:
                worker.end()
            raise
        kept: _Worker | None = worker
        if reply.get("reset") is not None:
            worker.end()
            kept = None
        shutil.rmtree(scratch, ignore_errors=True)
        return kept, _outcome(job.pn, reply, worker.pid)

    @staticmethod
    def _exchange(worker: _Worker, job: PartJob, scratch: Path) -> dict[str, Any]:
        worker.send({"op": "part", "pn": job.pn, "request": dict(job.request), "scratch": str(scratch)})
        reply = worker.receive()
        if reply.get("op") != "done" or reply.get("pn") != job.pn:
            raise WorkerLost("it sent a reply that isn't this part's")
        return reply

    def _remove_scratch(self, names: Sequence[str]) -> None:
        root = self.out_dir / SCRATCH
        for each in names:
            shutil.rmtree(root / each, ignore_errors=True)
        try:
            root.rmdir()
        except OSError:
            return
