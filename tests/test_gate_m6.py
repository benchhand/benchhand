# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The M6 gate's owner scenario (design-v8.8-m6 §14, "The M6 gate (rc.12)"; release-gate.toml's `gate-m6`): the
release tooling's wheels, installed outside this checkout, run M6's gate flow (tests/_rc_m6.py) on a copy of
`gate-test`, the owner's test project, extended by hand in M6.R with one `[drawing]` table, one `tool_access` step and
one load case, each mapped in its `MAPPING.md`: `serve` and the companion on two saved versions, a build's sheet,
tool reach and FEA picture, `lamp-fdm-motion`'s motion result from the same wheels, and a waived release with its bed layouts and `okh.toml`, verified.

`gate-test` is private: its records and geometry are never committed. The lead names its folder in
BENCHHAND_GATE_TEST when running the gate. Without it the test fails as "not run", never skips and never passes;
tests/test_gate_m1.py's checks of the folder apply. A record without M6.R's additions gives no credit for them: the
failure names each kind it lacks. The full release gate runs this as `pytest -m m6_gate`; the default test run and
CI's `--commands-only` gate leave it out.

The record is copied outside this checkout, as the M4 gate copies it, and the source folder is never written: the
test checks every file's digest after.

The waivers are proposals for the owner's approval: the M4 gate's (tests/test_gate_m4.py), the same ones for the push
tube GHA-0120 that M6.R added as the tool's envelope, and those for what the additions bring and the record doesn't
state: the retainers of the two steps, the fit limit source the flow doesn't list, and the load case's unconverged
solve. One is applied only when `release.approve` accepts it; a release refused at `release.prepare` applies none.
Nothing that step 2 credits has a proposed waiver: a sheet or a tool reach the build doesn't give stays unwaived, so
it blocks step 3's approval too."""

from __future__ import annotations

import platform
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from _rc_candidate import build_candidate
from _rc_m4 import Waiver, host_freecad
from _rc_m6 import check_m6, run_m6
from _rc_mcp import gate_record, record_digests
from _rc_wheels import UV
from benchhand_core.freecad.host import Host
from test_gate_m4 import RECORD_WAIVERS as M4_WAIVERS

pytestmark = [pytest.mark.m6_gate, pytest.mark.enable_socket]

MADE = ("GHA-0001", "GHA-0002", "GHA-0120")
"""The made FDM parts of the extended record: M4's two and the push tube."""
TOOL = "GHA-0120"


def _for_the_tool() -> list[Waiver]:
    """M4's waivers of GHA-0001's FDM checks, for the push tube: its record states what GHA-0001's does, an
    orientation and supports and no nozzle or layer height, in the same material."""
    return [
        replace(w, subject=TOOL) for w in M4_WAIVERS if w.subject == "GHA-0001" and w.check.startswith("fdm.")
    ]


RECORD_WAIVERS: list[Waiver] = [
    *M4_WAIVERS,
    *_for_the_tool(),
    Waiver(
        "drawing.limit_source",
        "GHA-0002/IF-011",
        "unknown",
        ("check.excluded",),
        "the record's flow.toml, kept from the M1 gate, lists no drawing.limit_source, so the fit's limit source on "
        "the sheet isn't assessed",
    ),
    *(
        Waiver(
            "assembly_order",
            step,
            "unknown",
            ("order.undecided",),
            f"the retainer that holds the part {step} places, and its step, aren't in the gate-test record ({held}), "
            "so no step is known to hold it",
        )
        for step, held in (("s-bearing", "GHA-0114, s-retainer"), ("s-ring", "GHA-0003, s-cring"))
    ),
    *(
        Waiver(
            check,
            "GHA-0002/axial_pull",
            "unknown",
            ("fea.not_converged",),
            "the load case M6.R added solves at five mesh levels but its largest displacement still changes by 3 % or "
            "more between the last two, so it gives no measured value; its picture is in the build, and no check reads "
            "it. strength_mpa is the owner's figure for the part as printed, and the source states none",
        )
        for check in ("fea.stiffness", "fea.strength")
    ),
]
"""What the extended gate-test record lacks for a release check: the waivers the gate proposes to the owner, each
applied only once `release.approve` accepts it. A release that stops at `release.prepare` applies none, and the
owner's decision on them is pending."""


def host_waivers() -> list[Waiver]:
    """What this host's kernel lacks for a check: on Linux arm64 lib3mf, as the M4 gate states it, for every made
    part; elsewhere the readback's reach on the two parts from the source's STEP (docs/design/print-readback-reach.md),
    whose print files lib3mf reads but can't hold to the STEP. The push tube's are read back and pass."""
    if sys.platform == "linux" and platform.machine() in ("aarch64", "arm64"):
        reason = (
            "lib3mf has no Linux arm64 wheel, so the kernel on this host can't read the print files back; the "
            "readback runs on Linux x86-64"
        )
        return [
            Waiver("fdm.print_readback", pn, "unknown", ("readback.oracle_missing",), reason) for pn in MADE
        ]
    reason = (
        "lib3mf reads the print files back, but the export's own mesh of the STEP lies too far from it to tell a "
        "correct file from a wrong one (readback.not_compared, docs/design/print-readback-reach.md)"
    )
    return [
        Waiver("fdm.print_readback", pn, "unknown", ("readback.not_compared",), reason) for pn in MADE[:2]
    ]


@pytest.mark.timeout(10800)
def test_the_installed_server_serves_builds_and_releases_a_copy_of_the_extended_gate_test_record(
    tmp_path: Path,
) -> None:
    """PR-justified: none; the lead runs it from the full release gate on the private record."""
    record = gate_record()
    assert UV is not None, "the M6 gate installs the wheels with uv"
    before = record_digests(record)
    freecad, freecad_waivers = host_freecad(Host.current())
    waivers = [*RECORD_WAIVERS, *host_waivers(), *freecad_waivers]
    try:
        candidate = build_candidate(tmp_path / "candidate")
        (tmp_path / "user").mkdir()

        run = run_m6(candidate, tmp_path / "user", record, waivers, freecad)

        check_m6(run, waivers)
    finally:
        assert record_digests(record) == before, "the flow changed the gate-test record it copied"
        print(f"the {len(before)} files of the gate-test record are unchanged")  # noqa: T201 - the failure's evidence
