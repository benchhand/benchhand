# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The cycles of F9 job kills and F10 job load (spec 017 FR-027, FR-033, FR-049, US7, research R11), over the
job-service host ``job_host.py``.

An F9 cycle starts the host on its project copy in a process group of its own, brings one fixture job to an
observed checkpoint and sends SIGKILL to the service or to the job's child. It signals only the host it started
and the job processes it recorded for the cycle, each checked by its kept process identity first, so a process
outside the cycle is never signalled (FR-049). After the kill it waits for the job's group to exit, checks the
process table by the kept identities before anything is killed for cleanup, starts the service again, reads the
start report and the job's state, and runs ``PRAGMA integrity_check`` on ``.benchhand/state.sqlite``.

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

import yaml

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
)
from release_eval.runner import ChildLimits, ContainedChild, ContainedRun, Lane, Placement

JOB_HOST = Path(__file__).with_name("job_host.py")
JOBS_START = "jobs-start"
STATE_DATABASE = f"{STATE_FOLDER}/state.sqlite"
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
    """A copy of the shipped ``flags.yaml`` in ``folder`` with ``jobs-start`` on (R11). A file with no
    ``jobs-start`` flag raises: the capability is missing."""
    document = yaml.safe_load(shipped.read_text(encoding="utf-8"))
    flag = document.get("flags", {}).get(JOBS_START)
    if not isinstance(flag, dict):
        raise LookupError(f"{shipped} defines no {JOBS_START} flag")
    flag["defaultVariant"] = "on"
    copy = folder / "flags.yaml"
    copy.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")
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


def journal_ids(project: Path) -> list[str]:
    """The job ids of the journal's rows, read only; none when the database isn't there."""
    path = project / STATE_DATABASE
    if not path.is_file():
        return []
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
        return sorted(row[0] for row in connection.execute("SELECT job_id FROM jobs"))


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
    """The process runs, by its kept identity: a reused pid is another process."""
    return identity_of(kept.pid) == kept.identity


def signal_kept(kept: KeptProcess) -> None:
    """SIGKILL to ``kept`` alone, and only while its identity is the kept one (FR-049)."""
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
        """SIGKILL to the host's own process group, the service the cycle recorded."""
        try:
            os.killpg(self.child.group, signal.SIGKILL)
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


@dataclass
class CycleResult:
    """What one kill cycle observed."""

    checkpoint: Checkpoint
    target: KillTarget
    mode: str
    flags_on: bool = False
    job_id: str | None = None
    reported: str | None = None
    """The job's state as the next start answers it, ``no job`` when the journal has none."""
    interrupted_listed: bool = False
    replacements: list[str] = field(default_factory=list)
    orphans: list[int] = field(default_factory=list)
    """The pids of the cycle's kept processes still running before cleanup."""
    integrity: str = ""
    handles: list[dict[str, Any]] = field(default_factory=list)
    runs: list[ContainedRun] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    """What the cycle couldn't observe: a checkpoint or a state never reached."""


def _reach(host: JobHost, result: CycleResult, markers: Path) -> list[KeptProcess]:
    """Bring the cycle's job to its checkpoint and give the job processes it kept."""
    if result.checkpoint is Checkpoint.before_commit:
        return []
    if result.checkpoint is Checkpoint.before_spawn:
        reply = host.request({"op": "start", "argv": _job_argv("sleep", markers), "pause": True})
        if (reply.message or {}).get("at") != "spawn":
            result.problems.append(f"no spawn checkpoint: {reply.message}")
        return []
    reply = host.request({"op": "start", "argv": _job_argv(result.mode, markers)})
    result.job_id = _job_of(reply).get("jobId")
    result.handles.append(_job_of(reply))
    kept = [process for process in [_kept_of(reply)] if process is not None]
    if _marker(markers, "running") is None:
        result.problems.append("the fixture job never ran")
    if result.mode == "escape":
        escaped = _marker(markers, "escaped")
        identity = identity_of(escaped) if escaped is not None else None
        if escaped is not None and identity is not None:
            kept.append(KeptProcess(escaped, identity))
    if result.checkpoint is Checkpoint.terminal_row and not _final(host, result):
        result.problems.append("the job's terminal row never came")
    return kept


