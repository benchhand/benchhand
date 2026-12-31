# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Crash classes (spec 017 FR-031, research R5): two failures with one triple give one class and one reproducer
file, a failure with no exception and no finding code takes its case id, and reruns never lower a severity."""

from __future__ import annotations

import json
from pathlib import Path

from release_eval.crash_class import CrashClasses, Failure, innermost_frame, rerun, traceback_frames

TRACEBACK = """Traceback (most recent call last):
  File "/tmp/candidate/lib/python3.12/site-packages/benchhand/cli/app.py", line 40, in main
    run()
  File "/tmp/candidate/lib/python3.12/site-packages/benchhand_core/record/validate.py", line 212, in validate
    raise KeyError(part)
  File "/usr/lib/python3.12/json/decoder.py", line 337, in decode
KeyError: 'LMP-0001'
"""


def a_failure(**changes: object) -> Failure:
    fields: dict[str, object] = {
        "oracle": "O1",
        "case_id": "F2-part-yaml-0007",
        "target": "f02_record_files",
        "severity": "P1",
        "input": {"document": "part: ["},
        "seed": 7,
        "exception_type": "KeyError",
        "frames": tuple(traceback_frames(TRACEBACK)),
    }
    return Failure(**(fields | changes))  # type: ignore[arg-type]


def test_the_innermost_benchhand_frame_names_the_site_without_its_line() -> None:
    assert innermost_frame(traceback_frames(TRACEBACK)) == "benchhand_core/record/validate.py:validate"
    moved = TRACEBACK.replace("line 212", "line 230")
    assert innermost_frame(traceback_frames(moved)) == innermost_frame(traceback_frames(TRACEBACK))


def test_two_failures_with_one_triple_give_one_class_and_one_corpus_file(tmp_path: Path) -> None:
    classes = CrashClasses()
    first = a_failure()
    second = a_failure(case_id="F2-part-yaml-0193", input={"document": "part: {"}, seed=193)

    assert classes.add(first)
    assert not classes.add(second)
    written = classes.write(tmp_path)

    digest = first.crash_class.digest
    assert len(digest) == 12
    assert written == [tmp_path / "f02_record_files" / f"{digest}.json"]
    document = json.loads(written[0].read_text())
    assert [reproducer["seed"] for reproducer in document["reproducers"]] == [7, 193]
    assert document["signature"] == {
        "oracle": "O1",
        "cause": "KeyError",
        "site": "benchhand_core/record/validate.py:validate",
    }


def test_another_oracle_exception_or_site_is_another_class() -> None:
    classes = CrashClasses()
    classes.add(a_failure())

    assert classes.add(a_failure(oracle="O3"))
    assert classes.add(a_failure(exception_type="ValueError"))
    assert classes.add(a_failure(frames=(), tool="record.read"))
    assert len(classes.failures) == 4


def test_a_finding_code_stands_in_for_a_missing_exception() -> None:
    failure = a_failure(
        exception_type=None, finding_code="record.yaml_invalid", frames=(), tool="record.read"
    )

    assert (failure.crash_class.cause, failure.crash_class.site) == ("record.yaml_invalid", "record.read")


def test_a_failure_with_no_exception_and_no_finding_code_takes_its_case_id() -> None:
    failure = a_failure(oracle="O6", exception_type=None, frames=(), tool="flow.impact")
    other_case = a_failure(oracle="O6", exception_type=None, frames=(), tool="flow.impact", case_id="F1-0002")

    assert failure.crash_class.cause == "F2-part-yaml-0007"
    assert failure.crash_class.digest != other_case.crash_class.digest


def test_a_failure_that_does_not_recur_in_10_reruns_keeps_its_severity(tmp_path: Path) -> None:
    attempts: list[int] = []

    def replay() -> bool:
        attempts.append(1)
        return False

    reruns = rerun(replay)
    classes = CrashClasses()
    failure = a_failure(oracle="O7", severity="P0")
    classes.add(failure, reruns)

    assert (reruns.count, reruns.reproduced, len(attempts)) == (10, False, 10)
    assert classes.severity(failure.crash_class.digest) == "P0"
    document = json.loads(classes.write(tmp_path)[0].read_text())
    assert document["severity"] == "P0"
    assert document["reproducers"][0]["reruns"] == {"count": 10, "reproduced": False}


def test_a_rerun_stops_at_the_first_reproduction() -> None:
    results = iter([False, False, True])

    assert rerun(lambda: next(results)).count == 3


def test_a_class_a_second_cell_reaches_adds_its_reproducer_to_the_file_the_first_wrote(
    tmp_path: Path,
) -> None:
    first, second = CrashClasses(), CrashClasses()
    first.add(a_failure())
    second.add(a_failure(case_id="F2-requirements-0003", input={"document": "x"}, seed=3, severity="P0"))

    (path,) = first.write(tmp_path)
    assert second.write(tmp_path) == [path]

    document = json.loads(path.read_text())
    assert [item["case_id"] for item in document["reproducers"]] == [
        "F2-part-yaml-0007",
        "F2-requirements-0003",
    ]
    assert document["severity"] == "P0"
