# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A job's work on a thread of this process (spec 004's ``JobWork`` for work that isn't a command), for a tool body
that starts its own job: ``evidence.assess`` and ``version.seal``.

``start_thread`` starts ``run`` on a daemon thread. ``run`` returns the job's output, written atomically to the job's
output file before the work counts as exited, and its exit status. Anything ``run`` raises ends the work with status
1 and no output, logged. Work that fails also writes why to the job's log, bounded by its size, so a failed job
never has an empty log (bead bhn-krsec): each error finding of its output, or what it raised. ``terminate`` sets the work's ``cancel`` event, which ``run`` may ask, and waits up to its
grace for the work to end, plus the work's stop allowance: how long the work takes at most to stop once it sees the
cancel, such as a build's provider request, which ends only after the provider's cancel grace and its group's kill
(``kernel.build_stage.STOP_ALLOWANCE_S``).

Work with a commit point, such as a seal's publishing rename, asks ``settle`` immediately before it: under the work's
own lock it either finds a cancel the service accepted, and the work stops before its commit point, or settles the
work, whose outcome is then its own. The service's ``accept_cancel`` takes the same lock, so a cancel is accepted
only before the work settled and the work settles only before a cancel was accepted: a cancel that comes after the
commit point leaves the job its own result.

A caller that cancels the work for a reason of its own, such as a newer build's supersession, offers it with
``offering`` around its cancel: the reason is bound in the same step as the acceptance, so ``cancel_reason`` names
the reason of the cancel the service accepted first, and None when none was offered with it. Work that writes its
report from that reason asks ``conclude`` first, which settles the work and gives the reason under the same lock, so
no cancel is accepted after the report was written without it."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from time import monotonic

from benchhand_contracts.models.jobs.job_schema import JobProgress, ProcessIdentity

from benchhand_core.jobs import WorkLaunch
from benchhand_core.jobs.identity import process_identity
from benchhand_core.jobs.supervisor import LOG_TRUNCATED_LINE
from benchhand_core.jobs.work import BoundedLog, WaitTimedOut
from benchhand_core.storage.atomic import write_atomic

__all__ = ["WORK_FAILED", "ThreadWork", "start_thread"]

log = logging.getLogger("benchhand.jobs")

WORK_FAILED = 1
"""The exit status of work that raised or gave no result."""
_WAIT_POLL_S = 0.05
"""How often ``terminate`` looks at its clock while it waits for the work to end."""

Run = Callable[[], tuple[bytes | None, int]]


class ThreadWork:
    """One job's work on a thread. Its status is ``run``'s, or ``WORK_FAILED`` when ``run`` raised.
    ``stop_allowance_s`` is how long the work takes at most to end once it sees its cancel, beyond the grace."""

    def __init__(  # noqa: PLR0913 - the identity, the output, the name, the stop allowance and the log, each named
        self,
        identity: ProcessIdentity,
        output: Path,
        name: str,
        *,
        stop_allowance_s: float = 0.0,
        log_file: _LogFile | None = None,
    ) -> None:
        self._log_file = log_file
        self._identity = identity
        self._output = output
        self._name = name
        self._stop_allowance_s = stop_allowance_s
        self._clock = monotonic
        self._done = threading.Event()
        self.cancel = threading.Event()
        """Set by ``accept_cancel`` and ``terminate``: the work may stop early when it asks it."""
        self._gate = threading.Lock()
        self._settled = False
        self._accepted = False
        self._offered: object | None = None
        self._reason: object | None = None
        self._status = WORK_FAILED
        self._thread: threading.Thread | None = None
        self._progress: JobProgress | None = None
        self._on_progress: Callable[[float | None, str | None], None] | None = None

    @property
    def identity(self) -> ProcessIdentity:
        return self._identity

    @property
    def provider_id(self) -> None:
        return None

    def start(self, run: Run) -> None:
        def target() -> None:
            why = b""
            try:
                output, status = run()
                if status != 0:
                    why = _failure_lines(output, status)
                if output is not None:
                    write_atomic(self._output, output)
                self._status = status
            except Exception as error:  # noqa: BLE001 - the job fails, whatever went wrong
                log.exception("the job work %s failed", self._name)
                why = f"benchhand: the job failed: {type(error).__name__}: {error}\n".encode()
            finally:
                if self._log_file is not None:
                    self._log_file.write_and_close(why)
                self._done.set()

        self._thread = threading.Thread(target=target, name=self._name, daemon=True)
        self._thread.start()

    def exited(self) -> bool:
        return self._done.is_set()

    def report_progress(self, fraction: float | None, message: str | None) -> None:
        """Hold the work's progress, which ``jobs.status`` reads through ``progress`` (bead bhn-u5t3d). A fraction
        or message the contract's ``JobProgress`` refuses is dropped: progress never fails the work."""
        try:
            self._progress = JobProgress(fraction=fraction, message=message)
        except ValueError:
            log.warning("the job work %s reported progress its contract refuses", self._name)
            return
        if self._on_progress is not None:
            self._on_progress(fraction, message)

    def follow_progress(self, on_progress: Callable[[float | None, str | None], None]) -> None:
        """Tell ``on_progress`` each progress the work reports from now on, as the job service has it marked in
        ``jobs.changes`` (bead bhn-etzaf)."""
        self._on_progress = on_progress

    def progress(self) -> JobProgress | None:
        """The progress the work reported last, None before any."""
        return self._progress

    def wait_exited(self, timeout: float) -> bool:
        """Whether the work ended, waiting up to ``timeout`` seconds for it (``jobs.watch``)."""
        return self._done.wait(timeout)

    def settle(self) -> bool:
        """The work's commit point: True when it settles the work, whose outcome no cancel changes from then on;
        False when the service accepted a cancel first, so the work stops before its commit point."""
        with self._gate:
            if self._accepted:
                return False
            self._settled = True
            return True

    def conclude(self) -> object | None:
        """Settle the work as it ends, whatever its outcome, and give the reason offered with the cancel the service
        accepted before, else None: from then on no cancel is accepted, so a report the work writes next names every
        cancel that took. Work calls it just before it writes its report, a failure's included, so a cancel
        accepted between a report that names no reason and the work's end can't happen."""
        with self._gate:
            self._settled = True
            return self._reason if self._accepted else None

    def accept_cancel(self) -> bool:
        """Accept a cancel unless the work settled or ended (``JobWork.accept_cancel``); an accepted one sets
        ``cancel``. The first accepted cancel binds the reason offered with it, if any (``offering``)."""
        with self._gate:
            if self._settled or self._done.is_set():
                return False
            if not self._accepted:
                self._accepted = True
                self._reason = self._offered
            self.cancel.set()
            return True

    @contextlib.contextmanager
    def offering(self, reason: object) -> Iterator[None]:
        """Offer ``reason`` for a cancel the service accepts while this holds, the caller's own cancel on the job
        thread: nothing else cancels in between, as the thread runs one operation at a time."""
        with self._gate:
            self._offered = reason
        try:
            yield
        finally:
            with self._gate:
                self._offered = None

    @property
    def cancel_reason(self) -> object | None:
        """The reason offered with the cancel the service accepted first, else None."""
        with self._gate:
            return self._reason

    def terminate(self, grace_seconds: float) -> int:
        """Ask the work to stop, wait up to `grace_seconds` plus its stop allowance for it, on the monotonic clock,
        and return its status. Raises ``WaitTimedOut`` when it still runs then, so the job stays tracked."""
        self.cancel.set()
        due = self._clock() + grace_seconds + self._stop_allowance_s
        while not self._done.is_set():
            left = due - self._clock()
            if left <= 0:
                raise WaitTimedOut(f"the job work {self._name} did not end")
            self._done.wait(min(_WAIT_POLL_S, left))
        return self._status


