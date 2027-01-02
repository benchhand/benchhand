# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The job runner: each hook call runs its FreeCAD work as one headless job of its own (spec 015, FR-027 to FR-031,
FR-043, FR-047, FR-062, FR-066 to FR-068; research R8; data-model.md, FreeCAD job).

``run_job(hook, script, params, ctx, environment)`` runs the job in the selected ``freecad`` environment, the built
folder ``environment`` that holds ``site/``, ``user/`` and ``Mod/`` (FR-023, FR-069): the caller names it, and the
runner never derives it from where its own code was imported. It makes a scratch folder private to the call in the provider's temp folder,
outside ``outDir``, and writes a ``JobSpec`` there with a fresh ``run_id`` and a result path in the same folder. It
starts the watchdog ``job_guard.py`` with ``start_new_session=True``, so the watchdog leads the job's own process
group and session, and the watchdog starts ``freecadcmd <script> -P <environment>/site`` in that group. The watchdog
runs under a Python: the provider's own, or under FreeCAD, whose ``sys.executable`` is ``freecadcmd``, the Python
FreeCAD bundles (``watchdog_python``). The provider holds the only write
end of the watchdog's pipe; the watchdog ends the group when the pipe reaches end-of-file, so a provider that dies
takes its jobs with it (FR-047, FR-051, FR-066).

The runner then reads the result until the first of:

- a complete result that validates against ``provider/freecad-job`` and carries this run's id: the runner stops
  waiting at once, without waiting for the job to exit (FR-030);
- the job's exit: the runner reads the result once more, so a job that ends between two reads isn't lost, and a
  result that is still missing, partial, stale or invalid fails the hook with ``freecad.job_result_invalid``
  (FR-029). A read before the exit that finds no valid result only waits for the next;
- ``$/cancelRequest``, from the host's deadline or the client: the runner raises ``RequestCancelled``. The runner
  has no deadline of its own (FR-062).

Whichever comes first, the runner stops the job before it returns or raises: ``SIGTERM`` to the watchdog, which ends
its group with ``SIGTERM``, a fixed grace and ``SIGKILL``, a lingering child included; then the runner reaps the
watchdog. A cancel that came while it stopped the job or removed the scratch folder still raises
``RequestCancelled``, after that cleanup. A watchdog that hasn't ended within its grace and a margin gets ``SIGKILL``
to its own group. The runner signals only the watchdog and its group, never the provider's group, so the provider and
its other calls keep running. A valid result found while the job ran is then read once more, with the group gone, and returned only if
that read gives the same result: a job that writes its result in place, against FR-028, can be read part way, and a
result that went on to pass ``RESULT_MAX_BYTES`` or changed fails the hook. The scratch folder is removed after that
and before the hook answers, so ``outDir`` holds only what the result lists (FR-068).

A provider that exits mid-request, at ``exit`` or at the end of its input, runs ``end_jobs`` first, which it registers
with ``Provider.at_exit``: every running job's group gets ``SIGKILL`` at once, without the watchdog's grace, which the
provider's exit can't wait out (spec 010 FR-022), then the watchdogs are reaped and the scratch folders removed, all
within ``EXIT_SECONDS``. A folder still there then is left, and said so on stderr. No job starts after that: a start
still copying its folders when the exit begins removes its own folder and raises ``RequestCancelled``. A call whose
job the exit ended without a valid result raises ``RequestCancelled``, not ``freecad.job_result_invalid``: the job
didn't fail, the provider ended it, and no result is claimed for what it left in ``outDir``. A provider killed
outright leaves its jobs to the watchdog, which ends each group at the pipe's end-of-file; their scratch folders then
stay in the temp folder.

Every check that a watchdog still runs, and the signal to its group that follows, holds the job's lock, as does
every reap of it: a reap can't free the watchdog's id, the number of its group, between the two. The exit's mark
that it ended a job is set under that lock too, with the signal, so a call that sees its watchdog ended by the exit
sees the mark as well.

A hook that answers once the provider's exit has begun, as one can while ``end_jobs`` runs, sends nothing: the
provider runtime queues no frame after the exit transition, and the host fails the request with ``provider-exited``
(spec 010 FR-023). A result read before the exit still gives no fresh PASS after it.

A scratch folder is removed as ``tempfile.TemporaryDirectory`` removes its own: a read-only folder in it, such as one
copied from a read-only user template, is made writable and the removal tried once more. Each folder is opened from
its parent's descriptor without following a link, so a folder swapped for a link is never followed out.

