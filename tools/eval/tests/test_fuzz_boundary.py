# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The per-example checks of F1 and F2 (spec 017 FR-027, FR-029, FR-034, US5 scenarios 1 and 2), with a scripted
caller in place of the debug-entry worker: a malformed reply is an O3 failure and the next example still runs; the
O6 twin call is judged for O1 to O3; an object the schema refuses gets ``argument_invalid`` and a non-object
``argument_not_json``; F2 reads a CSV file with the record's own decoder and needs a finding on the mutated file
and no passing verdict; and a schema ``hypothesis-jsonschema`` can't resolve gives both its draws and an
incomplete cell. Envelopes come from the published envelope examples."""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_contracts.models.record.verification_row_schema import VerificationRow
from hypothesis import Phase, given, settings
from hypothesis import strategies as st
from release_eval.boundary import (
    MINTED,
    CallCell,
    ProjectCopies,
    call_bounded,
    refused_with,
    schema_refusal,
    without_minted,
)
from release_eval.budget import BudgetCounter, Deadline, ExampleSource
from release_eval.fuzz import (
    Closed,
    DebugWorker,
    FuzzCell,
    FuzzRun,
    argument_strategies,
    gap_report,
    schema_examples,
)
from release_eval.mutate import contract_examples, csv_problems, document_text
from release_eval.oracles import CaseKind, OracleId, Outcome, applicable_oracles, declared_limit
from release_eval.runner import Breach, ChildLimits, ContainedRun, Placement

TOOL = "record.validate"
VERIFICATION_COLUMNS = tuple(field.alias or name for name, field in VerificationRow.model_fields.items())
"""verification.csv's columns by header name, from its row contract."""
ENVELOPE_EXAMPLES = json.loads(
    (files("benchhand_contracts") / "examples" / "envelope" / "envelope.examples.json").read_text()
)["cases"][0]["valid"]
ERROR_ENVELOPE = next(example for example in ENVELOPE_EXAMPLES if example["status"] == "error")
"""The published error envelope: the ``record.schema`` findings of a text that breaks its file's contract."""
ERROR_CODE = ERROR_ENVELOPE["findings"][0]["code"]
CRASH = (
    b"Traceback (most recent call last):\n  File \"/x/benchhand_core/a.py\", line 1, in f\nKeyError: 'k'\n"
)
REMOTE_SCHEMA = {"$ref": "https://benchhand.invalid/remote.schema.json", "examples": [{}]}
"""A schema whose only reference is remote, which ``hypothesis-jsonschema`` doesn't fetch."""


def clean_run(stderr: bytes = b"") -> ContainedRun:
    return ContainedRun(None, 0.1, 0, b"", stderr, 0)


class NothingHeld:
    """A caller that keeps nothing for a project folder, so ``close_project`` has nothing to drop."""

    def close_project(self, project: Path, deadline_seconds: float = 0.0) -> Closed:
        return Closed()


@dataclass
class ScriptedCaller(NothingHeld):
    """Gives each scripted ``(run, envelope)`` in turn, the last one again once the script runs out."""

    replies: list[tuple[ContainedRun, Any]]
    calls: list[str] = field(default_factory=list)

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, Any]:
        self.calls.append(arguments)
        return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]


@pytest.fixture
def copies(tmp_path: Path) -> ProjectCopies:
    seed = tmp_path / "seed"
    (seed / "design").mkdir(parents=True)
    (seed / "design" / "product.yaml").write_text("name: seed\n")
    return ProjectCopies.plant(tmp_path / "cell", seed)


def call_cell(caller: Any, copies: ProjectCopies, **overrides: Any) -> FuzzCell:
    deadline = overrides.get("deadline")
    check = CallCell(
        "F1/record.validate/valid",
        TOOL,
        caller,
        copies,
        declared_limit(TOOL, None),
        overrides.get("intended", refused_with(ERROR_CODE)),
        (),
        overrides.get("refuses", lambda _value: False),
        deadline,
    )
    return FuzzCell(
        "F1",
        "F1/record.validate/valid",
        BudgetCounter().cell("F1/record.validate/valid", 25),
        check.check,
        lambda index: applicable_oracles(CaseKind.fuzz, "F1", index),
        seed=0,
        deadline=deadline,
    )


