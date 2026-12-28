# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release candidate 9 acceptance (docs/release/candidates.md): the M3 gate of design-v8.7 §14, "Build a saved
version", run from the release tooling's wheels installed outside this checkout. The release gate runs it as
`pytest -m rc9`.

tests/_rc_m3.py's flow drives the installed `benchhand mcp` over stdio on a copy of `tests/fixtures/lamp-fdm-fea`:
`lamp-fdm` with one load case on LMP-0001's base plate, so the build runs the static analysis too. It saves 0.1.0
and builds it as a job into its job directory; it saves 0.1.1 after a change to `spec.md` alone, whose build reuses
the parts from the part cache; and it saves 0.1.2 after LMP-0004's `shade_wall` goes from 2.4 to 3.0 mm, whose
build misses for LMP-0004, and for LMP-0001 on a host without gmsh and ccx. Each build's receipt, `checks.json` and outputs, the print-file readback, the joint
sweep and the static analysis are asserted on their payloads and files, and `flow.guide` after each. A provider this
host lacks gives its documented outcome, never a skip: lib3mf on Linux arm64 (`readback.oracle_missing`), gmsh and
ccx (`fea.solver_missing`). The M3 gate itself runs the same flow on the owner's gate-test record, in
tests/test_gate_m3.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from _rc_candidate import build_candidate
from _rc_m3 import Consumed, check_m3, lib3mf_missing, run_m3, solver_on_path
from _rc_wheels import ROOT, UV

LAMP_FDM_FEA = ROOT / "tests" / "fixtures" / "lamp-fdm-fea"
SHADE_WALL = Consumed("LMP-0004", ("parameters",), "shade_wall", 3.0)
"""LMP-0004's shade wall, 2.4 mm in the fixture: a parameter its model reads, so its part key changes."""
LAMP_ALL = ["LMP-0001", "LMP-0003", "LMP-0004", "LMP-0008", "LMP-0009", "LMP-0010"]
UNBOUNDED = frozenset({"LMP-0004"})
"""The parts whose fresh readback in build A is `unknown` with `readback.not_compared` where lib3mf reads the files:
at the 2.4 mm shade wall the export's own mesh of LMP-0004's rim torus lies 0.170 mm from it, past the 0.155 mm
reach, so the readback can't vouch for it (bhn-iradr). At build C's 3.0 mm the bound holds every face of it, its
shade's B-spline and revolution faces too, and its readback passes (bhn-l0vrv). Build B reuses it."""
TRAVEL = {"quantity": "travel", "unit": "deg", "value": 45}
"""j-003's travel each side of nominal: the lamp head's 45 deg range, which nothing meets (M3.12b)."""

pytestmark = [pytest.mark.rc9, pytest.mark.skipif(UV is None, reason="needs uv")]


@pytest.mark.timeout(7200)
def test_the_installed_server_builds_a_saved_lamp_reuses_its_parts_and_misses_an_edited_one(
    tmp_path: Path,
) -> None:
    """PR-justified: none; it stamps and builds the candidate, every provider environment and three lamp builds, so
    only the release gate and the macos workflow run it, outside PRs: the default run and the wheels job leave it
    out."""
    candidate = build_candidate(tmp_path / "candidate")
    (tmp_path / "user").mkdir()

    run = run_m3(candidate, tmp_path / "user", LAMP_FDM_FEA, SHADE_WALL)

    check_m3(run, {"A": UNBOUNDED})
    a, b, c = (run.builds[name] for name in ("A", "B", "C"))
    assert (a.version, b.version, c.version) == ("0.1.0", "0.1.1", "0.1.2")
    for build in (a, b, c):
        assert sorted(build.rows()) == LAMP_ALL
        sweep = build.results("joint_sweep")
        assert {subject: (row["status"], row.get("measured")) for subject, row in sweep.items()} == {
            "j-003/low": ("pass", TRAVEL),
            "j-003/high": ("pass", TRAVEL),
            **{joint: ("not_applicable", None) for joint in ("j-007", "j-008", "j-009")},
        }
        assert sorted(build.results("fea.strength")) == ["LMP-0001/head"]
    assert c.rows()["LMP-0004"]["source"] == "built"
    missing = ("unknown", "readback.oracle_missing")
    built_a = missing if lib3mf_missing() else ("unknown", "readback.not_compared")
    # Build B reuses build A's part, so its row is A's (#1473); build C rebuilds it at 3.0 mm and its readback passes.
    head = [build.results("fdm.print_readback")["LMP-0004"] for build in (a, b, c)]
    assert [(row["status"], row.get("reason")) for row in head] == [
        built_a,
        built_a,
        missing if lib3mf_missing() else ("pass", None),
    ]
    reused = {"LMP-0003", "LMP-0008", "LMP-0009", "LMP-0010"} | (
        {"LMP-0001"} if solver_on_path(run.env) else set()
    )
    assert {pn for pn, row in c.rows().items() if row["source"] == "reused"} == reused