Every read of the result opens it without following a link and without blocking, refuses anything but a regular
file in the scratch folder, and reads at most ``RESULT_MAX_BYTES`` (FR-068). A FIFO, a link or an oversized result
fails the hook like any other invalid one.

The job's environment (FR-067) is the provider's own, which is spec 010's allowlisted provider environment, without
any ``PYTHON*`` or ``FREECAD*`` variable, and then: ``PYTHONPATH`` at the selected environment's ``site/``,
``PYTHONDONTWRITEBYTECODE=1``, so that an import writes no ``__pycache__`` into the shared ``site/`` or ``Mod/``
(FR-069), the job's own FreeCAD user, data and temp folders in the scratch folder (FR-069), the job spec's path, and
FreeCAD's headless setting. The job's stdin is
``/dev/null`` and its folder the scratch folder. Its stdout and stderr go to one pipe of the runner's own, never to
the provider's protocol stream; the runner drains it, keeps the last ``OUTPUT_TAIL_BYTES`` and shows them as written
in a ``freecad.job_result_invalid`` finding, where the host caps them at its sinks (spec 010 FR-073).

A job that crashes fails only its hook: the provider process carries on (FR-043).
"""

from __future__ import annotations

import errno
import json
import os
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from benchhand_contracts import violations
from benchhand_contracts.models.common.finding_schema import Finding
from benchhand_contracts.models.provider.freecad_job_schema import JobResult, JobSpec
from benchhand_contracts.models.provider.protocol_schema import (
    Coverage,
    HookParamsBase,
    HookResultBase,
    Status,
)
from benchhand_provider import AT_EXIT_SECONDS, Context, ExternalMissing, RequestCancelled

from benchhand_cad_app_freecad import job_guard
from benchhand_cad_app_freecad.job_main import JOB_SPEC_VARIABLE, RESULT_ID

RESULT_INVALID = "freecad.job_result_invalid"
FREECADCMD_VARIABLE = "FREECADCMD"
"""Where the host names the selected FreeCAD's ``freecadcmd`` (spec 010, FR-032)."""
RESULT_MAX_BYTES = 16 * 1024 * 1024
"""The fixed cap on one read of a result: a result has to fit a protocol message (16 MiB)."""
OUTPUT_TAIL_BYTES = 8 * 1024
"""How much of the job's last output a ``freecad.job_result_invalid`` finding shows."""
EXIT_STATUS_MAX_BYTES = 16
"""A status is a few digits and a sign; a longer file isn't one."""
POLL_SECONDS = 0.05
"""How often the runner reads the result while the job runs. A cancel wakes it at once."""
REAP_MARGIN_SECONDS = 3.0
"""How long past the watchdog's grace the runner waits for it to end before it kills the watchdog's group."""
REAP_POLL_SECONDS = 0.01
"""How often a wait for the watchdog's exit polls it."""
DRAIN_SECONDS = 2.0
"""How long the runner waits for the job's output pipe to close once the group is gone. A process that left the
group can hold it open; the runner stops reading then."""
EXIT_SECONDS = AT_EXIT_SECONDS - 0.25
"""The one deadline of ``end_jobs``, for the wait on a start or removal in progress, every watchdog's reap and every
scratch folder's removal together. It ends before the provider's own at-exit deadline, so ``end_jobs`` says
which folders it leaves before the provider exits without it."""
REMOVE_SECONDS = 0.25
"""The last part of ``EXIT_SECONDS``, kept for the removals: the reaps don't wait into it, so a watchdog that isn't
reaped in time doesn't keep every scratch folder."""
PROBE_SECONDS = 0.1
"""The last part of ``EXIT_SECONDS`` that the wait for a pending removal leaves for the check that its folder is gone,
which is still on the cleanup thread, so the exit's join doesn't end first."""
SCRATCH_PREFIX = "benchhand-freecad-job-"
SPEC_FILE, RESULT_FILE = "spec.json", "result.json"
EXIT_STATUS_FILE = "exit-status"
"""The file of the job's scratch folder the watchdog writes the status of a ``freecadcmd`` that exited on its own to
(``job_guard.EXIT_STATUS_VARIABLE``)."""
HEADLESS = {"QT_QPA_PLATFORM": "offscreen"}
"""FreeCAD's headless setting: Qt draws nowhere."""
USER_HOME, USER_DATA, USER_TEMP = "FREECAD_USER_HOME", "FREECAD_USER_DATA", "FREECAD_USER_TEMP"
NO_BYTECODE = {"PYTHONDONTWRITEBYTECODE": "1"}
"""An import in a job writes no ``__pycache__``: ``site/`` and ``Mod/`` are shared and never written (FR-069)."""
SITE_FOLDER, USER_FOLDER, MOD_FOLDER = "site", "user", "Mod"
PYTHON_PATH_OPTION = "-P"
"""``freecadcmd``'s option that adds a folder to its Python path. FreeCAD 1.1.4 starts its Python without reading
``PYTHONPATH``, so the job's ``site/`` reaches it on the command line. It follows the script: FreeCAD reads it
there as well, and a plain Python named as ``freecadcmd`` leaves it in the script's arguments."""
WATCHDOG_PYTHONS = ("python3", "python")
"""The names of the Python that FreeCAD bundles beside its own programs."""
_REMOVED_PREFIXES = ("PYTHON", "FREECAD")
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


