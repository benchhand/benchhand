# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel providers' hooks, driven over the protocol by the conformance kit (spec 016, FR-004 to FR-007).

These run in the workspace environment, which holds no kernel. The provider names its kernel from the installed
distribution's metadata and never imports it to do so, so each test gives the provider's interpreter a folder on
``PYTHONPATH`` that holds only that distribution's metadata: the provider then reads a kernel and version as it does
in its real environment, where ``just kernel-conformance`` runs the same smoke cases.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from benchhand_provider.conformance import load_inputs, load_manifest, run_conformance
from benchhand_provider.conformance.cases import Kit
from benchhand_provider.conformance.session import provider_environment

MANIFESTS = Path(__file__).resolve().parents[2] / "manifests"
INPUTS = MANIFESTS / "conformance-inputs.json"
COMMAND = [sys.executable, "-m", "benchhand_kernel"]
PROVIDERS = [("kernel-cadquery", "cadquery", "2.8.0"), ("kernel-build123d", "build123d", "0.13.0")]


def _kernel_metadata(folder: Path, *kernels: tuple[str, str]) -> Path:
    """A folder holding the installed metadata, and nothing else, of each ``(name, version)``."""
    for name, version in kernels:
        info = folder / f"{name}-{version}.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    return folder


@pytest.fixture
def cadquery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTHONPATH", str(_kernel_metadata(tmp_path / "site", ("cadquery", "2.8.0"))))


def _kit(tmp_path: Path, provider: str, inputs: dict[str, Any] | None = None) -> Kit:
    return Kit(
        command=COMMAND,
        scratch=tmp_path / "kit",
        env=provider_environment(["PYTHONPATH"]),
        manifest=load_manifest(MANIFESTS / f"{provider}.toml"),
        inputs=load_inputs(INPUTS) if inputs is None else inputs,
    )


@pytest.mark.parametrize(("provider", "kernel", "version"), PROVIDERS)
def test_the_kit_smoke_cases_pass_against_each_provider_from_its_manifest_and_inputs(
    provider: str, kernel: str, version: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(_kernel_metadata(tmp_path / "site", (kernel, version))))
    report = run_conformance(
        COMMAND,
        manifest=load_manifest(MANIFESTS / f"{provider}.toml"),
        inputs=load_inputs(INPUTS),
        only=["initialize", "coverage"],
        pass_env=["PYTHONPATH"],
    )
    assert [(case.name, case.status) for case in report.results] == [
        ("initialize", "pass"),
        ("coverage", "pass"),
    ], report.to_text()
    assert report.exit_code == 0


@pytest.mark.parametrize(("provider", "kernel", "version"), PROVIDERS)
def test_the_provider_declares_the_three_kernel_hooks_and_reports_its_kernel_at_initialize(
    provider: str, kernel: str, version: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONPATH", str(_kernel_metadata(tmp_path / "site", (kernel, version))))
    with _kit(tmp_path, provider).ready() as (_, result):
        pass
    assert (result["provider"]["name"], result["provider"]["version"]) == (provider, "0.0.0")
    assert result["hooks"] == [
        {"kind": "kernel", "id": "build"},
        {"kind": "kernel", "id": "export"},
        {"kind": "kernel", "id": "inspect"},
    ]
    assert result["runtime"] == {"name": kernel, "version": version, "addons": []}
    assert result["needs"] == {"freecad": False, "chromium": False, "network": False}


UNSERVED = [
    ("kernel/build", "call", "the parts stage of kernel/build"),
    ("kernel/build", "outside", "the assemble stage of kernel/build"),
    ("kernel/export", "call", "kernel/export"),
    ("kernel/inspect", "call", "the step_query operation of kernel/inspect"),
    ("kernel/inspect", "outside", "the diff operation of kernel/inspect"),
]


@pytest.mark.usefixtures("cadquery")
@pytest.mark.parametrize(("method", "which", "asked"), UNSERVED)
def test_an_unserved_provider_operation_answers_unknown_with_a_reason_naming_the_kernel_and_its_version(
    method: str, which: str, asked: str, tmp_path: Path
) -> None:
    kit = _kit(tmp_path, "kernel-cadquery")
    with kit.ready() as (session, _):
        reply = kit.checked_call(session, method, kit.hook_params(session, method, which))
    assert reply.message["result"] == {
        "coverage": {
            "status": "unknown",
            "reason": f"kernel-cadquery (cadquery 2.8.0) doesn't serve {asked} yet",
        },
        "artifacts": [],
    }


@pytest.mark.usefixtures("cadquery")
@pytest.mark.parametrize(
    ("method", "bad", "pointer"),
    [
        ("kernel/build", {"stage": "weld"}, "/input"),
        ("kernel/export", {"formats": ["stl"]}, "/input"),
        ("kernel/inspect", {"operation": "measure"}, "/input"),
    ],
)
def test_a_provider_input_that_breaks_its_contract_is_refused_with_invalid_params(
    method: str, bad: dict[str, Any], pointer: str, tmp_path: Path
) -> None:
    kit = _kit(tmp_path, "kernel-cadquery", {method: {"call": bad}})
    with kit.ready() as (session, _):
        reply = kit.checked_call(session, method, kit.hook_params(session, method))
    error = reply.message["error"]
    assert error["data"]["code"] == "invalid-params"
    assert error["data"]["detail"]["pointer"] == pointer


@pytest.mark.parametrize(
    ("kernels", "held"),
    [((), "neither"), ((("cadquery", "2.8.0"), ("build123d", "0.13.0")), "cadquery, build123d")],
)
def test_no_provider_starts_without_exactly_one_kernel_installed(
    kernels: tuple[tuple[str, str], ...], held: str, tmp_path: Path
) -> None:
    site = _kernel_metadata(tmp_path / "site", *kernels)
    done = subprocess.run(
        COMMAND,
        input=b"",
        capture_output=True,
        env={**provider_environment([]), "PYTHONPATH": str(site)},
        timeout=60,
        check=False,
    )
    assert done.returncode == 1
    assert done.stdout == b""
    assert done.stderr.decode().strip() == (
        "benchhand-kernel: a kernel provider's environment holds exactly one of cadquery and build123d, "
        f"this one holds {held}"
    )
