# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD selection status and the host's downgrade (spec 010, FR-077; spec 015, FR-052).

A ``freecad`` provider process started under a selection that isn't ``supported`` or ``deprecated`` gives UNKNOWN
for every verdict, whatever the job did, with the finding ``provider.freecad_unlisted``. A missing or unrecognised
status counts as unlisted. The manifest's environment kind says whether a provider is a FreeCAD one: a ``freecad``
start without a selection is refused, and a ``system`` provider keeps its verdicts. The provider only reports."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_core import codes
from benchhand_core.providers import call_hook, start_provider
from benchhand_core.providers.calls import UNLISTED_REASON, HookOutcome, PendingCall, unlisted
from benchhand_core.providers.connection import Connection, HookRequest
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.environments.freecad import FreeCADInterpreter
from benchhand_core.providers.jobs import ProviderRequestWork

SYNTHETIC = Path(__file__).resolve().parent.parent / "fixtures" / "synthetic_provider.py"
WAIT_SECONDS = 15.0
INTERPRETER = Path("/opt/freecad/bin/python")


UNLISTED_CODE = "provider.freecad_unlisted"


def manifest(kind: str, hook_id: str, environment: str = "freecad") -> ProviderManifest:
    return ProviderManifest.model_validate(
        {
            "name": "synthetic",
            "version": "1.0.0",
            "protocol": {"min": 1, "max": 1},
            "kinds": [kind],
            "hooks": [{"kind": kind, "id": hook_id}],
            "command": ["python", "synthetic_provider.py"],
            "environment": {"kind": environment},
            "needs": {"freecad": environment == "freecad", "chromium": False, "network": False},
        }
    )


@pytest.fixture
def started(tmp_path: Path) -> Iterator[Any]:
    """Start the synthetic provider under a selection, through `start_provider`; closed at the end."""
    made: list[Connection] = []

    def start(  # noqa: PLR0913 - the test's knobs, each with its default
        selection: FreeCADInterpreter | None,
        kind: str = "kernel",
        hook_id: str = "build",
        environment: str = "freecad",
        **config: Any,
    ) -> Connection:
        needs = {"freecad": environment == "freecad", "chromium": False, "network": False}
        config = {"log": str(tmp_path / "received.log"), **config}
        reply: dict[str, Any] = {"needs": needs}
        if kind == "cli":
            reply["hooks"] = [{"kind": "cli", "id": "run"}]
        config["reply"] = reply
        connection = start_provider(
            manifest(kind, hook_id, environment),
            [sys.executable, str(SYNTHETIC), json.dumps(config)],
            project_root=tmp_path,
            selection=selection,
        )
        assert not isinstance(connection, ProviderFailure), connection
        made.append(connection)
        return connection

    yield start
    for each in made:
        with suppress(Exception):
            each.close()


def build(tmp_path: Path) -> HookRequest:
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    return HookRequest("kernel", "build", {"projectRoot": str(tmp_path), "outDir": str(out), "input": {}})


def probe(tmp_path: Path) -> HookRequest:
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    params = {"projectRoot": str(tmp_path), "outDir": str(out), "input": {"command": "probe", "args": []}}
    return HookRequest("cli", "run", params)


def finding_codes(outcome: HookOutcome) -> list[str]:
    return [each.code for each in outcome.findings]


def unknown_by_the_host(outcome: HookOutcome) -> None:
    assert (outcome.coverage, outcome.reason, outcome.failure) == ("unknown", UNLISTED_REASON, None)
    assert outcome.result is not None
    assert outcome.result["coverage"] == {"status": "unknown", "reason": UNLISTED_REASON}
    assert finding_codes(outcome) == [UNLISTED_CODE]
    assert not outcome.findings[0].infrastructure


def test_selection_unlisted_with_a_successful_job_is_unknown_on_the_hook_result(
    started: Any, tmp_path: Path
) -> None:
    connection = started(FreeCADInterpreter(INTERPRETER, "unlisted"))
    outcome = call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS)
    unknown_by_the_host(outcome)


def test_selection_unlisted_with_a_successful_job_is_unknown_on_the_probe(
    started: Any, tmp_path: Path
) -> None:
    connection = started(FreeCADInterpreter(INTERPRETER, "unlisted"), "cli", "run")
    outcome = call_hook([connection], probe(tmp_path)).result(timeout=WAIT_SECONDS)
    unknown_by_the_host(outcome)


SUPPORTED_REPORT = {"verdict": "supported", "version": "1.0.2", "version_status": "unlisted"}