class JobProcess(Protocol):
    """What the runner's wait reads of a job: whether it has exited."""

    def poll(self) -> int | None: ...


@dataclass(frozen=True)
class ValidResult:
    """A complete, valid result of this run and the bytes it was read from."""

    result: JobResult
    data: bytes


ResultRead = ValidResult | str
"""A read of the result: the valid result, or why there is none."""


@dataclass(frozen=True)
class JobEnded:
    """A job's result and how the job itself ended: ``exit_code`` is the status of a ``freecadcmd`` that exited on
    its own within the wait, and None when it didn't (it still ran at the wait's end, was ended, or gave no result)."""

    result: JobResult
    exit_code: int | None


def run_job(  # noqa: PLR0913 - the hook's script and params, the call's context and the selected environment
    hook: str, script: Path, params: HookParamsBase, ctx: Context, environment: Path
) -> JobResult:
    """Run ``script`` as the FreeCAD job of ``hook`` with ``params`` in the selected ``freecad`` environment
    ``environment``, and return its result, or a ``failed`` one with ``freecad.job_result_invalid`` when it gave no
    valid result. Raises ``RequestCancelled`` once the job's group is reaped after a cancel, when a cancel came
    before the call returns, including during its cleanup, when the provider is exiting before the job starts, or
    when its exit ended the job without a valid result; ``ExternalMissing`` when no ``freecadcmd`` is named or
    found; and ``ValueError`` when ``environment`` isn't a built ``freecad`` environment."""
    return _run(hook, script, params, ctx, environment, None).result


def run_job_to_exit(  # noqa: PLR0913 - run_job's inputs, and how long the job has to exit after its result
    hook: str, script: Path, params: HookParamsBase, ctx: Context, environment: Path, exit_wait_s: float
) -> JobEnded:
    """``run_job``, then up to ``exit_wait_s`` seconds after a valid result for ``freecadcmd`` to exit on its own,
    with its exit status (``JobEnded.exit_code``). A job that doesn't exit in time is ended as ``run_job`` ends it. The
    probe needs this: a FreeCAD that writes its result and then crashes in its teardown isn't a working one."""
    return _run(hook, script, params, ctx, environment, exit_wait_s)


def _run(  # noqa: PLR0913 - run_job's inputs and the optional exit wait
    hook: str,
    script: Path,
    params: HookParamsBase,
    ctx: Context,
    environment: Path,
    exit_wait_s: float | None,
) -> JobEnded:
    program = freecadcmd()
    command = [program, str(script), PYTHON_PATH_OPTION, str(environment.resolve() / SITE_FOLDER)]
    spec, job = _JOBS.start(hook, command, params, environment)
    exit_code: int | None = None

    def read() -> ResultRead:
        return read_result(job.folder / RESULT_FILE, job.folder, spec.run_id)

    try:
        found = await_result(job, read, ctx.wait_cancelled)
        if exit_wait_s is not None and not isinstance(found, str):
            exit_code = await_exit(job, job.folder / EXIT_STATUS_FILE, exit_wait_s, ctx.wait_cancelled)
        job.stop()
        found = settled(found, read)
    finally:
        _JOBS.finish(job)
    ctx.raise_if_cancelled()  # a cancel that came after the result, or during the cleanup, still cancels
    if isinstance(found, str):
        if job.ended_by_exit:
            raise RequestCancelled()  # the provider's exit ended the job, not the job itself
        return JobEnded(invalid_result(spec, found, job.output()), None)
    return JobEnded(found.result, exit_code)


def await_exit(
    job: JobProcess, status: Path, wait_s: float, cancelled: Callable[[float], bool]
) -> int | None:
    """The exit status of the job's ``freecadcmd`` once its watchdog has ended, within ``wait_s`` seconds, read from
    ``status``, the job's ``EXIT_STATUS_FILE``; None when the watchdog still runs at the end of the wait or left no status.
    Raises ``RequestCancelled`` on a cancel."""
    deadline = time.monotonic() + wait_s
    while job.poll() is None:
        if time.monotonic() >= deadline:
            return None
        if cancelled(min(POLL_SECONDS, _left(deadline))):
            raise RequestCancelled()
    return exit_status(status)


