# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Finding drafts (spec 017 FR-030, FR-031, FR-037, FR-038): one draft per crash class, a class that matches an
open finding adding its reproducer there, a closed one reopened, and every open finding of the earlier rounds
carried forward with its reproducers and replayed before the budget."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, ValidationError
from release_eval.findings import (
    SCHEMA,
    build_findings,
    findings_document,
    open_reproducer_files,
    read_drafts,
)
from release_eval.fuzz import load_reproducers
from release_eval.report import write_report
from round_support import TAG, Round, a_failure

FR_037 = {
    "class",
    "signature",
    "oracle",
    "severity",
    "source_refs",
    "reproducers",
    "reproducer_files",
    "candidate",
}


def drafts_of(tmp_path: Path, *failures: Any) -> list[dict[str, Any]]:
    fixture = Round(tmp_path, failures=list(failures)).write()
    return read_drafts(fixture.folder)


def document_of(findings: list[dict[str, Any]]) -> dict[str, Any]:
    return findings_document("rc10", TAG, findings, clean=False)


def test_two_failures_of_one_class_give_one_draft_that_lists_both_reproducers(tmp_path: Path) -> None:
    first = a_failure()
    second = a_failure(case_id="F2-part-0193", input={"document": "part: {"}, seed=193)

    (finding,) = build_findings(drafts_of(tmp_path, first, second), TAG, "rc10")

    assert finding["class"] == first.crash_class.digest
    assert [item["seed"] for item in finding["reproducers"]] == [7, 193]
    assert finding["new_class"] is True and finding["reopened"] is False


def test_failures_of_two_targets_with_one_class_merge_into_one_finding_at_the_highest_severity(
    tmp_path: Path,
) -> None:
    fuzz = a_failure(severity="P2")
    agent = a_failure(target="agent", severity="P0", case_id="A03", input="the run's calls", seed=None)
    drafts = drafts_of(tmp_path, fuzz) + drafts_of(tmp_path / "other", agent)

    (finding,) = build_findings(drafts, TAG, "rc10")

    assert (finding["severity"], len(finding["reproducers"])) == ("P0", 2)


def test_a_class_that_matches_an_open_finding_adds_its_reproducer_there_and_is_no_new_class(
    tmp_path: Path,
) -> None:
    old = build_findings(drafts_of(tmp_path / "old", a_failure()), "rc/v0.3.0-rc.9", "rc9")
    earlier = [findings_document("rc9", "rc/v0.3.0-rc.9", old, clean=False)]
    again = a_failure(case_id="F2-part-0300", input={"document": "part: <"}, seed=300)

    (finding,) = build_findings(drafts_of(tmp_path / "new", again), TAG, "rc10", earlier)

    assert [item["case_id"] for item in finding["reproducers"]] == ["F2-part-0007", "F2-part-0300"]
    assert (finding["new_class"], finding["reopened"], finding["candidate"]) == (
        False,
        False,
        "rc/v0.3.0-rc.9",
    )
    assert finding["found_in"] == ["rc9", "rc10"]


def test_a_class_that_matches_a_closed_finding_is_reopened_and_counts_as_a_new_class(tmp_path: Path) -> None:
    old = build_findings(drafts_of(tmp_path / "old", a_failure()), "rc/v0.3.0-rc.9", "rc9")
    closed = [{**old[0], "status": "closed", "bead": "bhn-1", "regression_test": "tests/x.py::t"}]
    earlier = [findings_document("rc9", "rc/v0.3.0-rc.9", closed, clean=False)]

    (finding,) = build_findings(drafts_of(tmp_path / "new", a_failure(seed=9)), TAG, "rc10", earlier)

    assert (finding["status"], finding["reopened"], finding["new_class"]) == ("open", True, True)
    assert finding["candidate"] == TAG
    assert finding["bead"] is None


def test_a_closed_finding_with_its_regression_test_and_no_new_failure_is_not_carried_forward(
    tmp_path: Path,
) -> None:
    old = build_findings(drafts_of(tmp_path, a_failure()), "rc/v0.3.0-rc.9", "rc9")
    closed = [{**old[0], "status": "closed", "regression_test": "tests/x.py::t"}]

    assert build_findings([], TAG, "rc10", [findings_document("rc9", "rc/v0.3.0-rc.9", closed, False)]) == []


@pytest.mark.parametrize("severity", ["P1", "P2"])
def test_a_finding_closed_without_its_regression_test_is_carried_forward_still_closed(
    tmp_path: Path, severity: str
) -> None:
    old = build_findings(drafts_of(tmp_path, a_failure(severity=severity)), "rc/v0.3.0-rc.9", "rc9")
    closed = [{**old[0], "status": "closed"}]

    (finding,) = build_findings([], TAG, "rc10", [findings_document("rc9", "rc/v0.3.0-rc.9", closed, False)])

    assert (finding["status"], finding["regression_test"], finding["new_class"]) == ("closed", None, False)


def test_a_closed_p3_needs_no_regression_test(tmp_path: Path) -> None:
    old = build_findings(drafts_of(tmp_path, a_failure(severity="P3")), "rc/v0.3.0-rc.9", "rc9")
    closed = [{**old[0], "status": "closed"}]

    assert build_findings([], TAG, "rc10", [findings_document("rc9", "rc/v0.3.0-rc.9", closed, False)]) == []


