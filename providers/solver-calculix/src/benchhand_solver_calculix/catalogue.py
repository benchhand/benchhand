# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two tools the provider runs, and which versions of each it accepts (design-v8.7 §6 Static analysis, §13).

gmsh and CalculiX are GPL programs. The provider starts them as separate processes through their command-line tools,
and imports neither (D-17). Only the versions listed here are accepted: a tool of another version is refused, and the
analysis that wanted it is ``unknown``, never a number from a solver nobody validated. ``core``'s setup pins the same
versions for its download, and ``tests/test_solver_calculix_pins.py`` holds the two lists equal.

A version is read whole: ``2.24.1`` is not ``2.24``. A tool's reported version is its own word, and the provider calls
it self-reported (``locate``).

This module imports nothing but the standard library, so a test can read it without installing the provider.
"""

from __future__ import annotations

import os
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
    """The file name, on ``PATH`` and in the managed folder's ``bin/``."""
    versions: tuple[str, ...]
    """The versions the provider accepts, newest first."""
    version_args: tuple[str, ...]
    """The arguments that make the tool print its version and exit."""
    version_pattern: re.Pattern[str]
    """Finds the version in what the tool printed. Its one group is the version."""
    licence: str
    source: str
    """Where upstream publishes the tool's source."""


GMSH = Tool(
    name="gmsh",
    title="gmsh",
    executable="gmsh",
    versions=("5.0.0",),
    version_args=("--version",),
    version_pattern=re.compile(r"\A\s*(\d+\.\d+\.\d+)\s*\Z"),
    licence="GPL-2.0-or-later with an exception",
    source="https://gmsh.info/src/",
)
CCX = Tool(
    name="ccx",
    title="CalculiX",
    executable="ccx",
    versions=("2.24",),
    version_args=("-v",),
    version_pattern=re.compile(r"^\s*This is Version (\d+(?:\.\d+)*)\s*$", re.MULTILINE),
    licence="GPL-2.0",
    source="https://www.dhondt.de/",
)
TOOLS = (GMSH, CCX)


ROOT_VARIABLE = "BENCHHAND_SOLVER_ROOT"
"""Replaces the managed folder itself, for a shared or read-only home."""


def managed_root(environ: Mapping[str, str], data_dir: Path) -> Path:
    """The folder whose subfolders ``<tool>-<version>`` are the managed downloads, resolved: ``ROOT_VARIABLE`` when it
    is an absolute path, and ``<data_dir>/solvers`` otherwise. A relative override isn't used, since setup and the
    provider run in other working folders and must name one folder. ``benchhand_core.env.solvers`` says the same, and
    ``tests/test_solver_calculix_pins.py`` holds the two equal."""
    override = environ.get(ROOT_VARIABLE)
    chosen = Path(override) if override and os.path.isabs(override) else data_dir / "solvers"
    return chosen.resolve()
