# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The round report and its verdict (spec 017 FR-003, FR-004, FR-040 to FR-043, FR-050, SC-009). Each test builds
a fixture round as the runner leaves it and reads the structured report; ADR-0031 dropped the inventory, so there
is no ``cited`` case, no coverage table and no FR-043 item 4."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest
import release_eval.round as round_module
from release_eval.agent_tasks import MISSING_TASK, PORTING_BEAD, REQUIRED_TASKS, TASKS_FOLDER, load_tasks
from release_eval.budget import BudgetCounter, UncoveredCellError
from release_eval.cli import main
from release_eval.coverage import RETIRED_TARGETS, not_covered, uncovered
from release_eval.findings import build_findings, findings_document, read_drafts
from release_eval.report import (
    CONDITIONS,
    REQUIRED_FUZZ_TARGETS,
    REQUIRED_JOURNEYS,
    SECTIONS,
    ReportRefusedError,
    build_report,
    write_report,
)
from release_eval.results import result_line
from release_eval.round import CHECKOUT, write_plan
from round_support import CELLS, FUZZ_CASE, SCOPE, SIMPLE_CASE, Round, a_failure


def statuses(report: object) -> dict[str, str]:
    return {case.id: case.status for case in report.cases}  # type: ignore[attr-defined]


def test_a_round_with_every_condition_held_is_clean(tmp_path: Path) -> None:
    """Once no required agent task waits on its port, a round with every condition held is clean."""
    report = build_report(Round(tmp_path).write().folder, porting={})

    assert report.verdict.state == "clean"
    assert dict(report.verdict.conditions) == dict.fromkeys(CONDITIONS, True)


def test_a_round_with_a_required_agent_task_unported_names_it_and_is_never_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A task a release requires that has no v8 port yet: a frozen round with every other case passing, and with a
    line that claims a pass for it, names it required but not covered and isn't clean. A01, A03, A09 and A11 are
    ported (bhn-nti2s), so the same round with none waiting is clean."""
    porting = {"A98": "waits on its port"}
    runnable = dict.fromkeys((task.id for task in load_tasks()), "pass")
    fixture = Round(tmp_path, agents={**runnable, "A98": "pass"}).write()
    write_plan(fixture.folder, CHECKOUT)
    ported = build_report(fixture.folder)
    monkeypatch.setattr(round_module, "PORTING_TASKS", porting)
    write_plan(fixture.folder, CHECKOUT)

    report = build_report(fixture.folder, porting=porting)

    assert not any(case.status == "not-covered" for case in ported.cases)
    assert {"A01", "A03", "A09", "A11"} <= {case.id for case in ported.cases if case.status == "pass"}
    uncovered = {case.id: case.status for case in report.cases if case.status == "not-covered"}
    assert uncovered == {"A98": "not-covered"}
    assert report.verdict.state == "not-clean"
    assert [name for name, held in report.verdict.conditions.items() if not held] == ["agent_tasks"]
    body = dict(report.sections)["Plan"]
    assert f"- Agent task A98 required but not covered (porting: {PORTING_BEAD}): " in body


def test_a_round_on_a_harness_that_predates_a_required_task_names_each_gap_and_is_never_clean(
    tmp_path: Path,
) -> None:
    """A round frozen against the harness before A01, A03, A09 and A11 were ported (5f6987cdd holds only A06, A07
    and A13), with every other case passing and lines that claim a pass for the four: each of the four is required
    but not covered, by name, and the round isn't clean."""
    harness = tmp_path / "harness"
    tasks = harness / TASKS_FOLDER.relative_to(CHECKOUT)
    tasks.mkdir(parents=True)
    for task in ("A06", "A07", "A13"):
        shutil.copy(TASKS_FOLDER / f"{task}.yaml", tasks)
    fixture = Round(tmp_path / "rounds", agents=dict.fromkeys(REQUIRED_TASKS, "pass")).write()
    write_plan(fixture.folder, harness)

    report = build_report(fixture.folder, porting={})

    uncovered = sorted(case.id for case in report.cases if case.status == "not-covered")
    assert uncovered == ["A01", "A03", "A09", "A11"]
    assert report.verdict.state == "not-clean"
    assert [name for name, held in report.verdict.conditions.items() if not held] == ["agent_tasks"]
    body = dict(report.sections)["Plan"]
    assert all(f"- Agent task {task} required but not covered: {MISSING_TASK}" in body for task in uncovered)


def test_a_result_with_another_manifest_digest_is_rejected_and_its_case_stays_unrun(tmp_path: Path) -> None:
    fixture = Round(tmp_path, fuzz={"tests/fuzz/test_f01.py::test_a": "unrun"}).write()
    fixture.append(
        "fuzz/results.jsonl",
        result_line("f" * 64, {"case": "tests/fuzz/test_f01.py::test_a", "kind": "fuzz", "status": "pass"}),
    )

    report = build_report(fixture.folder)

    assert [item.reason for item in report.rejected] == ["manifest_mismatch"]
    assert statuses(report)["tests/fuzz/test_f01.py::test_a"] == "unrun"
    assert report.verdict.state == "incomplete"


def test_a_result_of_an_earlier_candidate_is_rejected_as_one(tmp_path: Path) -> None:
    earlier = Round(tmp_path, number=9).write()
    fixture = Round(tmp_path, fuzz={"tests/fuzz/test_f01.py::test_a": "unrun"}).write()
    old = result_line(
        earlier.digest(), {"case": "tests/fuzz/test_f01.py::test_a", "kind": "fuzz", "status": "pass"}
    )
    fixture.append("fuzz/results.jsonl", old)

    report = build_report(fixture.folder, [earlier.folder])

    assert [item.reason for item in report.rejected] == ["earlier_candidate"]
    assert statuses(report)["tests/fuzz/test_f01.py::test_a"] == "unrun"


