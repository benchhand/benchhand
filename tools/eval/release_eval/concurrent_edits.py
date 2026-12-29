# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The per-example checks of F8 concurrent edits (spec 017 FR-027, FR-034, US6 scenario 2, research R10).

Each example runs one write tool on the cell's working copy, reset from its seed first, while a scripted editor
saves one record file whole: ``before`` the call, ``during`` it (after its reads, just before its first write),
``after`` it, or at a ``random`` delay within it. The debug-entry worker writes the save and reports where it
landed and what the call wrote (``debug_worker.py``).

The ordering's expected result is the cell's ``Intended`` check, under O4 as in F1. Whatever the ordering, a
completed save that is gone with no conflict finding fails at P0 (lost user data), and so does a file that holds
neither the save nor its earlier bytes, a mixed file, whatever the call's findings say. A random save that its
timer lands after the call returned interleaved with nothing, so the example is unobserved. O5 leaves out the
editor's own save, and O6 doesn't apply to F8 (FR-034)."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from release_eval.boundary import DOCUMENTED_EXIT_CODES, Intended, ProjectCopies, call_bounded, worst
from release_eval.budget import Deadline
from release_eval.fuzz import CaseSite, Judged, WorkerReply, first_failure
from release_eval.oracles import (
    CallLimit,
    OracleId,
    OracleResult,
    Outcome,
    TreeChange,
    changed_paths,
    contract,
    in_state,
    no_crash,
    refusal_leaves_no_trace,
    tree_snapshot,
)
from release_eval.runner import ContainedRun

AFTER_RETURN = "timer after return"
"""Where the worker reports a random save that its timer landed after the call returned (``debug_worker.py``)."""
BEFORE_CALL = "timer before call"
"""Where the worker reports a random save that its timer landed before the call started (``debug_worker.py``)."""
JOIN_MARGIN_SECONDS = 5.0
"""How long past its call's bound a two-session example waits for a session's thread: the runner has already
ended a call that overran, so a thread that is still there after this is a hung session."""
SAVED_LINE = "# saved by the editor during the release eval (F8)\n"
"""What the editor's save appends to the file, so the save is a whole new version of it."""


class Ordering(StrEnum):
    before = "before"
    during = "during"
    recheck = "recheck"
    after = "after"
    random = "random"


SCRIPTED = (Ordering.before, Ordering.during, Ordering.after)


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class EditorSave:
    """One editor save: the file, its bytes before, and the bytes the save wrote whole."""

    path: str
    earlier: bytes
    saved: bytes


def save_problem(save: EditorSave, final: bytes | None, conflict: bool, *, kept: bool = False) -> str | None:
    """What went wrong with a completed ``save`` once both finished, None when nothing did. ``final`` is the file's
    bytes after both, None when it is gone; ``conflict`` says the call gave a conflict finding, which excuses a lost
    save unless the tool always ``kept`` it. The whole versions of the file are the two the harness knows, its
    earlier bytes and the save: a call's own write of the file isn't one, whatever it records."""
    if final == save.saved:
        return None
    if final is not None and final != save.earlier:
        return f"{save.path} holds a mix of versions, neither the save nor its earlier bytes"
    if conflict and kept:
        return f"the completed save of {save.path} was lost, though the call's conflict finding keeps it"
    if conflict:
        return None
    return f"the completed save of {save.path} was lost with no conflict finding"


class SavingCaller(Protocol):
    """How F8 calls a tool with the editor's save: the debug-entry worker, or a fixture over it."""

    def call_saving(
        self, project: Path, tool: str, arguments: str, save: Mapping[str, Any], deadline_seconds: float
    ) -> WorkerReply: ...


def _codes(envelope: Mapping[str, Any] | None) -> list[str]:
    findings = (envelope or {}).get("findings", [])
    return [str(finding.get("code")) for finding in findings if isinstance(finding, dict)]


def edit_result(
    save: EditorSave,
    landed: Mapping[str, Any] | None,
    final: bytes | None,
    envelope: Mapping[str, Any] | None,
    seed: WriteToolSeed,
) -> OracleResult | None:
    """The R10 invariants over one example as O4: None when they held, a failure at P0 when they broke, and
    unobserved when the save never landed or the envelope is missing."""
    if not isinstance(landed, dict) or landed.get("at") is None or envelope is None:
        return OracleResult(
            OracleId.O4, Outcome.incomplete, "the editor's save or the call's end wasn't observed"
        )
    if landed["at"] in (AFTER_RETURN, BEFORE_CALL):
        return OracleResult(
            OracleId.O4,
            Outcome.incomplete,
            f"the editor's save landed outside the call ({landed['at']}): nothing interleaved",
        )
    conflict = any(code in seed.conflict_codes for code in _codes(envelope))
    problem = save_problem(save, final, conflict, kept=seed.keeps_save)
    if problem is None:
        return None
    return OracleResult(OracleId.O4, Outcome.failed, problem, severity="P0")


