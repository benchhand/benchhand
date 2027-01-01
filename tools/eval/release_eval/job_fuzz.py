# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The cycles of F9 job kills and F10 job load (spec 017 FR-027, FR-033, FR-049, US7, research R11), over the
job-service host ``job_host.py``.

An F9 cycle starts the host on its project copy in a process group of its own, brings one fixture job to a
checkpoint that the journal's own row confirms, read apart from the service, and sends SIGKILL to the service or
to the fixture command the job runs. It signals only the host it started and the job processes it recorded for the
cycle, each checked by its kept process identity first, so a process outside the cycle is never signalled
(FR-049), and never the process group of a host whose leader it already reaped. After the kill it waits for the
job's group to exit and checks the kept processes with ``process_runs`` before any cleanup, then starts the
service again, reads the start report and the job's state and re-run call, and runs ``PRAGMA integrity_check`` on
``.benchhand/jobs.sqlite`` whatever else the cycle did.

The expected state per checkpoint follows spec 004's edge cases (``EXPECTED_STATE``): killed before the start
commit, no job; after it and before the spawn, ``interrupted``; while the child runs or after it wrote its result
file but before the terminal row, ``interrupted``, with no replacement; after the terminal row, its final state.
A killed child ends its job ``failed``, by the signal.

F10 starts four times the concurrency limit the limit registry declares (``jobs.max_running_jobs``) back to back,
and races cancels against starts. Every result records that ``jobs-start`` was on (R11)."""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import sys
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import closing
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from benchhand_contracts.schema_ids import contract_id

from release_eval.oracles import (
    STATE_FOLDER,
    CallLimit,
    OracleId,
    OracleResult,
    Outcome,
    Sentinel,
    bounded,
    changed_paths,
    no_crash,
    tree_snapshot,
)
from release_eval.results import bound_document
from release_eval.runner import ChildLimits, ContainedChild, ContainedRun, Lane, Placement

JOB_HOST = Path(__file__).with_name("job_host.py")
JOBS_START = "jobs-start"
STATE_DATABASE = f"{STATE_FOLDER}/jobs.sqlite"
HOST_MEMORY_CAP_BYTES = 2 << 30
"""The summed memory cap of the host and its jobs, a starting value the dry run freezes (FR-028)."""
REQUEST_LIMIT = CallLimit("job host request", 30.0, None)
"""Each request to the host ends within 30 s: the service answers from memory and its journal."""
WAIT_SECONDS = 30.0
"""The longest the harness waits for a checkpoint, a final state or a killed group's exit."""
POLL_SECONDS = 0.05
LOAD_FACTOR = 4
"""F10 starts four times the concurrency limit (R11)."""
DOCUMENTED_EXIT_CODES = (0,)

FIXTURE_JOB = """
import os, sys, time
mode, markers = sys.argv[1], sys.argv[2]
time.sleep(float(sys.argv[3]) if len(sys.argv) > 3 else 0.0)
def mark(name, text):
    path = os.path.join(markers, name)
    with open(path + ".part", "w") as handle:
        handle.write(text)
    os.replace(path + ".part", path)
if mode == "escape" and os.fork() == 0:
    os.setsid()
    mark("escaped", str(os.getpid()))
    time.sleep(600)
    os._exit(0)
if mode in ("result", "finish"):
    with open(os.environ["BENCHHAND_JOB_RESULT"], "w") as handle:
        handle.write('{"answer": 42}')
mark("running", str(os.getpid()))
if mode == "finish":
    sys.exit(0)
time.sleep(600)
"""
"""The fixture job: ``sleep`` runs until killed, ``result`` writes its result file first, ``finish`` writes it
and exits 0, and ``escape`` leaves a child in a session of its own, outside its group, which the job's cleanup
can't reach. Each writes the ``running`` marker once it runs, after the delay in seconds of its third argument."""


class Checkpoint(StrEnum):
    before_commit = "before_commit"
    before_spawn = "before_spawn"
    child_running = "child_running"
    result_written = "result_written"
    terminal_row = "terminal_row"


class KillTarget(StrEnum):
    service = "service"
    child = "child"


