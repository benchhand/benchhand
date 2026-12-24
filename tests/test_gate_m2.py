# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The M2 gate's owner scenario (design-v8.7 §14, "M2. Save twice and diff"; release-gate.toml's `gate-m2`): the
installed wheels run M2's flow (tests/_rc_m2.py) on a copy of `gate-test`, the owner's test project.

`gate-test` is private: its records and geometry are never committed. The lead names its folder in
BENCHHAND_GATE_TEST when running the gate. Without it the test fails as "not run", never skips and never passes, so
no gate credit is possible without the real record; tests/test_gate_m1.py's checks of the folder apply. The full
release gate runs this as `pytest -m m2_gate`; the default test run and CI's `--commands-only` gate leave it out.

The record is copied outside this checkout, without its `.git/` and benchhand's local state, and with each link
resolved to a regular file, so the source folder is never written: the test checks every file's digest after. The part field the flow changes is the first number in the first made part's `[parameters]`, else
that part's `title`: gate-test's parts are STEP parts with no parameters."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from _rc_m2 import check_m2, copied, first_edit, run_m2
from _rc_mcp import gate_record, installed_contracts, v8_view
from _rc_wheels import UV, install_wheels

pytestmark = [pytest.mark.m2_gate]


def test_the_installed_server_saves_twice_diffs_restores_and_replays_a_copy_of_the_gate_test_record(
    tmp_path: Path,
) -> None:
    """PR-justified: none; the lead runs it from the full release gate on the private record."""
    record = gate_record()
    assert UV is not None, "the M2 gate installs the wheels with uv"
    venv = install_wheels(tmp_path)
    before = _digests(record)
    project = copied(record, tmp_path / "gate-test")
    edit = first_edit(project)

    run = run_m2(venv, tmp_path, project, edit)

    check_m2(run, project)
    assert _digests(record) == before, "the flow changed the gate-test record it copied"
    assert [tool["name"] for tool in run.tools] == v8_view(installed_contracts(venv))


def _digests(record: Path) -> dict[str, str]:
    """The sha256 of every file of `record`, followed through any link, by its path."""
    return {
        path.relative_to(record).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(record.rglob("*"))
        if path.is_file()
    }