def exit_status(path: Path) -> int | None:
    """The status ``job_guard`` wrote at ``path``, or None when there is none that reads as one."""
    held = _read_regular(path)
    if isinstance(held, str) or len(held) > EXIT_STATUS_MAX_BYTES:
        return None
    try:
        return int(held.decode("ascii"))
    except (UnicodeDecodeError, ValueError):
        return None


def end_jobs() -> None:
    """End every running job at once and remove its scratch folder; no job starts after it. The provider registers
    it with ``Provider.at_exit``, so a host that goes away mid-request leaves no job and no scratch folder behind
    (FR-047, FR-068). Bounded: ``SIGKILL`` to every job's group, without the watchdog's grace, which the provider's
    exit can't wait out (spec 010 FR-022), then one deadline, ``EXIT_SECONDS``, for the reaps and removals. A removal
    that outlasts the deadline goes on until the exit, which ``Provider.at_exit`` bounds, and its folder is named on
    stderr as left."""
    _JOBS.end_all()


def hook_result(result: JobResult) -> HookResultBase:
    """The hook's answer to a job's result: its own result when ``ok``; when ``failed``, UNKNOWN with the finding's
    code and message as the reason, and the finding in ``output``."""
    if result.result is not None:
        return HookResultBase.model_validate(result.result.root.model_dump(mode="json", by_alias=True))
    assert result.finding is not None  # the contract gives a failed result its finding
    finding = result.finding
    return HookResultBase(
        coverage=Coverage(status=Status.unknown, reason=f"{finding.code}: {finding.message}"),
        artifacts=[],
        output={"finding": finding.model_dump(mode="json", by_alias=True, exclude_none=True)},
    )


def freecadcmd() -> str:
    """The ``freecadcmd`` a job runs under: the one the host named in ``FREECADCMD``, or else the one on ``PATH``."""
    named = os.environ.get(FREECADCMD_VARIABLE) or shutil.which("freecadcmd")
    if not named:
        raise ExternalMissing(
            "no FreeCAD to run the job: FREECADCMD isn't set and no freecadcmd is on PATH",
            fix="run `benchhand setup` to install FreeCAD, or set FREECADCMD to a supported FreeCAD",
        )
    return named


def watchdog_python() -> str:
    """The Python the watchdog runs under. Under FreeCAD, ``sys.executable`` is ``freecadcmd``, which takes no
    ``-I`` and opens every argument after a script as a document, so the watchdog runs under the Python that FreeCAD
    bundles in its ``bin`` folder. Raises ``ExternalMissing`` when there is none."""
    own = Path(sys.executable)
    if own.name.startswith("python"):
        return str(own)
    for name in WATCHDOG_PYTHONS:
        found = Path(sys.exec_prefix) / "bin" / name
        if found.is_file() and os.access(found, os.X_OK):
            return str(found)
    raise ExternalMissing(
        f"no Python to run the job's watchdog: {own} isn't one, and {sys.exec_prefix}/bin holds none",
        fix="use a FreeCAD build that bundles its Python, as the managed FreeCAD does",
    )


def job_folders(scratch: Path, environment: Path) -> dict[str, Path]:
    """Make the job's own FreeCAD user, data and temp folders in ``scratch`` (FR-069). ``environment`` is a built
    ``freecad`` environment: the user folder starts as a copy of its ``user/`` template and ``Mod`` in the data
    folder links to its ``Mod/``; nothing in the environment is written. Raises ``ValueError`` when ``environment``
    lacks ``site/``, ``user/`` or ``Mod/``, so a job never runs under a folder that isn't one."""
    for name in (SITE_FOLDER, USER_FOLDER, MOD_FOLDER):
        if not (environment / name).is_dir():
            raise ValueError(f"{environment} isn't a built freecad environment: it has no {name}/ folder")
    user, data, temp = scratch / "user", scratch / "data", scratch / "temp"
    shutil.copytree(environment / USER_FOLDER, user, symlinks=True)
    data.mkdir()
    temp.mkdir()
    (data / MOD_FOLDER).symlink_to(environment / MOD_FOLDER, target_is_directory=True)
    return {USER_HOME: user, USER_DATA: data, USER_TEMP: temp}