def test_a_line_that_is_not_json_is_rejected_as_unreadable(tmp_path: Path) -> None:
    fixture = Round(tmp_path).write()
    fixture.append("fuzz/results.jsonl", "{not json")

    assert [item.reason for item in build_report(fixture.folder).rejected] == ["unreadable"]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ({"capability": "record-store"}, "fail"),
        ({"capability": "phase-5-ui"}, "fail"),
        ({"capability": "phase-5-ui", "phase": 5}, "not-built"),
        ({"phase": 5}, "fail"),
        ({"capability": None, "phase": 5}, "fail"),
        ({"status": "made-up"}, "fail"),
    ],
    ids=[
        "in scope",
        "outside the scope but no phase",
        "outside the scope with its phase",
        "a phase but no capability",
        "a phase and a null capability",
        "unknown status",
    ],
)
def test_not_built_stands_only_outside_the_scope_with_its_phase(
    tmp_path: Path, line: dict, expected: str
) -> None:
    fixture = Round(tmp_path).write()
    result = {"case": "ui-1", "kind": "fuzz", "status": "not-built", **line}
    fixture.append("fuzz/results.jsonl", result_line(fixture.digest(), result))

    assert statuses(build_report(fixture.folder))["ui-1"] == expected


RETIRED_CASE = "tests/fuzz/test_f08_concurrent_edits.py::test_f08_two_sessions_on_one_project[flow.advance]"


def test_a_retired_cell_s_case_is_reported_retired_and_never_as_unrun(tmp_path: Path) -> None:
    case = RETIRED_CASE
    assert "F8/flow.advance/two_session" in uncovered()
    fixture = Round(tmp_path).write()
    fixture.append("fuzz/plan.jsonl", json.dumps({"case": case, "kind": "fuzz"}))
    fixture.append(
        "fuzz/results.jsonl",
        result_line(fixture.digest(), {"case": case, "kind": "fuzz", "status": "retired"}),
    )

    report = build_report(fixture.folder)

    assert statuses(report)[case] == "retired"
    body = dict(report.sections)["Results by suite"]
    assert f"- retired: {case}" in body
    assert f"- unrun: {case}" not in body


def test_a_retired_line_of_a_required_simple_case_is_unrun_and_blocks_the_verdict(tmp_path: Path) -> None:
    report = build_report(Round(tmp_path, simple={SIMPLE_CASE: "retired"}).write().folder)

    assert statuses(report)[SIMPLE_CASE] == "unrun"
    assert report.verdict.conditions["suites_ran"] is False
    assert report.verdict.state != "clean"


@pytest.mark.parametrize(
    ("kind", "case"),
    [
        ("simple", RETIRED_CASE),
        ("fuzz", FUZZ_CASE),
        (
            "fuzz",
            "tests/fuzz/test_f08_concurrent_edits.py::test_f08_interleaving_cell[record.edit]",
        ),  # credited
        ("fuzz", "tests/fuzz/test_f08_concurrent_edits.py::test_f08_two_sessions_on_one_project"),
        ("fuzz", "tests/fuzz/test_other.py::test_f08_two_sessions_on_one_project[flow.advance]"),
    ],
)
def test_a_retired_line_names_a_retired_cell_of_its_own_suite_or_reads_unrun(
    tmp_path: Path, kind: str, case: str
) -> None:
    fixture = Round(tmp_path).write()
    fixture.append(f"{kind}/plan.jsonl", json.dumps({"case": case, "kind": kind}))
    fixture.append(
        f"{kind}/results.jsonl",
        result_line(fixture.digest(), {"case": case, "kind": kind, "status": "retired"}),
    )

    assert statuses(build_report(fixture.folder))[case] == "unrun"


def test_a_capability_the_candidate_lacks_or_ships_disabled_fails_its_case(tmp_path: Path) -> None:
    fixture = Round(tmp_path, capabilities={"record-store": "missing", "job-service": "disabled"}).write()

    report = build_report(fixture.folder)

    assert statuses(report)["capability:record-store"] == "fail"
    assert statuses(report)["capability:job-service"] == "fail"
    assert report.verdict.state == "not-clean"
    assert report.verdict.conditions["capabilities"] is False


def test_a_freecad_or_kernel_the_runner_lacks_blocks_its_cases(tmp_path: Path) -> None:
    found = {"freecad": None, "kernels": {"cadquery": None, "build123d": "0.14"}, "hosts": {}}
    report = build_report(Round(tmp_path, found=found).write().folder)

    assert {id: status for id, status in statuses(report).items() if status == "blocked"} == {
        "runner:freecad": "blocked",
        "runner:kernel:cadquery": "blocked",
    }
    assert report.verdict.state == "incomplete"


@pytest.mark.parametrize(
    ("condition", "state", "change"),
    [
        ("capabilities", "not-clean", {"capabilities": {"record-store": "ok", "job-service": "missing"}}),
        ("suites_ran", "incomplete", {"steps": {"fuzz": "complete", "agents": "deadline"}}),
        ("suites_ran", "incomplete", {"fuzz": {"tests/fuzz/test_f01.py::test_a": "incomplete"}}),
        ("no_open_p0_p1", "not-clean", {"failures": [a_failure()]}),
        ("p2_resolved", "not-clean", {"failures": [a_failure(severity="P2")]}),
        (
            "fuzz_budgets",
            "not-clean",
            {"budget": {**CELLS, "F1/cell": {"unspent": 5, "incomplete": 0, "replay_incomplete": 0}}},
        ),
        ("fuzz_budgets", "not-clean", {"budget": None}),
        ("agent_tasks", "not-clean", {"agents": {"A01": "pass", "A02": "fail"}}),
        ("agent_tasks", "incomplete", {"agents": {}}),
    ],
    ids=[
        "a capability is missing",
        "a step hit the deadline",
        "a case never ended",
        "an open P1",
        "an open P2",
        "a budget is unspent",
        "no budget report",
        "an agent task failed",
        "no agent task ran",
    ],
)
def test_each_condition_failed_alone_leaves_the_verdict_not_clean(
    tmp_path: Path, condition: str, state: str, change: dict
) -> None:
    report = build_report(Round(tmp_path, **change).write().folder)

    assert report.verdict.conditions[condition] is False
    assert report.verdict.state == state
    assert not report.verdict.clean


def test_a_new_crash_class_fails_the_fuzz_condition_even_when_it_is_only_a_p3(tmp_path: Path) -> None:
    report = build_report(Round(tmp_path, failures=[a_failure(severity="P3")]).write().folder)

    assert report.verdict.conditions["no_open_p0_p1"] and report.verdict.conditions["p2_resolved"]
    assert report.verdict.conditions["fuzz_budgets"] is False