def test_a_malformed_reply_is_an_o3_failure_and_the_next_example_still_runs(copies: ProjectCopies) -> None:
    malformed = {**ERROR_ENVELOPE, "findings": 5}
    caller = ScriptedCaller([(clean_run(), malformed), (clean_run(), ERROR_ENVELOPE)])
    cell = call_cell(caller, copies)
    cell.generated = 1

    first = cell.run({}, ExampleSource.generated)
    second = cell.run({}, ExampleSource.generated)

    assert (first.results[OracleId.O3].outcome, first.results[OracleId.O4].outcome) == (
        Outcome.failed,
        Outcome.failed,
    )
    assert second.failure is None
    assert (cell.budget.counted, cell.budget.failed) == (2, 1)


def test_the_o6_twin_is_judged_for_a_crash_and_counts_toward_no_budget(copies: ProjectCopies) -> None:
    caller = ScriptedCaller([(clean_run(), ERROR_ENVELOPE), (clean_run(CRASH), ERROR_ENVELOPE)])
    cell = call_cell(caller, copies)

    judged = cell.run({}, ExampleSource.generated)

    assert len(caller.calls) == 2
    assert judged.results[OracleId.O6].outcome is Outcome.passed
    assert (judged.failure.oracle if judged.failure else None) == "O1"
    assert cell.budget.counted == 1


@dataclass
class FolderEcho(NothingHeld):
    """Names the folder it was called on in its envelope, and gives ``extra`` as well when it is not None."""

    extra: str | None = None

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, Any]:
        envelope = {**ERROR_ENVELOPE, "guidance": f"call project.open on {project}"}
        if self.extra is not None and project.name == "twin":
            envelope["guidance"] += self.extra
        return clean_run(), envelope


def test_o6_ignores_the_folder_the_twin_ran_on(copies: ProjectCopies) -> None:
    judged = call_cell(FolderEcho(), copies).run({}, ExampleSource.generated)

    assert judged.results[OracleId.O6].outcome is Outcome.passed
    assert judged.failure is None or judged.failure.oracle != "O6"


STALE = "stale-twin-marker"


@dataclass
class Recording:
    """Notes each call and each ``close_project``, in order, by the folder's name, and whether the twin still held
    the stale copy the previous example left in it."""

    events: list[str] = field(default_factory=list)

    def close_project(self, project: Path, deadline_seconds: float = 0.0) -> Closed:
        self.events.append(f"close {project.name}: {'stale' if (project / STALE).exists() else 'fresh'}")
        return Closed()

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, Any]:
        self.events.append(f"call {project.name}: {'stale' if (project / STALE).exists() else 'fresh'}")
        return clean_run(), ERROR_ENVELOPE


def test_the_caller_closes_the_twin_it_served_before_the_twin_is_planted_again_and_called(
    copies: ProjectCopies,
) -> None:
    copies.twin_from_work()
    (copies.twin / STALE).write_text("left by the previous example")
    caller = Recording()

    call_cell(caller, copies).run({}, ExampleSource.generated)

    assert caller.events == ["close twin: stale", "call work: fresh", "call twin: fresh"]


FORGET_CLEAN = {"forgotten": 1, "close_failed": []}


def reply_run(message: dict[str, Any] | None, **fields: Any) -> ContainedRun:
    stdout = b"" if message is None else json.dumps(message).encode() + b"\n"
    defaults: dict[str, Any] = {"breach": None, "elapsed_seconds": 0.1, "peak_rss_bytes": 0}
    return ContainedRun(stdout=stdout, stderr=b"", dropped_bytes=0, **{**defaults, **fields})


