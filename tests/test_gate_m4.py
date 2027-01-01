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

`RECORD_WAIVERS` and `host_waivers` are the owner's waivers, each of one check and subject, with the status and reason
codes it is for (tests/_rc_m4.py's `Waiver`). The flow refuses a waivable pair no waiver names, one that shows another
status or codes, one whose code the record or the build doesn't bear out, and a waiver that names no pair, before
any approval, so the list is held to the record both ways. Each entry is something the record or this host lacks,
never a change to the record. The FreeCAD lookup runs on this host before the flow isolates its child, so a managed
install the child's own home would hide is passed to it, and `cad.document` is waived only when the lookup finds
none."""

from __future__ import annotations

import platform
import sys
from pathlib import Path

import pytest
from _rc_candidate import build_candidate
from _rc_m4 import Waiver, check_m4, host_freecad, run_m4
from _rc_mcp import gate_record, record_digests
from _rc_wheels import UV
from benchhand_core.freecad.host import Host

pytestmark = [pytest.mark.m4_gate]

MADE = ("GHA-0001", "GHA-0002")
"""The record's made FDM parts."""
REQUIREMENTS = ("REQ-002", "REQ-004", "REQ-005", "REQ-008", "REQ-009")
"""The record's requirements, none of which binds a check."""
NO_FDM_TABLE = (
    "the record's material has no [<id>.fdm] table: its source gives no nozzle, bed or enclosure values"
)


def _each(
    check: str, subjects: tuple[str, ...], status: str, codes: tuple[str, ...], reason: str
) -> list[Waiver]:
    return [Waiver(check, subject, status, codes, reason) for subject in subjects]


RECORD_WAIVERS: list[Waiver] = [
    Waiver(
        "features_present",
        "project",
        "unknown",
        ("features.unread",),
        "the record's parts are STEP imports, and only a model's drawing_features emits features, so the features its "
        "interfaces name can't be looked up",
    ),
    *_each("fdm.enclosure", MADE, "unknown", ("material.missing",), NO_FDM_TABLE),
    *_each("fdm.temperatures", MADE, "unknown", ("material.missing",), NO_FDM_TABLE),
    *_each(
        "fdm.material_supported",
        MADE,
        "warn",
        (),
        "the owner accepts the exception the design permits: the printer made from machine.new's examples lists no "
        "materials, so nothing confirms it prints the material, and no temperature is checked either, as the material "
        "has no [<id>.fdm] table",
    ),
    *_each(
        "fdm.nozzle_layer",
        MADE,
        "unknown",
        ("hint.missing",),
        "the parts' [hints.fdm] state no nozzle or layer height: the source names neither, only an orientation and "
        "supports",
    ),
    Waiver(
        "fdm.min_feature",
        "GHA-0001",
        "unknown",
        ("wall.sampled",),
        "the sampled thinnest wall is above the limit; sampling bounds nothing, so the part is accepted on the sample",
    ),
    Waiver(
        "fdm.min_feature",
        "GHA-0002",
        "warn",
        (),
        "the owner accepts a declared ribbed feature whose tips are above the rib limit (0.75 x nozzle) but below the "
        "plain wall limit, judged on the machine's values",
    ),
    *_each(
        "joint_sweep",
        ("j-001/high", "j-001/low"),
        "unknown",
        ("sweep.clearance_unbounded",),
        "the owner accepts the overlap at every sampled pose, which a press fit the record declares explains; the "
        "sweep can't bound the clearance between samples",
    ),
    *_each(
        "requirements_met",
        REQUIREMENTS,
        "unknown",
        ("requirement.not_measured",),
        "the record's requirements bind no check (no quantity, limit or verified_by): its source verifies them by "
        "inspection and physical test",
    ),
]
"""What the gate-test record lacks for a release check, which the owner waives rather than change the record's
design. The owner's declarations in the record (features and timeouts) cleared what they could; these are what
remains."""


def host_waivers() -> list[Waiver]:
    """What this host's kernel lacks for a check, so the record can't be judged on it here."""
    if not (sys.platform == "linux" and platform.machine() in ("aarch64", "arm64")):
        return []
    reason = (
        "lib3mf has no Linux arm64 wheel, so the kernel on this host can't read the print files back; no host has "
        "read this record's print files back"
    )
    return _each("fdm.print_readback", MADE, "unknown", ("readback.oracle_missing",), reason)


@pytest.mark.timeout(7200)
def test_the_installed_server_releases_a_copy_of_the_gate_test_record_and_a_recipient_opens_it(
    tmp_path: Path,
) -> None:
    """PR-justified: none; the lead runs it from the full release gate on the private record."""
    record = gate_record()
    assert UV is not None, "the M4 gate installs the wheels with uv"
    before = record_digests(record)
    freecad, freecad_waivers = host_freecad(Host.current())
    waivers = [*RECORD_WAIVERS, *host_waivers(), *freecad_waivers]
    try:
        candidate = build_candidate(tmp_path / "candidate")
        (tmp_path / "user").mkdir()

        run = run_m4(candidate, tmp_path / "user", record, waivers, freecad)

        check_m4(run, waivers)
    finally:
        assert record_digests(record) == before, "the flow changed the gate-test record it copied"
        print(f"the {len(before)} files of the gate-test record are unchanged")  # noqa: T201 - the failure's evidence
