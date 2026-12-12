# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""O2 enforced from outside the process under test (spec 017 FR-034, FR-050, research R15): a child over its
memory cap or its deadline, or whose grandchild passes the cap, is killed and recorded as an O2 failure, and the
lane starts a fresh child after the cleanup."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from release_eval.oracles import (
    CaseKind,
    OracleId,
    Outcome,
    applicable_oracles,
    bounded,
    case_status,
    declared_limit,
    no_crash,
)
from release_eval.runner import Breach, ChildLimits, Lane, Placement, launched_processes, process_table

CAP = 150 << 20
HOG = "import time\nheld = []\nfor _ in range(100):\n    held.append(b'x' * (10 << 20))\n    time.sleep(0.02)\ntime.sleep(60)"
PARENT_OF = (
    "import subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', {code!r}])\n"
    "print(child.pid, flush=True)\n"
    "time.sleep(60)\n"
)


@pytest.fixture
def placement(tmp_path: Path) -> Placement:
    return Placement(tmp_path, tmp_path)


def alive(pid: int) -> bool:
    return any(process.pid == pid and not process.zombie for process in process_table())


def test_a_child_over_its_memory_cap_is_killed_and_recorded_as_o2(placement: Placement) -> None:
    with Lane().start([sys.executable, "-c", HOG], placement, ChildLimits(CAP)) as child:
        run = child.run(deadline_seconds=60)

    assert run.breach is Breach.memory
    assert run.peak_rss_bytes > CAP
    assert not alive(child.process.pid)
    assert bounded(run, declared_limit("selection.assess", None)).outcome is Outcome.failed


def test_a_child_past_its_deadline_is_killed_and_recorded_as_o2(placement: Placement) -> None:
    with Lane().start(
        [sys.executable, "-c", "import time; time.sleep(60)"], placement, ChildLimits(CAP)
    ) as child:
        run = child.run(deadline_seconds=0.5)

    assert run.breach is Breach.deadline
    assert not alive(child.process.pid)
    o2 = bounded(run, declared_limit("selection.assess", None))
    assert o2.outcome is Outcome.failed
    judged = {OracleId.O1: no_crash(run, {0}), OracleId.O2: o2}
    assert case_status(applicable_oracles(CaseKind.simple), judged) is Outcome.incomplete
    assert judged[OracleId.O2].outcome is Outcome.failed


def test_a_fixture_whose_grandchild_passes_the_cap_is_killed_and_recorded_as_o2(placement: Placement) -> None:
    lane = Lane()
    with lane.start([sys.executable, "-c", PARENT_OF.format(code=HOG)], placement, ChildLimits(CAP)) as child:
        run = child.run(deadline_seconds=60)

    grandchild = int(run.stdout.split()[0])
    assert run.breach is Breach.memory
    assert not alive(grandchild)
    assert bounded(run, declared_limit("selection.assess", None)).outcome is Outcome.failed

    with lane.start([sys.executable, "-c", "print('fresh')"], placement, ChildLimits(CAP)) as fresh:
        assert fresh.run(deadline_seconds=30).stdout == b"fresh\n"


def test_a_session_call_past_its_deadline_reaps_the_server(placement: Placement) -> None:
    echo_once = "import sys, time\nprint(sys.stdin.readline().strip(), flush=True)\ntime.sleep(60)"
    with Lane().start([sys.executable, "-c", echo_once], placement, ChildLimits(CAP), session=True) as child:
        assert child.request(b"first", deadline_seconds=30).stdout == b"first"
        late = child.request(b"second", deadline_seconds=0.5)

    assert late.breach is Breach.deadline
    assert launched_processes(process_table(), child.group) == []
