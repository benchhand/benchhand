# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD probe's verdict, without FreeCAD (spec 015, FR-037, FR-057; bead bhn-3ed7c).

The job runner is replaced by a function that gives the result a FreeCAD job would, so each case is one outcome of the
job and one selection the host could hand over: what the probe must never do is pass on a module that failed to import,
a round trip that failed, a job that gave no result, a version the list doesn't hold, or a selection nobody described.
``test_probe_freecad.py`` runs the job under the real FreeCAD.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from benchhand_cad_app_freecad import probe as probe_module
from benchhand_cad_app_freecad.hooks.probe_job import MODULES
from benchhand_cad_app_freecad.probe import NO_ENVIRONMENT, PLACE_VARIABLE, STATUS_VARIABLE, probe
from benchhand_contracts import violations
from benchhand_contracts.models.provider.freecad_job_schema import JobResult
from benchhand_contracts.models.provider.protocol_schema import CliRunParams, HookResultBase, Status
from benchhand_contracts.schema_ids import contract_id
from benchhand_provider import Context
from benchhand_provider.context import Request

REPORT = contract_id("env/freecad-probe.schema.json")
RUN_ID = "run-1"
GOOD: dict[str, Any] = {
    "version": "1.1.4",
    "python": "3.11.13",
    "modules": dict.fromkeys(MODULES, True),
    "roundTrip": {"ok": True, "detail": "saved, closed, opened again and read back"},
}
SELECTION = {
    "FREECADCMD": "/opt/freecad/bin/freecadcmd",
    PLACE_VARIABLE: "path",
    STATUS_VARIABLE: "supported",
}


def ok(output: dict[str, Any]) -> JobResult:
    return JobResult.model_validate(
        {
            "run_id": RUN_ID,
            "status": "ok",
            "result": {"coverage": {"status": "pass"}, "artifacts": [], "output": output},
        }
    )


def failed() -> JobResult:
    finding = {"code": "freecad.job_result_invalid", "severity": "error", "message": "the job crashed"}
    return JobResult.model_validate({"run_id": RUN_ID, "status": "failed", "finding": finding})


def run(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    job: JobResult,
    environ: dict[str, str] | None = None,
    *,
    environment: bool = True,
) -> HookResultBase:
    """The probe's answer when the job gives ``job`` under ``environ``'s selection."""
    monkeypatch.setattr(probe_module, "run_job", lambda *_args: job)
    params = CliRunParams.model_validate(
        {"projectRoot": str(tmp_path), "outDir": str(tmp_path), "input": {"command": "probe", "args": []}}
    )
    ctx = Context(Request(1, tmp_path, frozenset(), threading.Event()), lambda _method, _params: None)
    return probe(tmp_path if environment else None, SELECTION if environ is None else environ)(params, ctx)


def report_of(answer: HookResultBase) -> dict[str, Any]:
    assert isinstance(answer.output, dict)
    assert violations(REPORT, answer.output) == []
    return answer.output


def test_a_clean_job_under_a_supported_version_is_supported_and_passes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    answer = run(monkeypatch, tmp_path, ok(GOOD))
    report = report_of(answer)

    assert answer.coverage.status is Status.pass_
    assert (report["verdict"], report["version"], report["python"], report["found_via"]) == (
        "supported",
        "1.1.4",
        "3.11.13",
        "path",
    )
    assert report["executable"] == "/opt/freecad/bin/freecadcmd"
    assert report["round_trip"] is True
    assert all(report["modules"].values())


def test_a_deprecated_version_that_passes_everything_is_deprecated_with_its_fix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    answer = run(monkeypatch, tmp_path, ok(GOOD), SELECTION | {STATUS_VARIABLE: "deprecated"})
    report = report_of(answer)

    assert (answer.coverage.status, report["verdict"]) == (Status.pass_, "deprecated")
    assert "deprecated" in report["fix"]


@pytest.mark.parametrize("module", MODULES)
def test_a_module_that_fails_to_import_is_unsupported_and_named(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, module: str
) -> None:
    output = GOOD | {"modules": GOOD["modules"] | {module: False}}
    answer = run(monkeypatch, tmp_path, ok(output))
    report = report_of(answer)

    assert answer.coverage.status is Status.fail
    assert report["verdict"] == "unsupported"
    assert report["modules"][module] is False
    assert {"name": "missing_modules", "value": module} in report["facts"]
    assert module in report["fix"]


def test_a_module_the_job_didnt_report_counts_as_not_imported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    modules = {name: True for name in MODULES if name != "Assembly"}
    report = report_of(run(monkeypatch, tmp_path, ok(GOOD | {"modules": modules})))

    assert (report["verdict"], report["modules"]["Assembly"]) == ("unsupported", False)


def test_a_failed_round_trip_is_unsupported_and_says_why(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    output = GOOD | {"roundTrip": {"ok": False, "detail": "the solid's volume came back as 0"}}
    answer = run(monkeypatch, tmp_path, ok(output))
    report = report_of(answer)

    assert (answer.coverage.status, report["verdict"], report["round_trip"]) == (
        Status.fail,
        "unsupported",
        False,
    )
    assert {"name": "round_trip", "value": "the solid's volume came back as 0"} in report["facts"]


def test_a_job_with_no_result_is_unsupported_never_supported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    answer = run(monkeypatch, tmp_path, failed())
    report = report_of(answer)

    assert (answer.coverage.status, report["verdict"]) == (Status.fail, "unsupported")
    assert "modules" not in report
    assert any("the job crashed" in fact["value"] for fact in report["facts"])


@pytest.mark.parametrize("status", ["unlisted", "candidate", "nonsense", None])
def test_a_version_the_list_doesnt_hold_is_unknown_whatever_the_job_found(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, status: str | None
) -> None:
    selection = {key: value for key, value in SELECTION.items() if key != STATUS_VARIABLE}
    answer = run(
        monkeypatch, tmp_path, ok(GOOD), selection | ({} if status is None else {STATUS_VARIABLE: status})
    )
    report = report_of(answer)

    assert (answer.coverage.status, report["verdict"], report["version_status"]) == (
        Status.unknown,
        "unknown",
        "unlisted",
    )


@pytest.mark.parametrize("missing", ["FREECADCMD", PLACE_VARIABLE])
def test_a_selection_the_host_didnt_describe_gives_no_report_and_no_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, missing: str
) -> None:
    answer = run(monkeypatch, tmp_path, ok(GOOD), {k: v for k, v in SELECTION.items() if k != missing})

    assert answer.coverage.status is Status.unknown
    assert missing in (answer.coverage.reason or "")
    assert answer.output is None


def test_no_built_environment_gives_no_report_and_no_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    answer = run(monkeypatch, tmp_path, ok(GOOD), environment=False)

    assert (answer.coverage.status, answer.coverage.reason, answer.output) == (
        Status.unknown,
        NO_ENVIRONMENT,
        None,
    )


def test_the_location_under_the_home_folder_is_shown_as_a_tilde(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    executable = str(Path.home() / ".local" / "bin" / "freecadcmd")
    report = report_of(run(monkeypatch, tmp_path, ok(GOOD), SELECTION | {"FREECADCMD": executable}))

    assert {"name": "location", "value": "~/.local/bin/freecadcmd"} in report["facts"]