def start_thread(
    launch: WorkLaunch, run: Callable[[ThreadWork], Run], name: str, *, stop_allowance_s: float = 0.0
) -> ThreadWork:
    """Start the work `run(work)` gives on a thread named `name`, writing its output to `launch.output`. The work's
    identity is this process's; `stop_allowance_s` is its stop allowance."""
    pid = os.getpid()
    identity = process_identity(pid)
    if identity is None:
        raise RuntimeError("the process has no identity")
    log_file = _LogFile.of(launch.log)
    work = ThreadWork(
        ProcessIdentity(pid=pid, identity=identity),
        launch.output,
        name,
        stop_allowance_s=stop_allowance_s,
        log_file=log_file,
    )
    try:
        work.start(run(work))
    except BaseException:
        if log_file is not None:
            log_file.write_and_close(b"")
        raise
    return work


class _LogFile:
    """The job's log, held open by a descriptor of its own past the launch, which closes the service's: the work
    writes why it failed once, bounded by the log's size, and closes it."""

    def __init__(self, fd: int, max_bytes: int) -> None:
        self._fd = fd
        self._max_bytes = max_bytes

    @classmethod
    def of(cls, bounded: BoundedLog) -> _LogFile | None:
        """A descriptor of its own on ``bounded``'s file, or None when it can't be had: the work then logs nothing."""
        try:
            return cls(os.dup(bounded.file.fileno()), bounded.max_bytes)
        except (OSError, ValueError):
            return None

    def write_and_close(self, data: bytes) -> None:
        """Append ``data`` within what is left of the log's size, with the truncation line when it doesn't fit,
        then close. A log that can't be written is left as it is."""
        try:
            if data:
                room = max(0, self._max_bytes - os.fstat(self._fd).st_size)
                kept = (
                    data
                    if len(data) <= room
                    else data[:room] + f"\n{LOG_TRUNCATED_LINE.format(self._max_bytes)}\n".encode()
                )
                os.write(self._fd, kept)
        except OSError:
            pass
        finally:
            os.close(self._fd)


def _failure_lines(output: bytes | None, status: int) -> bytes:
    """Why work that ended with ``status`` failed, as log lines: each error finding of its JSON ``output``, or the
    status alone when it gives none."""
    try:
        document = json.loads(output) if output is not None else None
    except ValueError:
        document = None
    findings = document.get("findings") if isinstance(document, dict) else None
    lines = [
        f"benchhand: {each.get('code')}: {each.get('message')}"
        for each in (findings if isinstance(findings, list) else [])
        if isinstance(each, dict) and each.get("severity") == "error"
    ]
    return (
        "\n".join(lines or [f"benchhand: the job failed with status {status} and gave no finding"]).encode()
        + b"\n"
    )
