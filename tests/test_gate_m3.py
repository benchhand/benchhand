# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The M3 gate's owner scenario (design-v8.7 §14, "M3. Build a saved version"; release-gate.toml's `gate-m3`): the
release tooling's wheels, installed outside this checkout, run M3's flow (tests/_rc_m3.py) on a copy of `gate-test`,
the owner's test project.

`gate-test` is private: its records and geometry are never committed. The lead names its folder in
BENCHHAND_GATE_TEST when running the gate. Without it the test fails as "not run", never skips and never passes, so
no gate credit is possible without the real record; tests/test_gate_m1.py's checks of the folder apply. The full
release gate runs this as `pytest -m m3_gate`; the default test run and CI's `--commands-only` gate leave it out.

The record is copied outside this checkout, without its `.git/` and benchhand's local state, and with each link
resolved to a regular file, so the source folder is never written: the test checks every file's digest after. The
input the flow changes for the cache miss is the first number in the first made FDM part's `[parameters]`, else a
`note` in that part's `[hints.fdm]`: gate-test's parts are STEP parts with no parameters."""

from __future__ import annotations

from pathlib import Path

import pytest
from _rc_candidate import build_candidate
from _rc_m3 import check_m3, run_m3
from _rc_mcp import gate_record, record_digests
from _rc_wheels import UV

pytestmark = [pytest.mark.m3_gate]


@pytest.mark.timeout(7200)
def test_the_installed_server_builds_a_copy_of_the_gate_test_record_and_reuses_its_parts(
    tmp_path: Path,
) -> None:
    """PR-justified: none; the lead runs it from the full release gate on the private record."""
    record = gate_record()
    assert UV is not None, "the M3 gate installs the wheels with uv"
    before = record_digests(record)
    candidate = build_candidate(tmp_path / "candidate")
    (tmp_path / "user").mkdir()

    run = run_m3(candidate, tmp_path / "user", record)

    check_m3(run)
    assert record_digests(record) == before, "the flow changed the gate-test record it copied"
