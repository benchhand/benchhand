# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The build speed record of a candidate and the table that compares two (tools/ci/build_speed.py; bead bhn-7tkbu):
a build's top-level stages summed by name, the nested ones kept as listed, and a change column per stage."""

from __future__ import annotations

from pathlib import Path

import build_speed

RUNNER = {"platform": "Linux", "cpus": 4, "load": [1.0, 2.0, 3.0]}
STAGES = [
    {"stage": "provider_start", "detail": "kernel-cadquery", "offset_s": 0.1, "seconds": 1.2},
    {"stage": "parts", "offset_s": 0.0, "seconds": 10.0},
    {
        "stage": "request",
        "detail": "kernel-build123d kernel/inspect joint_sweep",
        "offset_s": 12.0,
        "seconds": 20.0,
    },
    {"stage": "checks", "offset_s": 11.0, "seconds": 30.0},
]


def test_a_record_sums_the_top_level_stages_and_a_comparison_shows_each_stage_s_change(
    tmp_path: Path,
) -> None:
    """The record's top-level stages are the build's own, not the requests inside them, and its total is the last
    stage's end. Two records compare stage by stage, a stage one of them lacks left blank, with the runners below."""
    old = build_speed.record(STAGES, fixture="lamp-fdm-full", candidate="rc.11", before=RUNNER, after=RUNNER)
    faster = [{**each, "seconds": each["seconds"] / 2} for each in STAGES if each["stage"] != "parts"]
    new = build_speed.record(faster, fixture="lamp-fdm-full", candidate="rc.12", before=RUNNER, after=RUNNER)
    path = tmp_path / "speed" / "build-speed.json"
    build_speed.write(path, new)

    assert old["top_level"] == {"parts": 10.0, "checks": 30.0}
    assert old["total_s"] == 41.0
    assert build_speed.load(path) == new
    table = build_speed.compare(old, new)
    assert "| parts | 10.0 |  |  |" in table
    assert "| checks | 30.0 | 15.0 | -15.0 |" in table
    assert "| **total** | **41.0** | **26.0** | **-15.0** |" in table
    assert "- rc.11: 4 CPUs, load 1/2/3 at the start, Linux" in table
    labelled = build_speed.compare(old, new, ("main", "branch"))
    assert labelled.startswith("| Stage | main | branch | Change |")
    assert "- branch: 4 CPUs" in labelled
