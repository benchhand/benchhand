# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures the kernel suites share."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from benchhand_kernel.pool import usable_cpus


@pytest.fixture
def two_slots() -> Iterator[None]:
    """Leaves this process, and the providers and workers it starts, two CPUs to run on, so a pool grants two workers.

    A test whose parts wait for each other (a rendezvous) or whose result depends on two parts running at once
    names this fixture: under a one-CPU pin (``taskset -c 0``) the pool rightly grants one worker and such a test
    could never progress. The pin is widened for the test and restored after. A host with fewer than two CPUs to
    give fails the test rather than skipping it: a skipped overlap test would pass a build that never overlapped."""
    pinned = os.sched_getaffinity(0) if hasattr(os, "sched_getaffinity") else None
    if pinned is not None and len(pinned) < 2:
        others = {cpu for cpu in range(os.cpu_count() or 1) if cpu not in pinned}
        for cpu in sorted(others)[:1]:
            try:
                os.sched_setaffinity(0, pinned | {cpu})
            except OSError:
                break  # the host's cpuset forbids it: the check below fails the test
    try:
        if usable_cpus() < 2:
            pytest.fail("this test needs two CPUs to overlap two workers and the host gives this process one")
        yield
    finally:
        if pinned is not None:
            os.sched_setaffinity(0, pinned)
