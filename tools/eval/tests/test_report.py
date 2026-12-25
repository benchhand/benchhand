# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The round report and its verdict (spec 017 FR-003, FR-004, FR-040 to FR-043, FR-050, SC-009). Each test builds
a fixture round as the runner leaves it and reads the structured report; ADR-0031 dropped the inventory, so there
is no ``cited`` case, no coverage table and no FR-043 item 4."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from release_eval.report import CONDITIONS, SECTIONS, build_report, write_report
from release_eval.results import result_line
from round_support import Round, a_failure


def statuses(report: object) -> dict[str, str]:
    return {case.id: case.status for case in report.cases}  # type: ignore[attr-defined]


def test_a_round_with_every_condition_held_is_clean(tmp_path: Path) -> None:
    report = build_report(Round(tmp_path).write().folder)

    assert report.verdict.state == "clean"
    assert dict(report.verdict.conditions) == dict.fromkeys(CONDITIONS, True)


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
        ({"status": "made-up"}, "fail"),
    ],
    ids=["in scope", "outside the scope but no phase", "outside the scope with its phase", "unknown status"],
)
def test_not_built_stands_only_outside_the_scope_with_its_phase(
    tmp_path: Path, line: dict, expected: str
) -> None:
    fixture = Round(tmp_path).write()
    result = {"case": "ui-1", "kind": "fuzz", "status": "not-built", **line}
    fixture.append("fuzz/results.jsonl", result_line(fixture.digest(), result))

    assert statuses(build_report(fixture.folder))["ui-1"] == expected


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


def fail_budget(round_: Round) -> None:
    assert round_.budget is not None
    round_.budget["F1[record.read]"]["unspent"] = 5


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
            {"budget": {"F1[record.read]": {"unspent": 5, "incomplete": 0, "replay_incomplete": 0}}},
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
    fixture = Round(tmp_path, steps={"fuzz": "deadline", "agents": "unstarted"}, fuzz={}, agents={}).write()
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
    fixture.lines("agent-plan/plan.jsonl", [{"case": "A01", "kind": "agent"}], None)
    failure = a_failure(
        oracle="O2", exception_type=None, finding_code="timeout", case_id="F1[b]", target="f01_tool_arguments"
    )
    fixture.failures.append(failure)
    fixture.write_findings()

    report = build_report(fixture.folder)

    assert {id: status for id, status in statuses(report).items() if not id.startswith("capability:")} == {
        "F1[a]": "pass",
        "F1[b]": "incomplete",
        "F1[c]": "unrun",
        "A01": "unrun",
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
