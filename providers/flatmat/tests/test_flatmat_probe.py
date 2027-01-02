# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``probe`` subcommand of sheet-flatmat as the host runs it: ``cli/run`` on the started provider, answered with a
``ProviderProbeReport`` (``provider/probe``), and its verdicts when a need is missing (bead bhn-sdf1k)."""

from __future__ import annotations

import importlib
from typing import Any

import pytest
from benchhand_contracts import violations
from benchhand_contracts.schema_ids import contract_id
from benchhand_flatmat import probe as provider_probe
from benchhand_provider import probe as reporting
from benchhand_provider.conformance.cases import Kit

REPORT = contract_id("provider/probe.schema.json")
NAME = "sheet-flatmat"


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
    assert {need["name"] for need in report["needs"]} >= {"python-module:flatmat", "flatmat:dxf-export"}
    assert all(need["state"] == "found" for need in report["needs"])
    assert (
        next(need for need in report["needs"] if need["name"] == "python-module:flatmat")["version"]
        == "0.2.1"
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
    broken(monkeypatch, "ezdxf")
    needs, findings = provider_probe.checked()
    result = reporting.probe_result(NAME, needs, findings)

    assert result.coverage.status.value == "fail"
    assert isinstance(result.output, dict)
    assert violations(REPORT, result.output) == []
    assert result.output["verdict"] == "missing"
    assert [need["name"] for need in result.output["needs"] if need["state"] == "missing"] == [
        "python-module:ezdxf",
        "flatmat:dxf-export",
    ]
    assert result.output["findings"][0]["code"] == "flatmat.ezdxf_missing"


def duplicated(
    monkeypatch: pytest.MonkeyPatch, lines: list[tuple[tuple[float, float], tuple[float, float]]]
) -> None:
    """Make flatmat's DXF writer write ``lines`` instead of the pattern's outline."""
    import ezdxf  # noqa: PLC0415 - this provider's library
    import flatmat  # noqa: PLC0415

    def write_dxf(_pattern: object, path: str, **_options: object) -> None:
        document = ezdxf.new()
        for start, end in lines:
            document.modelspace().add_line(start, end)
        document.saveas(path)

    monkeypatch.setattr(flatmat, "write_dxf", write_dxf)


@pytest.mark.parametrize(
    "lines",
    [
        [((0.0, 0.0), (40.0, 0.0))] * 4,
        [((0.0, 0.0), (40.0, 0.0)), ((40.0, 0.0), (40.0, 20.0)), ((40.0, 20.0), (0.0, 20.0))] * 1
        + [((0.0, 0.0), (40.0, 0.0))],
    ],
    ids=["one-edge-four-times", "an-edge-twice-and-one-gone"],
)
def test_four_lines_that_arent_the_rectangles_four_edges_are_a_failed_export(
    monkeypatch: pytest.MonkeyPatch, lines: list[tuple[tuple[float, float], tuple[float, float]]]
) -> None:
    """PR #1816 review r1, P1: four ``LINE`` entities aren't enough; the readback compares their endpoints."""
    duplicated(monkeypatch, lines)
    needs, findings = provider_probe.checked()
    result = reporting.probe_result(NAME, needs, findings)

    assert isinstance(result.output, dict)
    assert violations(REPORT, result.output) == []
    assert (result.coverage.status.value, result.output["verdict"]) == ("fail", "missing")
    assert [finding["code"] for finding in result.output["findings"]] == ["flatmat.dxf_export_failed"]


def test_the_rectangles_edges_in_another_order_and_direction_still_read_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    duplicated(
        monkeypatch,
        [
            ((0.0, 20.0), (40.0, 20.0)),
            ((0.0, 0.0), (0.0, 20.0)),
            ((40.0, 0.0), (0.0, 0.0)),
            ((40.0, 20.0), (40.0, 0.0)),
        ],
    )
    needs, _findings = provider_probe.checked()

    assert next(need for need in needs if need.name == provider_probe.EXPORT_NEED).state.value == "found"
