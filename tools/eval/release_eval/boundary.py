# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The per-example checks of F1 tool arguments and F2 record files (spec 017 FR-027, FR-029, FR-034, US5
scenarios 1 and 2), over the seeded project copies of one cell.

Each example runs on the cell's working copy of its seeded fixture project, beside a sentinel project (O7). On one
example in ten the same input runs on a twin copy too, for O6. A call that changes the record outside
``.benchhand/`` leaves the working copy to be restored from the seed before the next example.

F1 judges each call on O1 to O5 and O7, O6 on the sample, and on its cell's intended result: a valid argument set
gives the tool's intended result or a named refusal, and an invalid one the intended refusal. F2 writes the
mutated document into the copy, then runs record validation and the read tool ``recheck.verify``. A document its
contract refuses must give an error finding (O4, a wrong pass otherwise), and neither may change the record on
disk (O5)."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from benchhand_contracts.validation import violations

from release_eval.budget import NO_TIME_LEFT, Cap, dispatch_within
from release_eval.fuzz import CaseSite, Judged, first_failure, not_dispatched
from release_eval.mutate import contract_problems, csv_problems, document_text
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

FINDING_ID = "https://benchhand.dev/contracts/common/finding.schema.json"
READ_TOOL = "recheck.verify"
"""The read tool F2 reads each record through: the one built read tool that reads the whole record."""
DOCUMENTED_EXIT_CODES = (0,)
_REFUSALS = ("refused", "error")


class Caller(Protocol):
    """One surface's way to call a tool on a project copy: the debug-entry worker, or a stdio session."""

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]: ...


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


def schema_refusal(object_code: str, not_object_code: str) -> Intended:
    """An argument set its schema refuses: an object gets ``object_code``, anything else ``not_object_code``, and
    neither stands in for the other."""

    def problem(value: Any, envelope: Mapping[str, Any] | None) -> str | None:
        return _refusal_problem(envelope, (object_code if isinstance(value, dict) else not_object_code,))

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


def _never_refuses(_value: Any) -> bool | None:
    return False


def _as_on(envelope: Any, twin: Path, work: Path) -> Any:
    """The twin call's ``envelope`` as if it had run on ``work``. The folder of a project is where the cell put it,
    so a result that names it, such as the ``project.open`` next action that carries the folder, differs between
    the two copies without the tool being undeterministic."""
    if envelope is None:
        return None
    return json.loads(json.dumps(envelope).replace(json.dumps(str(twin))[1:-1], json.dumps(str(work))[1:-1]))


@dataclass(frozen=True)
class CallCell:
    """One F1 cell: a tool, the surface it is called on, its copies and what each call must give. Each call is
    bounded by its limit or by what is left of the cell's cap."""

    case_id: str
    tool: str
    caller: Caller
    copies: ProjectCopies
    limit: CallLimit
    intended: Intended
    volatile: Collection[str]
    refuses: Callable[[Any], bool | None] = _never_refuses
    """Whether the published schema refuses an input, None when it can't tell: O4 is then unobserved."""
    deadline: Cap | None = None

    def _seconds(self) -> float:
        return self.limit.seconds if self.deadline is None else self.deadline.bound(self.limit.seconds)

    def check(self, value: Any, index: int) -> Judged:
        text = json.dumps(value)
        sampled = index % O6_SAMPLE_EVERY == 0
        if sampled:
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
        results[OracleId.O4] = _intended_result(value, envelope, self.intended, self.refuses(value))
        results[OracleId.O5] = refusal_leaves_no_trace(envelope, TreeChange(before, after))
        if sampled:
            twin_result = _as_on(envelopes[1], self.copies.twin, self.copies.work)
            results[OracleId.O6] = deterministic(envelope, twin_result, self.volatile)
        results[OracleId.O7] = self.copies.sentinel.judge(runs)
        if record_changed(before, after):
            self.copies.reset()
        return first_failure(results, CaseSite(self.case_id, "F1", self.tool), run, first_code(envelope))


# F2


def findings_contract(findings: Any) -> OracleResult:
    """O3 over record validation's findings: each validates against the finding schema."""
    if not isinstance(findings, list):
        return OracleResult(OracleId.O3, Outcome.incomplete, "no findings list")
    problems = [str(found) for finding in findings for found in violations(FINDING_ID, finding)]
    if problems:
        return OracleResult(OracleId.O3, Outcome.failed, "; ".join(problems[:5]))
    return OracleResult(OracleId.O3, Outcome.passed)