class FakeChild:
    """A worker child that answers each request from the lane's script: ``forget`` with ``forget_run`` and anything
    else with a healthy envelope."""

    def __init__(self, lane: FakeLane) -> None:
        self.lane = lane
        self.process = SimpleNamespace(poll=lambda: None)

    def request(self, payload: bytes, deadline_seconds: float) -> ContainedRun:
        if json.loads(payload)["op"] == "forget":
            return self.lane.forget_run
        return reply_run({"envelope": ERROR_ENVELOPE})

    def reap(self) -> None:
        self.lane.reaped += 1


@dataclass
class FakeLane:
    forget_run: ContainedRun
    started: int = 0
    reaped: int = 0

    def start(self, argv: Any, placement: Any, limits: Any, *, session: bool) -> FakeChild:
        self.started += 1
        return FakeChild(self)


def sampled_example_on_a_worker(forget_run: ContainedRun, copies: ProjectCopies) -> tuple[Any, FakeLane]:
    """One example sampled for O6, on a worker that already serves the twin and answers its ``forget`` with
    ``forget_run``, and whose replacement, once a breach reaps it, answers every call well."""
    lane = FakeLane(forget_run)
    placement = Placement(copies.work.parent, copies.work.parent)
    worker = DebugWorker(lane, placement, ChildLimits(1 << 30), copies.work.parent / "user-config")  # type: ignore[arg-type]
    worker.call_envelope(copies.twin, TOOL, "{}", 5.0)
    judged = call_cell(worker, copies).run({}, ExampleSource.generated)
    return judged, lane


def test_a_memory_breach_while_the_twin_is_closed_fails_o2_though_the_replacement_worker_answers_well(
    copies: ProjectCopies,
) -> None:
    breach = reply_run(
        None, breach=Breach.memory, peak_rss_bytes=3 << 30, returncode=-9, deadline_seconds=30.0
    )

    judged, lane = sampled_example_on_a_worker(breach, copies)

    assert lane.started == 2, "the breach reaped the worker, and the example's calls ran on a new one"
    assert judged.results[OracleId.O2].outcome is Outcome.failed
    assert (judged.failure.oracle if judged.failure else None) == "O2"


@pytest.mark.parametrize(
    ("acknowledgement", "detail"),
    [
        ({"forgotten": 1, "close_failed": ["TimeoutError"]}, "TimeoutError"),
        ({"forgotten": 1}, "wasn't an acknowledgement"),
        ({"forgotten": True, "close_failed": []}, "wasn't an acknowledgement"),
        ({"forgotten": 1, "close_failed": [3]}, "wasn't an acknowledgement"),
        (None, "wasn't an acknowledgement"),
    ],
    ids=["close-failed", "no-failure-list", "boolean-count", "non-text-failure", "no-reply"],
)
def test_a_close_the_worker_reports_failed_or_doesn_t_acknowledge_fails_o2(
    acknowledgement: dict[str, Any] | None, detail: str, copies: ProjectCopies
) -> None:
    judged, _ = sampled_example_on_a_worker(reply_run(acknowledgement), copies)

    assert judged.results[OracleId.O2].outcome is Outcome.failed
    assert detail in (judged.results[OracleId.O2].detail or "")


def test_a_close_the_worker_acknowledges_leaves_o2_passed(copies: ProjectCopies) -> None:
    judged, lane = sampled_example_on_a_worker(reply_run(FORGET_CLEAN), copies)

    assert lane.started == 1
    assert judged.results[OracleId.O2].outcome is Outcome.passed
    assert judged.failure is None


def test_a_close_cut_by_the_cap_is_unobserved_not_credited(copies: ProjectCopies) -> None:
    cut = reply_run(None, breach=Breach.deadline, returncode=-9, deadline_seconds=1.0)

    judged, _ = sampled_example_on_a_worker(cut, copies)

    assert judged.results[OracleId.O2].outcome is Outcome.incomplete


def test_an_example_that_is_not_sampled_for_o6_leaves_the_twin_alone(copies: ProjectCopies) -> None:
    caller = Recording()
    cell = call_cell(caller, copies)
    cell.generated = 1

    cell.run({}, ExampleSource.generated)

    assert caller.events == ["call work: fresh"]