def test_an_owner_accepted_p2_leaves_a_failed_required_case_failing(tmp_path: Path) -> None:
    failure = a_failure(severity="P2")
    fixture = Round(tmp_path, fuzz={"tests/fuzz/test_f02.py::test_b": "fail"}, failures=[failure]).write()
    accepted = [{"class": failure.crash_class.digest, "words": "Fine for 0.3.0.", "date": "2026-12-30"}]
    fixture.folder.joinpath("accepted.json").write_text(json.dumps(accepted))

    report = build_report(fixture.folder)

    assert statuses(report)["tests/fuzz/test_f02.py::test_b"] == "fail"
    assert report.accepted == {failure.crash_class.digest: {"words": "Fine for 0.3.0.", "date": "2026-12-30"}}
    assert report.verdict.conditions["p2_resolved"] is False


@pytest.mark.parametrize("entry", [{"words": "", "date": "2026-12-30"}, {"words": "Fine.", "date": "soon"}])
def test_an_acceptance_without_the_owners_words_or_a_date_does_not_count(tmp_path: Path, entry: dict) -> None:
    failure = a_failure(severity="P2")
    fixture = Round(tmp_path, failures=[failure]).write()
    fixture.folder.joinpath("accepted.json").write_text(
        json.dumps([{"class": failure.crash_class.digest, **entry}])
    )

    assert build_report(fixture.folder).accepted == {}


def test_an_accepted_p2_with_every_required_case_passing_stops_blocking_the_p2_condition(
    tmp_path: Path,
) -> None:
    failure = a_failure(severity="P2")
    fixture = Round(tmp_path, failures=[failure]).write()
    fixture.folder.joinpath("accepted.json").write_text(
        json.dumps([{"class": failure.crash_class.digest, "words": "Accepted.", "date": "2026-12-30"}])
    )

    assert build_report(fixture.folder).verdict.conditions["p2_resolved"] is True


def test_a_round_past_its_deadline_keeps_a_started_case_incomplete_and_a_never_started_one_unrun(
    tmp_path: Path,
) -> None:
    steps = {"simple": "complete", "fuzz": "deadline", "agents": "unstarted"}
    fixture = Round(tmp_path, steps=steps, fuzz={}, agents={}).write()
    digest = fixture.digest()
    fixture.lines(
        "fuzz/plan.jsonl",
        [
            {"case": "F1[a]", "kind": "fuzz"},
            {"case": "F1[b]", "kind": "fuzz"},
            {"case": "F1[c]", "kind": "fuzz"},
        ],
        None,
    )
    fixture.lines(
        "fuzz/results.jsonl",
        [
            {"case": "F1[a]", "kind": "fuzz", "status": "pass"},
            {"case": "F1[b]", "kind": "fuzz", "event": "start"},
        ],
        digest,
    )
    fixture.lines("agent-plan/plan.jsonl", [{"case": "A06", "kind": "agent"}], None)
    failure = a_failure(
        oracle="O2", exception_type=None, finding_code="timeout", case_id="F1[b]", target="F1"
    )
    fixture.failures.append(failure)
    fixture.write_findings()

    report = build_report(fixture.folder)

    assert {case.id: case.status for case in report.cases if case.kind in ("fuzz", "agent")} == {
        "F1[a]": "pass",
        "F1[b]": "incomplete",
        "F1[c]": "unrun",
        "A06": "unrun",
        FUZZ_CASE: "unrun",
    }
    assert report.verdict.state == "incomplete"
    assert [(f["oracle"], f["class"]) for f in report.findings] == [("O2", failure.crash_class.digest)]


def test_the_report_writes_its_sections_in_order_and_findings_json(tmp_path: Path) -> None:
    fixture = Round(tmp_path, failures=[a_failure()]).write()

    report = write_report(fixture.folder)

    assert [title for title, _ in report.sections] == list(SECTIONS)
    assert re.findall(r"^## (.+)$", (fixture.folder / "report.md").read_text(), re.MULTILINE) == list(
        SECTIONS
    )
    document = json.loads((fixture.folder / "findings.json").read_text())
    assert (document["round"], document["tag"], document["clean"]) == ("rc10", "rc/v0.3.0-rc.10", False)


