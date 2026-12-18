# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCADPython seam (spec 010 B8, FR-032): the stub that finds nothing, and a locator a test supplies."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.providers.environments.freecad import (
    FreeCADInterpreter,
    FreeCADNotFound,
    FreeCADPython,
    NoFreeCAD,
)

STUB_SOURCE = Path(__file__).parents[2] / "src/benchhand_core/providers/environments/freecad.py"


class FixedLocator:
    """A test double that satisfies the protocol: it answers with one interpreter."""

    def find(self) -> FreeCADInterpreter:
        return FreeCADInterpreter(Path("/opt/freecad/bin/python"))


def test_freecad_stub_returns_a_reason_with_a_fix_and_no_interpreter() -> None:
    answer = NoFreeCAD().find()

    assert answer == FreeCADNotFound(
        reason="FreeCAD can't be located: this build has no FreeCAD runtime yet",
        fix="use a provider of kind 'uv' or 'system', or install a build of benchhand with the FreeCAD runtime",
    )


def test_freecad_locator_double_satisfies_the_protocol() -> None:
    locator: FreeCADPython = FixedLocator()

    assert locator.find() == FreeCADInterpreter(Path("/opt/freecad/bin/python"))


def test_freecad_stub_carries_its_marker() -> None:
    assert "# STUB(bhn-k9ib)" in STUB_SOURCE.read_text(encoding="utf-8")
