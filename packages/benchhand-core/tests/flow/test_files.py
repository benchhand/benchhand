# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow engine's contained read, `read_confined` (spec 001, FR-062; ADR-0026): a record YAML file is bounded by
`record.yaml_max_bytes` in force, the record store's own bound (owner decision 2026-12-14; bead bhn-kbhak)."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand_core.flow.files import read_confined
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordTooLargeError
from benchhand_core.record.rules import run_limits

LIMIT = 1_048_576


def pad_to(path: Path, size: int) -> None:
    """Pad the file at `path` by a comment line to exactly `size` bytes."""
    text = path.read_bytes()
    path.write_bytes(text + b"#" + b"x" * (size - len(text) - 2) + b"\n")
    assert path.stat().st_size == size


def test_a_record_yaml_file_past_the_limit_is_refused_and_one_under_a_raised_limit_is_read(
    lamp_arm: Path,
) -> None:
    pad_to(lamp_arm / documents.PRODUCT.path, LIMIT + 1)

    with pytest.raises(RecordTooLargeError) as caught:
        read_confined(lamp_arm, documents.PRODUCT.path)

    assert (caught.value.code, caught.value.path) == ("record.too_large", documents.PRODUCT.path)
    assert (caught.value.limit.name, caught.value.limit.value) == ("record.yaml_max_bytes", LIMIT)
    with run_limits.in_force(yaml_bytes=2 * LIMIT):
        data = read_confined(lamp_arm, documents.PRODUCT.path)
    assert data is not None and len(data) == LIMIT + 1