def test_a_round_without_a_manifest_has_no_report(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        build_report(tmp_path)


# Every required item needs candidate-bound, observed evidence: missing or unread evidence is never a pass.


def journeys_but(name: str) -> dict[str, str]:
    return {f"journey:{other}": "pass" for other in REQUIRED_JOURNEYS if other != name}


@pytest.mark.parametrize(
    "change",
    [
        {"simple": {}},
        {"steps": {"fuzz": "complete", "agents": "complete"}},
        *({"journeys": journeys_but(name)} for name in REQUIRED_JOURNEYS),
    ],
    ids=["no simple case", "no simple step", *(f"no {name} journey" for name in REQUIRED_JOURNEYS)],
)
def test_a_round_without_the_simple_suite_or_a_required_journey_is_not_clean(
    tmp_path: Path, change: dict
) -> None:
    fixture = Round(tmp_path, **change).write()

    report = build_report(fixture.folder)

    assert report.verdict.state == "incomplete"
    assert report.verdict.conditions["suites_ran"] is False
    assert main(["report", str(fixture.folder)]) != 0


def test_a_journey_line_of_another_candidate_leaves_the_journey_unrun(tmp_path: Path) -> None:
    fixture = Round(tmp_path, journeys=journeys_but("assembly")).write()
    line = {"case": "journey:assembly", "kind": "journey", "status": "pass"}
    fixture.append("journeys/results.jsonl", result_line("f" * 64, line))

    report = build_report(fixture.folder)

    assert statuses(report)["journey:assembly"] == "unrun"
    assert not report.verdict.clean


def break_prerequisites(fixture: Round, how: str) -> None:
    path = fixture.folder / "prerequisites.json"
    if how == "deleted":
        path.unlink()
    elif how == "truncated":
        path.write_text(path.read_text()[:20])
    elif how == "another candidate":
        path.write_text(path.read_text().replace(fixture.digest(), "f" * 64))


@pytest.mark.parametrize("how", ["deleted", "truncated", "another candidate"])
def test_a_missing_or_unread_prerequisite_answer_never_passes_the_capabilities(
    tmp_path: Path, how: str
) -> None:
    fixture = Round(tmp_path).write()
    break_prerequisites(fixture, how)

    report = build_report(fixture.folder)

    assert statuses(report)["prerequisites"] == "unrun"
    assert report.verdict.conditions["capabilities"] is False
    assert report.verdict.state == "incomplete"


def test_a_frozen_scope_id_missing_from_the_answers_scope_and_rows_is_unrun(tmp_path: Path) -> None:
    fixture = Round(tmp_path, capabilities={"record-store": "ok"}).write()

    report = build_report(fixture.folder)

    assert json.loads((fixture.folder / "prerequisites.json").read_text())["scope"] == ["record-store"]
    assert (statuses(report)["capability:job-service"], statuses(report)["prerequisites"]) == (
        "unrun",
        "fail",
    )
    assert report.verdict.conditions["capabilities"] is False
    assert main(["report", str(fixture.folder)]) != 0


@pytest.mark.parametrize(
    "change",
    [
        {"capabilities": {"record-store": "ok"}, "scope": SCOPE},
        {"capabilities": {}, "scope": ()},
        {"flags_seen": {}},
        {"flags_seen": {"jobs-start": "off"}},
    ],
    ids=[
        "a scope id without its row",
        "an empty scope",
        "a planned flag never observed on",
        "a planned flag observed off",
    ],
)
def test_each_scope_capability_and_planned_flag_needs_its_observed_result(
    tmp_path: Path, change: dict
) -> None:
    report = build_report(Round(tmp_path, **change).write().folder)

    assert report.verdict.conditions["capabilities"] is False
    assert not report.verdict.clean


def test_a_planned_flag_dropped_from_the_answer_still_has_its_case_and_fails_the_answer(
    tmp_path: Path,
) -> None:
    report = build_report(Round(tmp_path, flags_planned=[], flags_seen={}).write().folder)

    assert (statuses(report)["flag:jobs-start"], statuses(report)["prerequisites"]) == ("unrun", "fail")
    assert report.verdict.conditions["capabilities"] is False
    assert not report.verdict.clean


def test_a_planned_flag_dropped_from_the_answer_is_not_clean_though_observed_on(tmp_path: Path) -> None:
    report = build_report(Round(tmp_path, flags_planned=[]).write().folder)

    assert (statuses(report)["flag:jobs-start"], statuses(report)["prerequisites"]) == ("pass", "fail")
    assert report.verdict.conditions["capabilities"] is False


def test_a_flag_in_the_answer_that_the_manifest_never_froze_fails_the_answer(tmp_path: Path) -> None:
    fixture = Round(
        tmp_path,
        flags_planned=["jobs-start", "extra-flag"],
        flags_seen={"jobs-start": "on", "extra-flag": "on"},
    )

    report = build_report(fixture.write().folder)

    assert "flag:extra-flag" not in statuses(report)
    assert statuses(report)["prerequisites"] == "fail"
    assert report.verdict.conditions["capabilities"] is False


def test_the_frozen_flags_get_a_case_each_without_a_prerequisite_answer(tmp_path: Path) -> None:
    fixture = Round(tmp_path).write()
    (fixture.folder / "prerequisites.json").unlink()

    report = build_report(fixture.folder)

    assert (statuses(report)["flag:jobs-start"], statuses(report)["prerequisites"]) == ("pass", "unrun")
    assert report.verdict.conditions["capabilities"] is False


def test_a_round_with_no_planned_flag_has_no_flag_case_and_can_be_clean(tmp_path: Path) -> None:
    fixture = Round(tmp_path, flags_planned=[], flags_seen={})
    fixture.frozen["flags"] = []  # type: ignore[index]

    report = build_report(fixture.write().folder)

    assert not [case for case in statuses(report) if case.startswith("flag:")]
    assert report.verdict.conditions["capabilities"] is True


def test_a_manifest_whose_frozen_plan_names_no_flags_is_refused(tmp_path: Path) -> None:
    fixture = Round(tmp_path).write()
    path = fixture.folder / "manifest.json"
    manifest = json.loads(path.read_text())
    del manifest["frozen"]["flags"]
    path.write_text(json.dumps(manifest))

    with pytest.raises(ReportRefusedError, match="flags"):
        build_report(fixture.folder)


def test_a_flag_observation_of_another_candidate_does_not_turn_the_flag_on(tmp_path: Path) -> None:
    fixture = Round(tmp_path, flags_seen={}).write()
    fixture.folder.joinpath("f10-race-flags.json").write_text(
        json.dumps({"jobs-start": "on", "manifest": "f" * 64})
    )

    report = build_report(fixture.folder)

    assert statuses(report)["flag:jobs-start"] == "unrun"
    assert report.verdict.conditions["capabilities"] is False


def test_a_required_fuzz_target_with_no_cell_fails_the_budgets(tmp_path: Path) -> None:
    cells = {name: cell for name, cell in CELLS.items() if not name.startswith("F5/")}

    report = build_report(Round(tmp_path, budget=cells).write().folder)

    assert "F5" in REQUIRED_FUZZ_TARGETS
    assert report.verdict.conditions["fuzz_budgets"] is False


def test_a_frozen_plan_without_a_cell_of_a_required_target_fails_the_budgets(tmp_path: Path) -> None:
    cells = {name: cell for name, cell in CELLS.items() if not name.startswith("F5/")}
    fixture = Round(tmp_path, budget=cells)
    fixture.frozen["cells"] = {name: cell["budget"] for name, cell in cells.items()}  # type: ignore[index]

    report = build_report(fixture.write().folder)

    assert "F5: no cell in the frozen plan" in report.evidence.budget_problems()
    assert report.verdict.conditions["fuzz_budgets"] is False


F9_CASES = {"tests/fuzz/test_f09_job_kills.py::test_f09_kill_cell[service]": "pass"}
F9_CHILD = "tests/fuzz/test_f09_job_kills.py::test_f09_kill_cell[child]"


def a_round_planning_both_f9_cells(tmp_path: Path) -> Round:
    """A round whose frozen plan holds F9's service-kill and child-kill cells and cases, and whose budget report,
    plan and results hold the service kills alone."""
    cells = {name: cell for name, cell in CELLS.items() if name != "F9/cell"}
    fixture = Round(tmp_path, fuzz={**F9_CASES}, budget={**cells, "F9/service_kill": spent_cell(200)})
    fixture.frozen["cells"] = {  # type: ignore[index]
        **{name: cell["budget"] for name, cell in cells.items()},
        "F9/service_kill": 200,
        "F9/child_kill": 50,
    }
    fixture.frozen["fuzz"] = [*F9_CASES, F9_CHILD]  # type: ignore[index]
    return fixture.write()


def spent_cell(budget: int) -> dict:
    return {**CELLS["F1/cell"], "budget": budget, "counted": budget}


def test_a_planned_cell_missing_from_the_budget_report_and_the_cases_keeps_the_round_from_clean(
    tmp_path: Path,
) -> None:
    fixture = a_round_planning_both_f9_cells(tmp_path)

    report = build_report(fixture.folder)

    assert "F9/child_kill: no result" in report.evidence.budget_problems()
    assert statuses(report)[F9_CHILD] == "unrun"
    assert report.verdict.conditions["fuzz_budgets"] is False
    assert main(["report", str(fixture.folder)]) != 0


@pytest.mark.parametrize(
    ("cells", "problem"),
    [
        ({**CELLS, "F1/cell": spent_cell(10)}, "F1/cell: a budget of 10, not the frozen 1000"),
        ({**CELLS, "F1/extra": spent_cell(1000)}, "F1/extra: not in the frozen plan"),
    ],
    ids=["another budget", "a cell outside the plan"],
)
def test_a_budget_report_that_differs_from_the_frozen_cells_fails_the_budgets(
    tmp_path: Path, cells: dict, problem: str
) -> None:
    report = build_report(Round(tmp_path, budget=cells).write().folder)

    assert problem in report.evidence.budget_problems()
    assert report.verdict.conditions["fuzz_budgets"] is False


@pytest.mark.parametrize("planned", [True, False], ids=["planned", "outside the plan"])
def test_a_retired_cell_is_not_covered_whatever_its_budget_line_says(tmp_path: Path, planned: bool) -> None:
    """A cell whose check reaches no kept tool (``coverage.uncovered``) never counts: a spent line of an old
    harness for it is named not covered, in the plan or outside it."""
    retired = "F7/no_repository/project"
    cells = {**CELLS, retired: spent_cell(1)}
    fixture = Round(tmp_path, budget=cells)
    if planned:
        fixture.frozen["cells"] = {name: cell["budget"] for name, cell in cells.items()}  # type: ignore[index]

    report = build_report(fixture.write().folder)

    assert retired in uncovered()
    assert f"{retired}: not covered: {uncovered()[retired]}" in report.evidence.budget_problems()
    assert report.verdict.conditions["fuzz_budgets"] is False


def test_the_report_names_every_retired_cell_not_covered(tmp_path: Path) -> None:
    report = build_report(Round(tmp_path).write().folder)

    body = dict(report.sections)["Fuzz budgets spent"]
    assert all(f"- Not covered: {name}: " in body for name in uncovered())
    assert "- Not covered: F6/truncate/version" not in body


def test_a_retired_cell_with_a_budget_line_shows_as_not_covered_and_never_as_a_counted_row(
    tmp_path: Path,
) -> None:
    retired = "F7/no_repository/project"
    report = build_report(Round(tmp_path, budget={**CELLS, retired: spent_cell(1)}).write().folder)

    body = dict(report.sections)["Fuzz budgets spent"]
    assert f"- Not covered: {retired}: {uncovered()[retired]}" in body
    assert f"- {retired}: " not in body
    assert "- F1/cell: 1000 of 1000 counted, 0 unspent, 0 incomplete, 0 failed" in body


@pytest.mark.parametrize("planned", [True, False], ids=["planned", "outside the plan"])
def test_a_cell_of_a_retired_target_is_not_covered_whatever_its_budget_line_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, planned: bool
) -> None:
    """A spent line of an old harness for any cell of a retired target is named not covered, in the plan or outside
    it, and fails the budgets. No target is retired now, so the test retires one."""
    monkeypatch.setitem(RETIRED_TARGETS, "F11", "its cells went with a tool")
    retired = "F11/old"
    cells = {**CELLS, retired: spent_cell(1)}
    fixture = Round(tmp_path, budget=cells)
    if planned:
        fixture.frozen["cells"] = {name: cell["budget"] for name, cell in cells.items()}  # type: ignore[index]

    report = build_report(fixture.write().folder)

    assert f"{retired}: not covered: {not_covered(retired)}" in report.evidence.budget_problems()
    assert report.verdict.conditions["fuzz_budgets"] is False
    body = dict(report.sections)["Fuzz budgets spent"]
    assert "- Retired target, not covered: F11: its cells went with a tool" in body
    assert f"- {retired}: " not in body


