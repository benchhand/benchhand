# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The per-example checks of F1 tool arguments (spec 017 FR-027, FR-029, FR-034, US5 scenario 1), over the seeded
project copies of one cell, and the parts of them other targets share.

Each example runs on the cell's working copy of its seeded fixture project, beside a sentinel project (O7). On one
example in ten the same input runs on a twin copy too, for O6. A call that changes the record outside
``.benchhand/`` leaves the working copy to be restored from the seed before the next example.

F1 judges each call on O1 to O5 and O7, O6 on the sample, and on its cell's intended result: a valid argument set
gives the tool's intended result or a named refusal, and an invalid one the intended refusal. F2 and F3 load the
v8 project's file kinds in process (``tests/fuzz/test_f02_project_files.py``), so nothing here claims them."""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from benchhand_contracts.schema_ids import contract_id

from release_eval.budget import Cap
from release_eval.fuzz import FORGET_SECONDS, CaseSite, Closed, Judged, first_failure
from release_eval.oracles import (
    O6_SAMPLE_EVERY,
    STATE_FOLDER,
    CallLimit,
    OracleId,
    OracleResult,
    Outcome,
    Sentinel,
    TreeChange,
    bounded,
    changed_paths,
    contract,
    deterministic,
    no_crash,
    refusal_leaves_no_trace,
    tree_snapshot,
)
from release_eval.runner import Breach, ContainedRun

FINDING_ID = contract_id("common/finding.schema.json")
DOCUMENTED_EXIT_CODES = (0,)
_REFUSALS = ("refused", "error")


class Caller(Protocol):
    """One surface's way to call a tool on a project copy: the debug-entry worker, or a stdio session."""

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]: ...


class TwinCaller(Caller, Protocol):
    """A ``Caller`` that can drop what it holds for a project folder, which O6 deletes and plants again for each
    sampled example."""

    def close_project(self, project: Path, deadline_seconds: float) -> Closed:
        """Close and drop what the caller keeps for ``project``, such as the setup the debug worker built on it or
        the stdio server serving it, which hold the job service, its threads and the journal of the folder they were
        started on open: a call made after the folder is planted again must meet the new folder, not that one, and
        each one left open is a thread and a journal more. It answers only once closed, within ``deadline_seconds``,
        and says what it ran and what went wrong: the caller's check judges both."""
        ...


@dataclass(frozen=True)
class ProjectCopies:
    """A cell's seeded fixture project: the seed, never touched, the working copy, its twin for O6, and the
    sentinel beside them."""

    seed: Path
    work: Path
    twin: Path
    sentinel: Sentinel

    @classmethod
    def plant(cls, scratch: Path, seed: Path) -> ProjectCopies:
        work, twin = scratch / "work", scratch / "twin"
        shutil.copytree(seed, work, symlinks=True)
        return cls(seed, work, twin, Sentinel.plant(scratch / "sentinel"))

    def reset(self) -> None:
        shutil.rmtree(self.work)
        shutil.copytree(self.seed, self.work, symlinks=True)

    def twin_from_work(self) -> None:
        shutil.rmtree(self.twin, ignore_errors=True)
        shutil.copytree(self.work, self.twin, symlinks=True)


def worst(*results: OracleResult) -> OracleResult:
    """The first failed result, else the first incomplete one, else the first: one oracle over several runs."""
    for outcome in (Outcome.failed, Outcome.incomplete):
        for result in results:
            if result.outcome is outcome:
                return result
    return results[0]


def record_changed(before: Mapping[str, str], after: Mapping[str, str]) -> list[str]:
    return sorted(
        path
        for path in changed_paths(before, after)
        if path != STATE_FOLDER and not path.startswith(f"{STATE_FOLDER}/")
    )


def _codes(envelope: Any) -> list[str]:
    """The finding codes of an envelope, leaving out whatever on the wire isn't a finding with a text code."""
    findings = envelope.get("findings") if isinstance(envelope, Mapping) else None
    if not isinstance(findings, list):
        return []
    codes = [finding.get("code") for finding in findings if isinstance(finding, Mapping)]
    return [code for code in codes if isinstance(code, str)]


def first_code(envelope: Mapping[str, Any] | None) -> str | None:
    codes = _codes(envelope)
    return codes[0] if codes else None


def _status(envelope: Any) -> Any:
    return envelope.get("status") if isinstance(envelope, Mapping) else None


# F1


Intended = Callable[[Any, Mapping[str, Any] | None], str | None]
"""What is wrong with a call's envelope for its argument set against its cell's intended result, None when
nothing is."""


def intended_or_named_refusal(_value: Any, envelope: Mapping[str, Any] | None) -> str | None:
    """A schema-valid argument set: the tool's intended result, or a refusal that names its finding."""
    if envelope is None or _status(envelope) not in _REFUSALS:
        return None
    if first_code(envelope) is None:
        return f"a {_status(envelope)} result names no finding"
    return None