@dataclass(frozen=True)
class WriteToolSeed:
    """A write tool's F8 fixture: its arguments on the seeded project, the record file the editor saves, its
    conflict finding codes, and the intended result of each ordering."""

    tool: str
    arguments: Any
    save_path: str
    conflict_codes: frozenset[str]
    intended: Mapping[Ordering, Intended]
    keeps_save: bool = False
    """The tool keeps every completed save whole, conflict or not: its write refuses a file that changed since it
    read it, and a save after its write replaces it. A lost save is then lost data even with a conflict finding."""


def fresh_save(copies: ProjectCopies, path: str) -> EditorSave:
    """Reset the working copy from its seed and give the editor's save of ``path`` in it."""
    copies.reset()
    earlier = (copies.work / path).read_bytes()
    return EditorSave(path, earlier, earlier + SAVED_LINE.encode())


WINDOW_CALLS = 3
WINDOW_SHARE = 0.8
"""A cell times ``WINDOW_CALLS`` calls of its tool on the seed, takes the shortest, and draws each random save's delay
within ``WINDOW_SHARE`` of it, so a save lands while a call runs, on a fast machine and a slow one alike."""


def call_window(
    caller: SavingCaller, seed: WriteToolSeed, copies: ProjectCopies, deadline_seconds: float
) -> float:
    """The seconds the shortest of ``WINDOW_CALLS`` calls of ``seed``'s tool takes on the seed; the first is
    usually the slowest, as it loads the tool. Each runs on a fresh copy, with a save after it, which changes nothing
    of the call. A call is timed by the ``call_seconds`` its reply reports, the worker's own time for it: the round
    trip also holds the harness's sampling of the reply (``SAMPLE_SECONDS``), which can be several times the call.
    A caller whose reply reports none is timed by its round trip."""
    durations = []
    for _ in range(WINDOW_CALLS):
        save = fresh_save(copies, seed.save_path)
        request = {"path": save.path, "text": save.saved.decode(), "ordering": "after", "delay": 0.0}
        started = time.monotonic()
        reply = caller.call_saving(
            copies.work, seed.tool, json.dumps(seed.arguments), request, deadline_seconds
        )
        durations.append(_call_seconds(reply, time.monotonic() - started))
    copies.reset()
    return min(durations)


def _call_seconds(reply: WorkerReply, round_trip: float) -> float:
    reported = (reply.message or {}).get("call_seconds")
    return reported if isinstance(reported, float) else round_trip


def read_final(copies: ProjectCopies, save: EditorSave) -> bytes | None:
    target = copies.work / save.path
    return target.read_bytes() if target.is_file() else None


@dataclass(frozen=True)
class EditExample:
    """One judged example and what it observed: where the save landed, the envelope and the file's bytes after."""

    judged: Judged
    landed: Any
    envelope: Mapping[str, Any] | None
    final: bytes | None


@dataclass(frozen=True)
class EditCell:
    """One F8 cell: a write tool and its seed on the cell's copies. Each example is an ordering and, for
    ``random``, the save's delay in seconds."""

    case_id: str
    seed: WriteToolSeed
    caller: SavingCaller
    copies: ProjectCopies
    limit: CallLimit
    deadline: Deadline | None = None

    def _seconds(self) -> float:
        return self.limit.seconds if self.deadline is None else self.deadline.bound(self.limit.seconds)

    def check(self, value: Any, index: int) -> Judged:
        return self.run_example(value, index).judged

    def run_example(self, value: Any, _index: int) -> EditExample:
        """Judge one ordering on a fresh working copy and keep what it observed."""
        ordering = Ordering(value["ordering"])
        save = fresh_save(self.copies, self.seed.save_path)
        request: dict[str, Any] = {"path": save.path, "text": save.saved.decode(), "ordering": ordering.value}
        request["delay"] = float(value.get("delay", 0.0))
        request["stage"] = bool(value.get("stage", False))
        before = tree_snapshot(self.copies.work)
        reply = self.caller.call_saving(
            self.copies.work, self.seed.tool, json.dumps(self.seed.arguments), request, self._seconds()
        )
        after = tree_snapshot(self.copies.work)
        final = read_final(self.copies, save)
        message = reply.message or {}
        envelope = message.get("envelope") if isinstance(message.get("envelope"), dict) else None
        results = {
            OracleId.O1: no_crash(reply.run, DOCUMENTED_EXIT_CODES),
            OracleId.O2: call_bounded(reply.run, self.limit),
            OracleId.O3: contract(envelope, self.seed.tool),
            OracleId.O4: self._intended(ordering, save, message.get("save"), final, envelope),
            OracleId.O5: refusal_leaves_no_trace(
                envelope, TreeChange(before, after, {save.path: _digest(save.saved)})
            ),
            OracleId.O7: self.copies.sentinel.judge([reply.run]),
        }
        judged = first_failure(results, CaseSite(self.case_id, "F8", self.seed.tool), reply.run)
        return EditExample(judged, message.get("save"), envelope, final)

    def _intended(
        self,
        ordering: Ordering,
        save: EditorSave,
        landed: Any,
        final: bytes | None,
        envelope: Mapping[str, Any] | None,
    ) -> OracleResult:
        broken = edit_result(save, landed, final, envelope, self.seed)
        problem = self.seed.intended[ordering](None, envelope)
        intended = (
            OracleResult(OracleId.O4, Outcome.failed, problem)
            if problem is not None
            else OracleResult(OracleId.O4, Outcome.passed)
        )
        return worst(broken, intended) if broken is not None else intended


