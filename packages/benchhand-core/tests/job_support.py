# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Helpers for the job service tests: real processes that ignore SIGTERM, starts, and journal rows."""

from __future__ import annotations

import json
import signal
import socket
import sqlite3
import subprocess
import sys
import textwrap
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import Any

from benchhand_contracts.models.jobs.job_schema import JobJournalEntry
from benchhand_core.jobs import JobSpec, JobStart
from benchhand_core.jobs.database import JobsDatabaseFile, LockHold
from benchhand_core.jobs.finalise import FinishedJob
from benchhand_core.jobs.journal import JobJournal
from benchhand_core.storage.lock import hold_folder_lock
from repo_support import CHECKOUT
from wait_support import poll

PYTEST_ENV = CHECKOUT / "tools" / "pytest_env"
WAIT_PRELUDE = f"import sys\nsys.path.insert(0, {str(PYTEST_ENV)!r})\nfrom wait_support import wait_until\n"
"""The start of a child program that waits on an event: the child's path lacks tools/pytest_env, so it names it."""


class EmptyResult:
    """A finaliser for tests of the service itself, which don't run a chain and don't read a result: every job's
    result is `{}`. The tests that read a result start their jobs through the chain (tests/api)."""

    def finalise(self, finished: FinishedJob) -> bytes:
        return b"{}"


EMPTY_RESULT = EmptyResult()
CONTRACT = files("benchhand_contracts") / "schemas" / "jobs" / "job.schema.json"

# A job gets this long to start on a loaded host. A test that waits longer gives up.
STARTUP_SECONDS = 120.0

# A child and its grandchild that ignore SIGTERM and run for ten minutes; the child writes both pids.
FAMILY = textwrap.dedent("""
    import os, signal, subprocess, sys, time
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    with open(sys.argv[1] + ".tmp", "w") as out:
        out.write(f"{os.getpid()} {grandchild.pid}")
    os.replace(sys.argv[1] + ".tmp", sys.argv[1])
    time.sleep(600)
""")

# A child that dies on SIGTERM and a grandchild that ignores it. The child writes both pids once the
# grandchild reports that it ignores SIGTERM.
LINGERER = WAIT_PRELUDE + textwrap.dedent("""
    import os, signal, subprocess, sys, time
    ready = sys.argv[1] + ".ready"
    grandchild = subprocess.Popen([sys.executable, "-c", "import signal, sys, time; "
                                   "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                                   "open(sys.argv[1], 'w').close(); time.sleep(600)", ready])
    wait_until(lambda: os.path.exists(ready), 60, what="the grandchild to report that it ignores SIGTERM")
    with open(sys.argv[1] + ".tmp", "w") as out:
        out.write(f"{os.getpid()} {grandchild.pid}")
    os.replace(sys.argv[1] + ".tmp", sys.argv[1])
    time.sleep(600)
""")

# A command that leaves a grandchild behind and ends at once. It writes the pid the way the other
# scripts do (a temp file, then os.replace), so a reader sees the file whole or not at all. The optional
# second argument is a handshake prefix: once the output file is open the command creates "<prefix>.opened"
# (atomically), then waits for "<prefix>.go" before filling it. The test decides how long the file stays
# open and empty, with no sleeps.
LEAVER = WAIT_PRELUDE + textwrap.dedent("""
    import os, subprocess, sys, time
    grandchild = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
    with open(sys.argv[1] + ".tmp", "w") as out:
        if len(sys.argv) > 2:
            open(sys.argv[2] + ".opened.tmp", "w").close()
            os.replace(sys.argv[2] + ".opened.tmp", sys.argv[2] + ".opened")
            wait_until(lambda: os.path.exists(sys.argv[2] + ".go"), 120, what="the test to say go")
        out.write(str(grandchild.pid))
    os.replace(sys.argv[1] + ".tmp", sys.argv[1])
""")


# A job service in a child process. It starts each job of the JSON list in argv[2], one [tool, arguments, kind,
# argv] each, prints each job id on a line of its own, then sleeps until it is killed.
SERVICE_CHILD = textwrap.dedent("""
    import json, sys, time
    from benchhand_core.jobs import JobService, JobSpec, JobStart
    class Empty:
        def finalise(self, finished):
            return b"{}"
    service = JobService(sys.argv[1])
    for tool, arguments, kind, argv in json.loads(sys.argv[2]):
        handle = service.start(JobStart(tool, arguments, JobSpec(kind, argv), finaliser=Empty()))
        print(handle.job_id, flush=True)
    time.sleep(600)
""")


def folder_lock(project: Path) -> LockHold:
    """A project lock for a test project with no repository: the folder lock of `project` itself, an exclusive
    `flock` with the store lock's bound. The job service takes it only to move files (design-v8.7 §13 `jobs/`)."""
    return partial(hold_folder_lock, project)


def running(pid: int) -> bool:
    """Whether `pid` runs: a zombie waiting to be reaped has ended."""
    ps = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False, timeout=10
    )
    state = ps.stdout.strip()
    return bool(state) and not state.startswith("Z")


def wait_until(predicate: Callable[[], Any], timeout: float = 10.0) -> bool:
    """Whether `predicate` became true within `timeout` seconds; a predicate exception propagates."""
    return poll(predicate, timeout)