def test_an_open_finding_stays_with_its_evidence_when_this_rounds_replay_passed(tmp_path: Path) -> None:
    old = build_findings(drafts_of(tmp_path, a_failure()), "rc/v0.3.0-rc.9", "rc9")
    earlier = [findings_document("rc9", "rc/v0.3.0-rc.9", old, clean=False)]

    (finding,) = build_findings([], TAG, "rc10", earlier)

    assert finding["reproducers"] == old[0]["reproducers"]
    assert (finding["status"], finding["new_class"], finding["found_in"]) == (
        "open",
        False,
        ["rc9"],
    )


def test_findings_open_from_rounds_n_2_and_n_1_are_both_carried_forward_and_replayed_before_the_budget(
    tmp_path: Path,
) -> None:
    older = build_findings(drafts_of(tmp_path / "a", a_failure()), "rc/v0.3.0-rc.8", "rc8")
    other = a_failure(oracle="O3", case_id="F1-0001", target="F1", input={"tool": "x"})
    newer = build_findings(drafts_of(tmp_path / "b", other), "rc/v0.3.0-rc.9", "rc9")
    earlier = [
        findings_document("rc8", "rc/v0.3.0-rc.8", older, clean=False),
        findings_document("rc9", "rc/v0.3.0-rc.9", newer, clean=False),
    ]

    findings = build_findings([], TAG, "rc10", earlier)
    folder = tmp_path / "open"

    assert sorted(f["class"] for f in findings) == sorted([older[0]["class"], newer[0]["class"]])
    assert open_reproducer_files(earlier, folder) == 2
    assert [item.case_id for item in load_reproducers(folder, "F2")] == ["F2-part-0007"]
    assert [item.input for item in load_reproducers(folder, "F1")] == [{"tool": "x"}]


def test_a_closed_finding_is_not_replayed(tmp_path: Path) -> None:
    old = build_findings(drafts_of(tmp_path, a_failure()), "rc/v0.3.0-rc.9", "rc9")
    closed = [findings_document("rc9", "rc/v0.3.0-rc.9", [{**old[0], "status": "closed"}], clean=True)]

    assert open_reproducer_files(closed, tmp_path / "open") == 0


def test_findings_json_of_a_fixture_round_validates_and_carries_every_fr_037_field(tmp_path: Path) -> None:
    fixture = Round(tmp_path, failures=[a_failure()]).write()

    write_report(fixture.folder)
    document = json.loads((fixture.folder / "findings.json").read_text())

    Draft202012Validator(json.loads(SCHEMA.read_text())).validate(document)
    (finding,) = document["findings"]
    assert FR_037 <= set(finding)
    assert finding["oracle"] == "O1" and finding["candidate"] == TAG
    assert finding["reproducer_files"] == [f"corpus/F2/{finding['class']}.json"]
    assert finding["source_refs"] == [{"file": "specs/017-release-eval-fuzz/spec.md", "id": "FR-034"}]
    assert "corpus_path" not in finding
    assert document["clean"] is False


def reproducer_variants() -> list[Any]:
    return [
        pytest.param({"case_id": "c", "input": b"x".hex()}, id="the input"),
        pytest.param({"case_id": "c", "seed": 5}, id="the seed and case id"),
    ]


@pytest.mark.parametrize("reproducer", reproducer_variants())
def test_a_draft_holds_the_input_or_the_seed_and_case_id(tmp_path: Path, reproducer: dict) -> None:
    finding = build_findings(drafts_of(tmp_path, a_failure()), TAG, "rc10")[0]

    document = document_of([{**finding, "reproducers": [reproducer]}])

    assert document["findings"][0]["reproducers"] == [reproducer]


@pytest.mark.parametrize(
    "reproducer",
    [{"case_id": "c"}, {"case_id": "c", "input": None}, {"input": "x"}, {"case_id": "c", "seed": None}],
    ids=["nothing", "a null input", "no case id", "a null seed"],
)
def test_a_draft_with_no_input_and_no_seed_is_refused(tmp_path: Path, reproducer: dict) -> None:
    finding = build_findings(drafts_of(tmp_path, a_failure()), TAG, "rc10")[0]

    with pytest.raises(ValidationError):
        document_of([{**finding, "reproducers": [reproducer]}])


def test_a_draft_missing_an_fr_037_field_is_refused(tmp_path: Path) -> None:
    finding = build_findings(drafts_of(tmp_path, a_failure()), TAG, "rc10")[0]
    for field in sorted(FR_037):
        with pytest.raises(ValidationError):
            document_of([{key: value for key, value in finding.items() if key != field}])


def test_an_open_class_two_targets_reached_replays_each_input_under_its_case_s_target(tmp_path: Path) -> None:
    f2 = a_failure(case_id="F2/part")
    f3 = a_failure(case_id="F3/decision", target="F3", input={"id": "DR-001"}, seed=1)
    drafts = drafts_of(tmp_path / "a", f2) + drafts_of(tmp_path / "b", f3)
    (finding,) = build_findings(drafts, TAG, "rc9")
    folder = tmp_path / "open"

    assert open_reproducer_files([document_of([finding])], folder) == 2
    assert [item.case_id for item in load_reproducers(folder, "F2")] == ["F2/part"]
    assert [item.case_id for item in load_reproducers(folder, "F3")] == ["F3/decision"]