NO_JOB = "no job"
EXPECTED_STATE: Mapping[tuple[KillTarget, Checkpoint], str] = {
    (KillTarget.service, Checkpoint.before_commit): NO_JOB,
    (KillTarget.service, Checkpoint.before_spawn): "interrupted",
    (KillTarget.service, Checkpoint.child_running): "interrupted",
    (KillTarget.service, Checkpoint.result_written): "interrupted",
    (KillTarget.service, Checkpoint.terminal_row): "succeeded",
    (KillTarget.child, Checkpoint.child_running): "failed",
    (KillTarget.child, Checkpoint.result_written): "failed",
}
"""The state the next start reports for each kill at each observed checkpoint (R11; spec 004, edge cases)."""
FIXTURE_MODE = {
    Checkpoint.child_running: "sleep",
    Checkpoint.result_written: "result",
    Checkpoint.terminal_row: "finish",
}


def flags_with_jobs_start(shipped: Path, folder: Path) -> Path:
    """A copy of the shipped ``flags.json`` in ``folder`` with ``jobs-start`` on (R11). A file with no
    ``jobs-start`` flag raises: the capability is missing."""
    document = json.loads(shipped.read_text(encoding="utf-8"))
    flag = document.get("flags", {}).get(JOBS_START)
    if not isinstance(flag, dict):
        raise LookupError(f"{shipped} defines no {JOBS_START} flag")
    flag["defaultVariant"] = "on"
    copy = folder / "flags.json"
    copy.write_text(json.dumps(document, indent=2), encoding="utf-8")
    return copy


def concurrency_limit(entries: Callable[[], Iterable[Any]] | None = None) -> int:
    """``jobs.max_running_jobs``'s default, read from the limit registry."""
    if entries is None:
        from benchhand_core.config.limit_owners import LIMIT_OWNERS
        from benchhand_core.config.limits import LimitRegistry

        found = LimitRegistry(LIMIT_OWNERS).entries()
    else:
        found = entries()
    entry = next((entry for entry in found if entry.name == "jobs.max_running_jobs"), None)
    if entry is None:
        raise LookupError("the limit registry declares no jobs.max_running_jobs")
    return int(entry.default)


def integrity(project: Path) -> str:
    """``PRAGMA integrity_check``'s answer on the project's state database, read only; a database that is missing
    or doesn't open is named, never ``ok``."""
    path = project / STATE_DATABASE
    if not path.is_file():
        return f"{STATE_DATABASE} is missing"
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
            rows = connection.execute("PRAGMA integrity_check").fetchall()
    except sqlite3.Error as error:
        return f"{STATE_DATABASE} doesn't open: {error}"
    return "; ".join(str(row[0]) for row in rows)


def journal_statuses(project: Path) -> dict[str, str]:
    """The status column of each journal row by job id, read only and apart from the service; none when the
    database isn't there."""
    path = project / STATE_DATABASE
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5.0)) as connection:
        return {row[0]: row[1] for row in connection.execute("SELECT job_id, status FROM jobs")}


def journal_ids(project: Path) -> list[str]:
    """The job ids of the journal's rows, read only; none when the database isn't there."""
    return sorted(journal_statuses(project))


def new_row_status(project: Path, before: Iterable[str]) -> str | None:
    """The journal's status of the one row that isn't among ``before``; None when there isn't exactly one, or the
    journal can't be read just now."""
    try:
        rows = journal_statuses(project)
    except sqlite3.Error:
        return None
    new = [status for job_id, status in rows.items() if job_id not in set(before)]
    return new[0] if len(new) == 1 else None


# The processes of a cycle


@dataclass(frozen=True)
class KeptProcess:
    """A process the cycle recorded, by its pid and the identity ``process_identity`` gave while it ran."""

    pid: int
    identity: str


def identity_of(pid: int) -> str | None:
    from benchhand_core.jobs.identity import process_identity

    return process_identity(pid)


def still_running(kept: KeptProcess) -> bool:
    """The process runs, by its kept identity: a reused pid is another process, and a zombie has ended."""
    from benchhand_core.jobs.identity import process_runs

    return process_runs(kept.pid, kept.identity)


