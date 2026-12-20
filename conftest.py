# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Settings every pytest run shares, whether it starts from `just` or from a bare `pytest`."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Hypothesis writes its unicode and constants caches to `.hypothesis/` in the working directory even with
# `database=None`, and `reuse lint` running beside the tests flags them. Keep them outside the tree, under TMPDIR.
os.environ.setdefault(
    "HYPOTHESIS_STORAGE_DIRECTORY", str(Path(os.environ.get("TMPDIR", tempfile.gettempdir())) / "benchhand-hypothesis")
)