def test_o6_still_fails_a_twin_that_differs_beyond_its_folder(copies: ProjectCopies) -> None:
    judged = call_cell(FolderEcho(extra=" and more"), copies).run({}, ExampleSource.generated)

    assert judged.results[OracleId.O6].outcome is Outcome.failed
    assert (judged.failure.oracle if judged.failure else None) == "O6"


def test_an_object_the_schema_refuses_needs_argument_invalid_and_a_non_object_argument_not_json() -> None:
    refusal = schema_refusal("chain.validation.argument_invalid", "chain.validation.argument_not_json")

    def envelope(code: str) -> dict[str, Any]:
        return {"status": "error", "findings": [{"code": code}]}

    assert refusal({"x": 1}, envelope("chain.validation.argument_invalid")) is None
    assert refusal(None, envelope("chain.validation.argument_not_json")) is None
    assert refusal({"x": 1}, envelope("chain.validation.argument_not_json")) is not None
    assert refusal([], envelope("chain.validation.argument_invalid")) is not None


@pytest.mark.parametrize(
    "value",
    [
        {"select": {"to": {"face": 12825670031698526}}},
        {"face": -(2**53)},
        {"faces": [1, [2, {"n": 2**64}]]},
        {"name": "a\U0010ffffb"},
        {"name": "a\ufdd0"},
        {"a\ufffe": 1},
        {"name": "lone \ud800 surrogate"},
    ],
    ids=[
        "nested-integer",
        "negative-integer",
        "deep-integer",
        "plane-noncharacter",
        "fdd0",
        "key",
        "lone-surrogate",
    ],
)
def test_an_object_with_a_value_outside_the_i_json_domain_needs_argument_not_json(
    value: dict[str, Any],
) -> None:
    refusal = schema_refusal("chain.validation.argument_invalid", "chain.validation.argument_not_json")

    assert (
        refusal(value, {"status": "error", "findings": [{"code": "chain.validation.argument_not_json"}]})
        is None
    )
    assert (
        refusal(value, {"status": "error", "findings": [{"code": "chain.validation.argument_invalid"}]})
        is not None
    )


@pytest.mark.parametrize(
    "value",
    [
        {"face": 2**53 - 1},
        {"face": -(2**53 - 1)},
        {"face": True},
        {"face": 1.5},
        {"name": "plain \u00e9 text\ufffd"},
    ],
    ids=["largest", "smallest", "boolean", "float", "ordinary-text"],
)
def test_an_object_inside_the_i_json_domain_still_needs_argument_invalid(value: dict[str, Any]) -> None:
    refusal = schema_refusal("chain.validation.argument_invalid", "chain.validation.argument_not_json")

    assert (
        refusal(value, {"status": "error", "findings": [{"code": "chain.validation.argument_invalid"}]})
        is None
    )
    assert (
        refusal(value, {"status": "error", "findings": [{"code": "chain.validation.argument_not_json"}]})
        is not None
    )


# F2


def test_a_csv_file_is_judged_by_the_record_s_own_decoder_and_its_row_contracts() -> None:
    rows = contract_examples("bom-row")[:1]
    text = document_text(rows, csv_rows=True)
    verification = document_text(contract_examples("verification-row"), csv_rows=True)
    without_first_column = (
        "\n".join(",".join(line.split(",")[1:]) for line in verification.splitlines()) + "\n"
    )

    assert csv_problems("bom-row", text, None) == []
    assert csv_problems("bom-row", text.replace(",1,Base", ",many,Base"), None) == [
        "https://benchhand.dev/contracts/record/bom-row.schema.json: /qty: 'many' is not of type 'integer'"
    ]
    assert csv_problems("bom-row", "level,PN\n1\n", None)[0].startswith("unreadable: ")
    assert csv_problems("verification-row", verification, VERIFICATION_COLUMNS) == []
    assert csv_problems("verification-row", without_first_column, VERIFICATION_COLUMNS)[0] == (
        "missing column requirement"
    )


# An unresolvable schema (research R1)


