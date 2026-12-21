# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A pytest plugin (`-p benchhand_pytest_env` in the pytest addopts) for the settings every test run shares, whether
it starts from `just` or from a bare `pytest`. It is no `conftest.py`: one at the repository root makes ruff and
pyright resolve the tests' `from conftest import ...` to it."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

# Hypothesis writes its unicode and constants caches to `.hypothesis/` in the working directory even with
# `database=None`, and `reuse lint` running beside the tests flags them. Keep them outside the tree, under TMPDIR.
os.environ.setdefault(
    "HYPOTHESIS_STORAGE_DIRECTORY",
    str(Path(os.environ.get("TMPDIR", tempfile.gettempdir())) / "benchhand-hypothesis"),
)


# The tests that carry the `heavy` marker, one entry per line in tests/heavy-tests.txt: a test file, a test function
# (every parametrised case of it) or a class or full node id. A pull request leaves them out (`just test-shard-pr`);
# the merge queue, the nightly run and a release candidate run them. The list is data, not a decorator, so moving a
# test between tiers touches no test file. Each entry carries a reason after `#`.
HEAVY_LIST = Path(__file__).resolve().parents[2] / "tests" / "heavy-tests.txt"


def _heavy_entries() -> frozenset[str]:
    if not HEAVY_LIST.exists():
        return frozenset()
    lines = (line.split("#", 1)[0].strip() for line in HEAVY_LIST.read_text(encoding="utf-8").splitlines())
    return frozenset(line for line in lines if line)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    entries = _heavy_entries()
    if not entries:
        return
    heavy = pytest.mark.heavy
    for item in items:
        node = item.nodeid
        parts = node.split("::")
        # The node id without its parameters, then each enclosing prefix (class, file).
        stripped = [parts[0], *parts[1:-1], parts[-1].split("[", 1)[0]]
        candidates = {node} | {"::".join(stripped[: i + 1]) for i in range(len(stripped))}
        if candidates & entries:
            item.add_marker(heavy)