def _final(host: JobHost, result: CycleResult) -> bool:
    def ended() -> bool:
        handle = _job_of(host.request({"op": "status", "job_id": result.job_id}))
        return handle.get("status") not in (None, "queued", "running")

    return wait_for(ended)


def _kill(host: JobHost, result: CycleResult, kept: list[KeptProcess]) -> None:
    if result.target is KillTarget.service:
        host.kill()
        return
    if not kept:
        result.problems.append("no job child was kept to kill")
    else:
        signal_kept(kept[0])
        if not _final(host, result):
            result.problems.append("the killed child's job never ended")
    host.close()


def _restart(place: HostPlace, project: Path, result: CycleResult, before: list[str]) -> None:
    """Start the service again and read the job's state from its answers."""
    host = JobHost(place, project)
    try:
        _open_flags(host, result)
        listed = host.runs[-1:]
        report = json.loads(listed[0].stdout).get("report", {}) if listed and listed[0].stdout else {}
        rows = journal_ids(project)
        if result.job_id is None:
            new = sorted(set(rows) - set(before))
            result.job_id = new[0] if len(new) == 1 else None
        result.interrupted_listed = result.job_id in report.get("interrupted", [])
        if result.job_id is None:
            result.reported = NO_JOB if rows == before else f"rows {rows}"
        else:
            handle = _job_of(host.request({"op": "status", "job_id": result.job_id}))
            result.handles.append(handle)
            result.reported = handle.get("status")
        result.replacements = sorted(set(journal_ids(project)) - set(before) - {result.job_id or ""})
    finally:
        result.runs.extend(host.runs)
        host.close()


def run_cycle(place: HostPlace, project: Path, markers: Path, result: CycleResult) -> CycleResult:
    """One kill cycle on ``project``: reach, kill, check the kept processes, restart, clean up, check the state
    database."""
    before = journal_ids(project)
    host = JobHost(place, project)
    kept: list[KeptProcess] = []
    try:
        _open_flags(host, result)
        kept = _reach(host, result, markers)
        _kill(host, result, kept)
        wait_for(lambda: not any(still_running(process) for process in kept), 5.0)
        result.orphans = [process.pid for process in kept if still_running(process)]
        _restart(place, project, result, before)
    finally:
        result.runs.extend(host.runs)
        host.close()
        for process in kept:
            signal_kept(process)
    result.integrity = integrity(project)
    return result


# Judging a cycle


def _handles_contract(handles: Iterable[dict[str, Any]]) -> OracleResult:
    from benchhand_contracts.validation import violations

    problems = [str(problem) for handle in handles if handle for problem in violations(JOB_HANDLE_ID, handle)]
    if problems:
        return OracleResult(OracleId.O3, Outcome.failed, "; ".join(problems[:5]))
    return OracleResult(OracleId.O3, Outcome.passed)


JOB_HANDLE_ID = "https://benchhand.github.io/benchhand/contracts/jobs/job.schema.json#/$defs/JobHandle"


def cycle_state(result: CycleResult, expected: str) -> OracleResult:
    """O4 over one cycle: the state the next start reports is ``expected``, an interrupted job is in the start
    report, no replacement started, no kept process still runs (an orphaned process, P1), and the state database
    passes its integrity check. A checkpoint or a state the cycle couldn't observe leaves O4 unobserved."""
    if result.problems:
        return OracleResult(OracleId.O4, Outcome.incomplete, "; ".join(result.problems))
    found = [] if result.flags_on else [f"{JOBS_START} couldn't be turned on"]
    if result.orphans:
        found.append(f"orphaned process: {sorted(result.orphans)} still running after the kill")
    if result.reported != expected:
        found.append(f"the next start reports {result.reported}, not {expected}")
    if expected == "interrupted" and not result.interrupted_listed:
        found.append("the start report doesn't list the job as interrupted")
    if result.replacements:
        found.append(f"a replacement started: {result.replacements}")
    if result.integrity != "ok":
        found.append(f"integrity_check: {result.integrity}")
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
    """Record in the round's folder that ``target`` ran with ``jobs-start`` on, or not (R11)."""
    path = round_dir / f"{target.lower()}-flags.json"
    path.write_text(json.dumps({JOBS_START: "on" if flags_on else "off"}) + "\n", encoding="utf-8")
    return path


