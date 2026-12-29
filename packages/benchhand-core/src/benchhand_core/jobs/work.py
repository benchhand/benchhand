# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The work a job runs, as the service sees it (spec 004 FR-056, research R18).

The service runs every job through `JobWork`, so a command under a supervisor (`SupervisedProcess`) and spec 010's
provider request share one lifecycle. A `WorkLauncher` builds the work, and the service calls it at the spawn point,
after the `queued` row is committed and read back (FR-050); the work exists, and runs, only from then on.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Protocol

from benchhand_contracts.models.jobs.job_schema import ProcessIdentity

from benchhand_core.jobs.limits import DEFAULT_LOG_MAX_BYTES


@dataclass(frozen=True)
class BoundedLog:
    """Where a command's stdout and stderr go: `file`, which receives at most `max_bytes` bytes of it, then
    the truncation line (FR-055). The command runs on past the bound."""

    file: IO[bytes]
    max_bytes: int = DEFAULT_LOG_MAX_BYTES


class WaitTimedOut(TimeoutError):
    """A `terminate` raises this when it gave up waiting for work that may still end by itself. The service keeps
    the job tracked, whatever `exited()` says by then, so a later reap records the work's real outcome."""


class JobWork(Protocol):
    """What the service needs from the work of a running job.

    `identity` is the process identity the job's row records. Several jobs may share one, as jobs on one resident
    provider do. It is judged only after a restart, from the row, and never used to signal. During a session
    `exited()` alone decides that the work is done.
    """

    @property
    def identity(self) -> ProcessIdentity: ...

    @property
    def provider_id(self) -> str | None:
        """The provider that runs the work, which a kind's registration approves (FR-054); None for a command."""
        ...

    def exited(self) -> bool:
        """Whether the work is over, and the service may reap it. Cheap, and safe to call again."""
        ...

    def accept_cancel(self) -> bool:
        """Accept a cancel of the work, unless its outcome is decided, in one step, so a work that settles
        concurrently can't do so between the answer and the cancel: True when the cancel is accepted, and from then
        on the work can't settle by itself; False when its outcome was decided, so the stop that follows leaves the
        job its own status. It is decided once `exited()`, and may be before: a provider request settles at its
        answer, which it then writes to the job's output, and a thread's work at its commit point. The service asks
        it once for each cancel, before `terminate`. Cheap, and safe to call again."""
        ...

    def terminate(self, grace_seconds: float) -> int:
        """Stop the work if it still runs: ask it to stop, and end it by force once `grace_seconds` have passed.
        The service passes the grace its launcher got in `WorkLaunch`; a `SupervisedProcess` escalates after that
        one whatever is passed here. Returns its exit status. A POSIX process gives its own, a negative one for the
        signal that ended it; other work gives 0 for success and 1 for failure (FR-058). Idempotent: once the work
        is over it only returns the status. If it raises on work that is over, the job fails without a status, or
        ends `cancelled` when the service accepted its cancel. If it raises on work that still runs, the job stays
        tracked, and a cancel the service accepted still ends it `cancelled` at the reap that ends it. It raises
        `WaitTimedOut` when it stopped waiting for work that may still end: the job stays tracked then even if the
        work has exited since, and the next reap records its outcome, not a failure to read its status."""
        ...


@dataclass(frozen=True)
class WorkLaunch:
    """What the service gives a launcher: the job's id, the folder it runs from, the file it writes its result
    to, the log to write its output to and the grace period of a stop. `write_output` writes the bytes of the
    result to `output` whole, for work in this process: into the job logs folder when `output` is the default
    one, opened with no link followed and held to the project the job started in, so a project moved while the job
    ran gets no write. None where the launcher's caller made no service: the work writes `output` by its path."""

    job_id: str
    cwd: Path
    output: Path
    log: BoundedLog
    grace_seconds: float
    write_output: Callable[[bytes], None] | None = None


WorkLauncher = Callable[[WorkLaunch], JobWork]
"""Builds and starts a job's work. The service calls it without holding its lock, so a launch that takes long, a
provider's cold start, holds up no other job's call. The service owns the work, and stops it on a later error, only
once the launcher returns it. A launcher that raises must first undo what it started itself, as `SupervisedProcess` does."""