def _refusal_problem(envelope: Mapping[str, Any] | None, codes: Collection[str]) -> str | None:
    if envelope is None:
        return None
    found = _codes(envelope)
    if _status(envelope) == "error" and any(code in codes for code in found):
        return None
    return f"status {_status(envelope)} with {found}, not the refusal {', '.join(codes)}"


def refused_with(*codes: str) -> Intended:
    """An argument set the cell's documented refusal answers: status ``error`` with a finding of ``codes``."""
    return lambda _value, envelope: _refusal_problem(envelope, codes)


I_JSON_INTEGER_LIMIT = 2**53 - 1
"""The largest magnitude of an integer in the I-JSON domain (RFC 7493, 2.2), which spec 011 FR-067 holds a call's
arguments to."""
_NONCHARACTER = re.compile(
    "[\ud800-\udfff\ufdd0-\ufdef"
    + "".join(chr(plane << 16 | 0xFFFE) + chr(plane << 16 | 0xFFFF) for plane in range(17))
    + "]"
)
"""A lone surrogate or a Unicode noncharacter, which I-JSON excludes from a string (RFC 7493, 2.1)."""


def _outside_i_json(value: Any) -> bool:
    """Whether a value at any depth of ``value`` lies outside the I-JSON domain that spec 011 FR-067 holds a call's
    arguments to: an integer beyond ±(2^53 - 1), or a string or key with a lone surrogate or a noncharacter.
    Walked without recursion."""
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, str):
            if _NONCHARACTER.search(item):
                return True
        elif isinstance(item, int) and not isinstance(item, bool) and abs(item) > I_JSON_INTEGER_LIMIT:
            return True
    return False


def schema_refusal(object_code: str, not_json_code: str) -> Intended:
    """An argument set its schema refuses: an object gets ``object_code``, and anything that isn't one, or holds a
    value outside the I-JSON domain, gets ``not_json_code``, because the chain checks the domain before the
    schema (spec 011 FR-067), so the one finding it gives is ``not_json_code``. Neither stands in for the other."""

    def problem(value: Any, envelope: Mapping[str, Any] | None) -> str | None:
        is_object = isinstance(value, dict) and not _outside_i_json(value)
        return _refusal_problem(envelope, (object_code if is_object else not_json_code,))

    return problem


def _intended_result(
    value: Any, envelope: Mapping[str, Any] | None, intended: Intended, classified: bool | None
) -> OracleResult:
    """O4 over the cell's expectation: an argument set the cell expects refused that isn't is a wrong pass. A
    set the published schema can't classify leaves O4 unobserved."""
    if classified is None:
        return OracleResult(OracleId.O4, Outcome.incomplete, "the published schema can't classify this input")
    if envelope is None:
        return OracleResult(OracleId.O4, Outcome.incomplete, "no envelope")
    problem = intended(value, envelope)
    if problem is not None:
        return OracleResult(OracleId.O4, Outcome.failed, problem)
    return OracleResult(OracleId.O4, Outcome.passed)


def call_bounded(run: ContainedRun | None, limit: CallLimit) -> OracleResult:
    """O2 for one call. A call killed at a deadline that was less than its own limit was bounded by what was left
    of the cap, so the cap ran out, not the call: O2 stays unobserved and the example unspent. The deadline the
    call was given says which it was, not the elapsed time, which the runner's poll can overshoot. Only a call
    that runs past its own limit fails O2."""
    if run is not None and run.breach is Breach.deadline and run.deadline_seconds < limit.seconds:
        return OracleResult(OracleId.O2, Outcome.incomplete, "the cap ran out before the call's own limit")
    return bounded(run, limit)


def call_results(
    runs: list[ContainedRun], envelopes: list[dict[str, Any] | None], tool: str, limit: CallLimit
) -> dict[OracleId, OracleResult]:
    """O1 to O3 over every run of one example, the O6 twin's too."""
    return {
        OracleId.O1: worst(*(no_crash(run, DOCUMENTED_EXIT_CODES) for run in runs)),
        OracleId.O2: worst(*(call_bounded(run, limit) for run in runs)),
        OracleId.O3: worst(*(contract(envelope, tool) for envelope in envelopes)),
    }


CLOSE_LIMIT = CallLimit("forget", FORGET_SECONDS, None)
"""What the close of the twin's setup is judged at; a close cut at a deadline short of it was cut by the cap."""