def test_a_retired_target_s_cell_gets_no_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(RETIRED_TARGETS, "F11", "its cells went with a tool")

    with pytest.raises(UncoveredCellError, match="is retired"):
        BudgetCounter().cell("F11/old", 25)


@pytest.mark.parametrize("target", ["F2", "F3"])
def test_f2_and_f3_are_required_targets_whose_cells_get_a_budget(tmp_path: Path, target: str) -> None:
    """The release round's budget report names the examples each of their cells ran: a round that spent them is
    clean, and a frozen plan without a cell of either target fails the budgets."""
    assert target in REQUIRED_FUZZ_TARGETS
    assert RETIRED_TARGETS == {}
    assert BudgetCounter().cell(f"{target}/part", 25).budget == 25
    assert report_problems(tmp_path / "clean", CELLS) == []

    cells = {name: cell for name, cell in CELLS.items() if not name.startswith(f"{target}/")}

    assert f"{target}: no cell in the frozen plan" in report_problems(tmp_path / "missing", cells)


def report_problems(folder: Path, cells: dict[str, Any]) -> list[str]:
    folder.mkdir()
    fixture = Round(folder, budget=cells)
    fixture.frozen["cells"] = {name: cell["budget"] for name, cell in cells.items()}  # type: ignore[index]
    return build_report(fixture.write().folder).evidence.budget_problems()


