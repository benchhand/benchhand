# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Storage: the snapshot hash of a 50-part record tree (`snapshot`, which `tree_sha256`, `seal` and the build input hash stand on).

`storage.seal.seal` is not benchmarked: it runs `git` to judge the record-ignored files and publishes a version on
disk, so it is neither pure nor repeatable on one folder."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.storage.hashing import snapshot
from pytest_codspeed import BenchmarkFixture


def test_storage_snapshot_50_parts(benchmark: BenchmarkFixture, lamp_arm_50_parts: Path) -> None:
    assert len(snapshot(lamp_arm_50_parts)) > 50
    benchmark(snapshot, lamp_arm_50_parts)