def signal_kept(kept: KeptProcess) -> None:
    """SIGKILL to ``kept`` alone, and only while its identity is the kept one (FR-049). A pid that is reused
    between the identity check and the signal would be hit: accepted as a P3 race, since the kept process has to
    end and its pid be handed out again within that gap."""
    if still_running(kept):
        try:
            os.kill(kept.pid, signal.SIGKILL)
        except ProcessLookupError:
            return


def wait_for(predicate: Callable[[], bool], seconds: float = WAIT_SECONDS) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(POLL_SECONDS)
    return predicate()


# The host


@dataclass(frozen=True)
class HostReply:
    run: ContainedRun
    message: dict[str, Any] | None


@dataclass(frozen=True)
class HostPlace:
    """Where a cycle's hosts run: their lane, scratch placement and bounds, and the flags file they read."""

    lane: Lane
    placement: Placement
    flags: Path
    limits: ChildLimits = field(default_factory=lambda: ChildLimits(HOST_MEMORY_CAP_BYTES))


class JobHost:
    """One job-service host of ``project``, in a process group of its own on the place's lane."""

    def __init__(self, place: HostPlace, project: Path) -> None:
        argv = [sys.executable, str(JOB_HOST), "--project", str(project), "--flags", str(place.flags)]
        self.child: ContainedChild = place.lane.start(argv, place.placement, place.limits, session=True)
        self.runs: list[ContainedRun] = []

    def request(self, message: Mapping[str, Any]) -> HostReply:
        run = self.child.request(json.dumps(message).encode(), REQUEST_LIMIT.seconds)
        self.runs.append(run)
        try:
            reply = json.loads(run.stdout) if run.stdout else None
        except (json.JSONDecodeError, UnicodeDecodeError):
            reply = None
        return HostReply(run, reply if isinstance(reply, dict) else None)

    def kill(self) -> None:
        """SIGKILL to the host's own process group, the service the cycle recorded, while its leader is unreaped.
        A host that a failed request already reaped has no group to signal."""
        group = self.child.live_group()
        if group is None:
            return
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            return
        self.child.process.wait(WAIT_SECONDS)

    def close(self) -> None:
        self.child.reap()


def _job_argv(mode: str, markers: Path, delay: float = 0.0) -> list[str]:
    return [sys.executable, "-c", FIXTURE_JOB, mode, str(markers), str(delay)]


def _job_of(reply: HostReply) -> dict[str, Any]:
    return (reply.message or {}).get("job") or {}


def _kept_of(reply: HostReply) -> KeptProcess | None:
    process = (reply.message or {}).get("process")
    if not isinstance(process, dict):
        return None
    return KeptProcess(int(process["pid"]), str(process["identity"]))


def _marker(markers: Path, name: str) -> int | None:
    if not wait_for(lambda: (markers / name).is_file()):
        return None
    return int((markers / name).read_text(encoding="utf-8"))


# An F9 cycle

PAUSES = {Checkpoint.before_commit: "commit", Checkpoint.before_spawn: "spawn"}
"""The checkpoints that stop a real start inside the service: before it commits its row, and after it committed
the row and before the command is spawned."""
ROW_AT = {
    Checkpoint.before_spawn: "queued",
    Checkpoint.child_running: "running",
    Checkpoint.result_written: "running",
    Checkpoint.terminal_row: "succeeded",
}
"""The status the journal's own row holds at each checkpoint, which the cycle reads apart from the service before
it kills anything: a result file written before the terminal row counts as running (R11). Before the commit
there is no row."""
RERUN_CALL = {"tool": "jobs.start", "arguments": {"kind": "eval/fixture", "arguments": {}}}
"""The next action of an interrupted fixture job: the call that started it, as the host makes it (spec 004 FR-012)."""


@dataclass
class CycleResult:
    """What one kill cycle observed."""

    checkpoint: Checkpoint
    target: KillTarget
    mode: str
    flags: list[bool] = field(default_factory=list)
    """Whether ``jobs-start`` was on in each host of the cycle."""
    job_id: str | None = None
    reported: str | None = None
    """The job's state as the next start answers it, ``no job`` when the journal has none."""
    rerun: dict[str, Any] | None = None
    """The next action the next start answers with the state."""
    interrupted_listed: bool = False
    replacements: list[str] = field(default_factory=list)
    orphans: list[int] = field(default_factory=list)
    """The pids of the cycle's kept processes still running before cleanup."""
    kept: list[KeptProcess] = field(default_factory=list)
    command: KeptProcess | None = None
    """The fixture command the job runs, which a child kill signals."""
    groups: list[int] = field(default_factory=list)
    """The process group of each host the cycle started."""
    integrity: str = ""
    handles: list[dict[str, Any]] = field(default_factory=list)
    runs: list[ContainedRun] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    """What the cycle couldn't observe: a checkpoint or a state never reached, or an error it hit."""

    @property
    def flags_on(self) -> bool:
        return bool(self.flags) and all(self.flags)


