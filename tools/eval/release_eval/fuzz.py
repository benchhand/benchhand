# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fuzz cell runner of spec 017 (FR-028, FR-030, research R1, R2), shared by every target.

A cell is one tool, record file kind, path parameter or matrix cell. It replays first, outside its budget: every
reproducer of the committed corpus ``tests/fuzz/corpus/<target>/*.json`` for the cell, then those of the open
findings of earlier rounds. Then it generates its budget. A failing example is recorded and the cell goes on, so
a first failure doesn't end its budget. When the budget is spent, each new crash class's first input is shrunk,
and the shrunk input is written with the run's seed to the round's scratch corpus,
``<round>/corpus/<target>/<class>.json``, beside the reproducers other cells of the target already wrote there, with
the cell's finding draft at ``<round>/findings/<class>.<cell>.json``. The committed
corpus is only ever read: a reproducer gets a corpus path only when its reviewed fix promotes it there (FR-030,
SEC-008).

The round's folder is ``BENCHHAND_EVAL_ROUND_DIR`` when the round runner sets it, else a folder of the test
session. ``BENCHHAND_EVAL_OPEN_REPRODUCERS`` names the folder of the open findings' reproducer files, laid out
like the corpus, when the round carries findings forward.

F1's in-process calls go to the debug-entry worker (``debug_worker.py``), one long-lived child under the
runner's bounds, started again after a crash (R2)."""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, cast

from hypothesis import Phase, given, seed, settings
from hypothesis import strategies as st
from hypothesis.errors import Unsatisfiable
from hypothesis.statistics import collector
from hypothesis_jsonschema import from_schema
from jsonschema import Draft202012Validator

from release_eval.budget import BudgetCounter, Cap, CellBudget, ExampleSource, TargetCap, observed_all
from release_eval.coverage import RETIRED_TARGETS
from release_eval.crash_class import CrashClasses, Failure, rerun, traceback_frames
from release_eval.oracles import O6_SAMPLE_EVERY, OracleId, OracleResult, Outcome
from release_eval.runner import Census, ChildLimits, ContainedChild, ContainedRun, Lane, Placement
from release_eval.sessions import McpStdioSession, stdio_server_argv

ROUND_DIR_VARIABLE = "BENCHHAND_EVAL_ROUND_DIR"
OPEN_REPRODUCERS_VARIABLE = "BENCHHAND_EVAL_OPEN_REPRODUCERS"
CORPUS = Path(__file__).resolve().parents[3] / "tests" / "fuzz" / "corpus"
"""The committed corpus, read-only during every run."""
DEBUG_WORKER = Path(__file__).with_name("debug_worker.py")
MEMORY_CAP_BYTES = 2 << 30
"""The summed memory cap of F1's and F2's worker, a starting value the dry run freezes (FR-028)."""
FORGET_SECONDS = 30.0
"""How long the worker has to close and drop the setup of a project folder (``DebugWorker.close_project``), the wait
on its job service's close included."""
REUSE_GROWTH_DIVISOR = 16
"""A stdio server serves a next cell only if what its last cell left running holds no more than ``1 / this`` of the
memory cap beyond what the server held right after its start, and no process more (``StdioCaller.keep_if_clean``)."""
STDIO_SHARE = 10
"""One generated example in this many of F1's budget goes over stdio, the rest in process (R2)."""
SHRINK_STEPS = 200
"""The most candidate inputs one shrink tries."""
DEFAULT_SEVERITY = "P1"
"""A crash, hang or broken contract on malformed ordinary input (FR-036), unless the oracle sets a severity."""
EXHAUSTED = "nothing left to do"
"""Hypothesis's stop reason when it has generated every distinct input its strategy can give."""
_EXCEPTION_LINE = re.compile(r"^(?P<type>[A-Za-z_][\w.]*)(?::|$)")


# The debug-entry worker


@dataclass(frozen=True)
class WorkerReply:
    """One reply of the worker and the contained run that carried it; ``message`` is None when none came."""

    run: ContainedRun
    message: dict[str, Any] | None


@dataclass(frozen=True)
class Closed:
    """What ending a caller's hold on a project folder gave: the contained run of the request that asked, None when
    no request went out, and what is wrong with its answer, None when it acknowledged a clean close. A caller that
    cleans nothing gives the default."""

    run: ContainedRun | None = None
    failure: str | None = None


def _forget_failure(reply: WorkerReply) -> str | None:
    """What is wrong with the worker's answer to ``forget``: it must acknowledge with ``{"forgotten": <count>,
    "close_failed": [<exception type>...]}``, and name no edge it failed to close. A run that breached carries no
    answer to judge: its breach, which the caller's oracles read, says what happened."""
    if reply.run.breach is not None:
        return None
    message = reply.message
    forgotten = message.get("forgotten") if message is not None else None
    failed = message.get("close_failed") if message is not None else None
    if (
        type(forgotten) is not int
        or not isinstance(failed, list)
        or not all(isinstance(f, str) for f in failed)
    ):
        return f"the worker's reply to forget wasn't an acknowledgement: {reply.run.stdout[:200]!r}"
    if failed:
        return f"closing the edge of the project failed: {', '.join(failed)}"
    return None


class DebugWorker:
    """The debug-entry worker on ``lane``, started on first use and again after a crash or a breach (R2). With
    ``v8``, every project request runs on ``benchhand mcp``'s edge over a v8 project (``debug_worker.py``)."""

    def __init__(
        self, lane: Lane, placement: Placement, limits: ChildLimits, user_config: Path, *, v8: bool = False
    ) -> None:
        self._v8 = v8
        self._lane = lane
        self._placement = placement
        self._limits = limits
        self._argv = [sys.executable, str(DEBUG_WORKER), "--user-config", str(user_config)]
        self._child: ContainedChild | None = None

    def close(self) -> None:
        if self._child is not None:
            self._child.reap()
            self._child = None

    def request(self, request: Mapping[str, Any], deadline_seconds: float) -> WorkerReply:
        if self._v8 and "project" in request:
            request = {**request, "v8": True}
        child = self._child
        if child is None or child.process.poll() is not None:
            self.close()
            child = self._child = self._lane.start(self._argv, self._placement, self._limits, session=True)
        run = child.request(json.dumps(request).encode(), deadline_seconds)
        if run.breach is not None or run.returncode is not None:
            self.close()
        try:
            message = json.loads(run.stdout) if run.stdout else None
        except (json.JSONDecodeError, UnicodeDecodeError):
            message = None
        return WorkerReply(run, message if isinstance(message, dict) else None)

    def close_project(self, project: Path, deadline_seconds: float = FORGET_SECONDS) -> Closed:
        """Close and drop the worker's setup for ``project``: it keeps one per folder, with the job service, its
        threads and the journal of the folder it was built on open, so a folder that is deleted and planted again
        would be served by the journal of the deleted one, and each one left open holds a thread and a journal for
        good. A later call on ``project`` builds a new setup. The worker acknowledges only once it has closed, within
        ``deadline_seconds`` and at most ``FORGET_SECONDS``. Nothing happens when no worker runs."""
        if self._child is None:
            return Closed()
        reply = self.request({"op": "forget", "project": str(project)}, min(deadline_seconds, FORGET_SECONDS))
        return Closed(reply.run, _forget_failure(reply))

    def call(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float, surface: str | None = None
    ) -> WorkerReply:
        """``tool`` on the JSON text ``arguments`` through the chain on surface ``debug``, or on ``surface`` when
        one is named."""
        request = {"op": "call", "project": str(project), "tool": tool, "arguments": arguments}
        if surface is not None:
            request["surface"] = surface
        return self.request(request, deadline_seconds)

    def call_envelope(
        self,
        project: Path,
        tool: str,
        arguments: str,
        deadline_seconds: float,
        surface: str | None = None,
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        reply = self.call(project, tool, arguments, deadline_seconds, surface)
        envelope = (reply.message or {}).get("envelope")
        return reply.run, envelope if isinstance(envelope, dict) else None

    def call_saving(
        self, project: Path, tool: str, arguments: str, save: Mapping[str, Any], deadline_seconds: float
    ) -> WorkerReply:
        """``call`` with F8's editor ``save``, which the worker writes at its ordering's point (research R10)."""
        request = {"op": "call", "project": str(project), "tool": tool, "arguments": arguments, "save": save}
        return self.request(request, deadline_seconds)

    def cel_check(
        self,
        scope: str,
        expression: str,
        deadline_seconds: float,
        activation: Mapping[str, Any] | None = None,
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        """One standalone expression checked against ``scope`` (F4), and evaluated on ``activation`` when one is
        given and the check accepts it; None when no reply came."""
        request: dict[str, Any] = {"op": "cel_check", "scope": scope, "expression": expression}
        if activation is not None:
            request["activation"] = activation
        reply = self.request(request, deadline_seconds)
        checked = (reply.message or {}).get("cel")
        return reply.run, checked if isinstance(checked, dict) else None

    def rule_list(
        self,
        project: Path,
        kind: str,
        file: str,
        deadline_seconds: float,
        activations: Sequence[Mapping[str, Any]] = (),
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        """The project's rule list ``file`` of ``kind``, judged with its bundle and, once accepted, evaluated on
        each of ``activations`` (F4); None when no reply came."""
        request: dict[str, Any] = {"op": "rule_list", "project": str(project), "kind": kind, "file": file}
        if activations:
            request["activations"] = list(activations)
        reply = self.request(request, deadline_seconds)
        judged = (reply.message or {}).get("rule_list")
        return reply.run, judged if isinstance(judged, dict) else None

    def offered(self, project: Path, deadline_seconds: float) -> list[str] | None:
        """The tool names the chain offers on surface ``debug``, None when no reply came."""
        reply = self.request({"op": "list", "project": str(project)}, deadline_seconds)
        offered = (reply.message or {}).get("offered")
        return offered if isinstance(offered, list) else None


class StdioCaller:
    """F1's stdio share: one long-lived server per project copy on ``lane``, started again after a crash
    (R2), written against spec 014's ``benchhand mcp --project`` contract."""

    def __init__(self, lane: Lane, benchhand: Path, placement: Placement, limits: ChildLimits) -> None:
        self._lane = lane
        self._benchhand = benchhand
        self._placement = placement
        self._limits = limits
        self._sessions: dict[Path, McpStdioSession] = {}
        self._starts: dict[Path, Census] = {}
        """What each server's group held after its start, before its first call."""

    def close(self) -> None:
        for session in self._sessions.values():
            session.__exit__(None, None, None)
        self._sessions.clear()
        self._starts.clear()

    def close_project(self, project: Path, deadline_seconds: float = FORGET_SECONDS) -> Closed:
        """End the server of ``project``, which a cell that is done with it needn't keep: a server is some 250 MB, so
        the servers of all of a round's cells would not fit a hosted runner. A later call on ``project`` starts a new
        one. Nothing happens when none runs. The process's end is its journal's and job service's end."""
        session = self._forget(project)
        if session is not None:
            session.__exit__(None, None, None)
        return Closed()

    def keep_if_clean(self, project: Path) -> bool:
        """Keep the server of ``project`` for a next cell, or end it. A cell that is done leaves it running only when
        its group is what a start leaves: no process more than right after the start, so nothing a call launched
        outlives it, and summed memory within ``1 / REUSE_GROWTH_DIVISOR`` of the cap beyond the start's. The next
        cell's calls are then judged against the memory cap (O2) on a server as near a fresh one as a start makes it,
        and a leak of this cell never counts as the next's. A group that can't be counted ends the server. Gives
        whether it runs on."""
        session, start = self._sessions.get(project), self._starts.get(project)
        if session is not None and start is not None:
            try:
                now = session.census()
            except (OSError, subprocess.SubprocessError):
                now = None
            allowed = start.rss_bytes + self._limits.memory_cap_bytes // REUSE_GROWTH_DIVISOR
            if now is not None and now.processes <= start.processes and now.rss_bytes <= allowed:
                return True
        self.close_project(project)
        return False

    def _forget(self, project: Path) -> McpStdioSession | None:
        """Drop the server of ``project`` from the caller's books and give it, which the caller then ends."""
        self._starts.pop(project, None)
        return self._sessions.pop(project, None)

    def _register(self, project: Path, session: McpStdioSession) -> None:
        """Keep the server that has just started on ``project``, with its group's census, which ``keep_if_clean``
        compares to. A census that fails leaves none, so the server is never kept past its cell."""
        self._sessions[project] = session
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            self._starts[project] = session.census()

    def call_envelope_once(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        """``call_envelope`` on a server that serves this call alone: it ends after the call, whatever the call
        gave."""
        try:
            return self.call_envelope(project, tool, arguments, deadline_seconds)
        finally:
            self.close_project(project)

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]:
        """The tool's envelope within ``deadline_seconds`` of the call, a new server's start and ``initialize``
        included. One absolute deadline, set when the call begins, bounds the start, the request and the reply, so
        a reply taken after it is a deadline breach however late the request went out. The run reports the whole
        call's deadline and time, so a cut at the cell's cap is told from one at the call's limit, and it holds the
        evidence of the start with the call's. A server that ends, is cut or answers ``initialize`` with an error
        leaves no session behind and gets no tool call, and a deadline that passes during the start sends nothing."""
        started = time.monotonic()
        until = started + deadline_seconds
        decoded = json.loads(arguments)
        session = self._sessions.get(project)
        opened: ContainedRun | None = None
        fresh = session is None
        if session is None:
            session = McpStdioSession(
                self._lane, stdio_server_argv(self._benchhand, project), self._placement, self._limits
            )
            try:
                reply = session.initialize(deadline_seconds, until=until)
            except BaseException:
                session.__exit__(None, None, None)
                raise
            opened = reply.run
            if opened.breach is not None or opened.returncode is not None or not reply.succeeded:
                session.__exit__(None, None, None)
                return _whole(opened, started, deadline_seconds), None
        if time.monotonic() >= until:
            if fresh:
                session.__exit__(None, None, None)
            unsent = ContainedRun.unsent(deadline_seconds, 0.0)
            return _whole(unsent, started, deadline_seconds, opened), None
        if fresh:
            self._register(project, session)
        reply = session.call_tool(tool, decoded, until - time.monotonic(), until=until)
        if reply.run.breach is not None or reply.run.returncode is not None:
            self._forget(project)
            session.__exit__(None, None, None)
        return _whole(reply.run, started, deadline_seconds, opened), reply.envelope


def _whole(
    run: ContainedRun, started: float, deadline_seconds: float, opened: ContainedRun | None = None
) -> ContainedRun:
    """``run`` as the whole call's: its deadline and the time since ``started``. With ``opened``, the run of the
    server's start, the evidence of both: the first breach, the peak memory, the output of both, and a call
    monitored only when both phases were."""
    if opened is not None:
        run = dataclasses.replace(
            run,
            breach=opened.breach or run.breach,
            peak_rss_bytes=max(opened.peak_rss_bytes, run.peak_rss_bytes),
            stderr=opened.stderr + run.stderr,
            dropped_bytes=opened.dropped_bytes + run.dropped_bytes,
            monitored=opened.monitored and run.monitored,
        )
    return dataclasses.replace(
        run, deadline_seconds=deadline_seconds, elapsed_seconds=time.monotonic() - started
    )


def exception_type(stderr: bytes) -> str | None:
    """The exception type of the last traceback on ``stderr``, such as ``KeyError``, else None."""
    text = stderr.decode("utf-8", "replace")
    if "Traceback (most recent call last)" not in text:
        return None
    lines = [line for line in text.splitlines() if line and not line.startswith((" ", "\t"))]
    match = _EXCEPTION_LINE.match(lines[-1]) if lines else None
    return match["type"] if match else None


# One judged example


@dataclass(frozen=True)
class Judged:
    """What one example gave: every oracle it was checked against, and its failure, None when it passed."""

    results: Mapping[OracleId, OracleResult]
    failure: Failure | None = None
    detail: str = ""
    dispatched: bool = True
    """The example reached the code under test. False only for one the harness never sent (``not_dispatched``),
    which a cell that skips undispatched examples leaves out; a sent call whose evidence is missing is dispatched."""


@dataclass(frozen=True)
class CaseSite:
    """Where an example ran: its case id, its target and its tool, None outside a tool call."""

    case_id: str
    target: str
    tool: str | None = None


def first_failure(
    results: Mapping[OracleId, OracleResult],
    site: CaseSite,
    run: ContainedRun | None = None,
    finding_code: str | None = None,
) -> Judged:
    """The example's ``Judged``: its failure is that of the first failed oracle, O1 first, with the exception type
    and the ``benchhand*`` frames the run's stderr shows. A failure that stops the target, a sentinel change, goes
    first whatever its number, so a P0 escape is never filed under another oracle that failed beside it."""
    failed = [results[oracle] for oracle in sorted(results) if results[oracle].outcome is Outcome.failed]
    if not failed:
        return Judged(results)
    broken = next((result for result in failed if result.stops_target), failed[0])
    stderr = run.stderr if run is not None else b""
    failure = Failure(
        oracle=broken.oracle.value,
        case_id=site.case_id,
        target=site.target,
        severity=broken.severity or DEFAULT_SEVERITY,
        input=None,
        exception_type=exception_type(stderr),
        finding_code=finding_code,
        frames=tuple(traceback_frames(stderr.decode("utf-8", "replace"))),
        tool=site.tool,
    )
    return Judged(results, failure, broken.detail)


def not_dispatched(detail: str) -> Judged:
    """An example the harness didn't send: every oracle unobserved, so it counts nothing and a replay of it fails
    as incomplete. Such as a probe that would resolve outside the scratch folder (FR-048), or a call with no time
    left of its cap."""
    return Judged(
        {oracle: OracleResult(oracle, Outcome.incomplete, detail) for oracle in OracleId},
        None,
        detail,
        dispatched=False,
    )


# The cell


Check = Callable[[Any, int], Judged]
"""Judge one input: the input and its example index, which sets the O6 sample."""


class CapReached(Exception):
    """Raised in the generation loop once the cell's cap has passed, which ends hypothesis's drawing."""


class TargetStopped(CapReached):
    """Raised once a sentinel change has stopped the target: no cell of it runs another example, and the examples
    left stay unspent (the edge case "A fuzz input that escapes the project")."""


@dataclass
class Halt:
    """The stop switch the cells of one target share: an oracle result that ``stops_target`` trips it."""

    detail: str | None = None

    @property
    def tripped(self) -> bool:
        return self.detail is not None

    def trip(self, detail: str) -> None:
        if self.detail is None:
            self.detail = detail or "a sentinel change"


class BudgetCounted(Exception):
    """Raised in the generation loop of a skipping cell once the examples it kept reached its budget."""


def distinct_inputs(strategy: st.SearchStrategy[Any], limit: int) -> int:
    """How many distinct inputs ``strategy`` supplies, up to ``limit``: a no-op pass, derandomized, that runs no
    check. A cell of the heavy tier owes its whole count, so this is the count it can owe: a strategy of three
    values supplies 3, one that supplies more than ``limit`` gives ``limit``."""
    seen = 0

    @settings(max_examples=limit, phases=[Phase.generate], database=None, derandomize=True)
    @given(strategy)
    def examples(_value: Any) -> None:
        nonlocal seen
        seen += 1

    try:
        examples()
    except Unsatisfiable:
        return 0
    return seen


def counted_budget(
    counter: BudgetCounter, case: str, share: int, strategy: st.SearchStrategy[Any]
) -> CellBudget:
    """The budget of cell ``case``: its ``share`` of the count, and in a ``fixed`` run, which owes the whole count,
    no more than ``strategy`` can supply, reported as ``supplied``. A strategy that supplies nothing fails the
    cell, and a cell that then draws fewer than it supplied is unspent."""
    if not counter.fixed:
        return counter.cell(case, share)
    supplied = distinct_inputs(strategy, share)
    if supplied == 0:
        raise AssertionError(f"{case}: its strategy supplies no input")
    budget = counter.cell(case, min(share, supplied))
    budget.supplied = supplied
    return budget


SKIP_ALLOWANCE = 2
"""A skipping cell draws up to this many times its budget, so it can leave as many out as it counts; one that
still lacks its count then is unspent, which fails it."""


@dataclass
class FuzzCell:
    """One independent cell of a target, its budget and the failures it recorded."""

    target: str
    cell: str
    budget: CellBudget
    check: Check
    applicable: Callable[[int], Collection[OracleId]]
    seed: int
    sources: list[ExampleSource] = field(default_factory=list)
    """The source of each example the cell ran, in order."""
    failures: list[tuple[Failure, str]] = field(default_factory=list)
    """Each failure with its detail, in the order found."""
    generated: int = 0
    deadline: Cap | None = None
    """The cell's wall-clock cap, checked before each generated example; past it generation ends, the rest stay
    unspent, and ``finish`` keeps each failing input as found."""
    halt: Halt | None = None
    """The target's stop switch, shared by its cells, when an oracle result of the target can stop it."""
    skip_unobserved: bool = False
    """A generated example that leaves an applicable oracle unobserved is skipped, not counted and not incomplete,
    and generation goes on until the count reaches the budget; the cap still ends it, and what is then uncounted
    leaves the cell unspent. A failure the example showed is kept. Such a cell's example index, which sets the O6
    sample, is the count of examples kept so far, so a skipped draw takes no sample slot."""
    skip_undispatched: bool = False
    """A generated example the harness never sent, such as a draw that can't become a file, is skipped like
    ``skip_unobserved``'s; one that was sent and came back with evidence missing is ``incomplete``, so it blocks a
    clean cell (FR-028, FR-034). Generation goes on until the examples kept, counted or incomplete, reach the
    budget."""

    @property
    def _kept(self) -> int:
        """The generated examples not skipped: a skipping cell's example index and its count toward its budget."""
        return self.generated - self.budget.skipped

    @property
    def _skipping(self) -> bool:
        return self.skip_unobserved or self.skip_undispatched

    def run(self, value: Any, source: ExampleSource, twin: bool = False) -> Judged:
        """Judge ``value``. A result that stops the target trips the target's ``halt`` as soon as the example is
        judged, before the cap is looked at: a generated example's cell then ends its generation, and so does every
        other cell's, with the rest of the budget unspent. Nothing runs once the target has stopped."""
        if self.halt is not None and self.halt.tripped:
            self.budget.capped = self.budget.halted = True
            raise TargetStopped
        return self._judge(value, source, twin)

    def _stopped_by(self, judged: Judged) -> bool:
        """Trip the target's halt when ``judged`` holds a result that stops it; whether it did."""
        stops = next((result for result in judged.results.values() if result.stops_target), None)
        if self.halt is None or stops is None:
            return False
        self.halt.trip(stops.detail or judged.detail)
        return True

    def _judge(self, value: Any, source: ExampleSource, twin: bool) -> Judged:
        """Judge ``value``. A replay or shrink step runs the O6 twin call when ``twin`` says the failure it
        reproduces had one. A generated example the cap cut short is left unspent, and generation ends."""
        if source is ExampleSource.generated:
            index = self._kept
        else:
            index = 0 if twin else 1
        judged = self.check(value, index)
        stopped = self._stopped_by(judged)
        if source is ExampleSource.generated:
            self._count_generated(index, judged, value, stopped)
            return judged
        self.sources.append(source)
        self.budget.record(source, self.applicable(index), judged.results)
        if source is not ExampleSource.shrink:
            self._record_failure(judged, value, index)
        return judged

    def _count_generated(self, index: int, judged: Judged, value: Any, stopped: bool) -> None:
        """Record a generated example: unspent when the cap cut it short, which ends generation; skipped when the
        cell skips unobserved examples; else counted. An example that stopped the target ends generation once it
        is recorded, also when the cap passed during it."""
        if stopped:
            self.budget.halted = True
        if self._cut_by_cap(index, judged):
            self.budget.capped = True
            self.sources.append(ExampleSource.skipped)
            self._record_failure(judged, value, index)
            raise TargetStopped if stopped else CapReached
        self.generated += 1
        self._record_failure(judged, value, index)
        if self._skipped(index, judged):
            self.sources.append(ExampleSource.skipped)
            self.budget.skipped += 1
        else:
            self.sources.append(ExampleSource.generated)
            self.budget.record(ExampleSource.generated, self.applicable(index), judged.results)
        if stopped:
            self.budget.capped = True
            raise TargetStopped

    def _record_failure(self, judged: Judged, value: Any, index: int) -> None:
        """Keep a failure the example showed, also when the cap cut the rest of it short."""
        if judged.failure is not None:
            sampled = index % O6_SAMPLE_EVERY == 0
            failure = dataclasses.replace(judged.failure, input=value, seed=self.seed, twin=sampled)
            self.failures.append((failure, judged.detail))

    def _skipped(self, index: int, judged: Judged) -> bool:
        if self.skip_undispatched and not judged.dispatched:
            return True
        return self.skip_unobserved and not observed_all(self.applicable(index), judged.results)

    def _cut_by_cap(self, index: int, judged: Judged) -> bool:
        """The cap passed during the example and left an applicable oracle unobserved."""
        if self.deadline is None or not self.deadline.passed:
            return False
        return not observed_all(self.applicable(index), judged.results)

    def generate(self, strategy: st.SearchStrategy[Any]) -> None:
        """Generate the cell's budget from ``strategy`` at the loaded profile, with the run's seed. Each example
        is judged and recorded; none raises, so the cell spends its whole budget, unless its cap passes first,
        which ends the drawing."""

        draws = self.budget.budget * (SKIP_ALLOWANCE if self._skipping else 1)

        @settings(max_examples=draws, phases=[Phase.generate], database=None)
        @seed(self.seed)
        @given(strategy)
        def examples(value: Any) -> None:
            if self.deadline is not None and self.deadline.passed:
                self.budget.capped = True
                raise CapReached
            if self._skipping and self._kept >= self.budget.budget:
                raise BudgetCounted
            self.run(value, ExampleSource.generated)

        stops: list[str | None] = []
        statistics_collector = cast(Any, collector)  # typed DynamicVariable[None]; it takes a callback
        try:
            with statistics_collector.with_value(lambda stats: stops.append(stats.get("stopped-because"))):
                examples()
        except (CapReached, BudgetCounted):
            return
        self.budget.exhausted = stops[-1:] == [EXHAUSTED]

    def run_matrix(self, value: Any) -> None:
        """Run a matrix cell's one example as its whole budget, unless the cap has passed, which leaves it unspent
        (FR-028, FR-032)."""
        if self.deadline is not None and self.deadline.passed:
            self.budget.capped = True
            return
        with contextlib.suppress(CapReached):
            self.run(value, ExampleSource.generated)

    def finish(self, round_dir: Path) -> list[Path]:
        """Shrink each crash class's first input and write its reproducer and finding draft under the round's
        folder. The cap is checked before each shrink probe and rerun: once it has passed, the input is kept as
        found, with no rerun result. Gives the files written; none when the cell found no failure. A round folder
        whose corpus folder overlaps the committed corpus is refused, so a wrong ``BENCHHAND_EVAL_ROUND_DIR``
        can't write reproducers into it."""
        refuse_committed_corpus(round_dir)
        first: dict[str, tuple[Failure, str]] = {}
        for failure, detail in self.failures:
            first.setdefault(failure.crash_class.digest, (failure, detail))
        classes = CrashClasses()
        for failure, _ in first.values():
            reproduces = self._reproduces(failure)
            try:
                shrunk = shrink_json(failure.input, reproduces)
                reruns = rerun(partial(reproduces, shrunk))
            except CapReached:
                classes.add(failure)
                continue
            classes.add(dataclasses.replace(failure, input=shrunk), reruns)
        reproducers = classes.write(round_dir / "corpus")
        drafts = [
            write_finding_draft(round_dir, path, self.cell, first[path.stem][1]) for path in reproducers
        ]
        return reproducers + drafts

    def _reproduces(self, failure: Failure) -> Callable[[Any], bool]:
        def reproduces(value: Any) -> bool:
            if self.deadline is not None and self.deadline.passed:
                raise CapReached
            try:
                found = self.run(value, ExampleSource.shrink, twin=failure.twin).failure
            except (KeyError, ValueError, TypeError):
                return False  # a simpler input the cell can't read, such as one without its ordering, is no repro
            return found is not None and found.crash_class == failure.crash_class

        return reproduces


def refuse_committed_corpus(round_dir: Path, committed: Path = CORPUS) -> None:
    """Raise ``ValueError`` when the round folder lies inside the committed corpus, or its corpus folder is, holds
    or lies inside it."""
    folder = round_dir.resolve()
    written = (folder / "corpus").resolve()
    root = committed.resolve()
    if folder.is_relative_to(root) or written.is_relative_to(root) or root.is_relative_to(written):
        raise ValueError(
            f"the round folder {round_dir} would write reproducers into the committed corpus {root}; "
            f"name a scratch folder outside tests/fuzz/corpus in {ROUND_DIR_VARIABLE}"
        )


def named_round_dir(environ: Mapping[str, str], committed: Path = CORPUS) -> Path | None:
    """The round folder ``BENCHHAND_EVAL_ROUND_DIR`` names, resolved, checked against the committed corpus and
    then made at that resolved path, so a wrong name creates nothing inside it, not even a folder a ``..`` passes
    through; None when the variable names none."""
    named = environ.get(ROUND_DIR_VARIABLE)
    if not named:
        return None
    round_dir = Path(named).resolve()
    refuse_committed_corpus(round_dir, committed)
    round_dir.mkdir(parents=True, exist_ok=True)
    return round_dir


def draft_name(digest: str, cell: str) -> str:
    """The file name of one cell's draft of one crash class: a class that several cells reach keeps a draft per
    cell."""
    return f"{digest}.{re.sub(r'[^A-Za-z0-9.-]+', '_', cell)}.json"


def write_finding_draft(round_dir: Path, reproducer: Path, cell: str, detail: str) -> Path:
    """The finding draft of one crash class from one cell, beside its reproducer file, for the lead's triage (FR-037,
    FR-038): its class, signature, severity, target, cell, what broke, and the reproducer itself, input and seed.
    Each cell writes its own, so a class two cells reach keeps both."""
    document = json.loads(reproducer.read_text(encoding="utf-8"))
    draft = {
        "class": document["class"],
        "signature": document["signature"],
        "severity": document["severity"],
        "target": document["target"],
        "cell": cell,
        "detail": detail,
        "reproducer_file": reproducer.relative_to(round_dir).as_posix(),
        "reproducers": document["reproducers"],
    }
    path = round_dir / "findings" / draft_name(document["class"], cell)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(draft, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


@dataclass(frozen=True)
class Reproducer:
    """One reproducer of a reproducer file: its case id and its input."""

    file: Path
    case_id: str
    input: Any
    twin: bool
    """The failing example ran the O6 twin call, so its replay runs it too."""


def load_reproducers(root: Path, target: str) -> list[Reproducer]:
    """Every reproducer of ``target`` under ``root``, file by file in name order. A file that isn't a reproducer
    document raises, so a broken corpus never passes as empty."""
    found = []
    for path in sorted((root / target).glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        found.extend(
            Reproducer(path, item["case_id"], item["input"], item["twin"]) for item in document["reproducers"]
        )
    return found


@dataclass
class FuzzRun:
    """One target's cells in a session, each made on first use by ``make``. ``replay`` runs before any cell
    generates. ``halt`` is the target's stop switch, which its cells share with the target's other runs of the
    session, and ``cap`` the cap its cells' calls are bounded by, which the replay starts afresh with the target's
    first reproducer and charges only while the target's reproducers replay."""

    target: str
    case_ids: frozenset[str]
    make: Callable[[str], FuzzCell]
    cells: dict[str, FuzzCell] = field(default_factory=dict)
    halt: Halt | None = None
    cap: TargetCap | None = None
    unavailable: Callable[[str], str | None] | None = None
    """Why a cell can't run in this session, None when it can: the rule that generation skips the cell by, so a
    reproducer for such a cell is never replayed as a clean pass."""
    release: Callable[[str], None] | None = None
    """Ends what the cell ``case`` holds, called after each reproducer of the cell replays, whatever it gave, as
    generation does when the cell is done. A later reproducer of the cell makes what it needs again."""
    stopped: list[Reproducer] = field(default_factory=list, init=False)
    """The reproducers left unreplayed because the target had stopped."""
    unreplayable: dict[str, str] = field(default_factory=dict, init=False)
    """The cells whose reproducers were left unreplayed because the cell can't run here, with why."""
    _replay_started: bool = field(default=False, init=False, repr=False)

    def cell(self, case_id: str) -> FuzzCell:
        if case_id not in self.case_ids:
            raise KeyError(f"{self.target} has no cell {case_id}")
        if case_id not in self.cells:
            self.cells[case_id] = self.make(case_id)
        return self.cells[case_id]

    def replay(self, roots: Iterable[Path]) -> list[Reproducer]:
        """Replay every reproducer of the target under each of ``roots`` in turn, the committed corpus for every
        cell before the open findings' reproducers, outside the budget. A reproducer whose case id no cell of the
        run has raises before that root replays, so none is left unconsumed. The target's cap starts when its
        first reproducer replays, and is charged only while this target's reproducers replay: a root with none for
        it starts no clock, and the time between two roots isn't charged. Once the target has stopped, its
        reproducers left are kept in ``stopped``, unreplayed, and the stop ends at the target: other targets still
        replay."""
        replayed = []
        for root in roots:
            reproducers = load_reproducers(root, self.target)
            unmatched = sorted({item.case_id for item in reproducers} - self.case_ids)
            if unmatched:
                raise LookupError(f"{root}: reproducers for {unmatched}, which no cell of {self.target} runs")
            runnable = [item for item in reproducers if not self._skipped(item)]
            if runnable:
                with self._charged():
                    replayed.extend(self._replay_each(runnable))
        return replayed

    def _skipped(self, item: Reproducer) -> bool:
        """Note ``item`` as unreplayable when its cell can't run in this session."""
        reason = self.unavailable(item.case_id) if self.unavailable is not None else None
        if reason is not None:
            self.unreplayable[item.case_id] = reason
        return reason is not None

    def _charged(self) -> contextlib.AbstractContextManager[None]:
        """Charge the target's cap for what runs inside, starting it afresh the first time."""
        if self.cap is None:
            return contextlib.nullcontext()
        if not self._replay_started:
            self.cap.restart()
        self._replay_started = True
        return self.cap.charging()

    def _replay_each(self, reproducers: Iterable[Reproducer]) -> list[Reproducer]:
        replayed = []
        for item in reproducers:
            try:
                self.cell(item.case_id).run(item.input, ExampleSource.corpus_replay, twin=item.twin)
            except TargetStopped:
                self.stopped.append(item)
                continue
            finally:
                if self.release is not None:
                    self.release(item.case_id)
            replayed.append(item)
        return replayed


def replay_targets(
    runs: Iterable[FuzzRun], roots: Iterable[Path], retired: Mapping[str, str] = RETIRED_TARGETS
) -> dict[str, dict[str, Any]]:
    """Replay each of ``roots`` for every target in turn, so the committed corpus replays for every cell of every
    target before the open findings' reproducers. Gives the budget line of each cell whose replay failed or left
    an oracle unobserved, and of each target that left reproducers unreplayed: it stopped, a cell can't run here,
    or the target is one of ``retired``, which has no run, so its saved reproducers are named unreplayed with the
    retirement's reason and never pass as replayed (FR-030)."""
    runs, roots = list(runs), list(roots)
    for root in roots:
        for run in runs:
            run.replay([root])
    problems = {
        case: cell.budget.report()
        for run in runs
        for case, cell in sorted(run.cells.items())
        if not cell.budget.passed
    }
    for run in runs:
        if run.stopped or run.unreplayable:
            problems[run.target] = _unreplayed(run)
    problems.update(retired_reproducers(roots, retired))
    return problems


def retired_reproducers(roots: Iterable[Path], retired: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    """The budget line of each target of ``retired`` that has reproducers under any of ``roots``: the cases left
    unreplayed and why the target is retired. A retired target has no run, so nothing replays its inputs."""
    found: dict[str, dict[str, Any]] = {}
    for target, reason in sorted(retired.items()):
        cases = sorted({item.case_id for root in roots for item in load_reproducers(root, target)})
        if cases:
            found[target] = {"unreplayed": cases, "retired": reason}
    return found


def _unreplayed(run: FuzzRun) -> dict[str, Any]:
    """The budget line of a target that left reproducers unreplayed: it stopped, or a cell can't run here."""
    cases = {item.case_id for item in run.stopped} | set(run.unreplayable)
    found: dict[str, Any] = {}
    if run.stopped:
        found["stopped"] = run.halt.detail if run.halt is not None else None
    found["unreplayed"] = sorted(cases)
    if run.unreplayable:
        found["unavailable"] = dict(sorted(run.unreplayable.items()))
    return found


def replay_roots(environ: Mapping[str, str], corpus: Path = CORPUS) -> list[Path]:
    """The committed corpus, then the open findings' reproducers when the round names them. A named folder that
    isn't there raises, so a round never skips its open findings' replay."""
    roots = [corpus]
    open_reproducers = environ.get(OPEN_REPRODUCERS_VARIABLE)
    if open_reproducers:
        if not Path(open_reproducers).is_dir():
            raise FileNotFoundError(
                f"{OPEN_REPRODUCERS_VARIABLE} names {open_reproducers}, which isn't a folder"
            )
        roots.append(Path(open_reproducers))
    return roots


# Shrinking a recorded input


def _smaller_dict(value: dict[str, Any]) -> Iterator[Any]:
    for key in value:
        yield {name: item for name, item in value.items() if name != key}
    for key, item in value.items():
        for smaller in smaller_values(item):
            yield {**value, key: smaller}


def _smaller_list(value: list[Any]) -> Iterator[Any]:
    if len(value) > 1:
        yield value[: len(value) // 2]
        yield value[len(value) // 2 :]
    for index in range(len(value)):
        yield value[:index] + value[index + 1 :]
    for index, item in enumerate(value):
        for smaller in smaller_values(item):
            yield [*value[:index], smaller, *value[index + 1 :]]


def _smaller_scalar(value: Any) -> Iterator[Any]:
    if isinstance(value, bool):
        if value:
            yield False
    elif isinstance(value, int | float):
        if value != 0:
            yield type(value)(0)
            yield type(value)(value / 2) if isinstance(value, float) else value // 2
    elif isinstance(value, str) and value:
        yield ""
        yield value[: len(value) // 2]


def smaller_values(value: Any) -> Iterator[Any]:
    """Each input one step simpler than ``value``: a key or an element left out, a list halved, a number toward
    zero, a string shortened."""
    if isinstance(value, dict):
        yield from _smaller_dict(value)
    elif isinstance(value, list):
        yield from _smaller_list(value)
    else:
        yield from _smaller_scalar(value)


def shrink_json(value: Any, reproduces: Callable[[Any], bool], steps: int = SHRINK_STEPS) -> Any:
    """The smallest input reached from ``value`` that still ``reproduces`` the failure, one simpler step at a
    time, within ``steps`` tries. Shrinking starts from the recorded example, not a new search (R1)."""
    current = value
    tried = 0
    improved = True
    while improved and tried < steps:
        improved = False
        for candidate in smaller_values(current):
            if candidate == current:
                continue
            tried += 1
            if reproduces(candidate):
                current, improved = candidate, True
                break
            if tried >= steps:
                break
    return current


# F1's generators from the published input schemas


@dataclass(frozen=True)
class ArgumentStrategies:
    """A tool's valid and invalid argument strategies, and why ``hypothesis-jsonschema`` couldn't resolve its
    schema, None when it could (the per-tool gap report, R1)."""

    valid: st.SearchStrategy[Any] | None
    invalid: st.SearchStrategy[Any] | None
    gap: str | None
    refuses: Callable[[Any], bool | None]
    """Whether the schema refuses an argument set, None when it can't tell, such as past an unresolvable
    reference: the cell records such a draw incomplete."""


_WRONG_TYPED = (None, [], {}, "", 0, 1.5, True)
_NOT_AN_OBJECT = (None, [], "", 0, True, [{}])


def invalid_variants(schema: Mapping[str, Any], value: Any) -> list[Any]:
    """Variants of the valid ``value`` that the schema should refuse: each member given a value of each other JSON
    type, each member it needs left out, a member it doesn't know, and last, values that aren't objects. The
    caller keeps the ones the schema does refuse."""
    variants: list[Any] = []
    if not isinstance(value, dict):
        return list(_NOT_AN_OBJECT)
    members = schema.get("properties", {})
    for name in members:
        variants.extend({**value, name: wrong} for wrong in _WRONG_TYPED)
    for name in schema.get("required", []):
        variants.append({key: item for key, item in value.items() if key != name})
    if schema.get("additionalProperties") is False:
        variants.append({**value, "x-unknown-member": 1})
    return [*variants, *_NOT_AN_OBJECT]


def _resolved(strategy: st.SearchStrategy[Any]) -> None:
    """Draw one example of ``strategy``, which raises what ``hypothesis-jsonschema`` defers to the first draw,
    such as a remote reference it doesn't fetch."""

    @settings(max_examples=1, phases=[Phase.generate], database=None, derandomize=True)
    @given(strategy)
    def draw(_value: Any) -> None:
        pass

    draw()


def schema_refuses(schema: Mapping[str, Any]) -> Callable[[Any], bool | None]:
    """Whether ``schema`` refuses a value, None when validating it raises."""
    validator = Draft202012Validator(dict(schema))

    def refuses(value: Any) -> bool | None:
        try:
            return not validator.is_valid(value)
        except Exception:  # noqa: BLE001 - an unresolvable reference or another schema fault leaves it unknown
            return None

    return refuses


def schema_examples(schema: Mapping[str, Any]) -> st.SearchStrategy[Any] | None:
    """A schema's own examples as a strategy, None when it gives none."""
    examples = schema.get("examples") or []
    return st.sampled_from(examples) if examples else None


def argument_strategies(
    schema: Mapping[str, Any],
    fallback: Callable[[Mapping[str, Any]], st.SearchStrategy[Any] | None],
    explicit: st.SearchStrategy[Any] | None = None,
) -> ArgumentStrategies:
    """The valid strategy ``hypothesis-jsonschema`` builds from ``schema``, else ``fallback``'s, built from the
    same schema, with the gap named; and the invalid strategy over it, which keeps what the schema refuses or
    can't classify. An ``explicit`` strategy, built by construction for a schema whose conditional unions make
    ``from_schema`` filter nearly every draw out, replaces both: it is no gap, the schema resolves."""
    gap = None
    refuses = schema_refuses(schema)
    valid: st.SearchStrategy[Any] | None = explicit
    if explicit is None:
        try:
            valid = from_schema(dict(schema))
            _resolved(valid)
        except Exception as error:  # noqa: BLE001 - any failure to build or draw is the tool's harness gap
            gap = f"{type(error).__name__}: {error}"
            valid = fallback(schema)
    if valid is None:
        return ArgumentStrategies(None, None, gap, refuses)
    invalid = valid.flatmap(lambda value: st.sampled_from(invalid_variants(schema, value))).filter(
        lambda variant: refuses(variant) is not False
    )
    return ArgumentStrategies(valid, invalid, gap, refuses)


def gap_report(
    schemas: Mapping[str, Mapping[str, Any]], strategies: Mapping[str, ArgumentStrategies]
) -> dict:
    """Each tool whose input schema ``hypothesis-jsonschema`` couldn't resolve, with why and whether a fallback
    strategy stands in (R1)."""
    return {
        tool: {"reason": built.gap, "fallback": built.valid is not None}
        for tool, built in sorted(strategies.items())
        if tool in schemas and built.gap is not None
    }


GAP_REPORT = "f01-gaps.json"


def write_gap_report(round_dir: Path, report: Mapping[str, Any]) -> Path:
    """Write F1's per-tool gap report to ``<round>/f01-gaps.json``, whole or not at all, so two workers of one
    round never leave it half written."""
    path = round_dir / GAP_REPORT
    partial_path = path.with_name(f"{GAP_REPORT}.{os.getpid()}.partial")
    partial_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    partial_path.replace(path)
    return path
