# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one skip marker for a test that needs the pinned ``buf`` (it builds each CEL scope's descriptor set)."""

from __future__ import annotations

import os
import shutil

import pytest
from contracts_gen.cel_proto import BUF_COMMAND, BUF_VERSION

IN_CI = os.environ.get("CI") == "true"
needs_buf = pytest.mark.skipif(
    shutil.which(BUF_COMMAND) is None and not IN_CI,
    reason=f"buf is not on PATH: run `mise install` to get buf {BUF_VERSION}, as mise.toml pins it",
)
"""Skip a test locally when buf is missing; in CI it runs, and fails without it."""