def test_a_manifest_without_a_frozen_plan_is_never_clean(tmp_path: Path) -> None:
    report = build_report(Round(tmp_path, frozen=None).write().folder)

    assert statuses(report)["plan"] == "unrun"
    assert report.evidence.budget_problems() == ["no frozen plan of the cells"]
    assert report.verdict.state == "incomplete"


def test_a_simple_case_of_the_frozen_plan_missing_from_the_plan_and_the_results_is_unrun(
    tmp_path: Path,
) -> None:
    other = "tests/test_surface_catalogue.py::test_b"
    fixture = Round(tmp_path)
    fixture.frozen["simple"] = [SIMPLE_CASE, other]  # type: ignore[index]
    fixture.write()

    report = build_report(fixture.folder)

    assert (statuses(report)[SIMPLE_CASE], statuses(report)[other]) == ("pass", "unrun")
    assert report.verdict.state == "incomplete"
    assert main(["report", str(fixture.folder)]) != 0


def test_a_required_journey_that_is_not_built_fails(tmp_path: Path) -> None:
    fixture = Round(tmp_path, journeys=journeys_but("assembly")).write()
    line = {"case": "journey:assembly", "status": "not-built", "capability": "phase-5-ui", "phase": 5}
    fixture.append("journeys/results.jsonl", result_line(fixture.digest(), line))

    report = build_report(fixture.folder)

    assert statuses(report)["journey:assembly"] == "fail"
    assert not report.verdict.clean
    assert main(["report", str(fixture.folder)]) != 0


def test_a_journey_line_in_another_suites_results_is_no_journey(tmp_path: Path) -> None:
    fixture = Round(tmp_path, journeys=journeys_but("assembly")).write()
    line = {"case": "journey:assembly", "kind": "journey", "status": "pass"}
    fixture.lines("agents/A01/claude/run-1/results.jsonl", [line], fixture.digest())
    fixture.append("fuzz/results.jsonl", result_line(fixture.digest(), line))

    report = build_report(fixture.folder)

    assert [
        case.status for case in report.cases if case.id == "journey:assembly" and case.kind == "journey"
    ] == ["unrun"]
    assert not report.verdict.clean


@pytest.mark.parametrize(
    "cell",
    [
        {"unspent": False, "incomplete": 0, "replay_incomplete": 0},
        {"unspent": 0, "incomplete": 0},
        {"unspent": 0.0, "incomplete": 0, "replay_incomplete": 0},
    ],
    ids=["a bool as a count", "a count missing", "a float as a count"],
)
def test_a_budget_cell_whose_counts_are_not_exactly_zero_is_not_spent(tmp_path: Path, cell: dict) -> None:
    report = build_report(Round(tmp_path, budget={**CELLS, "F1/cell": cell}).write().folder)

    assert report.verdict.conditions["fuzz_budgets"] is False


def test_a_budget_report_of_another_candidate_is_no_budget_report(tmp_path: Path) -> None:
    fixture = Round(tmp_path).write()
    path = fixture.folder / "budget.json"
    path.write_text(path.read_text().replace(fixture.digest(), "f" * 64))

    report = build_report(fixture.folder)

    assert report.evidence.budgets is None
    assert report.verdict.conditions["fuzz_budgets"] is False


def test_a_round_copied_wholesale_into_a_later_folder_is_refused(tmp_path: Path) -> None:
    import shutil

    earlier = Round(tmp_path, number=9).write()
    write_report(earlier.folder)
    shutil.copytree(earlier.folder, tmp_path / "rc10")

    with pytest.raises(ReportRefusedError):
        build_report(tmp_path / "rc10", [earlier.folder])
    assert main(["report", str(tmp_path / "rc10")]) == 2


def test_a_manifest_an_earlier_round_already_holds_is_refused(tmp_path: Path) -> None:
    fixture = Round(tmp_path).write()
    earlier = tmp_path / "rc9"
    earlier.mkdir()
    (earlier / "manifest.json").write_bytes((fixture.folder / "manifest.json").read_bytes())

    with pytest.raises(ReportRefusedError, match="rc9"):
        build_report(fixture.folder, [earlier])


@pytest.mark.parametrize("field", ["round", "tag"])
def test_a_manifest_whose_round_or_tag_is_not_its_folders_is_refused(tmp_path: Path, field: str) -> None:
    fixture = Round(tmp_path).write()
    path = fixture.folder / "manifest.json"
    document = json.loads(path.read_text())
    document[field] = {"round": "rc11", "tag": "rc/v0.3.0-rc.11"}[field]
    path.write_text(json.dumps(document))

    with pytest.raises(ReportRefusedError):
        build_report(fixture.folder)


def an_earlier_round(tmp_path: Path, severity: str, **changes: object) -> Round:
    """rc9 with one finding of ``severity``, its ``findings.json`` written with ``changes`` to that finding."""
    earlier = Round(tmp_path, number=9, failures=[a_failure(severity=severity)]).write()
    (finding,) = build_findings(read_drafts(earlier.folder), earlier.tag, "rc9")
    document = findings_document("rc9", earlier.tag, [{**finding, **changes}], clean=False)
    (earlier.folder / "findings.json").write_text(json.dumps(document))
    return earlier


def test_an_unreadable_earlier_summary_with_an_open_p1_keeps_the_round_from_clean(tmp_path: Path) -> None:
    earlier = an_earlier_round(tmp_path, "P1")
    path = earlier.folder / "findings.json"
    path.write_text(path.read_text()[:40])
    fixture = Round(tmp_path).write()

    report = build_report(fixture.folder, [earlier.folder])

    assert report.evidence.earlier_unread == [str(path)]
    assert report.verdict.conditions["no_open_p0_p1"] is False
    assert not report.verdict.clean


def test_an_earlier_summary_that_breaks_the_schema_is_unread(tmp_path: Path) -> None:
    earlier = an_earlier_round(tmp_path, "P1")
    path = earlier.folder / "findings.json"
    document = json.loads(path.read_text())
    document["findings"][0]["status"] = None
    path.write_text(json.dumps(document))

    report = build_report(Round(tmp_path).write().folder, [earlier.folder])

    assert report.evidence.earlier_unread == [str(path)]
    assert not report.verdict.clean


