# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand doctor --json`` reports each provider's manifest, environment state and needs, and starts no provider
(spec 010, FR-045 and quickstart section 11; spec 009, FR-019; bead bhn-nbvvh), on a project with the built-in
providers installed."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import benchhand_core.providers.builtin as builtin_providers
import pytest
from benchhand.cli import main
from benchhand_core.jobs.process import SupervisedProcess
from benchhand_core.providers.environments import builder as builder_module
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.lock import parse_resolved_set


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
    work.mkdir(parents=True, exist_ok=True)
    (work / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")
    monkeypatch.chdir(work)
    with pytest.raises(SystemExit):
        main(["doctor", "--json"])
    payload: dict[str, Any] = json.loads(capsys.readouterr().out)["payload"]
    return payload


def _check_name(provider: str) -> str:
    """A provider's name as the doctor spells it in a check id."""
    return provider.replace("-", "_")


def _checks(report: dict[str, Any], prefix: str) -> dict[str, dict[str, Any]]:
    return {check["id"]: check for check in report["checks"] if check["id"].startswith(prefix)}


def _facts(check: dict[str, Any]) -> dict[str, str]:
    return {fact["name"]: fact["value"] for fact in check["facts"]}


def test_doctor_json_lists_the_manifest_of_each_built_in_provider_with_its_needs(
    report: dict[str, Any],
) -> None:
    manifests = _checks(report, "provider.manifest.")
    assert list(manifests) == [
        *(f"provider.manifest.{_check_name(name)}" for name in sorted(builtin_providers.SHIPPED)),
        "provider.manifest.kernel_build123d",
        "provider.manifest.kernel_cadquery",
    ]
    for kernel in ("kernel_build123d", "kernel_cadquery"):
        check = manifests[f"provider.manifest.{kernel}"]
        assert (check["status"], _facts(check)) == (
            "pass",
            {
                "version": "0.0.0",
                "source": "entry-point",
                "kinds": "kernel, cli",
                "hooks": "kernel/build, kernel/export, kernel/inspect, cli/run",
                "needs": "none",
            },
        )
    for name in ("solver_calculix", "topopt_scikit"):
        assert (
            manifests[f"provider.manifest.{name}"]["status"],
            _facts(manifests[f"provider.manifest.{name}"])["source"],
        ) == ("pass", "builtin")
    check = manifests["provider.manifest.freecad"]
    assert check["title"] == "freecad manifest"
    assert check["status"] == "pass"
    facts = _facts(check)
    assert facts["source"] == "builtin"
    assert facts["version"] == "0.0.0"
    assert facts["kinds"] == "cli, cad-app"
    assert facts["hooks"] == "cli/run, cad-app/document-export"
    assert facts["needs"] == "freecad"
    sheet = manifests["provider.manifest.sheet_flatmat"]
    assert (sheet["title"], sheet["status"]) == ("sheet-flatmat manifest", "pass")
    assert _facts(sheet) == {
        "version": "1.1.0",
        "source": "builtin",
        "kinds": "cad-app, cli",
        "hooks": "cad-app/unfold, cli/run",
        "needs": "none",
    }


def test_doctor_json_lists_the_environment_state_of_each_built_in_provider(report: dict[str, Any]) -> None:
    environments = _checks(report, "provider.environment.")
    assert list(environments) == [
        *(f"provider.environment.{_check_name(name)}" for name in sorted(builtin_providers.SHIPPED)),
        "provider.environment.kernel_build123d",
        "provider.environment.kernel_cadquery",
    ]
    for kernel in ("kernel_build123d", "kernel_cadquery"):
        check = environments[f"provider.environment.{kernel}"]
        assert (check["status"], _facts(check)) == (  # a fresh cache records no built environment
            "fail",
            {"warm_up": "missing", "availability": "unavailable", "recorded": "absent"},
        )
    check = environments["provider.environment.freecad"]
    assert check["title"] == "freecad environment"
    assert check["status"] == "skip"
    assert check["reason"] == "A freecad provider has no environment to build."
    sheet = environments["provider.environment.sheet_flatmat"]
    assert (sheet["title"], sheet["status"]) == ("sheet-flatmat environment", "fail")
    assert _facts(sheet) == {"warm_up": "missing", "availability": "unavailable", "recorded": "absent"}


def test_the_sheet_flatmat_built_in_lock_is_exact_hashed_pins_with_benchhands_own_three_unpublished() -> None:
    """C-15: the lock the host builds the environment from holds no source path, only exact pins with hashes, and
    pins benchhand's own three distributions at the empty file's sha256 until a release stamps them."""
    lock = Path(builtin_providers.__file__).parent / "sheet-flatmat" / "requirements.txt"
    resolved = parse_resolved_set(lock.read_text(encoding="utf-8"), default_index="https://pypi.org/simple")
    assert all(entry.version and entry.sha256 for entry in resolved)
    own = {
        (entry.name, entry.version, entry.sha256) for entry in resolved if entry.name.startswith("benchhand-")
    }
    empty = (hashlib.sha256(b"").hexdigest(),)
    assert own == {
        ("benchhand-contracts", "0.0.0", empty),
        ("benchhand-flatmat", "1.1.0", empty),
        ("benchhand-provider", "0.0.0", empty),
    }
    assert ("flatmat", "0.2.1") in {(entry.name, entry.version) for entry in resolved}


def test_doctor_json_starts_no_provider_process_and_builds_no_environment(
    report: dict[str, Any], started: list[str]
) -> None:
    ids = {check["id"] for check in report["checks"]}
    assert {"provider.manifest.freecad", "provider.manifest.sheet_flatmat"} <= ids
    assert started == []