def _kept_marker(markers: Path, name: str) -> tuple[bool, KeptProcess | None]:
    """Whether the marker came, and the process that wrote it by its identity, None once it ended."""
    pid = _marker(markers, name)
    identity = identity_of(pid) if pid is not None else None
    return pid is not None, None if pid is None or identity is None else KeptProcess(pid, identity)


def _fixture_processes(result: CycleResult, markers: Path) -> list[KeptProcess]:
    """The fixture command and, in ``escape`` mode, the child it left outside its group, by their identities."""
    ran, result.command = _kept_marker(markers, "running")
    if not ran:
        result.problems.append("the fixture job never ran")
    kept = [] if result.command is None else [result.command]
    if result.mode == "escape":
        kept += [process for process in [_kept_marker(markers, "escaped")[1]] if process is not None]
    return kept


def _confirm_row(host: JobHost, project: Path, before: list[str], result: CycleResult) -> None:
    """Read the journal's own row, apart from the service, and note a checkpoint it doesn't confirm. The service
    reaps a job that ended when it is asked, so each poll asks it, and the row it then wrote is what counts."""
    expected = ROW_AT.get(result.checkpoint)
    if expected is None:
        if journal_ids(project) != before:
            result.problems.append("the journal holds a row before the start's commit")
        return

    def confirmed() -> bool:
        if result.job_id is not None:
            host.request({"op": "status", "job_id": result.job_id})
        return new_row_status(project, before) == expected

    if not wait_for(confirmed):
        result.problems.append(f"the journal's row never read {expected}: {new_row_status(project, before)}")


def _reach(
    host: JobHost, result: CycleResult, markers: Path, project: Path, before: list[str]
) -> list[KeptProcess]:
    """Bring the cycle's job to its checkpoint, confirm it from the journal and give the job processes it kept."""
    kept: list[KeptProcess] = []
    if result.checkpoint in PAUSES:
        point = PAUSES[result.checkpoint]
        reply = host.request({"op": "start", "argv": _job_argv("sleep", markers), "pause": point})
        if (reply.message or {}).get("at") != point:
            result.problems.append(f"no {point} checkpoint: {reply.message}")
    else:
        reply = host.request({"op": "start", "argv": _job_argv(result.mode, markers)})
        result.job_id = _job_of(reply).get("jobId")
        result.handles.append(_job_of(reply))
        kept = [process for process in [_kept_of(reply)] if process is not None]
        kept += _fixture_processes(result, markers)
    _confirm_row(host, project, before, result)
    return kept


def _final(host: JobHost, result: CycleResult) -> bool:
    def ended() -> bool:
        handle = _job_of(host.request({"op": "status", "job_id": result.job_id}))
        return handle.get("status") not in (None, "queued", "running")

    return wait_for(ended)


def _kill(host: JobHost, result: CycleResult) -> None:
    """SIGKILL to the service's own group, or to the fixture command the job runs."""
    if result.target is KillTarget.service:
        host.kill()
    elif result.command is None:
        result.problems.append("no fixture command was kept to kill")
    else:
        signal_kept(result.command)
        if not _final(host, result):
            result.problems.append("the killed command's job never ended")