def test_a_carried_p2_with_null_owners_words_is_not_accepted(tmp_path: Path) -> None:
    earlier = an_earlier_round(tmp_path, "P2")
    fixture = Round(tmp_path).write()
    digest = json.loads((earlier.folder / "findings.json").read_text())["findings"][0]["class"]
    fixture.folder.joinpath("accepted.json").write_text(
        json.dumps([{"class": digest, "words": None, "date": "2026-12-30"}])
    )

    report = build_report(fixture.folder, [earlier.folder])

    assert report.accepted == {}
    assert report.verdict.conditions["p2_resolved"] is False


@pytest.mark.parametrize(
    "entry",
    [{"words": "Fine.", "date": "2026-02-30"}, {"words": "Fine.", "date": 20261230}, {"words": ["Fine."]}],
    ids=["no such day", "a number as the date", "a list as the words"],
)
def test_an_acceptance_with_a_malformed_word_or_date_does_not_count(tmp_path: Path, entry: dict) -> None:
    failure = a_failure(severity="P2")
    fixture = Round(tmp_path, failures=[failure]).write()
    fixture.folder.joinpath("accepted.json").write_text(
        json.dumps([{"class": failure.crash_class.digest, "date": "2026-12-30", **entry}])
    )

    assert build_report(fixture.folder).accepted == {}


def test_a_p2_closed_without_its_regression_test_keeps_blocking(tmp_path: Path) -> None:
    earlier = an_earlier_round(tmp_path, "P2", status="closed")

    report = build_report(Round(tmp_path).write().folder, [earlier.folder])

    assert [f["status"] for f in report.findings] == ["closed"]
    assert report.verdict.conditions["p2_resolved"] is False
    assert not report.verdict.clean


def test_a_p2_closed_with_its_regression_test_no_longer_blocks(tmp_path: Path) -> None:
    earlier = an_earlier_round(tmp_path, "P2", status="closed", regression_test="tests/x.py::test_y")

    report = build_report(Round(tmp_path).write().folder, [earlier.folder], porting={})

    assert report.findings == []
    assert report.verdict.state == "clean"


@pytest.mark.parametrize(
    "reproducer",
    [{"case_id": "F2-part-0007", "seed": 7}, {"case_id": "F2-part-0007", "seed": 7, "input": None}],
    ids=["the input omitted", "a null input"],
)
def test_an_open_fuzz_finding_with_a_seed_only_reproducer_leaves_the_replay_incomplete(
    tmp_path: Path, reproducer: dict
) -> None:
    earlier = an_earlier_round(tmp_path, "P3", reproducers=[reproducer])

    report = build_report(Round(tmp_path).write().folder, [earlier.folder])

    assert json.loads((earlier.folder / "findings.json").read_text())["findings"][0]["target"] == "F2"
    assert report.verdict.conditions["no_open_p0_p1"] and report.verdict.conditions["p2_resolved"]
    assert report.verdict.conditions["fuzz_budgets"] is False
    assert main(["report", str(tmp_path / "rc10")]) != 0


def test_an_earlier_round_with_drafts_but_no_summary_keeps_its_findings_unknown(tmp_path: Path) -> None:
    earlier = an_earlier_round(tmp_path, "P1")
    (earlier.folder / "findings.json").unlink()
    fixture = Round(tmp_path).write()

    report = build_report(fixture.folder, [earlier.folder])

    assert report.evidence.earlier_unread == [str(earlier.folder / "findings.json")]
    assert report.verdict.conditions["no_open_p0_p1"] is False
    assert main(["report", str(fixture.folder)]) != 0


def test_a_p2_closed_with_a_blank_regression_test_keeps_blocking(tmp_path: Path) -> None:
    earlier = an_earlier_round(tmp_path, "P2", status="closed", regression_test=" ")

    report = build_report(Round(tmp_path).write().folder, [earlier.folder])

    assert [f["status"] for f in report.findings] == ["closed"]
    assert report.verdict.conditions["p2_resolved"] is False
    assert main(["report", str(tmp_path / "rc10")]) != 0


# A rerun keeps the triage; a publication interrupted, or raced by an edit, leaves the earlier file.


TRIAGE = {"bead": "bhn-abc12", "regression_test": "tests/x.py::test_y", "severity": "P3"}


def triaged(fixture: Round, **changes: object) -> dict:
    """Publish the report, then write the lead's triage of its one finding to ``triage.json``."""
    write_report(fixture.folder)
    (finding,) = json.loads((fixture.folder / "findings.json").read_text())["findings"]
    triage = {finding["class"]: TRIAGE | changes}
    (fixture.folder / "triage.json").write_text(json.dumps(triage, indent=2))
    return finding


def test_a_rerun_of_the_report_keeps_the_leads_bead_and_regression_test(tmp_path: Path) -> None:
    fixture = Round(tmp_path, failures=[a_failure()]).write()
    published = triaged(fixture)

    report = write_report(fixture.folder)

    (finding,) = json.loads((fixture.folder / "findings.json").read_text())["findings"]
    assert (finding["bead"], finding["regression_test"], finding["severity"]) == (
        "bhn-abc12",
        "tests/x.py::test_y",
        "P3",
    )
    assert finding["reproducers"] == published["reproducers"]
    assert "bead bhn-abc12" in (fixture.folder / "report.md").read_text()
    assert report.verdict.conditions["no_open_p0_p1"] is True
    assert write_report(fixture.folder).findings == report.findings


