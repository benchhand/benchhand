# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``probe`` subcommand of the kernel providers, on the kernel of this suite's environment (bead bhn-sdf1k): the
report names the kernel, its OCP and, for kernel-build123d, what the manifest pins beyond it, and finds a box that the
kernel builds, exports and reads back. A need that isn't importable is ``missing`` and named, and the verdict is never
``ready`` with it."""

from __future__ import annotations

import importlib
import math
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.schema_ids import contract_id
from benchhand_kernel import probe as kernel_probe
from benchhand_kernel.provider import installed_kernel, provider_name
from benchhand_provider import probe as reporting

REPORT = contract_id("provider/probe.schema.json")


def report_of(tmp_path: Path) -> dict[str, Any]:
    kernel = installed_kernel()
    needs, findings = kernel_probe.checked(kernel, tmp_path)
    result = reporting.probe_result(provider_name(kernel), needs, findings)
    assert isinstance(result.output, dict)
    return result.output


def test_the_environments_kernel_is_ready_with_its_version_and_a_box_that_reads_back(tmp_path: Path) -> None:
    report = report_of(tmp_path)
    kernel = installed_kernel()
    needs = {need["name"]: need for need in report["needs"]}

    assert violations(REPORT, report) == []
    assert (report["provider"], report["verdict"], report["findings"]) == (
        f"kernel-{kernel.name.value}",
        "ready",
        [],
    )
    assert needs[f"python-module:{kernel.name.value}"]["version"] == kernel.version
    assert needs[kernel_probe.ROUND_TRIP]["state"] == "found"
    assert all(need["state"] == "found" for need in report["needs"])
    assert list(tmp_path.iterdir()) == []  # the box's STEP is gone with its scratch folder


def test_a_kernel_that_cant_import_its_ocp_is_missing_and_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = importlib.import_module

    def import_module(name: str, package: str | None = None) -> Any:
        if name == "OCP":
            raise ImportError(name)
        return real(name, package)

    monkeypatch.setattr(reporting.importlib, "import_module", import_module)
    report = report_of(tmp_path)

    assert report["verdict"] == "missing"
    assert [need["name"] for need in report["needs"] if need["state"] == "missing"] == ["python-module:OCP"]
    assert [finding["code"] for finding in report["findings"]] == ["kernel.ocp_missing"]


@pytest.mark.parametrize("volume", [1.0, math.nan, math.inf])
def test_a_box_that_comes_back_with_another_or_no_finite_volume_is_a_failed_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, volume: float
) -> None:
    """A ``NaN`` compares false with every bound, so a readback that gives one must still fail (PR #1816 review r1)."""
    monkeypatch.setattr(kernel_probe, "_box_volume", lambda _name, _target: volume)
    report = report_of(tmp_path)

    assert report["verdict"] == "missing"
    assert [need["name"] for need in report["needs"] if need["state"] == "missing"] == [
        kernel_probe.ROUND_TRIP
    ]
    assert [finding["code"] for finding in report["findings"]] == ["kernel.round_trip_failed"]
