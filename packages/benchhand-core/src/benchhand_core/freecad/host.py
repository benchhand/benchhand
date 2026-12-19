# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The machine the FreeCAD lookup runs on (spec 015, FR-005, FR-011, FR-014, FR-044; research R4; data-model.md,
Lookup: ``Host``).

A ``Host`` holds the platform, the home folder, the environment and the user data folder, and nothing reads the
machine behind its back, so a test builds one by hand and the lookup runs on a fixture machine (spec 009's
``test_freecad_check_uses_spec28_lookup``). ``Host.current()`` is the one place that reads the real machine.

The managed root is ``<user data folder of benchhand>/freecad``, the folder that ``platformdirs`` names for the
platform: ``~/.local/share/benchhand`` or ``$XDG_DATA_HOME/benchhand`` on Linux and the Application Support folder
on macOS. ``BENCHHAND_FREECAD_ROOT`` replaces the ``freecad`` folder itself, for a shared or read-only home.
"""

from __future__ import annotations

import os
import platform
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import platformdirs
from benchhand_contracts.models.env.freecad_versions_schema import FreecadPlatformName

ROOT_VARIABLE = "BENCHHAND_FREECAD_ROOT"
"""Replaces the managed root: installs lie at ``<root>/<version>`` (FR-044)."""

_SYSTEMS = {"darwin": "macos", "linux": "linux"}
_X86_64 = {"x86_64", "amd64", "x64"}
_ARM64 = {"arm64", "aarch64"}
_MACOS_APPLICATIONS = (Path("/Applications"),)


@dataclass(frozen=True)
class Host:
    """The facts about a machine that the FreeCAD lookup depends on. Tests build one by hand."""

    system: str
    """``macos`` or ``linux``; anything else for an operating system benchhand has no FreeCAD download for."""
    machine: str
    """The CPU architecture, as ``platform.machine()`` gives it."""
    home: Path
    environ: Mapping[str, str]
    data_dir: Path
    """The user data folder of benchhand, ``platformdirs.user_data_path("benchhand")`` on a real machine."""
    applications: tuple[Path, ...] = ()
    """The folders that hold ``FreeCAD.app`` on macOS, searched in this order; none elsewhere."""

    @classmethod
    def current(cls) -> Host:
        """The machine this process runs on."""
        system = _SYSTEMS.get(sys.platform, sys.platform)
        home = Path.home()
        return cls(
            system=system,
            machine=platform.machine(),
            home=home,
            environ=dict(os.environ),
            data_dir=platformdirs.user_data_path("benchhand"),
            applications=(home / "Applications", *_MACOS_APPLICATIONS) if system == "macos" else (),
        )

    @property
    def platform(self) -> FreecadPlatformName | None:
        """The platform name of ``freecad-versions.toml``: ``macos-arm64``, ``linux-x86_64`` or
        ``linux-aarch64``. None for a machine with no FreeCAD download (spec 015, FR-004)."""
        machine = self.machine.lower()
        if machine in _X86_64:
            architecture = "x86_64"
        elif machine in _ARM64:
            architecture = "arm64" if self.system == "macos" else "aarch64"
        else:
            return None
        try:
            return FreecadPlatformName(f"{self.system}-{architecture}")
        except ValueError:
            return None

    @property
    def managed_root(self) -> Path:
        """The folder whose subfolders ``<version>`` are the managed installs (FR-014, FR-044), made absolute in
        this process's working folder, so a relative ``BENCHHAND_FREECAD_ROOT`` names the same folder wherever a
        child runs."""
        override = self.environ.get(ROOT_VARIABLE)
        return (Path(override) if override else self.data_dir / "freecad").absolute()

    def shown(self, path: Path) -> str:
        """``path`` as the doctor shows it: ``~`` for the home folder (FR-011)."""
        try:
            relative = path.relative_to(self.home)
        except ValueError:
            return str(path)
        return "~" if not relative.parts else f"~/{relative.as_posix()}"
