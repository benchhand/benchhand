# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD selection status and the host's downgrade (spec 010, FR-052; spec 015, FR-052).

A provider process started under a selection that isn't ``supported`` or ``deprecated`` gives UNKNOWN for every
verdict, whatever the job did. A missing or unrecognised status counts as unlisted. The provider only reports."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_core.providers import call_hook, start_provider
from benchhand_core.providers.calls import UNLISTED_REASON, HookOutcome
from benchhand_core.providers.connection import Connection, HookRequest
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.environments.freecad import FreeCADInterpreter

SYNTHETIC = Path(__file__).resolve().parent.parent / "fixtures" / "synthetic_provider.py"
WAIT_SECONDS = 15.0
INTERPRETER = Path("/opt/freecad/bin/python")


def manifest(kind: str, hook_id: str) -> ProviderManifest:
    return ProviderManifest.model_validate(
        {
            "name": "synthetic",
            "version": "1.0.0",
            "protocol": {"min": 1, "max": 1},
            "kinds": [kind],
            "hooks": [{"kind": kind, "id": hook_id}],
            "command": ["python", "synthetic_provider.py"],
            "environment": {"kind": "system"},
            "needs": {"freecad": False, "chromium": False, "network": False},
        }
    )


@pytest.fixture
def started(tmp_path: Path) -> Iterator[Any]:
    """Start the synthetic provider under a selection, through `start_provider`; closed at the end."""
    made: list[Connection] = []

    def start(
        selection: FreeCADInterpreter | None, kind: str = "kernel", hook_id: str = "build", **config: Any
    ) -> Connection:
        config = {"log": str(tmp_path / "received.log"), **config}
        if kind == "cli":
            config["reply"] = {"hooks": [{"kind": "cli", "id": "run"}]}
        connection = start_provider(
            manifest(kind, hook_id),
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


def unknown_by_the_host(outcome: HookOutcome) -> None:
    assert (outcome.coverage, outcome.reason, outcome.failure) == ("unknown", UNLISTED_REASON, None)
    assert outcome.result is not None
    assert outcome.result["coverage"] == {"status": "unknown", "reason": UNLISTED_REASON}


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
    connection = started(None)
    outcome = call_hook([connection], build(tmp_path)).result(timeout=WAIT_SECONDS)
    assert (outcome.coverage, outcome.reason) == ("pass", None)