def _error_at(finding: Any, path: str) -> bool:
    return isinstance(finding, Mapping) and finding.get("severity") == "error" and finding.get("path") == path


def record_fails_closed(findings: Any, problems: list[str], path: str) -> OracleResult:
    """O4 over record validation: a document its contract refuses gives an error finding on that document."""
    if not isinstance(findings, list):
        return OracleResult(OracleId.O4, Outcome.incomplete, "no findings list")
    if problems and not any(_error_at(finding, path) for finding in findings):
        detail = f"{path} breaks its contract ({problems[0]}) and validated with no error finding on it"
        return OracleResult(OracleId.O4, Outcome.failed, detail, severity="P0")
    return OracleResult(OracleId.O4, Outcome.passed)


def read_fails_closed(envelope: Any, problems: list[str], path: str) -> OracleResult:
    """O4 over the read tool: over a document its contract refuses, it never gives a passing verdict."""
    if not isinstance(envelope, Mapping):
        return OracleResult(OracleId.O4, Outcome.incomplete, "no envelope")
    payload = envelope.get("payload")
    verdict = payload.get("status") if isinstance(payload, Mapping) else None
    if problems and _status(envelope) == "ok" and verdict == "pass":
        detail = f"{path} breaks its contract ({problems[0]}) and {READ_TOOL} passed the record"
        return OracleResult(OracleId.O4, Outcome.failed, detail, severity="P0")
    return OracleResult(OracleId.O4, Outcome.passed)


def read_leaves_no_trace(before: Mapping[str, str], after: Mapping[str, str]) -> OracleResult:
    """O5 over a read: validation and a read tool leave the record byte-identical."""
    changed = record_changed(before, after)
    if changed:
        return OracleResult(OracleId.O5, Outcome.failed, f"reading the record changed {', '.join(changed)}")
    return OracleResult(OracleId.O5, Outcome.passed)


class RecordReader(Protocol):
    """The debug-entry worker's record validation and tool calls."""

    def validate_findings(self, project: Path, deadline_seconds: float) -> tuple[ContainedRun, Any]: ...

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, dict[str, Any] | None]: ...


@dataclass(frozen=True)
class Reading:
    """What validation and the read tool gave on one project: their runs, the findings and the envelope. Not
    ``whole`` when a call wasn't sent because no time was left of the cap."""

    runs: list[ContainedRun]
    findings: Any
    envelope: dict[str, Any] | None
    whole: bool = True


