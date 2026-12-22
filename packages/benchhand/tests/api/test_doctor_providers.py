# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand doctor --json`` reports each provider's manifest, environment state and needs, and starts no provider
(spec 010, FR-045 and quickstart section 11; spec 009, FR-019; bead bhn-nbvvh), on a project with the built-in
providers installed."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from benchhand.cli import main
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.providers.environments import builder as builder_module
from benchhand_core.providers.environments.builder import EnvironmentBuilder


@pytest.fixture
def edge_environ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mapping[str, str]:
    """A PATH with a ``uv`` of the test's own."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text('#!/bin/sh\necho "uv 0.9.7"\n', encoding="utf-8")
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    return {"PATH": str(bin_dir), "HOME": str(tmp_path)}


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the run started: a provider process, an environment build or a pinned-file download."""
    seen: list[str] = []

    def spawned(*_args: Any, **_kwargs: Any) -> None:
        seen.append("process")
        raise AssertionError("a provider process was started")

    def built(*_args: Any, **_kwargs: Any) -> None:
        seen.append("build")
        raise AssertionError("an environment was built or downloaded")

    monkeypatch.setattr(SupervisedProcess, "__init__", spawned)
    for method in ("build", "resolve", "build_resolved"):
        monkeypatch.setattr(EnvironmentBuilder, method, built)
    monkeypatch.setattr(builder_module, "download_pinned", built)
    return seen


@pytest.fixture
def report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], started: list[str]
) -> dict[str, Any]:
    """The payload of ``benchhand doctor --json`` in a project, with nothing allowed to start."""
    work = tmp_path / "work"
    (work / "design").mkdir(parents=True)
    monkeypatch.chdir(work)
    with pytest.raises(SystemExit):
        main(["doctor", "--json"])
    payload: dict[str, Any] = json.loads(capsys.readouterr().out)["payload"]
    return payload


def _checks(report: dict[str, Any], prefix: str) -> dict[str, dict[str, Any]]:
    return {check["id"]: check for check in report["checks"] if check["id"].startswith(prefix)}


def _facts(check: dict[str, Any]) -> dict[str, str]:
    return {fact["name"]: fact["value"] for fact in check["facts"]}


def test_doctor_json_lists_the_manifest_of_each_built_in_provider_with_its_needs(
    report: dict[str, Any],
) -> None:
    manifests = _checks(report, "provider.manifest.")
    assert list(manifests) == ["provider.manifest.freecad"]
    check = manifests["provider.manifest.freecad"]
    assert check["title"] == "freecad manifest"
    assert check["status"] == "pass"
    facts = _facts(check)
    assert facts["source"] == "builtin"
    assert facts["version"] == "0.0.0"
    assert facts["kinds"] == "cli, cad-app"
    assert facts["hooks"] == "cli/run, cad-app/document-export"
    assert facts["needs"] == "freecad"


def test_doctor_json_lists_the_environment_state_of_each_built_in_provider(report: dict[str, Any]) -> None:
    environments = _checks(report, "provider.environment.")
    assert list(environments) == ["provider.environment.freecad"]
    check = environments["provider.environment.freecad"]
    assert check["title"] == "freecad environment"
    assert check["status"] == "skip"
    assert check["reason"] == "A freecad provider has no environment to build."


def test_doctor_json_starts_no_provider_process_and_builds_no_environment(
    report: dict[str, Any], started: list[str]
) -> None:
    assert "provider.manifest.freecad" in {check["id"] for check in report["checks"]}
    assert started == []