def job_environment(
    environ: Mapping[str, str], folders: Mapping[str, Path], spec_path: Path, environment: Path
) -> dict[str, str]:
    """The whole environment of the watchdog and the job (FR-067): ``environ`` without any ``PYTHON*`` or
    ``FREECAD*`` variable, then ``PYTHONPATH`` at ``environment``'s ``site/``, ``PYTHONDONTWRITEBYTECODE``, the
    job's own folders, its temp folder as ``TMPDIR``, the spec's path and FreeCAD's headless setting."""
    kept = {name: value for name, value in environ.items() if not name.startswith(_REMOVED_PREFIXES)}
    own = {name: str(path) for name, path in folders.items()}
    return {
        **kept,
        "PYTHONPATH": str(environment / SITE_FOLDER),
        **NO_BYTECODE,
        **own,
        "TMPDIR": own[USER_TEMP],
        JOB_SPEC_VARIABLE: str(spec_path),
        **HEADLESS,
    }


def await_result(
    job: JobProcess, read: Callable[[], ResultRead], cancelled: Callable[[float], bool]
) -> ResultRead:
    """Read until a valid result exists, the job exits or the call is cancelled (FR-029, FR-030, FR-062).

    After the exit the result is read once more, whatever the read before it found. ``cancelled(seconds)`` waits up
    to ``seconds`` and says whether the call is cancelled; then this raises ``RequestCancelled``."""
    while True:
        found = read()
        if not isinstance(found, str):
            return found
        if job.poll() is not None:
            return read()
        if cancelled(POLL_SECONDS):
            raise RequestCancelled()


def settled(found: ResultRead, read: Callable[[], ResultRead]) -> ResultRead:
    """The verdict on ``found``, the read that ended ``await_result``, once the job's group is gone: the result
    only when ``read()`` then gives the same bytes. A result that grew past ``RESULT_MAX_BYTES``, or changed by one
    byte, after the read that found it is refused: a job that writes its result in place, breaking FR-028, can be
    read while it is still writing, and only the file it leaves is the result (FR-029, FR-068)."""
    if isinstance(found, str):
        return found
    final = read()
    if isinstance(final, str) or final.data == found.data:
        return final
    return "the result changed after it was read"


def read_result(path: Path, folder: Path, run_id: str) -> ResultRead:
    """One read of the job's result: the result when it is a complete, valid one of the run ``run_id``, otherwise
    why not. Only a regular file at ``path`` inside ``folder`` is read, opened without following a link or blocking,
    and at most ``RESULT_MAX_BYTES`` of it (FR-068)."""
    if path.parent.resolve() != folder:
        return f"the result path {path} isn't inside the call's scratch folder"
    data = _read_regular(path)
    if isinstance(data, str):
        return data
    try:
        document = json.loads(data)
    except ValueError:
        return "the result isn't complete JSON"
    found = violations(RESULT_ID, document)
    if found:
        return f"the result breaks provider/freecad-job: {found[0]}"
    if document["run_id"] != run_id:
        return f"the result is another run's ({document['run_id']}), not this run's ({run_id})"
    return ValidResult(JobResult.model_validate(document), data)


def _read_regular(path: Path) -> bytes | str:
    """The bytes of the regular file ``path``, or why they can't be read."""
    try:
        fd = os.open(path, _READ_FLAGS)
    except FileNotFoundError:
        return "the job wrote no result"
    except OSError as error:
        if error.errno == errno.ELOOP:
            return "the result is a link, not a regular file"
        return f"the result can't be opened: {error.strerror}"
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return "the result isn't a regular file"
        chunks, size = [], 0
        while chunk := os.read(fd, 1024 * 1024):
            size += len(chunk)
            if size > RESULT_MAX_BYTES:
                return f"the result is over {RESULT_MAX_BYTES} bytes"
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as error:
        return f"the result can't be read: {error.strerror}"
    finally:
        os.close(fd)


def invalid_result(spec: JobSpec, problem: str, output: str) -> JobResult:
    """The ``failed`` result the runner gives a job that left no valid one: ``freecad.job_result_invalid``."""
    message = f"The {spec.hook.value} job gave no valid result: {problem}."
    if output:
        message += f" Its last output:\n{output}"
    finding = Finding.model_validate(
        {"code": RESULT_INVALID, "severity": "error", "message": message, "subject": spec.hook.value}
    )
    return JobResult.model_validate(
        {
            "run_id": spec.run_id,
            "status": "failed",
            "finding": finding.model_dump(mode="json", by_alias=True, exclude_none=True),
        }
    )


