# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two tools the provider runs, and which versions of each it accepts (design-v8.7 §6 Static analysis, §13).

gmsh and CalculiX are GPL programs. The provider starts them as separate processes through their command-line tools,
and imports neither (D-17). Only the versions listed here are accepted: a tool of another version is refused, and the
analysis that wanted it is ``unknown``, never a number from a solver nobody validated. ``core``'s setup pins the same
versions for its download, and ``tests/test_solver_calculix_pins.py`` holds the two lists equal.

This module imports nothing but the standard library, so a test can read it without installing the provider.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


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
    version_pattern=re.compile(r"This is Version (\d+\.\d+)\b"),
    licence="GPL-2.0",
    source="https://www.dhondt.de/",
)
TOOLS = (GMSH, CCX)