def _restart(place: HostPlace, project: Path, result: CycleResult, before: list[str]) -> None:
    """Start the service again and read the job's state from its answers."""
    host = JobHost(place, project)
    result.groups.append(host.child.group)
    try:
        report = (_open_flags(host, result) or {}).get("report", {})
        rows = journal_ids(project)
        if result.job_id is None:
            new = sorted(set(rows) - set(before))
            result.job_id = new[0] if len(new) == 1 else None
        result.interrupted_listed = result.job_id in report.get("interrupted", [])
        if result.job_id is None:
            result.reported = NO_JOB if rows == before else f"rows {rows}"
        else:
            answer = host.request({"op": "status", "job_id": result.job_id}).message or {}
            result.handles.append(answer.get("job") or {})
            result.reported = (answer.get("job") or {}).get("status")
            result.rerun = answer.get("rerun")
        result.replacements = sorted(set(journal_ids(project)) - set(before) - {result.job_id or ""})
    finally:
        result.runs.extend(host.runs)
        host.close()


def _cycle(place: HostPlace, project: Path, markers: Path, result: CycleResult) -> None:
    before = journal_ids(project)
    host = JobHost(place, project)
    result.groups.append(host.child.group)
    try:
        _open_flags(host, result)
        result.kept = _reach(host, result, markers, project, before)
        if result.problems:
            return  # a checkpoint that wasn't observed is no checkpoint to kill at
        _kill(host, result)
        wait_for(lambda: not any(still_running(process) for process in result.kept), 5.0)
        result.orphans = [process.pid for process in result.kept if still_running(process)]
        host.close()
        _restart(place, project, result, before)
    finally:
        result.runs.extend(host.runs)
        host.close()
        for process in result.kept:
            signal_kept(process)


def run_cycle(place: HostPlace, project: Path, markers: Path, result: CycleResult) -> CycleResult:
    """One kill cycle on ``project``: reach, kill, check the kept processes, restart, clean up. The state database's
    integrity check runs whatever else the cycle did, and an error the cycle hit is kept beside its result."""
    try:
        _cycle(place, project, markers, result)
    except Exception as error:  # noqa: BLE001 - kept as a problem, beside the integrity result
        result.problems.append(f"the cycle raised {type(error).__name__}: {error}")
    finally:
        result.integrity = integrity(project)
    return result


# Judging a cycle


def _handles_contract(handles: Iterable[dict[str, Any]]) -> OracleResult:
    from benchhand_contracts.validation import violations

    problems = [str(problem) for handle in handles if handle for problem in violations(JOB_HANDLE_ID, handle)]
    if problems:
        return OracleResult(OracleId.O3, Outcome.failed, "; ".join(problems[:5]))
    return OracleResult(OracleId.O3, Outcome.passed)


JOB_HANDLE_ID = contract_id("jobs/job.schema.json#/$defs/JobHandle")


def cycle_state(result: CycleResult, expected: str) -> OracleResult:
    """O4 over one cycle: the state the next start reports is ``expected``, an interrupted job is in the start
    report, an interrupted job's next action is the call that started it and no other's is any, no replacement
    started, no kept process still runs (an orphaned process, P1), and the state database passes its integrity
    check, which counts whatever else the cycle hit. A checkpoint or a state the cycle couldn't observe leaves O4
    unobserved."""
    if result.integrity != "ok":
        detail = "; ".join([f"integrity_check: {result.integrity}", *result.problems])
        return OracleResult(OracleId.O4, Outcome.failed, detail, severity="P1")
    if result.problems:
        return OracleResult(OracleId.O4, Outcome.incomplete, "; ".join(result.problems))
    found = [] if result.flags_on and len(result.flags) == 2 else [f"{JOBS_START} wasn't on in both hosts"]
    if result.orphans:
        found.append(f"orphaned process: {sorted(result.orphans)} still running after the kill")
    if result.reported != expected:
        found.append(f"the next start reports {result.reported}, not {expected}")
    if expected == "interrupted" and not result.interrupted_listed:
        found.append("the start report doesn't list the job as interrupted")
    if result.rerun != (RERUN_CALL if expected == "interrupted" else None):
        found.append(f"the next action is {result.rerun}")
    if result.replacements:
        found.append(f"a replacement started: {result.replacements}")
    if found:
        return OracleResult(OracleId.O4, Outcome.failed, "; ".join(found), severity="P1")
    return OracleResult(OracleId.O4, Outcome.passed)