class EnvelopeCaller(Protocol):
    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]: ...


def wrote(
    envelopes: Collection[Mapping[str, Any] | None],
    before: Mapping[str, str],
    after: Mapping[str, str],
    save_path: str,
) -> bool:
    """Whether a session's call is ``ok`` and the tree changed at a path other than the editor's save, outside
    ``.benchhand/``, where a refusal writes its own logs."""
    ok = any(envelope is not None and envelope.get("status") == "ok" for envelope in envelopes)
    changed = {path for path in changed_paths(before, after) if path != save_path and not in_state(path)}
    return ok and bool(changed)


@dataclass(frozen=True)
class TwoSessionCell:
    """F8's two-session cell, written against spec 014's stdio server: two sessions on one project call the write
    tool at once while the editor saves at the example's delay. The harness can't see what a session wrote, so only
    the save itself or a conflict finding keeps it. An example in which neither session's call is ``ok`` and wrote
    something besides the editor's save raced no write, so its O4 is unobserved and it spends no budget."""

    case_id: str
    seed: WriteToolSeed
    sessions: tuple[EnvelopeCaller, EnvelopeCaller]
    copies: ProjectCopies
    limit: CallLimit

    def check(self, value: Any, _index: int) -> Judged:
        save = fresh_save(self.copies, self.seed.save_path)
        before = tree_snapshot(self.copies.work)
        calls = self._race(save, value)
        if calls is None:
            hung = OracleResult(
                OracleId.O2, Outcome.failed, "a session didn't return within its call's bound"
            )
            return first_failure({OracleId.O2: hung}, CaseSite(self.case_id, "F8", self.seed.tool))
        after = tree_snapshot(self.copies.work)
        runs = [run for run, _ in calls]
        envelopes = [envelope for _, envelope in calls]
        conflict = any(
            code in self.seed.conflict_codes for envelope in envelopes for code in _codes(envelope)
        )
        problem = save_problem(save, read_final(self.copies, save), conflict)
        tree = TreeChange(before, after, {save.path: _digest(save.saved)})
        results = self._results(runs, envelopes, problem, tree)
        if problem is None and not wrote(envelopes, before, after, save.path):
            results[OracleId.O4] = OracleResult(
                OracleId.O4, Outcome.incomplete, "neither session's call wrote, so no write raced the save"
            )
        return first_failure(results, CaseSite(self.case_id, "F8", self.seed.tool), runs[0] if runs else None)

    def _race(self, save: EditorSave, value: Any) -> list[tuple[ContainedRun, dict[str, Any] | None]] | None:
        """The calls of both sessions while the editor saves `value["delay"]` seconds in, or None when a thread
        is still running after its bound. The delay is read after the arguments are serialised."""
        calls: list[tuple[ContainedRun, dict[str, Any] | None]] = []
        arguments = json.dumps(self.seed.arguments)

        def call(session: EnvelopeCaller) -> None:
            calls.append(
                session.call_envelope(self.copies.work, self.seed.tool, arguments, self.limit.seconds)
            )

        threads = [threading.Thread(target=call, args=(session,), daemon=True) for session in self.sessions]
        editor = threading.Timer(
            float(value["delay"]), (self.copies.work / save.path).write_bytes, (save.saved,)
        )
        editor.daemon = True
        everyone = [*threads, editor]
        for thread in everyone:
            thread.start()
        for thread in everyone:
            thread.join(self.limit.seconds + JOIN_MARGIN_SECONDS)
        if len(calls) != len(threads) or any(thread.is_alive() for thread in everyone):
            return None
        return calls

    def _results(
        self,
        runs: list[ContainedRun],
        envelopes: list[dict[str, Any] | None],
        problem: str | None,
        tree: TreeChange,
    ) -> dict[OracleId, OracleResult]:
        return {
            OracleId.O1: worst(*(no_crash(run, DOCUMENTED_EXIT_CODES) for run in runs)),
            OracleId.O2: worst(*(call_bounded(run, self.limit) for run in runs)),
            OracleId.O3: worst(*(contract(envelope, self.seed.tool) for envelope in envelopes)),
            OracleId.O4: OracleResult(OracleId.O4, Outcome.passed)
            if problem is None
            else OracleResult(OracleId.O4, Outcome.failed, problem, severity="P0"),
            OracleId.O5: worst(*(refusal_leaves_no_trace(envelope, tree) for envelope in envelopes)),
            OracleId.O7: self.copies.sentinel.judge(runs),
        }