def test_a_publication_interrupted_before_the_replace_leaves_the_earlier_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = Round(tmp_path, failures=[a_failure()]).write()
    triaged(fixture)
    before = (fixture.folder / "findings.json").read_bytes()

    def killed(*args: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("benchhand_core.storage.atomic.os.replace", killed)
    with pytest.raises(KeyboardInterrupt):
        write_report(fixture.folder)

    assert (fixture.folder / "findings.json").read_bytes() == before
    assert sorted(path.name for path in fixture.folder.glob("*findings.json*")) == ["findings.json"]


def test_an_edit_made_while_the_report_runs_is_refused_not_lost(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import release_eval.report as report_module

    fixture = Round(tmp_path, failures=[a_failure()]).write()
    triaged(fixture)
    write_report(fixture.folder)
    path = fixture.folder / "findings.json"
    build = report_module.build_report

    def build_then_edit(*args: object) -> object:
        built = build(*args)  # type: ignore[arg-type]
        path.write_text(path.read_text().replace("bhn-abc12", "bhn-def34"))
        return built

    monkeypatch.setattr(report_module, "build_report", build_then_edit)
    with pytest.raises(ReportRefusedError):
        write_report(fixture.folder)

    assert "bhn-def34" in path.read_text()


def test_an_unreadable_findings_json_of_the_round_is_refused_never_replaced(tmp_path: Path) -> None:
    fixture = Round(tmp_path, failures=[a_failure()]).write()
    path = fixture.folder / "findings.json"
    path.write_text('{"round": "rc10", "fin')

    with pytest.raises(ReportRefusedError):
        write_report(fixture.folder)

    assert path.read_text() == '{"round": "rc10", "fin'


def test_a_reproducer_that_arrives_after_the_triage_reopens_the_finding_at_its_higher_severity(
    tmp_path: Path,
) -> None:
    fixture = Round(tmp_path, failures=[a_failure()]).write()
    triaged(fixture)
    fixture.failures.append(a_failure(case_id="F2-part-0300", input={"document": "part: <"}, seed=300))
    fixture.write_findings()

    report = write_report(fixture.folder)

    (finding,) = report.findings
    assert (finding["severity"], finding["status"], finding["bead"]) == ("P1", "open", "bhn-abc12")
    assert [item["case_id"] for item in finding["reproducers"]] == ["F2-part-0007", "F2-part-0300"]
    assert report.verdict.conditions["no_open_p0_p1"] is False
    assert [(f["severity"], f["status"]) for f in write_report(fixture.folder).findings] == [("P1", "open")]


def test_a_changed_triage_confirms_it_for_the_evidence_that_arrived_after_it(tmp_path: Path) -> None:
    fixture = Round(tmp_path, failures=[a_failure()]).write()
    (published,) = [triaged(fixture)]
    fixture.failures.append(a_failure(case_id="F2-part-0300", input={"document": "part: <"}, seed=300))
    fixture.write_findings()
    write_report(fixture.folder)
    triage = {published["class"]: TRIAGE | {"note": "Both inputs hit the same parse refusal."}}
    (fixture.folder / "triage.json").write_text(json.dumps(triage))

    (finding,) = write_report(fixture.folder).findings

    assert (finding["severity"], finding["bead"]) == ("P3", "bhn-abc12")


def an_upgrade_by_triage(earlier: Round, digest: str) -> None:
    (earlier.folder / "triage.json").write_text(json.dumps({digest: {"severity": "P1"}}))
    write_report(earlier.folder)


def an_upgrade_by_hand(earlier: Round, digest: str) -> None:
    path = earlier.folder / "findings.json"
    document = json.loads(path.read_text())
    document["findings"][0]["severity"] = "P1"
    path.write_text(json.dumps(document))


@pytest.mark.parametrize(
    "upgrade", [an_upgrade_by_triage, an_upgrade_by_hand], ids=["by its triage", "by hand"]
)
def test_an_earlier_finding_upgraded_to_p1_after_a_later_round_published_it_is_never_hidden(
    tmp_path: Path, upgrade: object
) -> None:
    earlier = Round(tmp_path, number=9, failures=[a_failure(severity="P3")]).write()
    write_report(earlier.folder)
    fixture = Round(tmp_path).write()
    (carried,) = write_report(fixture.folder, [earlier.folder]).findings
    upgrade(earlier, carried["class"])  # type: ignore[operator]

    report = write_report(fixture.folder, [earlier.folder])

    assert carried["severity"] == "P3"
    assert [(f["severity"], f["status"]) for f in report.findings] == [("P1", "open")]
    assert report.verdict.conditions["no_open_p0_p1"] is False
    assert main(["report", str(fixture.folder)]) != 0


def test_an_earlier_summary_whose_triage_changed_after_it_was_written_is_unread(tmp_path: Path) -> None:
    earlier = Round(tmp_path, number=9, failures=[a_failure(severity="P3")]).write()
    (finding,) = write_report(earlier.folder).findings
    (earlier.folder / "triage.json").write_text(json.dumps({finding["class"]: {"severity": "P1"}}))

    report = build_report(Round(tmp_path).write().folder, [earlier.folder])

    assert report.evidence.earlier_unread == [str(earlier.folder / "findings.json")]
    assert not report.verdict.clean


def test_an_editor_save_of_the_triage_after_the_last_check_and_before_the_rename_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import benchhand_core.storage.atomic as atomic

    fixture = Round(tmp_path, failures=[a_failure()]).write()
    published = triaged(fixture)
    triage = fixture.folder / "triage.json"
    replace = atomic.os.replace

    def save_then_replace(source: object, target: object) -> None:
        if Path(str(target)).name == "findings.json":
            triage.write_text(json.dumps({published["class"]: TRIAGE | {"bead": "bhn-def34"}}))
        replace(source, target)  # type: ignore[arg-type]

    monkeypatch.setattr(atomic.os, "replace", save_then_replace)
    write_report(fixture.folder)
    monkeypatch.setattr(atomic.os, "replace", replace)

    assert json.loads(triage.read_text())[published["class"]]["bead"] == "bhn-def34"
    assert [f["bead"] for f in write_report(fixture.folder).findings] == ["bhn-def34"]


def test_a_findings_json_edited_by_hand_is_refused_not_replaced(tmp_path: Path) -> None:
    fixture = Round(tmp_path, failures=[a_failure()]).write()
    write_report(fixture.folder)
    path = fixture.folder / "findings.json"
    path.write_text(path.read_text().replace('"bead": null', '"bead": "bhn-def34"'))
    edited = path.read_text()

    with pytest.raises(ReportRefusedError, match="triage.json"):
        write_report(fixture.folder)

    assert "bhn-def34" in edited and path.read_text() == edited


def test_a_findings_json_of_another_round_in_the_folder_is_refused(tmp_path: Path) -> None:
    fixture = Round(tmp_path, failures=[a_failure()]).write()
    write_report(fixture.folder)
    path = fixture.folder / "findings.json"
    document = json.loads(path.read_text()) | {"round": "rc9", "tag": "rc/v0.3.0-rc.9"}
    path.write_text(json.dumps(document))

    with pytest.raises(ReportRefusedError):
        write_report(fixture.folder)
