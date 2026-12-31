# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The installed-build runner's containment (spec 017 FR-002, FR-048 to FR-050, research R15).

Every call under test runs in a child of the harness, in its own process group, with ``PYTHONPATH`` and
``VIRTUAL_ENV`` cleared and a working directory in the round's scratch. The runner samples the summed RSS of the
group and every process it launched with ``ps`` on every platform, and kills the group when a call passes its
deadline, the sum passes the memory cap or the scratch tree passes its total. Each child stream is kept up to a
fixed byte bound per call. After any end, a normal one, a breach or an interruption, the runner reaps every process
it launched before it starts a replacement. A reap that leaves one running stops the lane, which then starts
nothing new.

The memory cap is sampled, not set with ``ulimit -v``: a per-process address-space limit can't bound the sum over
a worker and its descendants that O2 judges (lead ruling on bhn-mv7d7)."""

from __future__ import annotations

import contextlib
import math
import os
import queue
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import IO

from release_eval.guard import CLEARED_VARIABLES

OUTPUT_BOUND_BYTES = 1 << 20
"""The most bytes kept of one child stream per call (R15: 1 MiB)."""
SCRATCH_TOTAL_BYTES = 20 << 30
"""The most bytes a round's scratch tree holds, kept examples and logs included (R15: 20 GiB)."""
SAMPLE_SECONDS = 0.05
SCRATCH_SAMPLE_SECONDS = 1.0
REAP_SECONDS = 5.0
BUILD_SECONDS = 600.0
_PS_SECONDS = 5.0
CLEANUP_CENSUS_ATTEMPTS = 2
"""How many times one cleanup census asks ``ps`` when it times out: one retry, within the census's budget."""
_CHUNK_BYTES = 65536
_LINES_PER_SAMPLE = 1024
"""The most queued lines a request reads between two watchdog samples."""


class Breach(StrEnum):
    """Why the runner killed a child before it finished."""

    deadline = "deadline"
    memory = "memory"
    scratch_total = "scratch_total"


class OutsideScratchError(ValueError):
    """A path the harness would damage, edit or delete resolves outside the scratch root (FR-048)."""


class CleanupFailedError(RuntimeError):
    """A process the runner launched outlived its kill (FR-049)."""


class LaneStoppedError(RuntimeError):
    """The lane stopped after a failed cleanup, and starts nothing new (FR-049)."""


def child_environment(environ: Mapping[str, str] = os.environ) -> dict[str, str]:
    """The environment of every benchhand child: ``environ`` without ``PYTHONPATH`` and ``VIRTUAL_ENV``."""
    return {key: value for key, value in environ.items() if key not in CLEARED_VARIABLES}


