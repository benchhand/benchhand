# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The workers a pool grants, against the CPUs the process may use (spec 016, FR-068; bead bhn-ktmb.speckit.implement.2).

The pin is real: the test sets this process's affinity to one CPU, as ``taskset -c <n>`` does, and reports many
more CPUs on the machine, as a pinned process on a big host sees."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from benchhand_kernel.pool import worker_count

pytestmark = pytest.mark.skipif(
    not hasattr(os, "sched_setaffinity"), reason="this platform has no CPU affinity to pin (Linux has)"
)


@pytest.fixture
def one_cpu_of_eight(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The process pinned to the one CPU it runs on, while ``os.cpu_count()`` says the machine has eight."""
    before = os.sched_getaffinity(0)
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    os.sched_setaffinity(0, {min(before)})
    try:
        yield
    finally:
        os.sched_setaffinity(0, before)


@pytest.mark.usefixtures("one_cpu_of_eight")
@pytest.mark.parametrize(("parts", "granted"), [(20, None), (20, 4), (20, 12), (5, 3)])
def test_a_process_pinned_to_one_cpu_gets_exactly_one_worker_however_many_the_machine_has(
    parts: int, granted: int | None
) -> None:
    assert os.cpu_count() == 8
    assert len(os.sched_getaffinity(0)) == 1

    assert worker_count(parts, granted) == 1