def close_results(closed: Closed) -> dict[OracleId, OracleResult]:
    """O1 and O2 over the close of the twin's setup, which an example's verdict carries like a call's: the close is
    bounded, a breach or a crash of the run that closed it counts, and so does a close its caller reports failed,
    as an O2 failure, since a setup left open is a resource the run doesn't bound. Nothing closed, nothing judged."""
    if closed.run is None and closed.failure is None:
        return {}
    bound = call_bounded(closed.run, CLOSE_LIMIT)
    if closed.failure is not None:
        bound = worst(OracleResult(OracleId.O2, Outcome.failed, closed.failure), bound)
    results = {OracleId.O2: bound}
    if closed.run is not None:
        results[OracleId.O1] = no_crash(closed.run, DOCUMENTED_EXIT_CODES)
    return results


def _with_close(results: dict[OracleId, OracleResult], closed: Closed) -> None:
    """``results`` with the close's O1 and O2 in them: a failure of the close is never covered by a call that passed."""
    for oracle, result in close_results(closed).items():
        results[oracle] = worst(results[oracle], result)


def _never_refuses(_value: Any) -> bool | None:
    return False


def _as_on(envelope: Any, twin: Path, work: Path) -> Any:
    """The twin call's ``envelope`` as if it had run on ``work``. The folder of a project is where the cell put it,
    so a result that names it, such as the ``project.open`` next action that carries the folder, differs between
    the two copies without the tool giving two answers."""
    if envelope is None:
        return None
    return json.loads(json.dumps(envelope).replace(json.dumps(str(twin))[1:-1], json.dumps(str(work))[1:-1]))


MINTED = "<minted>"
"""What O6 compares in place of a value each run makes of its own: an ``op_id`` the server made for a call that gave
none, and the ``init_confirmation`` token a refusal issues, keyed by its server run (beads bhn-9rd01, bhn-4qttp)."""


def without_minted(envelope: Any, arguments: Any) -> Any:
    """``envelope`` with the values its run minted swapped for ``MINTED``: its ``op_id`` when ``arguments``, the
    call's, gave none, and each next action's ``init_confirmation``. An ``op_id`` the caller gave stays compared."""
    if not isinstance(envelope, dict):
        return envelope
    kept = dict(envelope)
    given = isinstance(arguments, dict) and "op_id" in arguments
    if "op_id" in kept and not given:
        kept["op_id"] = MINTED
    actions = kept.get("next_actions")
    if isinstance(actions, list):
        kept["next_actions"] = [_action_without_token(action) for action in actions]
    return kept


def _action_without_token(action: Any) -> Any:
    arguments = action.get("arguments") if isinstance(action, dict) else None
    if not isinstance(arguments, dict) or "init_confirmation" not in arguments:
        return action
    return {**action, "arguments": {**arguments, "init_confirmation": MINTED}}


@dataclass(frozen=True)
class CallCell:
    """One F1 cell: a tool, the surface it is called on, its copies and what each call must give. Each call is
    bounded by its limit or by what is left of the cell's cap."""

    case_id: str
    tool: str
    caller: TwinCaller
    copies: ProjectCopies
    limit: CallLimit
    intended: Intended
    volatile: Collection[str]
    refuses: Callable[[Any], bool | None] = _never_refuses
    """Whether the published schema refuses an input, None when it can't tell: O4 is then unobserved."""
    deadline: Cap | None = None

    def _seconds(self) -> float:
        return self._seconds_of(self.limit.seconds)

    def _seconds_of(self, seconds: float) -> float:
        """``seconds``, or what is left of the cell's cap when that is less."""
        return seconds if self.deadline is None else self.deadline.bound(seconds)

    def check(self, value: Any, index: int) -> Judged:
        text = json.dumps(value)
        sampled = index % O6_SAMPLE_EVERY == 0
        closed = Closed()
        if sampled:
            closed = self.caller.close_project(self.copies.twin, self._seconds_of(FORGET_SECONDS))
            self.copies.twin_from_work()
        before = tree_snapshot(self.copies.work)
        run, envelope = self.caller.call_envelope(self.copies.work, self.tool, text, self._seconds())
        after = tree_snapshot(self.copies.work)
        runs, envelopes = [run], [envelope]
        if sampled:
            second_run, second = self.caller.call_envelope(self.copies.twin, self.tool, text, self._seconds())
            runs.append(second_run)
            envelopes.append(second)
        results = call_results(runs, envelopes, self.tool, self.limit)
        _with_close(results, closed)
        results[OracleId.O4] = _intended_result(value, envelope, self.intended, self.refuses(value))
        results[OracleId.O5] = refusal_leaves_no_trace(envelope, TreeChange(before, after))
        if sampled:
            twin_result = without_minted(_as_on(envelopes[1], self.copies.twin, self.copies.work), value)
            results[OracleId.O6] = deterministic(without_minted(envelope, value), twin_result, self.volatile)
        results[OracleId.O7] = self.copies.sentinel.judge(runs)
        if record_changed(before, after):
            self.copies.reset()
        return first_failure(results, CaseSite(self.case_id, "F1", self.tool), run, first_code(envelope))
