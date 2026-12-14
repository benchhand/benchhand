# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The suite asserts no tight wall-time budget: those run serially under `just bench` (bhn-btblz)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST_TESTS = "packages/benchhand-core/tests/api/test_provider_host.py"


def collect(*args: str) -> str:
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "-p", "no:xdist", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return done.stdout


def test_the_suite_leaves_out_the_5_ms_host_overhead_benchmark_and_keeps_the_sanity_bound() -> None:
    listing = collect(HOST_TESTS, "-k", "host_overhead")
    assert "under_5_ms" not in listing
    assert "host_overhead_measure_still_fails" not in listing
    assert "under_the_250_ms_sanity_bound" in listing


def test_just_bench_collects_the_5_ms_host_overhead_benchmark() -> None:
    listing = collect("-m", "bench", HOST_TESTS)
    assert "test_connection_host_overhead_for_a_60_kib_message_is_under_5_ms" in listing
    assert "under_the_250_ms_sanity_bound" not in listing
