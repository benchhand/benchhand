# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""docs/contract/storage.md, the storage page for maintainers, states the fixed bounds that the code holds."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.storage import (
    bundles,
    carry,
    collection,
    git,
    ignores,
    lock,
    recovery,
    seal,
    state,
    verify,
)

_STORAGE_DOC = Path(__file__).resolve().parents[4] / "docs" / "contract" / "storage.md"

# One row per bound of the page's table "The fixed bounds in the code": the constant, its value, and the start of
# its row as the page writes it.
_BOUNDS = [
    (bundles.MANIFEST_CAP, 16 * 1024 * 1024, "| `MANIFEST_CAP` | 16 MiB | `storage/bundles.py` |"),
    (seal.FILE_CAP, 256 * 1024 * 1024, "| `FILE_CAP` | 256 MiB | `storage/seal.py` |"),
    (carry.RESULT_FILE_CAP, 256 * 1024 * 1024, "| `RESULT_FILE_CAP` | 256 MiB | `storage/carry.py` |"),
    (recovery.INTENT_CAP, 4 * 1024 * 1024, "| `INTENT_CAP` | 4 MiB | `storage/recovery.py` |"),
    (verify.LFS_POINTER_CAP, 1024, "| `LFS_POINTER_CAP` | 1 KiB | `storage/verify.py` |"),
    (state._MARKER_MAX_BYTES, 4097, "| `_MARKER_MAX_BYTES` | 4,097 bytes | `storage/state.py` |"),
    (lock.LOCK_WAIT_SECONDS, 10, "| `LOCK_WAIT_SECONDS` | 10 s | `storage/lock.py` |"),
    (collection.MIN_AGE_SECONDS, 24 * 60 * 60, "| `MIN_AGE_SECONDS` | 24 hours | `storage/collection.py` |"),
    (git.GIT_TIMEOUT_SECONDS, 5, "| `GIT_TIMEOUT_SECONDS` | 5 s | `storage/git.py` |"),
    (git._MAX_OUTPUT_BYTES, 4 * 1024, "| `_MAX_OUTPUT_BYTES` | 4 KiB | `storage/git.py` |"),
    (ignores._TRACKING_TIMEOUT_SECONDS, 10, "| `_TRACKING_TIMEOUT_SECONDS` | 10 s | `storage/ignores.py` |"),
    (
        ignores._TRACKING_OUTPUT_BYTES,
        8 * 1024 * 1024,
        "| `_TRACKING_OUTPUT_BYTES` | 8 MiB | `storage/ignores.py` |",
    ),
    (state.StateLimits().busy_timeout_s, 5, "| `StateLimits.busy_timeout_s` | 5 s | `storage/state.py` |"),
    (state.StateLimits().quick_check_s, 10, "| `StateLimits.quick_check_s` | 10 s | `storage/state.py` |"),
    (
        state.StateLimits().quick_check_max_pages,
        65_536,
        "| `StateLimits.quick_check_max_pages` | 65,536 pages | `storage/state.py` |",
    ),
    (
        state._CONFIRM_READ_MAX_BYTES,
        64 * 1024 * 1024,
        "| `_CONFIRM_READ_MAX_BYTES` | 64 MiB | `storage/state.py` |",
    ),
]

_TABLE_HEADING = "### The fixed bounds in the code"


def _bounds_table_rows() -> list[str]:
    """The rows of the page's bounds table, after its heading and before the next blank line that follows the rows."""
    lines = _STORAGE_DOC.read_text(encoding="utf-8").split(_TABLE_HEADING, 1)[1].splitlines()
    rows: list[str] = []
    for line in lines:
        if line.startswith("|"):
            rows.append(line)
        elif rows:
            break
    return rows[2:]  # the header and its rule


@pytest.mark.parametrize(
    ("value", "expected", "row"), _BOUNDS, ids=[row.split("`")[1] for *_, row in _BOUNDS]
)
def test_the_storage_doc_states_each_fixed_bound(value: float, expected: int, row: str) -> None:
    """A bound changed in the code without its row on the page fails here, and so does a row the page lost."""
    assert value == expected
    assert any(line.startswith(row) for line in _bounds_table_rows()), f"no row {row!r} in the bounds table"


def test_the_bounds_table_has_no_row_without_a_pinned_value() -> None:
    """A row added to the table without a value pinned above fails here, so the table can't drift from the test."""
    named = {line.split("`")[1] for line in _bounds_table_rows()}
    assert named == {row.split("`")[1] for *_, row in _BOUNDS}