def build_celcheck(source: Path, out: Path, environ: Mapping[str, str] = os.environ) -> None:
    """Build the compile tool from ``source`` into ``out`` with the local Go toolchain and no cgo, bounded by
    ``BUILD_SECONDS``; a failed or stalled build raises."""
    subprocess.run(  # noqa: S603
        ["go", "build", "-trimpath", "-o", str(out), "."],  # noqa: S607
        cwd=source,
        env={**environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0"},
        check=True,
        capture_output=True,
        timeout=BUILD_SECONDS,
    )


def resolve_in_scratch(scratch_root: Path, path: Path) -> Path:
    """``path`` with every link followed, refused before any action when it leaves ``scratch_root``."""
    root = scratch_root.resolve()
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise OutsideScratchError(f"{path} resolves to {resolved}, outside the scratch root {root}")
    return resolved


def scratch_bytes(root: Path) -> int:
    """The summed size of every file under ``root``, links counted as themselves."""
    total = 0
    for folder, _, names in os.walk(root):
        for name in names:
            try:
                total += (Path(folder) / name).lstat().st_size
            except FileNotFoundError:
                continue
    return total


@dataclass(frozen=True)
class Process:
    pid: int
    ppid: int
    pgid: int
    rss_bytes: int
    zombie: bool


def process_table(timeout: float = _PS_SECONDS) -> list[Process]:
    """Every process ``ps`` lists, on macOS and Linux alike; ``ps`` gets at most ``timeout`` seconds."""
    listed = subprocess.run(
        ["ps", "-A", "-o", "pid=,ppid=,pgid=,rss=,stat="],
        capture_output=True,
        text=True,
        check=True,
        timeout=timeout,
    )
    table = []
    for line in listed.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 5:
            pid, ppid, pgid, rss = (int(value) for value in fields[:4])
            table.append(Process(pid, ppid, pgid, rss * 1024, fields[4].startswith("Z")))
    return table


def launched_processes(table: Sequence[Process], group: int) -> list[Process]:
    """The live members of ``group`` and every live descendant of one, whatever group it moved to."""
    # Cleanup assumes children stay in the group: one that leaves it and loses its parent is out of reach.
    children: dict[int, list[Process]] = {}
    for process in table:
        children.setdefault(process.ppid, []).append(process)
    found = {process.pid: process for process in table if process.pgid == group}
    pending = list(found)
    while pending:
        for child in children.get(pending.pop(), []):
            if child.pid not in found:
                found[child.pid] = child
                pending.append(child.pid)
    return [process for process in found.values() if not process.zombie]


@dataclass(frozen=True)
class Census:
    """What a child's group holds at one moment: its live processes and their summed memory."""

    processes: int
    rss_bytes: int


@dataclass(frozen=True)
class ChildLimits:
    """A child's bounds: the frozen memory cap of its target or suite, and the fixed output and scratch bounds."""

    memory_cap_bytes: int
    output_bound_bytes: int = OUTPUT_BOUND_BYTES
    scratch_total_bytes: int = SCRATCH_TOTAL_BYTES


@dataclass(frozen=True)
class Placement:
    """Where a child runs: its working directory, inside the round's scratch root (FR-002, FR-005), and its
    environment: ``env`` replaces ``child_environment()`` for a child that gets only named variables (FR-047)."""

    scratch_root: Path
    cwd: Path
    env: Mapping[str, str] | None = None


@dataclass(frozen=True)
class ContainedRun:
    """What one call or one run of a child gave, as the runner observed it from outside."""

    breach: Breach | None
    elapsed_seconds: float
    peak_rss_bytes: int
    stdout: bytes
    stderr: bytes
    dropped_bytes: int
    returncode: int | None = None
    """None while the child of a session still runs."""
    deadline_seconds: float = math.inf
    """The deadline the call was given, so a kill at it can be told from the call's own limit. Infinite when a
    caller doesn't say, which reads as the call's own limit."""
    ended_at: float | None = None
    """The wall time the call ended, before any shutdown grace; None when the runner didn't observe it."""
    monitored: bool = True
    """Every census until the call ended succeeded, and at least one did: its memory was watched throughout. A
    census in the shutdown grace can still find a memory breach, but never makes a call monitored."""

    @classmethod
    def unsent(cls, deadline_seconds: float, elapsed_seconds: float) -> ContainedRun:
        """The run of a call whose deadline passed before it was sent, while its child started: a deadline breach,
        its bounds unobserved."""
        return cls(
            Breach.deadline,
            elapsed_seconds,
            0,
            b"",
            b"",
            0,
            deadline_seconds=deadline_seconds,
            monitored=False,
        )


def _end_of(start: float, deadline_seconds: float, until: float | None) -> float:
    """The monotonic time a call that began at ``start`` must end by: ``until`` when an enclosing call sets it."""
    return start + deadline_seconds if until is None else until


class _BoundedStream:
    """One child stream, read on a daemon thread, keeping at most ``bound`` bytes per window, the span between two
    takes. Bytes mode keeps the first ``bound`` bytes; line mode queues each line, and taking a queued line gives
    no room back, so the bound holds over the whole call. Lines a window leaves queued count toward the next. The
    rest is read and dropped, so the child never blocks on a full pipe."""

    def __init__(self, stream: IO[bytes], bound: int, *, lines: bool) -> None:
        self._stream = stream
        self._bound = bound
        self._lines = lines
        self._lock = threading.Lock()
        self._kept = bytearray()
        self._dropped = 0
        self._spent = 0
        self._queued_bytes = 0
        self._queue: queue.Queue[bytes] = queue.Queue()
        self.closed = threading.Event()
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self) -> None:
        read = getattr(self._stream, "read1", self._stream.read)
        try:
            while chunk := read(_CHUNK_BYTES):
                with self._lock:
                    self._take(chunk)
        except (OSError, ValueError):
            pass
        finally:
            self.closed.set()

    def _take(self, chunk: bytes) -> None:
        while self._lines and b"\n" in chunk:
            head, _, chunk = chunk.partition(b"\n")
            self._keep(head)
            if self._kept:
                self._queue.put(bytes(self._kept))
                self._queued_bytes += len(self._kept)
                self._kept.clear()
        self._keep(chunk)

    def _keep(self, data: bytes) -> None:
        kept = data[: max(self._bound - self._spent, 0)]
        self._kept += kept
        self._spent += len(kept)
        self._dropped += len(data) - len(kept)

    def next_line(self) -> bytes | None:
        """The oldest queued line, or None when none is queued."""
        try:
            line = self._queue.get_nowait()
        except queue.Empty:
            return None
        with self._lock:
            self._queued_bytes -= len(line)
        return line

    def take(self) -> tuple[bytes, int]:
        """The bytes kept since the last take and the count dropped, and a fresh window."""
        with self._lock:
            kept, dropped = bytes(self._kept), self._dropped
            self._kept.clear()
            self._dropped = 0
            self._spent = self._queued_bytes
        return kept, dropped

    def join(self, seconds: float) -> None:
        self._thread.join(seconds)


