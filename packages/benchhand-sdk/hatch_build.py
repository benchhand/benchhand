# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The wheel's SDK signature listing, generated when the wheel is built (spec 016, FR-049; research R15, task T008).

Hatch runs this hook for the wheel target. It writes the listing from the source tree's public functions, with
``benchhand_sdk.describe``, to a scratch folder, and ships that file as ``benchhand_sdk/describe.json`` in place of
the committed one, which the wheel target excludes. So a wheel can't ship a listing that differs from the functions
it ships. Generating it imports the SDK's modules, which load no kernel (FR-043), in a child interpreter with only
the source tree on its path. An editable build ships no files, so it reads the committed listing, which
``tests/test_describe.py`` keeps equal to a regeneration.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

LISTING = "benchhand_sdk/describe.json"
"""Where the listing sits in the wheel, beside ``describe.py``."""

_GENERATE = "import sys; sys.path.insert(0, sys.argv[1]); from benchhand_sdk.describe import main; raise SystemExit(main(sys.argv[2:]))"
"""Writes the listing of the SDK under ``argv[1]`` to ``argv[2]``."""


class ListingHook(BuildHookInterface):
    """Generates the listing for a wheel and force-includes it."""

    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        if self.target_name != "wheel" or version == "editable":
            return
        self._scratch = Path(tempfile.mkdtemp(prefix="benchhand-sdk-listing-"))
        target = self._scratch / "describe.json"
        subprocess.run(
            [sys.executable, "-I", "-B", "-c", _GENERATE, str(Path(self.root) / "src"), str(target)],
            check=True,
            timeout=120,
        )
        build_data["force_include"][str(target)] = LISTING

    def finalize(self, version: str, build_data: dict[str, Any], artifact_path: str) -> None:
        del version, build_data, artifact_path
        scratch = getattr(self, "_scratch", None)
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
