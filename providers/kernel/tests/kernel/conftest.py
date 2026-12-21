# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures the kernel suites share."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from benchhand_kernel.pool import usable_cpus


def _add_a_cpu(pinned: set[int]) -> None:
    """Widen this process's affinity by one CPU the host lets it use. Linux intersects a request with the cpuset
    without an error, so a CPU the cpuset lacks leaves the mask as it was: each candidate is tried in turn and the
    effective mask read back, and the search stops at the first that took. None taking is the caller's to report."""
    for cpu in range(max(os.cpu_count() or 1, max(pinned) + 1, 1024)):
        if cpu in pinned:
            continue
        try:
            os.sched_setaffinity(0, pinned | {cpu})
        except OSError:
            continue  # this one is outside the cpuset
        if len(os.sched_getaffinity(0)) >= 2:
            return


@pytest.fixture
def two_slots() -> Iterator[None]:
    """Leaves this process, and the providers and workers it starts, two CPUs to run on, so a pool grants two workers.

    A test whose parts wait for each other (a rendezvous) or whose result depends on two parts running at once
    names this fixture: under a one-CPU pin (``taskset -c 0``) the pool rightly grants one worker and such a test
    could never progress. The pin is widened for the test and restored after. A host with fewer than two CPUs to
    give fails the test rather than skipping it: a skipped overlap test would pass a build that never overlapped."""
    pinned = os.sched_getaffinity(0) if hasattr(os, "sched_getaffinity") else None
    if pinned is not None and len(pinned) < 2:
        _add_a_cpu(pinned)
    try:
        if usable_cpus() < 2:
            pytest.fail("this test needs two CPUs to overlap two workers and the host gives this process one")
        yield
    finally:
        if pinned is not None:
            os.sched_setaffinity(0, pinned)
