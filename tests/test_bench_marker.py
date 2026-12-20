# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The suite asserts no tight wall-time budget: those run serially under `just bench` (bhn-btblz)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST_TESTS = "packages/benchhand-core/tests/api/test_provider_host.py"
FRAMING_TESTS = "packages/benchhand-provider/tests/test_framing_codec.py"
BENCHMARK = "test_loads_strict_is_faster_than_json_on_a_megabyte_result"


def collect(*args: str) -> str:
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-p", "no:cacheprovider", "-p", "no:xdist", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    return done.stdout


def test_the_suite_leaves_out_the_benchmark_that_remains() -> None:
    listing = collect(FRAMING_TESTS)
    assert BENCHMARK not in listing
    assert "test_the_large_body_decodes_the_same_through_both_decoders" in listing


def test_just_bench_collects_the_benchmark_that_remains() -> None:
    listing = collect("-m", "bench", "packages")
    assert BENCHMARK in listing


def test_the_host_tests_time_nothing_against_a_budget() -> None:
    listing = collect(HOST_TESTS)
    assert "host_overhead" not in listing
    assert "_ms_" not in listing
