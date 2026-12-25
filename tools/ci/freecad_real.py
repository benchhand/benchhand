# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which FreeCAD the real-FreeCAD tests are for, and the ``freecadcmd`` that is it (spec 015, FR-049, FR-054).

The real tests (``providers/freecad/tests/test_*_freecad.py``, ``tests/test_release_freecad.py``,
``tests/test_acceptance_document.py``) once hard-coded 1.1.4, so a second row of the qualification matrix skipped or
failed them. They read the version here instead:

- ``FREECAD_VERSION`` names it. ``freecad-qualification.yml`` exports the matrix row's ``version`` to every step of the
  leg, so each leg tests the version it installed.
- Without it, an installed ``freecadcmd`` (``FREECADCMD``, else the one on ``PATH``) names it, when it reports a version
  that ``freecad-versions.toml`` pins. A local run with one installed FreeCAD needs no variable.
- Under CI (``CI`` is ``true``), a ``freecadcmd`` with no ``FREECAD_VERSION`` is an error, not a skip: a leg that lost
  its version would otherwise skip every case, and it is the evidence step that must see the failure.

- ``bundled_tools`` names the gmsh and CalculiX versions that version's bundle ships. ``freecad-versions.toml`` doesn't
  record them, so a table here does, keyed by FreeCAD version. A version with no row is an error, never a guess.

A host with no ``freecadcmd``, or one of another version than wanted, still skips, as the pull request runners do.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from benchhand_core.freecad.versions import shipped

if TYPE_CHECKING:
    from collections.abc import Mapping

VERSION_VARIABLE = "FREECAD_VERSION"
COMMAND_VARIABLE = "FREECADCMD"
REPORTED = re.compile(r"^FreeCAD (\d+(?:\.\d+)*)")
"""The first words of ``freecadcmd --version``: ``FreeCAD 1.1.4, Libs: 1.1.4R39000``."""
TRUE = ("1", "true")
BUNDLED_TOOLS: dict[str, dict[str, str]] = {
    "1.1.4": {"gmsh": "4.15.0", "ccx": "2.23"},
}
"""The version of each tool that a FreeCAD's bundle ships beside its ``freecadcmd``, on every platform it ships for.
A matrix row with another FreeCAD adds its row here, from what that bundle reports."""


class MissingVersionError(RuntimeError):
    """A CI run has a ``freecadcmd`` and no ``FREECAD_VERSION``."""


class UnknownBundleError(RuntimeError):
    """A FreeCAD version whose bundled gmsh and ccx versions ``BUNDLED_TOOLS`` doesn't record."""


def bundled_tools(version: str) -> dict[str, str]:
    """The gmsh and ccx versions the bundle of FreeCAD ``version`` ships.

    Raises ``UnknownBundleError`` for a version with no row, so a new matrix row fails its real tests until its
    row is added, and never passes them against another version's numbers."""
    try:
        return dict(BUNDLED_TOOLS[version])
    except KeyError:
        message = f"BUNDLED_TOOLS in tools/ci/freecad_real.py has no row for FreeCAD {version!r}: add its gmsh and ccx versions"
        raise UnknownBundleError(message) from None


def _named(environ: Mapping[str, str]) -> str | None:
    """The ``freecadcmd`` that ``FREECADCMD`` names, as a path or a name on ``PATH``, or the one on ``PATH``."""
    return shutil.which(environ.get(COMMAND_VARIABLE) or "freecadcmd", path=environ.get("PATH"))


def _reported(command: str) -> str | None:
    """The version ``command --version`` prints, or None when it prints none or can't run."""
    try:
        printed = subprocess.run(
            [command, "--version"], capture_output=True, text=True, timeout=60, check=False
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    found = REPORTED.match(printed)
    return found.group(1) if found else None


def wanted_version(environ: Mapping[str, str] | None = None) -> str:
    """The FreeCAD version under test, or ``""`` when there is no FreeCAD to test.

    Raises ``MissingVersionError`` under CI when a ``freecadcmd`` is there and ``FREECAD_VERSION`` isn't."""
    environ = os.environ if environ is None else environ
    if named := environ.get(VERSION_VARIABLE):
        return named
    command = _named(environ)
    if command is None:
        return ""
    if environ.get("CI", "").lower() in TRUE:
        message = (
            f"{VERSION_VARIABLE} isn't set, and CI has a freecadcmd ({command}): the leg's version is lost"
        )
        raise MissingVersionError(message)
    installed = _reported(command)
    return installed if installed and shipped().find(installed) is not None else ""


def real_freecadcmd(version: str, environ: Mapping[str, str] | None = None) -> Path | None:
    """The ``freecadcmd`` that reports exactly ``version`` (not another that starts with it), or None."""
    environ = os.environ if environ is None else environ
    command = _named(environ)
    if not version or command is None or _reported(command) != version:
        return None
    return Path(command)
