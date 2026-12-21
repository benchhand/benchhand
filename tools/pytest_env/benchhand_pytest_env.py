# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A pytest plugin (`-p benchhand_pytest_env` in the pytest addopts) for the settings every test run shares, whether
it starts from `just` or from a bare `pytest`. It is no `conftest.py`: one at the repository root makes ruff and
pyright resolve the tests' `from conftest import ...` to it."""

from __future__ import annotations

import os
import re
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
# (every parametrised case of it) or a class or full node id. A pull request and the merge queue leave them out
# (`just test-shard-pr`); the nightly run and a release candidate run them. The list is data, not a decorator, so moving a
# test between tiers touches no test file. Each entry carries a reason after `#`.
HEAVY_LIST = Path(__file__).resolve().parents[2] / "tests" / "heavy-tests.txt"


def _heavy_entries() -> frozenset[str]:
    if not HEAVY_LIST.exists():
        return frozenset()
    entries = set()
    for line in HEAVY_LIST.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            continue
        # The reason follows whitespace and `#`; a `#` inside a node id (a parameter) has no whitespace before it.
        entry = re.split(r"\s+#", line, maxsplit=1)[0].strip()
        if entry:
            entries.add(entry)
    return frozenset(entries)


def is_heavy(node: str, entries: frozenset[str]) -> bool:
    """Whether `node` or an enclosing function, class or file is an entry."""
    # The node id without its parameters (which may hold `::`), then each enclosing prefix (class, file).
    stripped = node.split("[", 1)[0].split("::")
    candidates = {node} | {"::".join(stripped[: i + 1]) for i in range(len(stripped))}
    return bool(candidates & entries)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    entries = _heavy_entries()
    if not entries:
        return
    heavy = pytest.mark.heavy
    for item in items:
        if is_heavy(item.nodeid, entries):
            item.add_marker(heavy)
