# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The M4 gate's owner scenario (design-v8.7 §14, "M4. Release to someone else"; release-gate.toml's `gate-m4`): the
release tooling's wheels, installed outside this checkout, run M4's flow (tests/_rc_m4.py) on a copy of `gate-test`,
the owner's test project: save and build, prepare, approve, compose, verify, and the recipient's opening of the zip.

`gate-test` is private: its records and geometry are never committed. The lead names its folder in
BENCHHAND_GATE_TEST when running the gate. Without it the test fails as "not run", never skips and never passes, so
no gate credit is possible without the real record; tests/test_gate_m1.py's checks of the folder apply. The full
release gate runs this as `pytest -m m4_gate`; the default test run and CI's `--commands-only` gate leave it out.

The record is copied outside this checkout, without its `.git/` and benchhand's local state, and with each link
resolved to a regular file, so the source folder is never written: the test checks every file's digest after.

`WAIVERS` is the owner's reason for each waiver, by check and reason code. The flow waives a pair only for a reason
listed here, fails on a waivable pair the list doesn't name, and fails on an entry no pair needed, so the list is
held to the record both ways. Each entry is something the record or this host lacks, never a change to the record."""

from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path

import pytest
from _rc_candidate import build_candidate
from _rc_m4 import Waivers, check_m4, run_m4
from _rc_mcp import gate_record, record_digests
from _rc_wheels import UV

pytestmark = [pytest.mark.m4_gate]

RECORD_WAIVERS: Waivers = {
    ("features_present", "features.unread"): (
        "the record's parts are STEP imports, and only a model's drawing_features emits features, so the features its "
        "interfaces name can't be looked up"
    ),
    ("fdm.enclosure", "material.missing"): (
        "the record's material has no [<id>.fdm] table: its source gives no nozzle, bed or enclosure values"
    ),
    ("fdm.temperatures", "material.missing"): (
        "the record's material has no [<id>.fdm] table: its source gives no nozzle, bed or enclosure values"
    ),
    ("fdm.material_supported", "warn"): (
        "the printer made from machine.new's examples lists no materials, so only the material's temperatures are "
        "checked against it"
    ),
    ("fdm.nozzle_layer", "hint.missing"): (
        "the parts' [hints.fdm] state an orientation only: the source names no nozzle or layer height"
    ),
    ("fdm.min_feature", "wall.sampled"): (
        "the sampled thinnest wall is above the limit; sampling bounds nothing, so the part is accepted on the sample"
    ),
    ("requirements_met", "requirement.not_measured"): (
        "the record's requirements bind no check (no quantity, limit or verified_by): its source verifies them by "
        "inspection and physical test"
    ),
}
"""What the gate-test record lacks for a release check, which the owner waives rather than change the record's
design."""


def host_waivers() -> Waivers:
    """What this host lacks for a check, so the record can't be judged on it here."""
    found: dict[tuple[str, str], str] = {}
    if sys.platform == "linux" and platform.machine() in ("aarch64", "arm64"):
        found[("fdm.print_readback", "readback.oracle_missing")] = (
            "lib3mf has no Linux arm64 wheel, so this host can't read the print files back; CI's x86-64 and macOS "
            "runs read them"
        )
    if not (os.environ.get("FREECADCMD") or shutil.which("freecadcmd") or shutil.which("FreeCADCmd")):
        found[("cad.document", "fcstd.freecad_missing")] = (
            "this host has no FreeCAD, so the build makes no FreeCAD document and the handover holds none"
        )
    return found


@pytest.mark.timeout(7200)
def test_the_installed_server_releases_a_copy_of_the_gate_test_record_and_a_recipient_opens_it(
    tmp_path: Path,
) -> None:
    """PR-justified: none; the lead runs it from the full release gate on the private record."""
    record = gate_record()
    assert UV is not None, "the M4 gate installs the wheels with uv"
    before = record_digests(record)
    candidate = build_candidate(tmp_path / "candidate")
    (tmp_path / "user").mkdir()
    waivers = {**RECORD_WAIVERS, **host_waivers()}

    run = run_m4(candidate, tmp_path / "user", record, waivers)

    check_m4(run, waivers)
    assert record_digests(record) == before, "the flow changed the gate-test record it copied"