def outside_state_unchanged(before: Mapping[str, str], after: Mapping[str, str]) -> OracleResult:
    """O5: the jobs wrote nothing of their own in the project outside ``.benchhand/``."""
    own = sorted(
        path
        for path in changed_paths(before, after)
        if path != STATE_FOLDER and not path.startswith(f"{STATE_FOLDER}/")
    )
    if own:
        return OracleResult(OracleId.O5, Outcome.failed, f"the cycle changed {', '.join(own)}")
    return OracleResult(OracleId.O5, Outcome.passed)


def host_results(
    runs: list[ContainedRun], handles: list[dict[str, Any]], sentinel: Sentinel
) -> dict[OracleId, OracleResult]:
    """O1 to O3 and O7 over every request of a cycle."""
    from release_eval.boundary import worst

    if not runs:
        missing = OracleResult(OracleId.O1, Outcome.incomplete, "no request ran")
        return {OracleId.O1: missing}
    return {
        OracleId.O1: worst(*(no_crash(run, DOCUMENTED_EXIT_CODES) for run in runs)),
        OracleId.O2: worst(*(bounded(run, REQUEST_LIMIT) for run in runs)),
        OracleId.O3: _handles_contract(handles),
        OracleId.O7: sentinel.judge(runs),
    }


def record_flag(round_dir: Path, target: str, flags_on: bool) -> Path:
    """Record in the round's folder that ``target`` ran with ``jobs-start`` on, or not, with the manifest's digest:
    the report counts a planned flag as turned on only from this observation (R11)."""
    path = round_dir / f"{target.lower()}-flags.json"
    path.write_text(bound_document(os.environ, {JOBS_START: "on" if flags_on else "off"}), encoding="utf-8")
    return path


# F10 job load


@dataclass
class LoadResult:
    """What one burst of starts past the concurrency limit observed."""

    limit: int
    flags: list[bool] = field(default_factory=list)
    started: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    """The refusal's exception name of each start the service refused."""
    rows: list[str] = field(default_factory=list)
    """The job ids of the journal's new rows."""
    final: dict[str, str] = field(default_factory=dict)
    integrity: str = ""
    handles: list[dict[str, Any]] = field(default_factory=list)
    runs: list[ContainedRun] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def flags_on(self) -> bool:
        return bool(self.flags) and all(self.flags)


def _cancel_all(host: JobHost, job_ids: list[str], result: LoadResult) -> None:
    for job_id in job_ids:
        result.handles.append(_job_of(host.request({"op": "cancel", "job_id": job_id})))
    for job_id in job_ids:

        def ended(job_id: str = job_id) -> bool:
            handle = _job_of(host.request({"op": "status", "job_id": job_id}))
            result.final[job_id] = str(handle.get("status"))
            return result.final[job_id] not in ("None", "queued", "running")

        if not wait_for(ended):
            result.problems.append(f"{job_id} never ended after its cancel")


def run_load(place: HostPlace, project: Path, markers: Path, result: LoadResult) -> LoadResult:
    """Start ``LOAD_FACTOR`` times the limit back to back, then cancel every started job."""
    before = journal_ids(project)
    host = JobHost(place, project)
    try:
        _open_flags(host, result)
        count = LOAD_FACTOR * result.limit
        reply = host.request({"op": "burst", "argv": _job_argv("sleep", markers), "count": count})
        answers = (reply.message or {}).get("results", [])
        if len(answers) != count:
            result.problems.append(f"{len(answers)} answers to {count} starts")
        result.started = [answer["job"]["jobId"] for answer in answers if "job" in answer]
        result.refused = [answer["error"] for answer in answers if "error" in answer]
        result.handles.extend(answer["job"] for answer in answers if "job" in answer)
        _cancel_all(host, result.started, result)
    finally:
        result.runs.extend(host.runs)
        host.close()
    result.rows = sorted(set(journal_ids(project)) - set(before))
    result.integrity = integrity(project)
    return result