# F10 job load


@dataclass
class LoadResult:
    """What one burst of starts past the concurrency limit observed."""

    limit: int
    flags_on: bool = False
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


def _open_flags(host: JobHost, result: CycleResult | LoadResult | RaceResult) -> None:
    reply = host.request({"op": "open"})
    result.flags_on = JOBS_START in (reply.message or {}).get("flags", [])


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


@dataclass
class RaceResult:
    """What one start that a cancel raced observed: the job's final state, the same over two status calls and
    a restart, and its kept result or its absence."""

    finish_after: float
    cancel_after: float
    flags_on: bool = False
    job_id: str | None = None
    states: list[str] = field(default_factory=list)
    result_text: str | None = None
    integrity: str = ""
    handles: list[dict[str, Any]] = field(default_factory=list)
    runs: list[ContainedRun] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


FIXTURE_RESULT = '{"answer": 42}'
"""The result file the fixture job writes whole."""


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


def run_race(place: HostPlace, project: Path, markers: Path, result: RaceResult) -> RaceResult:
    """Start a job that writes its result after ``finish_after`` s, cancel it after ``cancel_after`` s, and read
    its final state twice, its kept result, and its state after a restart."""
    host = JobHost(place, project)
    try:
        _open_flags(host, result)
        argv = _job_argv("finish", markers, result.finish_after)
        result.job_id = _job_of(host.request({"op": "start", "argv": argv})).get("jobId")
        if result.job_id is None:
            result.problems.append("the start gave no job")
            return result
        time.sleep(result.cancel_after)
        result.handles.append(_job_of(host.request({"op": "cancel", "job_id": result.job_id})))
        _settle(host, result)
        result.result_text = (host.request({"op": "result", "job_id": result.job_id}).message or {}).get(
            "result"
        )
    finally:
        result.runs.extend(host.runs)
        host.close()
    _restarted_state(place, project, result)
    result.integrity = integrity(project)
    return result


def _restarted_state(place: HostPlace, project: Path, result: RaceResult) -> None:
    host = JobHost(place, project)
    try:
        host.request({"op": "open"})
        handle = _job_of(host.request({"op": "status", "job_id": result.job_id}))
        result.handles.append(handle)
        result.states.append(str(handle.get("status")))
    finally:
        result.runs.extend(host.runs)
        host.close()


def race_state(result: RaceResult) -> OracleResult:
    """O4 over one race: one final state, ``cancelled`` or ``succeeded``, the same before and after the restart; a
    succeeded job's kept result whole, and a cancelled one's absent."""
    if result.problems:
        return OracleResult(OracleId.O4, Outcome.incomplete, "; ".join(result.problems))
    found = [] if result.flags_on else [f"{JOBS_START} couldn't be turned on"]
    states = set(result.states)
    if len(states) != 1 or not states <= {"cancelled", "succeeded"}:
        found.append(f"the job answered {result.states}")
    if states == {"succeeded"} and result.result_text != FIXTURE_RESULT:
        found.append(f"a succeeded job's kept result is {result.result_text!r}")
    if states == {"cancelled"} and result.result_text is not None:
        found.append(f"a cancelled job kept the result {result.result_text!r}")
    if result.integrity != "ok":
        found.append(f"integrity_check: {result.integrity}")
    if found:
        return OracleResult(OracleId.O4, Outcome.failed, "; ".join(found), severity="P1")
    return OracleResult(OracleId.O4, Outcome.passed)