class _Tail:
    """Drains one pipe on a thread of its own and keeps its last ``OUTPUT_TAIL_BYTES``."""

    def __init__(self, fd: int) -> None:
        self._fd = fd
        self._kept = b""
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._drain, name="freecad-job-output", daemon=True)
        self._thread.start()

    def _drain(self) -> None:
        while not self._stop.is_set():
            ready, _, _ = select.select([self._fd], [], [], POLL_SECONDS)
            if not ready:
                continue
            chunk = os.read(self._fd, 65536)
            if not chunk:
                return
            self._kept = (self._kept + chunk)[-OUTPUT_TAIL_BYTES:]

    def close(self) -> None:
        """Wait a bounded while for the end of the pipe, then stop reading and close it. A second call does
        nothing."""
        if self._fd < 0:
            return
        self._thread.join(DRAIN_SECONDS)
        self._stop.set()
        self._thread.join()
        os.close(self._fd)
        self._fd = -1

    def text(self) -> str:
        return self._kept.decode("utf-8", "replace").strip()


class _Job:
    """One running job: its watchdog, the write end of the watchdog's pipe, and the tail of its output.

    One lock covers every reap of the watchdog and every check-then-signal of its group, so no reap can free the
    watchdog's id between the check that it still runs and the signal to the group it names. A wait for the exit
    is a loop of polls under that lock, never a blocking wait that holds it."""

    def __init__(self, process: subprocess.Popen[bytes], write_fd: int, tail: _Tail, folder: Path) -> None:
        self.folder = folder
        """The call's scratch folder, where the job runs."""
        self._process = process
        self._write_fd: int | None = write_fd
        self._tail = tail
        self._reaping = threading.Lock()
        self.ended_by_exit = False
        """Whether the provider's exit (``end_jobs``) killed this job while its watchdog still ran."""

    @classmethod
    def start(cls, command: list[str], folder: Path, environment: dict[str, str]) -> _Job:
        """Start the watchdog in a session of its own, with the pipe's read end, on ``command``."""
        read_fd, write_fd = (
            os.pipe()
        )  # neither end is inheritable; pass_fds hands the watchdog the read end only
        output_read, output_write = os.pipe()
        try:
            process = subprocess.Popen(
                [watchdog_python(), "-I", str(Path(job_guard.__file__)), str(read_fd), *command],
                pass_fds=(read_fd,),
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=output_write,
                stderr=output_write,
                cwd=folder,
                env={**environment, job_guard.EXIT_STATUS_VARIABLE: str(folder / EXIT_STATUS_FILE)},
            )
        except BaseException:
            for fd in (write_fd, output_read):
                os.close(fd)
            raise
        finally:
            os.close(read_fd)
            os.close(output_write)
        return cls(process, write_fd, _Tail(output_read), folder)

    def poll(self) -> int | None:
        with self._reaping:
            return self._process.poll()

    def stop(self) -> None:
        """End the job's group through its watchdog and reap the watchdog. Only the watchdog and its own group are
        signalled. Bounded: the watchdog's grace, a margin, then ``SIGKILL`` to its group. A second call only waits
        for the reaped watchdog."""
        with self._reaping:
            if self._process.poll() is None:
                os.kill(self._process.pid, signal.SIGTERM)
        if not self._wait(time.monotonic() + job_guard.GRACE_SECONDS + REAP_MARGIN_SECONDS):
            self._kill_running()
            self._wait(None)
        if self._write_fd is not None:
            os.close(self._write_fd)
            self._write_fd = None
        self._tail.close()

    def kill(self) -> None:
        """``SIGKILL`` to the job's group at once, at the provider's exit, marked as the exit's in the same hold of
        the lock as the signal. The descriptors stay for ``stop``. A job whose watchdog already ended, such as one
        its call has stopped, is left as it ended."""
        self._kill_running(by_exit=True)

    def _kill_running(self, *, by_exit: bool = False) -> bool:
        """``SIGKILL`` to the job's group while its watchdog still runs, and say whether it did. ``by_exit`` marks
        the job as ended by the exit before the lock is released, so no poll sees the watchdog ended without the
        mark; ``stop``'s own fallback leaves it unmarked."""
        with self._reaping:
            if self._process.poll() is not None:
                return False
            _kill_group(self._process.pid)
            if by_exit:
                self.ended_by_exit = True
            return True

    def reap(self, deadline: float) -> None:
        """Wait for the killed watchdog until ``deadline`` (``time.monotonic``) at most."""
        self._wait(deadline)

    def _wait(self, deadline: float | None) -> bool:
        """Poll until the watchdog is reaped, or ``deadline`` passes, and say whether it is reaped."""
        while self.poll() is None:
            if deadline is not None and time.monotonic() >= deadline:
                return False
            time.sleep(REAP_POLL_SECONDS if deadline is None else min(REAP_POLL_SECONDS, _left(deadline)))
        return True

    def output(self) -> str:
        return self._tail.text()


