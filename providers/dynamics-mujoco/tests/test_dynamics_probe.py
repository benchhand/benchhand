# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``probe`` subcommand of dynamics-mujoco as the host runs it: ``cli/run`` on the started provider, answered with a
``ProviderProbeReport`` (``provider/probe``), and its verdicts when a need is missing (bead bhn-sdf1k)."""

from __future__ import annotations

import importlib
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.schema_ids import contract_id
from benchhand_dynamics_mujoco import probe as provider_probe
from benchhand_provider import probe as reporting
from benchhand_provider.conformance.cases import Kit

REPORT = contract_id("provider/probe.schema.json")
NAME = "dynamics-mujoco"


def asked(kit: Kit) -> dict[str, Any]:
    """The result of one ``cli/run`` of ``probe`` on a fresh provider."""
    with kit.ready() as (session, _):
        params = kit.hook_params(session, "cli/run")
        params["input"] = {"command": "probe", "args": []}
        return kit.checked_call(session, "cli/run", params).message["result"]


def test_the_started_provider_answers_ready_with_each_need_found(kit: Kit) -> None:
    result = asked(kit)
    report = result["output"]

    assert violations(REPORT, report) == []
    assert result["coverage"] == {"status": "pass"}
    assert (report["provider"], report["verdict"], report["findings"]) == (NAME, "ready", [])
    assert {need["name"] for need in report["needs"]} >= {"python-module:mujoco", "simulation:one-step"}
    assert all(need["state"] == "found" for need in report["needs"])
    assert (
        next(need for need in report["needs"] if need["name"] == "python-module:mujoco")["version"] == "4.2.0"
    )


def broken(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """Make the import of each of ``names`` fail, as a library that isn't installed does."""
    real = importlib.import_module

    def import_module(name: str, package: str | None = None) -> Any:
        if name in names:
            raise ImportError(name)
        return real(name, package)

    monkeypatch.setattr(reporting.importlib, "import_module", import_module)


def test_a_library_that_isnt_importable_is_missing_and_named_never_ready(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    broken(monkeypatch, "mujoco")
    needs, findings = provider_probe.checked()
    result = reporting.probe_result(NAME, needs, findings)

    assert result.coverage.status.value == "fail"
    assert isinstance(result.output, dict)
    assert violations(REPORT, result.output) == []
    assert result.output["verdict"] == "missing"
    assert [need["name"] for need in result.output["needs"] if need["state"] == "missing"] == [
        "python-module:mujoco",
        "simulation:one-step",
    ]
    assert result.output["findings"][0]["code"] == "dynamics.mujoco_missing"
