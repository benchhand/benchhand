# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two tools the provider runs, and which versions of each it accepts (design-v8.7 §6 Static analysis, §13).

gmsh and CalculiX are GPL programs. The provider starts them as separate processes through their command-line tools,
and imports neither (D-17). Only the versions listed here are accepted: a tool of another version is refused, and the
analysis that wanted it is ``unknown``, never a number from a solver nobody validated. The tools come from the pinned
FreeCAD install, which carries gmsh 4.15.0 and CalculiX 2.23 beside its ``freecadcmd`` (bead bhn-u9dh5), or from
``PATH``. ``core``'s setup reads the same tools and versions, and ``tests/test_solver_calculix_pins.py`` holds the two
lists equal.

A version is read whole: ``2.24.1`` is not ``2.24``. A tool's reported version is its own word, and the provider calls
it self-reported (``locate``).

This module imports nothing but the standard library, so a test can read it without installing the provider.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Tool:
    """One command-line tool: how it is named and asked for its version, and what its licence obliges us to say."""

    name: str
    """The tool's id, as a step of setup and a field of the provider's reports name it."""
    title: str
    executable: str
    """The file name, on ``PATH`` and beside ``freecadcmd`` in a FreeCAD install."""
    versions: tuple[str, ...]
    """The versions the provider accepts, newest first."""
    version_args: tuple[str, ...]
    """The arguments that make the tool print its version and exit."""
    version_pattern: re.Pattern[str]
    """Finds the version in what the tool printed. Its one group is the version."""
    version_exit_codes: tuple[int, ...]
    """The exit codes of a version read that count: 0, and for ccx 201, which FreeCAD's CalculiX 2.23 exits with after
    it prints its banner for ``-v`` (measured, bead bhn-u9dh5). A read that exits any other way is refused."""
    licence: str
    source: str
    """Where upstream publishes the tool's source."""


GMSH = Tool(
    name="gmsh",
    title="gmsh",
    executable="gmsh",
    versions=("5.0.0", "4.15.0"),
    version_args=("--version",),
    version_pattern=re.compile(r"\A\s*(\d+\.\d+\.\d+)\s*\Z"),
    version_exit_codes=(0,),
    licence="GPL-2.0-or-later with an exception",
    source="https://gmsh.info/src/",
)
CCX = Tool(
    name="ccx",
    title="CalculiX",
    executable="ccx",
    versions=("2.24", "2.23"),
    version_args=("-v",),
    version_pattern=re.compile(r"^\s*This is Version (\d+(?:\.\d+)*)\s*$", re.MULTILINE),
    version_exit_codes=(0, 201),
    licence="GPL-2.0",
    source="https://www.dhondt.de/",
)
TOOLS = (GMSH, CCX)


FREECAD_ROOT_VARIABLE = "BENCHHAND_FREECAD_ROOT"
"""Replaces the folder of the managed FreeCAD installs, as ``benchhand_core.freecad.host`` reads it."""
INSTALL_RECORD = "install.json"
"""The record in each managed FreeCAD install, ``env/freecad-install``: what it was installed from and the path of its
``freecadcmd``."""


@dataclass(frozen=True)
class Bundle:
    """One FreeCAD archive whose bundle carries the accepted gmsh and ccx beside its ``freecadcmd``, as
    ``freecad-versions.toml`` pins it: an install's record names all five fields, and only an install whose record
    names one of these exactly, for this machine's platform, is a place the tools are taken from."""

    version: str
    platform: str
    kind: str
    url: str
    sha256: str


_RELEASES = "https://github.com/FreeCAD/FreeCAD/releases/download"
BUNDLES = (
    Bundle(
        "1.1.4",
        "macos-arm64",
        "dmg",
        f"{_RELEASES}/1.1.4/FreeCAD_1.1.4-macOS-arm64-py311.dmg",
        "071343b4abb70492b75c973f41eaf1d2528f9b9c7ea018d22a4f46ae14d27ac0",
    ),
    Bundle(
        "1.1.4",
        "linux-x86_64",
        "appimage",
        f"{_RELEASES}/1.1.4/FreeCAD_1.1.4-Linux-x86_64-py311.AppImage",
        "f6dc6ba676e5ac96a565ebc8d657232f94c6158e85b4352141bd1a46f6b43434",
    ),
    Bundle(
        "1.1.4",
        "linux-aarch64",
        "appimage",
        f"{_RELEASES}/1.1.4/FreeCAD_1.1.4-Linux-aarch64-py311.AppImage",
        "675d1a4295b2183e0e1d816a4b5557dcb63aeced4e60aaa28d6c3686f4c71dc9",
    ),
)
"""The FreeCAD archives whose bundled tools the provider takes: FreeCAD 1.1.4, which carries gmsh 4.15.0 and CalculiX
2.23, on each platform ``freecad-versions.toml`` lists for it. ``tests/test_solver_calculix_pins.py`` holds them equal
to that list and to setup's ``env/solvers``."""

BUNDLE_VERIFIED = ("linux-aarch64",)
"""The platforms where the bundled gmsh and ccx have been started and reported their versions with nothing but
``PATH`` (bead bhn-u9dh5). On ``linux-x86_64`` and ``macos-arm64`` they were inspected, not run, so a message that
offers the bundle says so."""

_SYSTEMS = {"darwin": "macos", "linux": "linux"}
_ARCHITECTURES = {
    "x86_64": "x86_64",
    "amd64": "x86_64",
    "x64": "x86_64",
    "arm64": "arm64",
    "aarch64": "arm64",
}
_PLATFORMS = ("macos-arm64", "linux-x86_64", "linux-aarch64")


def host_platform(system: str, machine: str) -> str | None:
    """The platform name of ``freecad-versions.toml`` for ``sys.platform`` and ``platform.machine()``, as
    ``benchhand_core.freecad.host.Host.platform`` names it, or None for a machine FreeCAD ships no archive for."""
    name, architecture = _SYSTEMS.get(system), _ARCHITECTURES.get(machine.lower())
    if architecture == "arm64" and name == "linux":
        architecture = "aarch64"
    found = f"{name}-{architecture}"
    return found if found in _PLATFORMS else None


def freecad_root(environ: Mapping[str, str], data_dir: Path) -> Path:
    """The folder whose subfolders ``<version>`` are the managed FreeCAD installs, made absolute in this process's
    working folder: ``FREECAD_ROOT_VARIABLE`` when it is set, and ``<data_dir>/freecad`` otherwise. It is the folder
    that ``benchhand_core.freecad.host.Host.managed_root`` names, and ``tests/test_solver_calculix_pins.py`` holds
    the two equal."""
    override = environ.get(FREECAD_ROOT_VARIABLE)
    return (Path(override) if override else data_dir / "freecad").absolute()