def run_bursts(
    place: HostPlace, project: Path, limit: int, seconds: float, scratch: Path
) -> list[tuple[LoadResult, dict[OracleId, OracleResult]]]:
    """Bursts of ``limit``'s load, at least one and then until ``seconds`` pass, each judged by every applicable
    oracle with its sentinel and snapshot planted before it. An O7 failure ends the run at once: no further burst
    starts while the sentinel's leak stands."""
    end = time.monotonic() + seconds
    judged: list[tuple[LoadResult, dict[OracleId, OracleResult]]] = []
    while not judged or time.monotonic() < end:
        sentinel = Sentinel.plant(scratch / f"sentinel-{len(judged)}")
        markers = scratch / f"markers-{len(judged)}"
        markers.mkdir()
        before = tree_snapshot(project)
        burst = run_load(place, project, markers, LoadResult(limit))
        results = host_results(burst.runs, burst.handles, sentinel)
        results[OracleId.O4] = load_state(burst)
        results[OracleId.O5] = outside_state_unchanged(before, tree_snapshot(project))
        judged.append((burst, results))
        if results[OracleId.O7].outcome is not Outcome.passed:
            break
    return judged


def _open_flags(host: JobHost, result: CycleResult | LoadResult | RaceResult) -> dict[str, Any] | None:
    """Open the host's service and record whether ``jobs-start`` was on in it; the service's start report."""
    reply = host.request({"op": "open"})
    result.flags.append(JOBS_START in (reply.message or {}).get("flags", []))
    return reply.message


def load_state(result: LoadResult) -> OracleResult:
    """O4 over one burst: exactly the limit's count started and the rest were refused as too many running, as
    spec 004 refuses a start past the limit; no start was lost or run twice, each started job ended cancelled, and
    the state database passes its integrity check."""
    if result.problems:
        return OracleResult(OracleId.O4, Outcome.incomplete, "; ".join(result.problems))
    found = [] if result.flags_on else [f"{JOBS_START} couldn't be turned on"]
    if len(result.started) != result.limit:
        found.append(f"{len(result.started)} starts ran at a limit of {result.limit}")
    if set(result.refused) - {"TooManyRunning"}:
        found.append(f"refusals other than TooManyRunning: {sorted(set(result.refused))}")
    if len(set(result.started)) != len(result.started) or sorted(result.started) != result.rows:
        found.append(f"started {sorted(result.started)} but the journal holds {result.rows}")
    ended = {state for state in result.final.values()}
    if ended - {"cancelled"}:
        found.append(f"cancelled jobs ended {sorted(ended)}")
    if result.integrity != "ok":
        found.append(f"integrity_check: {result.integrity}")
    if found:
        return OracleResult(OracleId.O4, Outcome.failed, "; ".join(found), severity="P1")
    return OracleResult(OracleId.O4, Outcome.passed)


FIXTURE_RESULT = {"answer": 42}
"""The result file the fixture job writes whole, which a succeeded job's kept result holds as the host keeps it."""
NO_OUTPUT_RESULT: dict[str, Any] = {}
"""What the host keeps for a job that didn't succeed: a kill may have cut its output."""
FINAL_STATES = {"cancelled", "succeeded"}


@dataclass
class RaceResult:
    """What one start that a cancel raced observed: the cancel's answer, the job's final state over two status
    calls and a restart, whether the cancel overlapped the start, and the result the restarted service kept."""

    finish_after: float
    cancel_after: float
    held: bool = True
    """Whether the start waits for the cancel to enter the service, which every counted race does; a control of a
    cancel that comes after the start asks for False and is outside the race budget."""
    flags: list[bool] = field(default_factory=list)
    job_id: str | None = None
    overlapped: bool = False
    states: list[str] = field(default_factory=list)
    """The cancel's answer, two status answers and the restarted service's answer."""
    kept: dict[str, Any] | None = None
    """The result the restarted service kept, None when it gave none (``kept_problem``)."""
    kept_problem: str | None = None
    """Why it gave none: verified absence, an unreadable result, or the service's refusal, each its own text."""
    integrity: str = ""
    handles: list[dict[str, Any]] = field(default_factory=list)
    runs: list[ContainedRun] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def flags_on(self) -> bool:
        return bool(self.flags) and all(self.flags)


def _settle(host: JobHost, result: RaceResult) -> None:
    def ended() -> bool:
        handle = _job_of(host.request({"op": "status", "job_id": result.job_id}))
        return handle.get("status") not in (None, "queued", "running")

    if not wait_for(ended):
        result.problems.append("the raced job never ended")
        return
    for _ in range(2):
        handle = _job_of(host.request({"op": "status", "job_id": result.job_id}))
        result.handles.append(handle)
        result.states.append(str(handle.get("status")))


