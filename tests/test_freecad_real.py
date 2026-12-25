# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which FreeCAD the real-FreeCAD tests are for (bead bhn-3p0t2; spec 015, FR-049; ``tools/ci/freecad_real.py``):
the matrix row's version, not 1.1.4. A stand-in ``freecadcmd`` prints what a real one does for ``--version``."""

from __future__ import annotations

import stat
from pathlib import Path

import pytest
from freecad_real import MissingVersionError, real_freecadcmd, wanted_version


def stand_in(folder: Path, printed: str) -> Path:
    """A ``freecadcmd`` in ``folder`` that prints ``printed`` for any arguments."""
    folder.mkdir(exist_ok=True)
    command = folder / "freecadcmd"
    command.write_text(f"#!/bin/sh\necho '{printed}'\n", encoding="utf-8")
    command.chmod(command.stat().st_mode | stat.S_IXUSR)
    return command


def environ(tmp_path: Path, printed: str | None, **more: str) -> dict[str, str]:
    """A host whose ``PATH`` holds only a ``freecadcmd`` printing ``printed``, or none when that is None."""
    folder = tmp_path / "bin"
    folder.mkdir(exist_ok=True)
    if printed is not None:
        stand_in(folder, printed)
    return {"PATH": str(folder), **more}


def test_the_version_comes_from_the_matrix_row_not_from_1_1_4(tmp_path: Path) -> None:
    host = environ(tmp_path, "FreeCAD 1.2.0, Libs: 1.2.0R40000", FREECAD_VERSION="1.2.0")
    found = real_freecadcmd(wanted_version(host), host)
    assert (wanted_version(host), found) == ("1.2.0", tmp_path / "bin" / "freecadcmd")


def test_a_freecadcmd_of_another_version_than_the_row_is_none_so_the_case_skips(tmp_path: Path) -> None:
    host = environ(tmp_path, "FreeCAD 1.1.4, Libs: 1.1.4R39000", FREECAD_VERSION="1.2.0")
    assert real_freecadcmd(wanted_version(host), host) is None


def test_a_freecadcmd_whose_version_only_starts_with_the_row_is_none(tmp_path: Path) -> None:
    host = environ(tmp_path, "FreeCAD 1.1.40, Libs: 1.1.40R1", FREECAD_VERSION="1.1.4")
    assert real_freecadcmd("1.1.4", host) is None


def test_without_the_variable_the_installed_freecad_names_the_version_when_the_list_pins_it(
    tmp_path: Path,
) -> None:
    host = environ(tmp_path, "FreeCAD 1.1.4, Libs: 1.1.4R39000")
    assert wanted_version(host) == "1.1.4"


def test_without_the_variable_an_installed_freecad_the_list_does_not_pin_names_no_version(
    tmp_path: Path,
) -> None:
    host = environ(tmp_path, "FreeCAD 9.9.9, Libs: 9.9.9R1")
    assert wanted_version(host) == ""


def test_without_the_variable_or_a_freecadcmd_there_is_no_version_and_no_command(tmp_path: Path) -> None:
    host = environ(tmp_path, None)
    assert (wanted_version(host), real_freecadcmd("", host)) == ("", None)


def test_under_ci_a_freecadcmd_with_no_version_is_a_failure_not_a_skip(tmp_path: Path) -> None:
    host = environ(tmp_path, "FreeCAD 1.1.4, Libs: 1.1.4R39000", CI="true")
    with pytest.raises(MissingVersionError, match="FREECAD_VERSION isn't set"):
        wanted_version(host)


def test_under_ci_a_host_with_no_freecadcmd_still_skips(tmp_path: Path) -> None:
    assert wanted_version(environ(tmp_path, None, CI="true")) == ""


def test_under_ci_the_variable_names_the_version(tmp_path: Path) -> None:
    host = environ(tmp_path, "FreeCAD 1.2.0", CI="true", FREECAD_VERSION="1.2.0")
    assert wanted_version(host) == "1.2.0"