@dataclass
class _Watch:
    limits: ChildLimits
    scratch_root: Path
    group: int
    peak_rss_bytes: int = 0
    live: int = 1
    """How many processes of the group the last sample found."""
    samples: int = 0
    """How many censuses succeeded."""
    misses: int = 0
    """How many censuses failed or timed out."""
    _next_scratch: float = field(default=0.0)

    @property
    def monitored(self) -> bool:
        return self.samples > 0 and self.misses == 0

    def breach(self, now: float, end: float) -> Breach | None:
        if now >= end:
            return Breach.deadline
        if self._census(now, end) is Breach.memory:
            return Breach.memory
        # The scratch check doesn't depend on the census: a host that can't list processes still has its disk
        # watched.
        if now >= self._next_scratch:
            self._next_scratch = now + SCRATCH_SAMPLE_SECONDS
            if scratch_bytes(self.scratch_root) > self.limits.scratch_total_bytes:
                return Breach.scratch_total
        return None

    def _census(self, now: float, end: float) -> Breach | None:
        """Sample the group's memory, the wait bounded by what is left until ``end``. A census the host couldn't
        give is counted as a miss and never ends the call: the call ends unmonitored instead. One that ``end``
        itself cut short isn't a miss: the call ended during it. A census given its full wait and timing out is a
        miss however late the handler runs."""
        timeout = min(_PS_SECONDS, end - now)
        try:
            launched = launched_processes(process_table(timeout), self.group)
        except subprocess.TimeoutExpired:
            if timeout >= _PS_SECONDS or time.monotonic() < end:
                self.misses += 1
            return None
        except (OSError, subprocess.SubprocessError):
            self.misses += 1
            return None
        self.samples += 1
        self.live = len(launched)
        rss = sum(process.rss_bytes for process in launched)
        self.peak_rss_bytes = max(self.peak_rss_bytes, rss)
        return Breach.memory if rss > self.limits.memory_cap_bytes else None


