# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runtime report of the FreeCAD provider (spec 015, FR-033, FR-058; research R13; task T016).

The report is built in process from a stand-in ``FreeCAD`` module, because the workspace environment has no FreeCAD,
and the provider process runs under a stand-in ``freecadcmd`` (``freecad_stand_in.py``).
"""

from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path
from typing import Any

import pytest
from benchhand_cad_app_freecad import EXIT_NO_RUNTIME
from benchhand_cad_app_freecad.runtime_report import ADDONS_FILE, RuntimeReporter, environment_addons
from benchhand_contracts import violations
from benchhand_contracts.models.common.runtime_schema import RuntimeAddon
from benchhand_core.freecad.environment import ADDONS_FILE as BUILT_ADDONS_FILE
from benchhand_provider import contract, framing
from freecad_stand_in import make_environment, make_stand_in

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


INITIALIZE = {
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
SHIPPED_ENTRY = "import benchhand_cad_app_freecad; benchhand_cad_app_freecad.main()"
"""The code the shipped manifest's command gives ``freecadcmd -c``."""


class Session:
    """One provider process on pipes, spoken to frame by frame."""

    def __init__(self, command: list[str]) -> None:
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
        )

    def send(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(framing.encode_frame(framing.dumps(message)))
        self.process.stdin.flush()

    def reply(self) -> dict[str, Any]:
        assert self.process.stdout is not None
        body = framing.read_frame(self.process.stdout, lambda: framing.DEFAULT_MAX_MESSAGE_BYTES)
        assert body is not None, self.close()
        return framing.loads_strict(body)

    def close(self) -> bytes:
        """End the process; its standard error."""
        self.process.kill()
        _, stderr = self.process.communicate()
        return stderr


def probe_request(request_id: int, root: Path) -> dict[str, Any]:
    params = {"projectRoot": str(root), "outDir": str(root), "input": {"command": "probe", "args": []}}
    return {"jsonrpc": "2.0", "id": request_id, "method": "cli/run", "params": params}


def test_initialize_carries_the_runtime_report_and_validates_against_the_protocol(tmp_path: Path) -> None:
    """The shipped entry point under a stand-in ``freecadcmd`` of FreeCAD 1.1.4: ``initialize`` sends the report
    (FR-033), and the reply is a valid ``InitializeResult``."""
    stand_in = make_stand_in(tmp_path / "freecad")
    session = Session([str(stand_in.freecadcmd), "-c", SHIPPED_ENTRY])
    try:
        session.send(INITIALIZE)
        result = session.reply()["result"]
    finally:
        session.close()

    assert contract.check("InitializeResult", result) == []
    assert result["runtime"] == {"name": "freecad", "version": "1.1.4", "addons": []}
    # codeDigest is left out when the code can't be covered (an editable install), so it isn't part of the check
    assert sorted(set(result) - {"codeDigest"}) == [
        "features",
        "hooks",
        "limits",
        "needs",
        "protocolVersion",
        "provider",
        "runtime",
    ]


def test_the_runtime_report_is_built_once_per_process(tmp_path: Path) -> None:
    """Across ``initialize`` and two ``probe`` calls, the provider process reads FreeCAD's version once."""
    stand_in = make_stand_in(tmp_path / "freecad")
    session = Session([str(stand_in.freecadcmd), "-c", SHIPPED_ENTRY])
    try:
        session.send(INITIALIZE)
        assert "result" in session.reply()
        session.send({"jsonrpc": "2.0", "method": "initialized", "params": {}})
        for request_id in (2, 3):
            session.send(probe_request(request_id, tmp_path))
            assert session.reply()["result"]["coverage"]["status"] == "unknown"
    finally:
        session.close()

    assert stand_in.version_reads() == [session.process.pid]


def test_a_freecad_whose_version_cant_be_read_starts_no_provider() -> None:
    """Under plain Python there is no ``FreeCAD`` module: the provider exits before it serves, and sends nothing."""
    done = subprocess.run(
        [sys.executable, "-m", "benchhand_cad_app_freecad"],
        input=framing.encode_frame(framing.dumps(INITIALIZE)),
        capture_output=True,
        timeout=60,
        check=False,
    )

    assert done.returncode == EXIT_NO_RUNTIME
    assert done.stdout == b""
    assert b"no runtime report, so the provider doesn't start: No module named 'FreeCAD'" in done.stderr


def test_the_addons_are_the_selected_environments_record_the_build_writes(tmp_path: Path) -> None:
    """The provider reads the file that the environment build writes (``benchhand_core.freecad.environment``)."""
    environment = make_environment(
        tmp_path / "env", addons=[{"url": SHEET_METAL.url, "commit": SHEET_METAL.commit}]
    )

    assert ADDONS_FILE == BUILT_ADDONS_FILE == "addons.json"
    assert environment_addons(environment) == (SHEET_METAL,)


@pytest.mark.parametrize(
    "record",
    [None, "", "not json", '{"url": "https://x.test"}', '[{"url": "https://x.test"}]'],
    ids=["missing", "empty", "not json", "not a list", "no commit"],
)
def test_an_environment_whose_addon_record_cant_be_read_names_no_addons(
    tmp_path: Path, record: str | None
) -> None:
    """Fail closed: an environment that names no addons isn't taken to hold none."""
    environment = make_environment(tmp_path / "env")
    if record is None:
        (environment / ADDONS_FILE).unlink()
    else:
        (environment / ADDONS_FILE).write_text(record)

    with pytest.raises(ValueError, match="addon record"):
        environment_addons(environment)


def test_a_provider_under_an_environment_with_no_addon_record_starts_no_provider(tmp_path: Path) -> None:
    """``main(environment)`` exits before it serves, as it does for a FreeCAD with no version."""
    stand_in = make_stand_in(tmp_path / "freecad")
    environment = make_environment(tmp_path / "env")
    (environment / ADDONS_FILE).unlink()
    entry = f"import benchhand_cad_app_freecad; benchhand_cad_app_freecad.main({str(environment)!r})"

    done = subprocess.run(
        [str(stand_in.freecadcmd), "-c", entry],
        input=framing.encode_frame(framing.dumps(INITIALIZE)),
        capture_output=True,
        timeout=60,
        check=False,
    )

    assert done.returncode == EXIT_NO_RUNTIME
    assert done.stdout == b""
    assert b"no runtime report, so the provider doesn't start: the environment's addon record" in done.stderr


def test_no_stub_is_left_in_the_provider() -> None:
    stubs = [
        f"{path.name}: {line.strip()}"
        for path in sorted(SOURCE.rglob("*.py"))
        for line in path.read_text().splitlines()
        if "STUB(" in line
    ]

    assert stubs == []
