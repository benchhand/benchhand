# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Release candidate 6 acceptance (docs/release/candidates.md): the M2 gate of design-v8.7 §14, "Save twice and
diff", run from installed wheels outside this checkout. The release gate runs it as `pytest -m rc6`.

The wheels are installed into a fresh venv (tests/_rc_wheels.py), and tests/_rc_m2.py's flow drives that venv's
`benchhand mcp` over stdio on a copy of `tests/fixtures/lamp-fdm` outside the checkout: open; create the printer
`h2d` through the guided `machine.new`; save 0.1.0; raise LMP-0004's `knuckle_r` from 9.0 to 9.5 and lower the
printer's `hotend_max_c` from 350 to 300; save 0.1.1; list; diff the two, and 0.1.1 against `@working` after an
unsaved 9.75; write a proposed decision and read it back; restore 0.1.0; approve a second decision and retitle a
third that `spec.md` links to; a restore of 0.1.1 killed with SIGKILL once the part is installed, finished by
`write.replay` with `resume` in the copy and with `abort` in a second copy of it; then `record.read` and
`flow.guide`. Each step is asserted by its payload and finding codes, never its
prose. The M2 gate itself runs the same flow on the owner's gate-test record, in tests/test_gate_m2.py.

The record the flow copies has its `spec.md` linked to a file outside it, which the copy resolves to a regular
file, so the flow never writes through it; a copy that still holds such a link is refused before any server starts
(fix2: the owner scenario never writes into the source record).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from _rc_m2 import SPEC, Edit, check_m2, copied, run_m2
from _rc_mcp import installed_contracts, v8_view
from _rc_wheels import ROOT, UV, install_wheels

LAMP_FDM = ROOT / "tests" / "fixtures" / "lamp-fdm"
KNUCKLE = Edit("LMP-0004", "parameter", "knuckle_r", 9.0, 9.5, 9.75)
CHANGED = {"code": "semver.parameter_changed", "bump": "patch", "subject": "LMP-0004/knuckle_r"}
TOUCHED = {"code": "semver.interface_part_touched", "bump": "patch", "ambiguous": True}
"""LMP-0004 is the head that the fit interfaces IF-003, IF-005 and IF-006 name, so its parameter change also
touches an interface part, which the agent confirms."""
MACHINE = {"code": "machine.changed", "bump": "patch", "subject": "fdm", "ambiguous": True}

pytestmark = [pytest.mark.wheel, pytest.mark.rc6, pytest.mark.skipif(UV is None, reason="needs uv")]


def test_the_installed_server_saves_twice_diffs_restores_and_replays_a_copy_of_lamp_fdm(
    tmp_path: Path,
) -> None:
    """PR-justified: none; it builds and installs every wheel, so it runs with the `wheel` tests, outside PRs."""
    venv = install_wheels(tmp_path)
    source, sentinel = _linked_record(tmp_path)
    linked = sentinel.read_bytes()
    project = copied(source, tmp_path / "lamp-fdm")

    run = run_m2(venv, tmp_path, project, KNUCKLE)

    check_m2(run, project)
    assert sentinel.read_bytes() == linked, "the flow wrote through the record's spec.md link"
    assert [tool["name"] for tool in run.tools] == v8_view(installed_contracts(venv))
    assert run.versions() == ("0.1.0", "0.1.1")
    assert run.payload("save.B")["suggestion"]["reasons"] == [
        MACHINE,
        {**TOUCHED, "subject": "LMP-0004"},
        CHANGED,
    ]
    diff = run.payload("diff.A.B")
    assert diff["changes"] == [
        {**KNUCKLE.change(9, 9.5), "reasons": [{**TOUCHED, "subject": "LMP-0004/knuckle_r"}, CHANGED]}
    ]
    assert diff["machines"] == [
        {
            "process": "fdm",
            "field": "hotend_max_c",
            "op": "changed",
            "before": 350,
            "after": 300,
            "reasons": [MACHINE],
        }
    ]
    assert diff["bump"] == "patch"
    assert run.payload("diff.B.working")["changes"][0]["after"] == 9.75
    assert run.payload("write.first")["path"] == "decisions/DR-001-check-the-m2-flow.md"
    assert run.payload("restore.A")["version"] == "0.1.0"
    assert run.payload("approve")["path"] == "decisions/DR-001-approve-the-m2-flow.md"
    assert run.payload("retitle")["path"] == "decisions/DR-002-renamed-by-the-m2-gate.md"
    assert b"knuckle_r = 9.5\n" in run.states["resumed.installed"].files[KNUCKLE.path]


def _linked_record(tmp_path: Path) -> tuple[Path, Path]:
    """A copy of lamp-fdm whose `spec.md` is a link to a file outside it, the sentinel, which holds its bytes."""
    source = tmp_path / "linked-record"
    shutil.copytree(LAMP_FDM, source)
    sentinel = tmp_path / "sentinel-spec.md"
    sentinel.write_bytes((source / SPEC).read_bytes())
    (source / SPEC).unlink()
    (source / SPEC).symlink_to(sentinel)
    return source, sentinel


def test_a_copy_whose_spec_md_links_outside_it_is_refused_before_the_flow_and_the_target_is_never_written(
    tmp_path: Path,
) -> None:
    """A copy that kept the record's link would let the flow's own edit of `spec.md`, or a restore, write through
    it into the record: the flow refuses such a copy before any server starts, and the file it names keeps its
    bytes whatever the outcome."""
    source, sentinel = _linked_record(tmp_path)
    linked = sentinel.read_bytes()
    project = tmp_path / "kept-link"
    shutil.copytree(source, project, symlinks=True)

    try:
        run_m2(tmp_path / "no-venv", tmp_path, project, KNUCKLE)
    except AssertionError as refused:
        outcome = str(refused)
    else:
        outcome = "ran"

    assert sentinel.read_bytes() == linked
    assert "resolves outside the copy" in outcome, outcome
