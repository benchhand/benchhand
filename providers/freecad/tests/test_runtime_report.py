# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runtime report of the FreeCAD provider (spec 015, FR-033, FR-058; research R13; task T016).

The report is built in process from a stand-in ``FreeCAD`` module, because the workspace environment has no FreeCAD.
"""

from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path

import pytest
from benchhand_cad_app_freecad.runtime_report import RuntimeReporter
from benchhand_contracts import violations
from benchhand_contracts.models.common.runtime_schema import RuntimeAddon
from benchhand_provider import contract, framing

REPORT_ID = "https://benchhand.github.io/benchhand/contracts/common/runtime.schema.json#/$defs/RuntimeReport"
SOURCE = Path(__file__).resolve().parents[1] / "src"

SHEET_METAL = RuntimeAddon(
    url="https://github.com/shaise/FreeCAD_SheetMetal", commit="5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c"
)
FASTENERS = RuntimeAddon(
    url="https://github.com/shaise/FreeCAD_FastenersWB", commit="e1f0d9c8b7a6958473625140f9e8d7c6b5a49382"
)


class StandInFreeCAD:
    """The ``FreeCAD`` module of a FreeCAD 1.1.4, counting its version reads."""

    def __init__(self) -> None:
        self.reads = 0

    def Version(self) -> list[str]:  # noqa: N802 - FreeCAD's own name
        self.reads += 1
        return ["1", "1", "4", "45912 (Git)", "2026/05/01 10:00:00", "main", "abc123"]


@pytest.fixture
def freecad(monkeypatch: pytest.MonkeyPatch) -> StandInFreeCAD:
    stand_in = StandInFreeCAD()
    monkeypatch.setitem(sys.modules, "FreeCAD", types.SimpleNamespace(Version=stand_in.Version))
    return stand_in


def test_report_names_freecad_its_version_and_both_addons_sorted_by_url(freecad: StandInFreeCAD) -> None:
    report = RuntimeReporter([SHEET_METAL, FASTENERS]).report()

    wire = report.model_dump(mode="json")
    assert wire == {
        "name": "freecad",
        "version": "1.1.4",
        "addons": [
            {
                "url": "https://github.com/shaise/FreeCAD_FastenersWB",
                "commit": "e1f0d9c8b7a6958473625140f9e8d7c6b5a49382",
            },
            {
                "url": "https://github.com/shaise/FreeCAD_SheetMetal",
                "commit": "5c2a6d3e9f0b1a4c7d8e2f3a6b9c0d1e4f5a7b8c",
            },
        ],
    }
    assert violations(REPORT_ID, wire) == []


def test_report_with_no_addons_has_an_empty_list(freecad: StandInFreeCAD) -> None:
    assert RuntimeReporter().report().model_dump(mode="json") == {
        "name": "freecad",
        "version": "1.1.4",
        "addons": [],
    }


def test_report_is_built_once_per_reporter(freecad: StandInFreeCAD) -> None:
    reporter = RuntimeReporter([FASTENERS])

    first, second = reporter.report(), reporter.report()

    assert second is first
    assert freecad.reads == 1


def test_a_report_whose_addon_url_holds_a_control_character_is_refused_and_not_kept(
    freecad: StandInFreeCAD,
) -> None:
    """The generated model's URL pattern lets U+0001 through; the published schema doesn't (common/url)."""
    broken = RuntimeAddon(url="https://github.com/shaise/FreeCAD\u0001SheetMetal", commit=SHEET_METAL.commit)
    reporter = RuntimeReporter([broken])

    with pytest.raises(ValueError, match="breaks common/runtime: .*/addons/0/url"):
        reporter.report()
    with pytest.raises(ValueError, match="breaks common/runtime"):
        reporter.report()  # nothing was kept: the next call checks again
    assert freecad.reads == 2


def test_a_failed_version_read_builds_no_report_and_the_next_call_reads_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "FreeCAD", types.SimpleNamespace(Version=lambda: ["1", "1"]))
    reporter = RuntimeReporter()
    with pytest.raises(ValueError, match="no major, minor and patch"):
        reporter.report()

    monkeypatch.setitem(sys.modules, "FreeCAD", types.SimpleNamespace(Version=lambda: ["1", "1", "4"]))

    assert reporter.report().version == "1.1.4"


def test_initialize_carries_no_runtime_field_and_validates_against_the_protocol() -> None:
    """The shipped provider's entry point under plain Python, not freecadcmd: no extra field (FR-058)."""
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": 1,
            "host": {"name": "benchhand", "version": "0"},
            "capabilities": {"hooks": ["cli"], "features": ["progress", "cancel", "artifacts"]},
            "limits": {},
        },
    }
    provider = subprocess.Popen(
        [sys.executable, "-m", "benchhand_cad_app_freecad"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    assert provider.stdin is not None
    assert provider.stdout is not None
    try:
        provider.stdin.write(framing.encode_frame(framing.dumps(request)))
        provider.stdin.flush()
        body = framing.read_frame(provider.stdout, lambda: framing.DEFAULT_MAX_MESSAGE_BYTES)
    finally:
        provider.kill()
        provider.wait()
        provider.stdin.close()
        provider.stdout.close()
    assert body is not None
    result = framing.loads_strict(body)["result"]

    assert contract.check("InitializeResult", result) == []
    assert "runtime" not in result
    # codeDigest is left out when the code can't be covered (an editable install), so it isn't part of the check
    assert sorted(set(result) - {"codeDigest"}) == [
        "features",
        "hooks",
        "limits",
        "needs",
        "protocolVersion",
        "provider",
    ]


def test_the_stub_that_will_send_the_report_names_its_swap_bead() -> None:
    stubs = [
        f"{path.name}: {line.strip()}"
        for path in sorted(SOURCE.rglob("*.py"))
        for line in path.read_text().splitlines()
        if "STUB(" in line
    ]

    assert len(stubs) == 1
    assert stubs[0].startswith("provider.py: # STUB(bhn-5jsi2): ")
