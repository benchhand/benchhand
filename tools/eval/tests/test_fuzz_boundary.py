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
from typing import Any

import pytest
from benchhand_core.record.store import VERIFICATION_COLUMNS
from hypothesis import Phase, given, settings
from hypothesis import strategies as st
from release_eval.boundary import (
    CallCell,
    ProjectCopies,
    RecordCell,
    call_bounded,
    read_fails_closed,
    record_fails_closed,
    refused_with,
    schema_refusal,
)
from release_eval.budget import BudgetCounter, Deadline, ExampleSource
from release_eval.fuzz import FuzzCell, FuzzRun, argument_strategies, gap_report, schema_examples
from release_eval.mutate import contract_examples, csv_problems, document_text
from release_eval.oracles import CaseKind, OracleId, Outcome, applicable_oracles, declared_limit
from release_eval.runner import Breach, ContainedRun

TOOL = "record.validate"
ENVELOPE_EXAMPLES = json.loads(
    (files("benchhand_contracts") / "examples" / "envelope" / "envelope.examples.json").read_text()
)["cases"][0]["valid"]
ERROR_ENVELOPE = next(example for example in ENVELOPE_EXAMPLES if example["status"] == "error")
"""The published error envelope: one ``record.version_unsupported`` finding."""
ERROR_CODE = ERROR_ENVELOPE["findings"][0]["code"]
CRASH = (
    b"Traceback (most recent call last):\n  File \"/x/benchhand_core/a.py\", line 1, in f\nKeyError: 'k'\n"
)
REMOTE_SCHEMA = {"$ref": "https://benchhand.invalid/remote.schema.json", "examples": [{}]}
"""A schema whose only reference is remote, which ``hypothesis-jsonschema`` doesn't fetch."""


def clean_run(stderr: bytes = b"") -> ContainedRun:
    return ContainedRun(None, 0.1, 0, b"", stderr, 0)


@dataclass
class ScriptedCaller:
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
class FolderEcho:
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
    assert refusal({"x": 1}, envelope("chain.validation.argument_not_json")) == (
        "status error with ['chain.validation.argument_not_json'], not the refusal chain.validation.argument_invalid"
    )
    assert refusal([], envelope("chain.validation.argument_invalid")) == (
        "status error with ['chain.validation.argument_invalid'], not the refusal chain.validation.argument_not_json"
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


def test_a_refused_document_needs_an_error_finding_on_that_document() -> None:
    elsewhere = [{"severity": "error", "path": "design/bom.csv", "code": "bom.unknown_part"}]
    on_it = [{"severity": "error", "path": "design/product.yaml", "code": "record.schema"}]

    assert record_fails_closed(elsewhere, ["a problem"], "design/product.yaml").outcome is Outcome.failed
    assert record_fails_closed(on_it, ["a problem"], "design/product.yaml").outcome is Outcome.passed
    assert record_fails_closed(elsewhere, [], "design/product.yaml").outcome is Outcome.passed


def test_the_read_tool_never_passes_a_refused_document() -> None:
    passing = {"status": "ok", "verdict": "pass", "payload": {}, "findings": []}
    failing = {"status": "ok", "verdict": "fail", "payload": {}, "findings": []}

    assert read_fails_closed(passing, ["a problem"], "design/product.yaml").outcome is Outcome.failed
    assert read_fails_closed(failing, ["a problem"], "design/product.yaml").outcome is Outcome.passed
    assert read_fails_closed(passing, [], "design/product.yaml").outcome is Outcome.passed
    assert read_fails_closed(None, ["a problem"], "design/product.yaml").outcome is Outcome.incomplete


@dataclass
class ScriptedReader:
    """Record validation's findings and the read tool's reply, the twin's read crashing."""

    reads: int = 0

    def validate_findings(self, project: Path, deadline_seconds: float) -> tuple[ContainedRun, Any]:
        return clean_run(), []

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, Any]:
        self.reads += 1
        return clean_run(CRASH if project.name == "twin" else b""), ERROR_ENVELOPE


def test_the_f2_twin_read_is_judged_for_a_crash(copies: ProjectCopies) -> None:
    reader = ScriptedReader()
    cell = RecordCell(
        "F2/product", "design/product.yaml", "product", False, reader, copies, declared_limit(TOOL, None), ()
    )

    judged = cell.check(contract_examples("product")[0], 0)

    assert reader.reads == 2
    assert (judged.failure.oracle if judged.failure else None) == "O1"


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
class TwinCrash:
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
class CutByCap:
    """A call that outlasts what is left of the cap and is killed there, at its bound."""

    deadline: Deadline

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, Any]:
        time.sleep(self.deadline.left())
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
class CrashThenCutTwin:
    """The primary call crashes; the O6 twin call outlasts what is left of the cap and is killed there."""

    deadline: Deadline

    def call_envelope(
        self, project: Path, tool: str, arguments: str, deadline_seconds: float
    ) -> tuple[ContainedRun, Any]:
        if project.name != "twin":
            return clean_run(CRASH), ERROR_ENVELOPE
        time.sleep(self.deadline.left())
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