@dataclass(frozen=True)
class RecordCell:
    """One F2 or F3 cell: a record file kind, at its path in the seeded project, and how its documents are read. A
    CSV kind read by header name names its columns in ``keyed_columns``. Each call, validation and read alike, is
    bounded by its limit or by what is left of the target's cap, checked just before it is dispatched: none is sent
    once no time is left, and an example whose calls weren't all sent leaves what they would have shown
    unobserved."""

    case_id: str
    path: str
    contract: str
    csv_rows: bool
    reader: RecordReader
    copies: ProjectCopies
    limit: CallLimit
    volatile: Collection[str]
    keyed_columns: tuple[str, ...] | None = None
    deadline: Cap | None = None
    render: Callable[[Any], str] | None = None
    """How a document becomes its file's text, for a kind that isn't plain YAML or CSV: F3's decision record, a
    front matter and a body. Its contract is then that of the document."""
    target: str = "F2"

    def _text(self, document: Any) -> str:
        return document_text(document, self.csv_rows) if self.render is None else self.render(document)

    def _read(self, project: Path) -> Reading:
        """Validation, then the read tool, each sent only while time is left of the cap."""
        validated = dispatch_within(
            self.limit.seconds, self.deadline, lambda seconds: self.reader.validate_findings(project, seconds)
        )
        if validated is None:
            return Reading([], None, None, whole=False)
        read = dispatch_within(
            self.limit.seconds,
            self.deadline,
            lambda seconds: self.reader.call_envelope(project, READ_TOOL, "{}", seconds),
        )
        if read is None:
            return Reading([validated[0]], validated[1], None, whole=False)
        return Reading([validated[0], read[0]], validated[1], read[1])

    def _problems(self, document: Any, text: str) -> list[str]:
        """What the contract says is wrong with the written document: a CSV file as the record's own decoder
        reads its text, row by row; a YAML document as it is."""
        if self.csv_rows:
            return csv_problems(self.contract, text, self.keyed_columns)
        return contract_problems(self.contract, document, csv_rows=False)

    def check(self, document: Any, index: int) -> Judged:
        if self.deadline is not None and self.deadline.passed:
            return not_dispatched(NO_TIME_LEFT)
        target = self.copies.work / self.path
        original = target.read_bytes() if target.is_file() else None
        target.parent.mkdir(parents=True, exist_ok=True)
        text = self._text(document)
        target.write_text(text, encoding="utf-8")
        sampled = index % O6_SAMPLE_EVERY == 0
        if sampled:
            self.copies.twin_from_work()
        before = tree_snapshot(self.copies.work)
        reading = self._read(self.copies.work)
        after = tree_snapshot(self.copies.work)
        twin = self._read(self.copies.twin) if sampled and reading.whole else None
        results = self._results(document, text, reading, twin, (before, after))
        self._restore(target, original, before, after)
        first_run = reading.runs[0] if reading.runs else None
        return first_failure(results, CaseSite(self.case_id, self.target, READ_TOOL), first_run)

    def _results(
        self,
        document: Any,
        text: str,
        reading: Reading,
        twin: Reading | None,
        tree: tuple[dict[str, str], dict[str, str]],
    ) -> dict[OracleId, OracleResult]:
        """The oracles over the working copy's reading and, on a sampled case, over its twin's."""
        if reading.whole:
            results = self._judged(document, text, reading, tree)
        else:
            results = {oracle: OracleResult(oracle, Outcome.incomplete, NO_TIME_LEFT) for oracle in OracleId}
        if twin is not None:
            results[OracleId.O6] = self._twin(reading, twin)
        results[OracleId.O7] = self.copies.sentinel.judge(
            reading.runs + (twin.runs if twin is not None else [])
        )
        if twin is not None:
            self._add_twin_runs(results, twin)
        return results

    def _add_twin_runs(self, results: dict[OracleId, OracleResult], twin: Reading) -> None:
        """Fold the twin's runs into O1 and O2, and its contracts into O3, when it has them."""
        if twin.runs:
            results[OracleId.O1] = worst(results[OracleId.O1], *self._ran(twin))
            bounds = (call_bounded(run, self.limit) for run in twin.runs)
            results[OracleId.O2] = worst(results[OracleId.O2], *bounds)
        if twin.whole:
            results[OracleId.O3] = worst(results[OracleId.O3], *self._contracts(twin))

    def _judged(
        self, document: Any, text: str, reading: Reading, tree: tuple[dict[str, str], dict[str, str]]
    ) -> dict[OracleId, OracleResult]:
        """O1 to O5 over the working copy's whole reading."""
        problems = self._problems(document, text)
        return {
            OracleId.O1: worst(*self._ran(reading)),
            OracleId.O2: worst(*(call_bounded(run, self.limit) for run in reading.runs)),
            OracleId.O3: worst(*self._contracts(reading)),
            OracleId.O4: worst(
                record_fails_closed(reading.findings, problems, self.path),
                read_fails_closed(reading.envelope, problems, self.path),
            ),
            OracleId.O5: read_leaves_no_trace(*tree),
        }

    def _twin(self, reading: Reading, twin: Reading | None) -> OracleResult:
        """O6: the twin's reading is the working copy's, unobserved when its calls weren't all sent."""
        if twin is None or not twin.whole:
            return OracleResult(OracleId.O6, Outcome.incomplete, NO_TIME_LEFT)
        return worst(
            deterministic(reading.findings, twin.findings, ()),
            deterministic(reading.envelope, twin.envelope, self.volatile),
        )

    @staticmethod
    def _ran(reading: Reading) -> list[OracleResult]:
        return [no_crash(run, DOCUMENTED_EXIT_CODES) for run in reading.runs]

    @staticmethod
    def _contracts(reading: Reading) -> tuple[OracleResult, OracleResult]:
        return findings_contract(reading.findings), contract(reading.envelope, READ_TOOL)

    def _restore(
        self, target: Path, original: bytes | None, before: dict[str, str], after: dict[str, str]
    ) -> None:
        if record_changed(before, after):
            self.copies.reset()
        elif original is None:
            target.unlink()
        else:
            target.write_bytes(original)