def test_selection_unlisted_turns_the_probe_reports_verdict_unknown_with_its_coverage(
    started: Any, tmp_path: Path
) -> None:
    connection = started(
        FreeCADInterpreter(INTERPRETER, "unlisted"), "cli", "run", hook_output=SUPPORTED_REPORT
    )
    outcome = call_hook([connection], probe(tmp_path)).result(timeout=WAIT_SECONDS)
    unknown_by_the_host(outcome)
    assert outcome.result is not None
    assert outcome.result["output"]["verdict"] == "unknown"
    assert outcome.result["output"]["version"] == "1.0.2"


def test_selection_unlisted_turns_a_supported_verdict_unknown_under_a_providers_own_unknown(
    started: Any, tmp_path: Path
) -> None:
    config = {
        "result": {"coverage": {"status": "unknown", "reason": "no mesh"}},
        "hook_output": SUPPORTED_REPORT,
    }
    connection = started(FreeCADInterpreter(INTERPRETER, "unlisted"), "cli", "run", **config)
    outcome = call_hook([connection], probe(tmp_path)).result(timeout=WAIT_SECONDS)
    assert (outcome.coverage, outcome.reason, outcome.failure) == ("unknown", "no mesh", None)
    assert outcome.result is not None
    assert outcome.result["output"]["verdict"] == "unknown"
    assert finding_codes(outcome) == [UNLISTED_CODE]


@pytest.mark.parametrize("status", ["supported", "deprecated"])
def test_selection_listed_keeps_the_probe_reports_verdict(started: Any, tmp_path: Path, status: str) -> None:
    connection = started(FreeCADInterpreter(INTERPRETER, status), "cli", "run", hook_output=SUPPORTED_REPORT)
    outcome = call_hook([connection], probe(tmp_path)).result(timeout=WAIT_SECONDS)
    assert (outcome.coverage, finding_codes(outcome)) == ("pass", [])
    assert outcome.result is not None
    assert outcome.result["output"]["verdict"] == "supported"


def test_selection_unlisted_finding_is_registered_and_not_infrastructure() -> None:
    assert UNLISTED_CODE in codes.CODES
    assert not UNLISTED_CODE.startswith("infra.")


def test_selection_unlisted_finding_leaves_the_provider_job_a_success(started: Any, tmp_path: Path) -> None:
    """The finding rides with the answer: the job's output holds it, and its exit status stays 0."""
    connection = started(FreeCADInterpreter(INTERPRETER, "unlisted"))
    outcome = call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS)
    output = tmp_path / "job.json"
    work = ProviderRequestWork(connection.identity, "synthetic", Released(), output)  # type: ignore[arg-type]
    work.follow(PendingCall(outcome=outcome))  # type: ignore[arg-type]
    assert work.terminate(0) == 0
    written = json.loads(output.read_text())
    assert written["coverage"] == "unknown"
    assert [each["code"] for each in written["findings"]] == [UNLISTED_CODE]
    assert "failure" not in written


class Released:
    """A lease the job releases when its answer is kept."""

    def release(self) -> None:
        pass


def test_selection_reason_says_the_status_is_unknown_and_claims_no_flag() -> None:
    assert "isn't known to be supported or deprecated" in UNLISTED_REASON
    assert "--allow-unsupported" not in UNLISTED_REASON


def test_selection_unlisted_turns_a_failing_verdict_into_unknown_too(started: Any, tmp_path: Path) -> None:
    config = {"result": {"coverage": {"status": "fail", "reason": "thin"}}}
    connection = started(FreeCADInterpreter(INTERPRETER, "unlisted"), **config)
    unknown_by_the_host(call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS))


@pytest.mark.parametrize("status", [None, "", "removed", "Supported", "supported "])
def test_selection_missing_or_unrecognised_status_is_unknown(
    started: Any, tmp_path: Path, status: str | None
) -> None:
    connection = started(FreeCADInterpreter(INTERPRETER, status))
    unknown_by_the_host(call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS))


def test_selection_without_a_status_argument_is_unknown(started: Any, tmp_path: Path) -> None:
    connection = started(FreeCADInterpreter(INTERPRETER))
    unknown_by_the_host(call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS))


@pytest.mark.parametrize("status", ["supported", "deprecated"])
def test_selection_listed_keeps_the_providers_verdict(started: Any, tmp_path: Path, status: str) -> None:
    passing = started(FreeCADInterpreter(INTERPRETER, status))
    outcome = call_hook([passing], build(tmp_path)).result(timeout=WAIT_SECONDS)
    assert (outcome.coverage, outcome.reason) == ("pass", None)
    assert outcome.result is not None
    assert outcome.result["coverage"] == {"status": "pass"}


