# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCADPython seam (spec 010 B8, FR-032): a locator a test supplies satisfies the protocol."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.providers.environments.freecad import (
    FreeCADInterpreter,
    FreeCADPython,
)


class FixedLocator:
    """A test double that satisfies the protocol: it answers with one interpreter."""

    def find(self) -> FreeCADInterpreter:
        return FreeCADInterpreter(Path("/opt/freecad/bin/python"))


def test_freecad_locator_double_satisfies_the_protocol() -> None:
    locator: FreeCADPython = FixedLocator()

    assert locator.find() == FreeCADInterpreter(Path("/opt/freecad/bin/python"))