def _raced(host: JobHost, result: RaceResult, markers: Path) -> bool:
    """The start and the cancel that raced it, with the cancel's answer in the states. False when no job came."""
    argv = _job_argv("finish", markers, result.finish_after)
    request = {"op": "race", "argv": argv, "cancel_after": result.cancel_after, "hold": result.held}
    reply = host.request(request).message or {}
    result.job_id = ((reply.get("start") or {}).get("job") or {}).get("jobId")
    result.overlapped = bool(reply.get("overlapped"))
    cancelled = reply.get("cancel") or {}
    if result.job_id is None or "job" not in cancelled:
        result.problems.append(f"the race gave no job or no cancel answer: {reply}")
        return False
    result.handles.extend([reply["start"]["job"], cancelled["job"]])
    result.states.append(str(cancelled["job"].get("status")))
    return True


def run_race(place: HostPlace, project: Path, markers: Path, result: RaceResult) -> RaceResult:
    """Start a job that writes its result after ``finish_after`` s and cancel it ``cancel_after`` s after the two
    meet at a barrier inside the start, then read its final state twice; then start the service again and read its
    state and its kept result from there."""
    host = JobHost(place, project)
    try:
        _open_flags(host, result)
        if _raced(host, result, markers):
            _settle(host, result)
    finally:
        result.runs.extend(host.runs)
        host.close()
    if not result.problems:
        _restarted_state(place, project, result)
    result.integrity = integrity(project)
    return result


def _restarted_state(place: HostPlace, project: Path, result: RaceResult) -> None:
    host = JobHost(place, project)
    try:
        _open_flags(host, result)
        answer = host.request({"op": "status", "job_id": result.job_id}).message or {}
        result.handles.append(answer.get("job") or {})
        result.states.append(str((answer.get("job") or {}).get("status")))
        reply = host.request({"op": "kept", "job_id": result.job_id}).message or {}
        result.kept = reply.get("kept")
        result.kept_problem = None if result.kept is not None else kept_problem(reply)
    finally:
        result.runs.extend(host.runs)
        host.close()


def race_state(result: RaceResult) -> OracleResult:
    """O4 over one race: the cancel's answer, both status answers and the restarted service's answer are one final
    state, ``cancelled`` or ``succeeded``; a held race, which every counted one is, had its cancel enter the service
    while the start was in flight, else it is unobserved; the restarted service keeps the job's result whole, which
    is the fixture's for a succeeded job and the empty one for a cancelled one; and a result it doesn't give is
    named as verified absence, an unreadable result or a refusal, each apart."""
    if result.problems:
        return OracleResult(OracleId.O4, Outcome.incomplete, "; ".join(result.problems))
    if result.held and not result.overlapped:
        return OracleResult(OracleId.O4, Outcome.incomplete, "the cancel never overlapped the start")
    found = [] if result.flags_on else [f"{JOBS_START} couldn't be turned on"]
    states = set(result.states)
    if len(states) != 1 or not states <= FINAL_STATES:
        found.append(f"the job answered {result.states}")
    if result.kept_problem is not None or result.kept is None:
        found.append(f"the restarted service gave no kept result, it is {result.kept_problem}")
    elif len(states) == 1:
        found.extend(_kept_problem(states, result.kept))
    if result.integrity != "ok":
        found.append(f"integrity_check: {result.integrity}")
    if found:
        return OracleResult(OracleId.O4, Outcome.failed, "; ".join(found), severity="P1")
    return OracleResult(OracleId.O4, Outcome.passed)


def kept_problem(reply: dict[str, Any]) -> str:
    """Why the restarted service gave no kept result, from the host's answer: its file is verifiably absent, it
    is there and unreadable, or the service refused to give it."""
    if reply.get("absent"):
        return "absent: there is no kept result file"
    if "unreadable" in reply:
        return f"unreadable: {reply['unreadable']}"
    return f"refused: {reply.get('error')}"


def _kept_problem(states: set[str], kept: dict[str, Any]) -> list[str]:
    whole = FIXTURE_RESULT if states == {"succeeded"} else NO_OUTPUT_RESULT
    return [] if kept == whole else [f"the kept result is {kept!r}, not the whole {whole!r}"]