@pytest.mark.parametrize("status", ["supported", "deprecated"])
def test_selection_listed_keeps_a_failing_verdict_and_its_reason(
    started: Any, tmp_path: Path, status: str
) -> None:
    config = {"result": {"coverage": {"status": "fail", "reason": "thin"}}}
    connection = started(FreeCADInterpreter(INTERPRETER, status), **config)
    outcome = call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS)
    assert (outcome.coverage, outcome.reason) == ("fail", "thin")


def test_selection_unlisted_keeps_the_providers_own_reason_for_an_unknown(
    started: Any, tmp_path: Path
) -> None:
    config = {"result": {"coverage": {"status": "unknown", "reason": "no mesh for this part"}}}
    connection = started(FreeCADInterpreter(INTERPRETER, "unlisted"), **config)
    outcome = call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS)
    assert (outcome.coverage, outcome.reason) == ("unknown", "no mesh for this part")


def test_selection_a_provider_that_isnt_freecad_is_not_downgraded(started: Any, tmp_path: Path) -> None:
    connection = started(None, environment="system")
    outcome = call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS)
    assert (outcome.coverage, outcome.reason, finding_codes(outcome)) == ("pass", None, [])


def test_selection_given_to_a_system_provider_leaves_its_verdicts(started: Any, tmp_path: Path) -> None:
    """A selection is no proof of FreeCAD: a ``system`` provider given an unlisted one keeps its pass."""
    connection = started(FreeCADInterpreter(INTERPRETER, "unlisted"), environment="system")
    outcome = call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS)
    assert (outcome.coverage, outcome.reason, finding_codes(outcome)) == ("pass", None, [])


def test_selection_a_freecad_start_without_one_is_refused_with_nothing_spawned(tmp_path: Path) -> None:
    spawned: list[object] = []
    marker = tmp_path / "received.log"
    failure = start_provider(
        manifest("kernel", "build"),
        [sys.executable, str(SYNTHETIC), json.dumps({"log": str(marker)})],
        project_root=tmp_path,
        on_spawn=spawned.append,
    )
    assert isinstance(failure, ProviderFailure)
    assert (failure.code, failure.infrastructure) == ("infra.provider.environment_failed", True)
    assert failure.code in codes.CODES
    assert (spawned, marker.exists()) == ([], False)


@pytest.mark.parametrize(
    ("kind", "selection", "expected"),
    [
        ("freecad", None, True),
        ("freecad", FreeCADInterpreter(INTERPRETER, "unlisted"), True),
        ("freecad", FreeCADInterpreter(INTERPRETER, "supported"), False),
        ("system", None, False),
        ("system", FreeCADInterpreter(INTERPRETER, "unlisted"), False),
        ("uv", FreeCADInterpreter(INTERPRETER), False),
    ],
)
def test_selection_the_manifests_kind_decides_whether_a_process_is_unlisted(
    kind: str, selection: FreeCADInterpreter | None, expected: bool
) -> None:
    """A missing selection never means "not FreeCAD": a ``freecad`` process without one is unlisted."""
    assert unlisted(kind, selection) is expected


def test_selection_listed_carries_its_place_and_version_on_the_process(started: Any, tmp_path: Path) -> None:
    """A supported selection keeps the place and version the locator read, beside the status, per process."""
    connection = started(FreeCADInterpreter(INTERPRETER, "supported", "managed", "1.1.4"))
    selection = connection.selection
    assert selection is not None
    assert (selection.path, selection.status, selection.place, selection.version) == (
        INTERPRETER,
        "supported",
        "managed",
        "1.1.4",
    )
    outcome = call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS)
    assert (outcome.coverage, finding_codes(outcome)) == ("pass", [])


def test_selection_unlisted_carries_its_place_and_version_and_is_still_unknown(
    started: Any, tmp_path: Path
) -> None:
    connection = started(FreeCADInterpreter(INTERPRETER, "unlisted", "path", "1.0.9"))
    selection = connection.selection
    assert selection is not None
    assert (selection.status, selection.place, selection.version) == ("unlisted", "path", "1.0.9")
    unknown_by_the_host(call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS))


def test_selection_missing_place_and_version_stay_none_and_the_selection_is_unknown(
    started: Any, tmp_path: Path
) -> None:
    """An unreadable version isn't guessed: it stays None, and a selection without a status is unlisted."""
    connection = started(FreeCADInterpreter(INTERPRETER))
    selection = connection.selection
    assert selection is not None
    assert (selection.status, selection.place, selection.version) == (None, None, None)
    unknown_by_the_host(call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS))
