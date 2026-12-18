# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""docs/contract/storage.md, the storage page for maintainers, states the fixed bounds that the code holds."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.storage import bundles, carry, collection, git, lock, recovery, seal, state, verify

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
    (state.StateLimits().busy_timeout_s, 5, "| `StateLimits.busy_timeout_s` | 5 s | `storage/state.py` |"),
    (state.StateLimits().quick_check_s, 10, "| `StateLimits.quick_check_s` | 10 s | `storage/state.py` |"),
]


@pytest.mark.parametrize(
    ("value", "expected", "row"), _BOUNDS, ids=[row.split("`")[1] for *_, row in _BOUNDS]
)
def test_the_storage_doc_states_each_fixed_bound(value: float, expected: int, row: str) -> None:
    """A bound changed in the code without its row on the page fails here, and so does a row the page lost."""
    assert value == expected
    assert row in _STORAGE_DOC.read_text(encoding="utf-8")