class _Jobs:
    """The provider's running jobs, so that its exit can end them and remove their scratch folders (FR-047).

    A start registers its scratch folder as pending as soon as it makes it, under the lock, then fills it without
    the lock: the copy of the user template can be slow, and the exit doesn't wait for it. Under the lock again it
    checks that the provider isn't exiting, launches the job and moves it from pending to running, so the exit's
    snapshot holds each job either as running, which it kills, or as pending, whose start then removes its own folder
    and raises ``RequestCancelled``. ``end_all`` marks the exit before it waits for the lock, so a launch it can't
    wait for sees the mark and kills its own job at once. A launch still starting the watchdog when the provider
    exits isn't waited for: the watchdog then ends its group at its pipe's end-of-file, as for a provider killed
    outright, and the exit names the folder as left.

    A call's finish registers its folder as pending too, while it removes the folder without the lock, and leaves it
    registered when the removal fails, so the exit names a folder a finished call left. A start that fails drops its
    registration even when it can't remove its folder, so the exit doesn't name that one."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._running: list[_Job] = []
        self._pending: dict[Path, threading.Event] = {}
        self._ended = False

    def start(
        self, hook: str, command: list[str], params: HookParamsBase, environment: Path
    ) -> tuple[JobSpec, _Job]:
        """Make the call's scratch folder in the provider's temp folder, write the job's spec there and start the
        job in it, under the selected ``environment`` (FR-068, FR-069). Raises ``RequestCancelled`` when the provider is
        exiting before the launch."""
        environment = environment.resolve()  # the data folder's link to Mod/ must not depend on the cwd
        folder, settled = self._reserve()
        try:
            spec = _write_spec(folder, hook, params)
            variables = job_environment(
                os.environ, job_folders(folder, environment), folder / SPEC_FILE, environment
            )
            job = self._launch(command, folder, variables)
        except BaseException:
            remove_scratch(folder)
            with self._lock:
                self._pending.pop(folder, None)
            settled.set()
            raise
        if self._ended:
            job.kill()  # the exit didn't wait for this launch; the call's finish removes the folder
        return spec, job

    def _reserve(self) -> tuple[Path, threading.Event]:
        """Make a scratch folder and register it as pending, unless the provider is exiting."""
        with self._lock:
            if self._ended:
                raise RequestCancelled()
            folder = Path(tempfile.mkdtemp(prefix=SCRATCH_PREFIX)).resolve()
            settled = self._pending[folder] = threading.Event()
        return folder, settled

    def _launch(self, command: list[str], folder: Path, variables: dict[str, str]) -> _Job:
        """Start the job in ``folder`` and move it from pending to running, unless the provider is exiting."""
        with self._lock:
            if self._ended:
                raise RequestCancelled()
            job = _Job.start(command, folder, variables)
            self._running.append(job)
            self._pending.pop(folder).set()
        return job

    def finish(self, job: _Job) -> None:
        """Stop ``job`` and remove its scratch folder, before the hook answers (FR-068). The folder is pending
        before the job leaves the running ones, so the exit's snapshot holds it in one or the other, and stays
        pending when its removal fails."""
        job.stop()
        with self._lock:
            settled = self._pending[job.folder] = threading.Event()
            if job in self._running:
                self._running.remove(job)
        gone = remove_scratch(job.folder)
        if gone:
            with self._lock:
                self._pending.pop(job.folder, None)
        settled.set()

    def end_all(self) -> None:
        """Kill every running job, remove its scratch folder and refuse later starts (``end_jobs``), all within
        ``EXIT_SECONDS``: the wait for the lock, then ``SIGKILL`` to every group, every reap against the one
        deadline less ``REMOVE_SECONDS``, then the removals and the wait for every pending start to remove its own
        folder while the deadline lasts. A start or removal that still holds the lock when the reaps' time comes
        isn't waited for. One stderr line names every folder still there at the deadline."""
        deadline = time.monotonic() + EXIT_SECONDS
        self._ended = True
        locked = self._lock.acquire(timeout=_left(deadline - REMOVE_SECONDS))
        try:
            running, pending = list(self._running), dict(self._pending)
        finally:
            if locked:
                self._lock.release()
        for job in running:
            job.kill()
        for job in running:
            job.reap(deadline - REMOVE_SECONDS)
        left = _settle_until([job.folder for job in running], pending, deadline)
        if left:
            print(
                f"benchhand-freecad: scratch folders left at exit: {', '.join(map(str, left))}",
                file=sys.stderr,
            )


_JOBS = _Jobs()