def draws(strategy: st.SearchStrategy[Any], count: int) -> Iterator[Any]:
    found: list[Any] = []

    @settings(max_examples=count, phases=[Phase.generate], database=None, derandomize=True)
    @given(strategy)
    def collect(value: Any) -> None:
        found.append(value)

    collect()
    return iter(found)


def test_the_gap_report_lists_an_unresolvable_schema_with_its_fallback() -> None:
    built = argument_strategies(REMOTE_SCHEMA, schema_examples)

    report = gap_report({"fuzz.remote": REMOTE_SCHEMA}, {"fuzz.remote": built})

    assert list(report) == ["fuzz.remote"]
    assert report["fuzz.remote"]["fallback"] is True
    assert "does not fetch remote references" in report["fuzz.remote"]["reason"]


def test_an_explicit_strategy_replaces_the_schema_s_own_and_is_no_gap() -> None:
    schema = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer"}}}
    built = argument_strategies(schema, schema_examples, st.just({"n": 7}))

    assert built.gap is None and gap_report({"fuzz.explicit": schema}, {"fuzz.explicit": built}) == {}
    assert built.valid is not None and built.invalid is not None
    assert next(draws(built.valid, 1)) == {"n": 7}
    assert built.refuses(next(draws(built.invalid, 1))) is True


def test_both_fallback_draws_of_an_unresolvable_schema_run_and_leave_the_cell_incomplete(
    copies: ProjectCopies,
) -> None:
    built = argument_strategies(REMOTE_SCHEMA, schema_examples)
    assert built.valid is not None and built.invalid is not None

    valid, invalid = next(draws(built.valid, 1)), next(draws(built.invalid, 1))
    caller = ScriptedCaller([(clean_run(), ERROR_ENVELOPE)])
    cell = call_cell(caller, copies, refuses=built.refuses)
    cell.generate(built.invalid)

    assert valid == {}
    assert invalid in (None, [], "", 0, True, [{}])
    assert (built.refuses(valid), built.refuses(invalid)) == (None, None)
    assert (cell.budget.counted, cell.budget.incomplete) == (0, 6)


# The O6 twin's mode in a reproducer, and the cap against a call's own limit


@dataclass
class TwinCrash(NothingHeld):
    """Replies with the error envelope, except that the call on the O6 twin copy crashes."""

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, Any]:
        return clean_run(CRASH if project.name == "twin" else b""), ERROR_ENVELOPE


def test_a_planted_twin_crash_is_saved_with_its_twin_and_fails_on_replay(
    tmp_path: Path, copies: ProjectCopies
) -> None:
    cell = call_cell(TwinCrash(), copies)
    cell.generate(st.just({}))

    written = cell.finish(tmp_path / "round")
    run = FuzzRun("F1", frozenset({"F1/record.validate/valid"}), lambda _case: call_cell(TwinCrash(), copies))
    run.replay([tmp_path / "round" / "corpus"])

    reproducer = json.loads(written[0].read_text())["reproducers"][0]
    assert (reproducer["input"], reproducer["twin"], reproducer["reruns"]) == (
        {},
        True,
        {"count": 1, "reproduced": True},
    )
    replayed = run.cell("F1/record.validate/valid").budget
    assert (replayed.replayed, replayed.replay_failed) == (1, 1)


def test_a_call_killed_before_its_own_limit_is_the_cap_not_an_o2_breach() -> None:
    limit = declared_limit(TOOL, None)
    cut = ContainedRun(Breach.deadline, 1.0, 0, b"", b"", 0, deadline_seconds=1.0)
    hung = ContainedRun(Breach.deadline, limit.seconds + 1.0, 0, b"", b"", 0, deadline_seconds=limit.seconds)

    assert call_bounded(cut, limit).outcome is Outcome.incomplete
    assert call_bounded(hung, limit).outcome is Outcome.failed


