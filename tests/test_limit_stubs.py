# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""No constant waits on the limit registry any more (spec 009, FR-071; ADR-0024, Consequences): the code and the
contracts carry no ``STUB(...)`` marker naming the registry bead (``bhn-5gsb``) or its swap (``bhn-ektj``). Each
limit that a constant marked held is a registry entry, and its owner reads it from the entry."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCANNED = ("packages", "tools", "contracts")
"""The code and the contracts. The specs and the reference prototype quote the marker as history."""
SKIPPED = frozenset({"node_modules", "__pycache__", "tsp-output", ".venv"})
MARKER = re.compile(rb"STUB\(bhn-(?:5gsb|ektj)\)")


def _files() -> Iterator[Path]:
    for root in SCANNED:
        for path in sorted((REPO_ROOT / root).rglob("*")):
            if path.is_file() and not SKIPPED.intersection(path.relative_to(REPO_ROOT).parts):
                yield path


def test_no_constant_is_marked_as_waiting_on_the_limit_registry() -> None:
    marked = [
        f"{path.relative_to(REPO_ROOT)}:{number}"
        for path in _files()
        for number, line in enumerate(path.read_bytes().splitlines(), start=1)
        if MARKER.search(line)
    ]

    assert marked == []


def test_the_scan_finds_the_marker_it_looks_for() -> None:
    assert MARKER.search(b"X = 1  # STUB(bhn-ektj): the registry gives it")
    assert MARKER.search(b"# STUB(bhn-5gsb): flow.settled_retention_days")
    assert not MARKER.search(b"# STUB(bhn-3muc): another bead's stub")