def _settle_until(running: list[Path], pending: dict[Path, threading.Event], deadline: float) -> list[Path]:
    """Remove the folders of ``running`` jobs and wait for the ``pending`` ones' own removals, all on a thread of
    its own, and return the folders not confirmed gone by ``deadline`` (``time.monotonic``). Every probe of the
    filesystem is on that thread, so a stalled one holds the exit no longer than ``deadline``: a folder it hasn't
    confirmed by then is named as left. A running folder is removed unless its turn comes at or past ``deadline``,
    and a pending one is waited for until ``PROBE_SECONDS`` before it; either is confirmed gone when it no longer exists, so a folder its
    call's finish removed meanwhile, even one whose finish hasn't yet said so, isn't named."""
    confirmed: list[Path] = []

    def settle() -> None:
        for folder in running:
            if time.monotonic() < deadline:
                gone = remove_scratch(folder)
            else:
                gone = _is_gone(folder)
            if gone:
                confirmed.append(folder)
        for folder, settled in pending.items():
            settled.wait(_left(deadline - PROBE_SECONDS))
            if _is_gone(folder):
                confirmed.append(folder)

    worker = threading.Thread(target=settle, name="freecad-job-cleanup", daemon=True)
    worker.start()
    worker.join(_left(deadline))
    done = set(confirmed)  # the worker may go on, but only appends: a copy of the list is safe
    return [folder for folder in [*running, *pending] if folder not in done]


def _write_spec(folder: Path, hook: str, params: HookParamsBase) -> JobSpec:
    """The job's spec, with a fresh ``run_id`` and its result path in ``folder``, written to ``folder``."""
    spec = JobSpec.model_validate(
        {
            "run_id": uuid.uuid4().hex,
            "hook": hook,
            "params": params.model_dump(mode="json", by_alias=True, exclude_none=True),
            "result_path": str(folder / RESULT_FILE),
        }
    )
    (folder / SPEC_FILE).write_text(
        json.dumps(spec.model_dump(mode="json", by_alias=True, exclude_none=True))
    )
    return spec


def remove_scratch(folder: Path) -> bool:
    """Remove the scratch folder ``folder`` and say whether it is gone. A folder in it that can't be emptied, such as a
    read-only copy of the user template, is made writable when the provider owns it, and the removal is tried once
    more, as ``tempfile.TemporaryDirectory``'s cleanup does."""
    shutil.rmtree(folder, ignore_errors=True)
    if _is_gone(folder):
        return True
    _make_writable(folder)
    shutil.rmtree(folder, ignore_errors=True)
    return _is_gone(folder)


def _is_gone(folder: Path) -> bool:
    """Whether ``folder`` is confirmed absent: its lookup says not found. Any other failure, such as a permission
    or I/O error, leaves it unconfirmed, so the folder is named as left, never taken as removed."""
    try:
        os.lstat(folder)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _make_writable(top: Path) -> None:
    """Give the owner full rights to ``top`` and every folder under it the provider owns. Each folder is opened
    relative to its parent's descriptor without following a link, and changed through that descriptor, so a folder
    swapped for a link meanwhile is skipped, never followed out of ``top``. A folder the owner can't read is
    skipped too."""
    try:
        fd = os.open(top, _DIR_FLAGS)
    except OSError:
        return
    _make_writable_at(fd, os.getuid())


def _make_writable_at(fd: int, owner: int) -> None:
    """``_make_writable`` of the open folder ``fd``, which it closes once its folders are done."""
    try:
        for name in _writable_entries(fd, owner):
            try:
                child = os.open(name, _DIR_FLAGS, dir_fd=fd)
            except OSError:
                continue  # gone, a link now, or not readable
            _make_writable_at(child, owner)
    finally:
        os.close(fd)


def _writable_entries(fd: int, owner: int) -> list[str]:
    """Give the owner full rights to the open folder ``fd`` when ``owner`` owns it, and name the folders in it."""
    try:
        found = os.fstat(fd)
        if found.st_uid != owner:
            return []
        os.fchmod(fd, stat.S_IMODE(found.st_mode) | stat.S_IRWXU)
        with os.scandir(fd) as entries:
            return [entry.name for entry in entries if entry.is_dir(follow_symlinks=False)]
    except OSError:
        return []


def _left(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


def _kill_group(leader: int) -> None:
    """``SIGKILL`` to the group the watchdog ``leader`` leads; it is not yet reaped, so its id names that group."""
    if leader <= 1 or leader == os.getpgrp():
        return  # never this process's own group, nor every process
    try:
        os.killpg(leader, signal.SIGKILL)
    except ProcessLookupError:
        pass