def test_a_cap_kill_that_the_poll_overshoots_past_the_call_limit_is_still_the_cap() -> None:
    limit = declared_limit(TOOL, None)
    overshot = ContainedRun(
        Breach.deadline, limit.seconds + 0.05, 0, b"", b"", 0, deadline_seconds=limit.seconds - 0.01
    )
    no_deadline_given = ContainedRun(Breach.deadline, 1.0, 0, b"", b"", 0)

    assert call_bounded(overshot, limit).outcome is Outcome.incomplete
    assert call_bounded(no_deadline_given, limit).outcome is Outcome.failed


@dataclass
class CutByCap(NothingHeld):
    """A call that outlasts what is left of the cap and is killed there, at its bound."""

    deadline: Deadline

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, Any]:
        time.sleep(self.deadline.left())  # a deliberate stall: the call outlasts what is left of the cap
        return ContainedRun(
            Breach.deadline, deadline_seconds, 0, b"", b"", 0, deadline_seconds=deadline_seconds
        ), None


def test_an_example_the_cap_cut_short_is_left_unspent_with_no_draft(
    tmp_path: Path, copies: ProjectCopies
) -> None:
    deadline = Deadline.after(0.2)
    cell = call_cell(CutByCap(deadline), copies, deadline=deadline)

    cell.generate(st.just({}))
    written = cell.finish(tmp_path / "round")

    report = cell.budget.report()
    assert (report["counted"], report["incomplete"], report["unspent"], report["capped"]) == (0, 0, 25, True)
    assert (cell.failures, written) == ([], [])


@dataclass
class CrashThenCutTwin(NothingHeld):
    """The primary call crashes; the O6 twin call outlasts what is left of the cap and is killed there."""

    deadline: Deadline

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, Any]:
        if project.name != "twin":
            return clean_run(CRASH), ERROR_ENVELOPE
        time.sleep(self.deadline.left())  # a deliberate stall: the call outlasts what is left of the cap
        return ContainedRun(
            Breach.deadline, deadline_seconds, 0, b"", b"", 0, deadline_seconds=deadline_seconds
        ), None


def test_a_crash_seen_before_the_cap_cut_the_twin_is_saved_with_its_draft(
    tmp_path: Path, copies: ProjectCopies
) -> None:
    deadline = Deadline.after(0.5)
    cell = call_cell(CrashThenCutTwin(deadline), copies, deadline=deadline)

    cell.generate(st.just({}))
    written = cell.finish(tmp_path / "round")

    assert [path.parent.name for path in written] == ["F1", "findings"]
    reproducer = json.loads(written[0].read_text())
    assert reproducer["signature"] == {"oracle": "O1", "cause": "KeyError", "site": "benchhand_core/a.py:f"}
    assert reproducer["reproducers"] == [
        {"case_id": "F1/record.validate/valid", "input": {}, "seed": 0, "twin": True, "reruns": None}
    ]
    report = cell.budget.report()
    assert (report["counted"], report["incomplete"], report["unspent"], report["capped"]) == (0, 0, 25, True)


def test_o6_compares_a_given_op_id_but_not_one_each_twin_minted_nor_an_issued_token() -> None:
    """Two twins answer a call with no op_id with ids and confirmation tokens of their own; only those differ."""
    action = {
        "tool": "project.open",
        "arguments": {"folder": "/p", "init": True, "init_confirmation": "a" * 32},
    }
    envelope = {"status": "refused", "op_id": "01JFZ8Q4K2M7N3P5R6S8T9V0WX", "next_actions": [action]}

    minted = without_minted(envelope, {"to": "intent"})
    given = without_minted(envelope, {"to": "intent", "op_id": "01JFZ8Q4K2M7N3P5R6S8T9V0WX"})

    assert minted["op_id"] == MINTED
    assert given["op_id"] == "01JFZ8Q4K2M7N3P5R6S8T9V0WX"
    assert [
        each["arguments"]["init_confirmation"] for each in (*minted["next_actions"], *given["next_actions"])
    ] == [
        MINTED,
        MINTED,
    ]
    assert minted["next_actions"][0]["arguments"]["folder"] == "/p"
    assert envelope["op_id"] == "01JFZ8Q4K2M7N3P5R6S8T9V0WX", "the envelope itself is left as it came"