def unkeyed(spec: JobSpec, tool: str = "jobs.start") -> JobStart:
    """A start of `spec` by a call of `tool` with no arguments and no idempotency key."""
    return JobStart(tool=tool, arguments={}, spec=spec, finaliser=EMPTY_RESULT)


def rows(project: Path) -> dict[str, dict[str, Any]]:
    """Every committed row of the project's `jobs` table, read straight from the file: job id to its entry."""
    connection = sqlite3.connect(project / ".benchhand" / "jobs.sqlite")
    try:
        found = connection.execute("SELECT job_id, entry FROM jobs").fetchall()
    finally:
        connection.close()
    return {job_id: json.loads(entry) for job_id, entry in found}


def queued_entry(project: Path, job_id: str, owner: dict[str, Any], **overrides: Any) -> JobJournalEntry:
    """A `queued` entry of job `job_id` owned by `owner` (`pid` and `identity`), as a start commits it: the
    contract's first example with no process, no key and `overrides` (wire names)."""
    fields = {
        **json.loads(CONTRACT.read_text())["$defs"]["JobJournalEntry"]["examples"][0],
        "jobId": job_id,
        "idempotencyKey": None,
        "arguments": {},
        "status": "queued",
        "resultPath": None,
        "resultSha256": None,
        "exitCode": None,
        "finishedAt": None,
        "host": socket.gethostname(),
        "owner": owner,
        "process": None,
        "startedAt": None,
        "logPath": str(project / ".benchhand" / "logs" / "jobs" / f"{job_id}.log"),
    }
    return JobJournalEntry.model_validate(fields | overrides)


def journal_row(project: Path, pids: Any, job_id: str = "stale0000001", **overrides: Any) -> dict[str, Any]:
    """Commit a `running` row of another service, one whose owner and supervisor ended unless `overrides` say
    otherwise, through the journal itself. With `status="queued"`, the row stays queued with no process, as a start
    killed between its commit and its spawn leaves it. Returns the entry."""
    ended = pids.ended_pid()
    leader = {"pid": ended, "identity": "ended"}
    fields = {k: v for k, v in overrides.items() if k not in ("process", "owner")}
    queued = queued_entry(project, job_id, overrides.get("owner", leader), **fields)
    journal = JobJournal(JobsDatabaseFile(project))
    try:
        with journal.start() as transaction:
            transaction.insert_queued(queued)
        if overrides.get("status") == "queued":
            return queued.model_dump(mode="json", by_alias=True)
        running = queued.model_dump(by_alias=True) | {
            "status": "running",
            "process": overrides.get("process", leader),
            "startedAt": queued.created_at,
        }
        journal.write(JobJournalEntry.model_validate(running))
    finally:
        journal.close()
    return running


def read_only_write(connection: sqlite3.Connection, columns: Any) -> None:
    """A stand-in for the journal's `_write` that fails as a read-only database does, which turns it off."""
    error = sqlite3.OperationalError("attempt to write a readonly database")
    error.sqlite_errorcode = sqlite3.SQLITE_READONLY  # type: ignore[attr-defined]
    raise error


def python(code: str, *args: str) -> list[str]:
    return [sys.executable, "-c", code, *args]


class Pids:
    """Process ids a test learned of, killed at the end whatever the test did."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.known: list[int] = []

    def family(self, path: Path, timeout: float = STARTUP_SECONDS) -> tuple[int, int]:
        assert wait_until(path.exists, timeout), f"the job did not write its pids to {path} within {timeout}s"
        child, grandchild = (int(pid) for pid in path.read_text().split())
        self.known += [child, grandchild]
        return child, grandchild

    def sleeper(self) -> subprocess.Popen[bytes]:
        """A live session leader that is no job."""
        sleep = [
            sys.executable,
            "-c",
            "import time; time.sleep(600)",
        ]  # alive until `Pids` kills it; nothing waits
        process = subprocess.Popen(sleep, start_new_session=True)
        self.known.append(process.pid)
        return process

    def ended_pid(self) -> int:
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        return process.pid

    def assert_gone(self, *pids: int) -> None:
        for pid in pids:
            assert wait_until(lambda pid=pid: not running(pid)), f"process {pid} survived"


@dataclass
class ServiceChild:
    """A job service in a child process, with the ids of the jobs it started, for a test to kill outright."""

    process: subprocess.Popen[str]
    job_ids: list[str]

    def kill(self) -> None:
        """SIGKILL the service, so nothing of it can clean up, and reap it."""
        self.process.send_signal(signal.SIGKILL)
        self.process.wait(timeout=STARTUP_SECONDS)
        assert self.process.stdout is not None
        self.process.stdout.close()


def service_child(
    project: Path, starts: Sequence[tuple[str, dict[str, Any], str, list[str]]]
) -> ServiceChild:
    """Run a job service of `project` in a child process that starts each (tool, arguments, kind, argv) of `starts`
    and keeps running. Returns once it reported every job id; the caller kills it."""
    process = subprocess.Popen(
        python(SERVICE_CHILD, str(project), json.dumps(starts)), stdout=subprocess.PIPE, text=True
    )
    assert process.stdout is not None
    child = ServiceChild(process, [])
    try:
        child.job_ids = [process.stdout.readline().strip() for _ in starts]
        assert all(child.job_ids), "the service child did not report every job it started"
    except BaseException:
        child.kill()
        raise
    return child