def _signal_processes(group: int | None, processes: Sequence[Process]) -> None:
    """SIGKILL to ``group``, when there is one, and to each of ``processes``, gone ones ignored."""
    targets = [(os.kill, process.pid) for process in processes]
    for kill, target in [*([(os.killpg, group)] if group is not None else []), *targets]:
        try:
            kill(target, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            continue


def _write_all(stream: IO[bytes], data: bytes) -> None:
    """Write and flush ``data``; a child that dies or is reaped mid-write ends it."""
    with contextlib.suppress(OSError, ValueError):
        stream.write(data)
        stream.flush()


class Lane:
    """The children of one suite step, started one at a time (FR-050). A failed cleanup or a full scratch stops
    the lane: it keeps the reason and refuses every later start (FR-049, FR-050). A deadline or memory breach
    alone doesn't: the next start is the fresh child R15 asks for."""

    def __init__(self) -> None:
        self.stopped: str | None = None

    def start(
        self, argv: Sequence[str | Path], placement: Placement, limits: ChildLimits, *, session: bool = False
    ) -> ContainedChild:
        """A started child, its working directory checked against the scratch root; refused once stopped."""
        if self.stopped is not None:
            raise LaneStoppedError(f"the lane stopped and starts nothing new: {self.stopped}")
        resolve_in_scratch(placement.scratch_root, placement.cwd)
        return ContainedChild(self, argv, placement, limits, session=session)


class ContainedChild:
    """One child under the runner's bounds, started by ``Lane.start``. ``run`` waits for it to end;
    ``request`` writes one line to a session child and waits for its one-line reply. Leaving the ``with`` block,
    by any route, an interruption included, reaps it."""

    def __init__(
        self,
        lane: Lane,
        argv: Sequence[str | Path],
        placement: Placement,
        limits: ChildLimits,
        *,
        session: bool,
    ) -> None:
        self._lane = lane
        self._limits = limits
        self._scratch_root = placement.scratch_root
        self.process = subprocess.Popen(
            [str(part) for part in argv],
            cwd=placement.cwd,
            env=child_environment() if placement.env is None else dict(placement.env),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        if self.process.stdout is None or self.process.stderr is None:
            raise RuntimeError("Popen gave no pipe")
        self._stdout = _BoundedStream(self.process.stdout, limits.output_bound_bytes, lines=session)
        self._stderr = _BoundedStream(self.process.stderr, limits.output_bound_bytes, lines=False)
        self._reaped = False

    @property
    def group(self) -> int:
        return self.process.pid

    def __enter__(self) -> ContainedChild:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self.reap()

    def _watch(
        self,
        deadline_seconds: float,
        done: Callable[[], bool],
        settle_seconds: float = 0.0,
        until: float | None = None,
    ) -> tuple[Breach | None, float, int, float, bool]:
        """Sample the child until ``done`` or a breach; with ``settle_seconds``, keep sampling memory and scratch
        while what the child launched gets up to that long to end by itself, so a breach in the grace is the
        result too. Scratch is checked once more off the sample schedule before the grace, since a
        shutdown can remove a file that passed the total between two samples. Gives the breach, the seconds until
        ``done`` or the breach, the peak RSS, the wall time then, before any grace, which is when the call ended,
        and whether the call was monitored, decided then too. ``until`` is an absolute monotonic deadline that
        replaces ``deadline_seconds`` as the end, for a call that is part of a longer one. The caller reaps, then
        checks scratch last."""
        watch = _Watch(self._limits, self._scratch_root, self.group)
        start = time.monotonic()
        end = _end_of(start, deadline_seconds, until)
        while True:
            # One sample before the first ``done``, so a call that ends at once still had its memory observed.
            breach = watch.breach(time.monotonic(), end)
            if breach is not None:
                break
            if done():
                # A census or scratch scan can run past ``end``: what ``done`` takes after it came too late.
                breach = Breach.deadline if time.monotonic() >= end else None
                break
            time.sleep(SAMPLE_SECONDS)
        elapsed, ended_at, monitored = time.monotonic() - start, time.time(), watch.monitored
        if breach is None and scratch_bytes(self._scratch_root) > self._limits.scratch_total_bytes:
            breach = Breach.scratch_total
        settle_end = time.monotonic() + settle_seconds
        while breach is None and watch.live and (now := time.monotonic()) < settle_end:
            breach = watch.breach(now, settle_end)
            if breach is None and watch.live:
                time.sleep(SAMPLE_SECONDS)
        return breach, elapsed, watch.peak_rss_bytes, ended_at, monitored

    def _scratch_last(self, breach: Breach | None) -> Breach | None:
        """Check scratch once more after the reap, after a breach too: a child can write past the total between
        two samples and then exit, hang or blow its cap (FR-050). A breach keeps its kind for O2, and a full
        scratch stops the lane whatever ended the call."""
        if (
            breach is Breach.scratch_total
            or scratch_bytes(self._scratch_root) > self._limits.scratch_total_bytes
        ):
            self.reap()
            self._lane.stopped = f"the round's scratch passed {self._limits.scratch_total_bytes} bytes"
            breach = breach or Breach.scratch_total
        return breach

    def run(self, deadline_seconds: float, settle_seconds: float = 0.0) -> ContainedRun:
        """Wait for the child to end within ``deadline_seconds``, then reap what it left. With ``settle_seconds``,
        what the child launched gets up to that long after a child that ended by itself, to finish its own
        shutdown first, under the same memory and scratch watch; a breach is reaped at once. Scratch is checked
        last, after the reap."""
        if self.process.stdin is not None:
            self.process.stdin.close()
        breach, elapsed, peak, ended_at, monitored = self._watch(
            deadline_seconds, lambda: self.process.poll() is not None, settle_seconds
        )
        self.reap()
        self._stdout.join(REAP_SECONDS)
        self._stderr.join(REAP_SECONDS)
        stdout, dropped_out = self._stdout.take()
        stderr, dropped_err = self._stderr.take()
        return ContainedRun(
            self._scratch_last(breach),
            elapsed,
            peak,
            stdout,
            stderr,
            dropped_out + dropped_err,
            returncode=self.process.returncode,
            deadline_seconds=deadline_seconds,
            ended_at=ended_at,
            monitored=monitored,
        )

    def request(
        self,
        line: bytes,
        deadline_seconds: float,
        accept: Callable[[bytes], bool] = lambda reply: True,
        until: float | None = None,
    ) -> ContainedRun:
        """Write ``line`` to a session child and wait for the first stdout line ``accept`` takes, skipping the
        others, all within ``deadline_seconds``. The write runs on its own thread, so a child that stops reading
        still meets the deadline, and the skipped lines are read in batches with a watchdog sample between two.
        A breach reaps the child; so does its exit, which ``returncode`` then reports. A reply taken after the deadline,
        once a watchdog sample that ran past it returned, is a deadline breach, and the run carries no reply. With
        ``until``, the absolute monotonic time the deadline is, ``deadline_seconds`` only says what the call was
        given: a request that is one step of a longer call is cut at the longer call's end."""
        if self.process.stdin is None:
            raise RuntimeError("Popen gave no stdin")
        replies: list[bytes] = []

        def replied() -> bool:
            for _ in range(_LINES_PER_SAMPLE):
                reply = self._stdout.next_line()
                if reply is None:
                    return self.process.poll() is not None
                if accept(reply):
                    replies.append(reply)
                    return True
            return False

        data = line.rstrip(b"\n") + b"\n"
        threading.Thread(target=_write_all, args=(self.process.stdin, data), daemon=True).start()
        breach, elapsed, peak, ended_at, monitored = self._watch(deadline_seconds, replied, until=until)
        if breach is not None or not replies:
            self.reap()
        breach = self._scratch_last(breach)
        _, dropped_out = self._stdout.take()
        stderr, dropped_err = self._stderr.take()
        reply = replies[0] if replies and breach is not Breach.deadline else b""
        return ContainedRun(
            breach,
            elapsed,
            peak,
            reply,
            stderr,
            dropped_out + dropped_err,
            returncode=self.process.poll(),
            deadline_seconds=deadline_seconds,
            ended_at=ended_at,
            monitored=monitored,
        )

    def _launched(self, until: float) -> list[Process]:
        """The processes the child launched, listed by monotonic time ``until``. When ``ps`` fails or can't answer
        in time, the known group still gets its kill, and the lane stops, since the cleanup can't be verified
        (FR-049)."""
        try:
            return launched_processes(self._cleanup_census(until), self.group)
        except (OSError, subprocess.SubprocessError) as error:
            _signal_processes(self.live_group(), [])
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.process.wait(REAP_SECONDS)
            reason = (
                f"ps failed while cleaning up group {self.group}, so the cleanup can't be verified: {error}"
            )
            self._lane.stopped = reason
            raise CleanupFailedError(reason) from error

    @staticmethod
    def _cleanup_census(until: float) -> list[Process]:
        """``process_table()``, asked at most ``CLEANUP_CENSUS_ATTEMPTS`` times when ``ps`` times out, each wait
        bounded by what is left until ``until``; a failure, no time left, or an answer that arrives after ``until``
        goes to the caller as a timeout."""
        for attempt in range(1, CLEANUP_CENSUS_ATTEMPTS + 1):
            left = until - time.monotonic()
            if left <= 0:
                break
            try:
                table = process_table(min(_PS_SECONDS, left))
            except subprocess.TimeoutExpired:
                if attempt == CLEANUP_CENSUS_ATTEMPTS:
                    raise
                continue
            if time.monotonic() > until:
                raise subprocess.TimeoutExpired(["ps"], left)
            return table
        raise subprocess.TimeoutExpired(["ps"], 0.0)

    def census(self) -> Census:
        """The live processes of the child's group and their summed RSS now, the sample ``_Watch`` takes in a call.
        Raises what ``ps`` raises when it fails or doesn't answer in time."""
        launched = launched_processes(process_table(), self.group)
        return Census(len(launched), sum(process.rss_bytes for process in launched))

    def live_group(self) -> int | None:
        """The child's process group while its leader is unreaped, which keeps the group id its own; None once the
        leader is reaped, when the number could belong to another group and only the launched processes are
        signalled."""
        return self.group if self.process.poll() is None else None

    def reap(self) -> None:
        """Kill the group and every process it launched, wait for them, and stop the lane if one survives. A group
        whose leader was already reaped isn't signalled by its old number."""
        if self._reaped:
            return
        launched = self._launched(time.monotonic() + CLEANUP_CENSUS_ATTEMPTS * _PS_SECONDS)
        _signal_processes(self.live_group(), launched)
        try:
            self.process.wait(REAP_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        pids = {process.pid for process in launched} | {self.process.pid}
        end = time.monotonic() + REAP_SECONDS
        while survivors := [p.pid for p in self._launched(end) if p.pid in pids]:
            if time.monotonic() >= end:
                reason = f"processes {sorted(survivors)} of group {self.group} outlived their kill"
                self._lane.stopped = reason
                raise CleanupFailedError(reason)
            time.sleep(SAMPLE_SECONDS)
        self._reaped = True
        if self.process.stdin is not None and not self.process.stdin.closed:
            with contextlib.suppress(OSError):
                self.process.stdin.close()
