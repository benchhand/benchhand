# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The seam to the FreeCAD runtime (spec 010, FR-032; research R10; ledger 010-M8).

For a provider of kind ``freecad`` the host runs the manifest's command under the Python of a supported FreeCAD.
Finding FreeCAD, gating its version and the managed install belong to the FreeCAD runtime (item 28), which
implements ``FreeCADPython``. Until it does, ``NoFreeCAD`` answers "not found", so such a provider's hooks give
UNKNOWN with the external need named.

The locator hands on the selection's status with the interpreter (spec 015, FR-052). A process started under
a selection that isn't ``supported`` or ``deprecated`` gives UNKNOWN for every verdict, and the host applies that
(``calls.under_selection``): the provider only reports. The rule fails closed, so a missing or unrecognised status
counts as ``unlisted``. The selection also carries the place and the version, so the probe reports them without a
second lookup (spec 015, FR-057).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

FREECAD_VARIABLE = "FREECADCMD"
"""The variable the host sets for a ``freecad`` provider: the path of the interpreter it runs under (FR-002)."""

LISTED_STATUSES = frozenset({"supported", "deprecated"})


def is_listed(status: object) -> bool:
    """Whether a selection status lets its verdicts stand: only ``supported`` and ``deprecated`` do. ``unlisted``,
    a missing status (None) and one the host doesn't know all fail closed."""
    return isinstance(status, str) and status in LISTED_STATUSES


@dataclass(frozen=True)
class FreeCADInterpreter:
    """The Python interpreter of the FreeCAD the lookup selected, and the selection's ``status``
    (``supported``, ``deprecated`` or ``unlisted``), ``place`` (the place that found it: ``environment``,
    ``managed``, ``path``, ``macos-app`` or ``appimage``) and ``version`` (the version read, None when it
    couldn't be). A missing status counts as ``unlisted``; a missing place or version stays None, and the host
    never guesses one (spec 015, FR-057)."""

    path: Path
    status: str | None = None
    place: str | None = None
    version: str | None = None


@dataclass(frozen=True)
class FreeCADNotFound:
    """Why no supported FreeCAD was found, and what the user does about it."""

    reason: str
    fix: str


class FreeCADPython(Protocol):
    """Finds the interpreter of a supported FreeCAD, or says why it can't and how to fix that."""

    def find(self) -> FreeCADInterpreter | FreeCADNotFound: ...


# STUB(bhn-k9ib): replaced by the FreeCAD runtime's locator (item 28); that task wires the host's default to it.
class NoFreeCAD:
    """The locator that finds nothing: the FreeCAD runtime isn't built yet."""

    def find(self) -> FreeCADNotFound:
        return FreeCADNotFound(
            reason="FreeCAD can't be located: this build has no FreeCAD runtime yet",
            fix="use a provider of kind 'uv' or 'system', or install a build of benchhand with the FreeCAD runtime",
        )
