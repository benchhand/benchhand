# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""M2.8's hold cost through the installed server (design-v8.7 §14 M2.8, §21; bead bhn-v5uvu): from wheels installed
into a clean venv, 20 saves of lamp-fdm, each after one parameter change, with each ``HEAD.lock`` hold logged from its
``link()`` to its unlink; the median and the maximum are printed for the host.

The wheels are installed as in tests/test_acceptance_m2_11.py and the installed `benchhand mcp` runs on a copy of
`tests/fixtures/lamp-fdm` outside this checkout. It gets ``BENCHHAND_HOLD_LOG``, the file that
``benchhand_core.project.git_locks`` appends one JSON line to for each lock it releases, so the log is the save's own
and the test only reads it. The test asserts the 20 holds are there and positive; it states no duration. Run it with
``pytest -s -m hold_cost``, as the macos workflow does, to see the line it prints; the median and maximum per host go
to docs/phases/phase-2.md."""

from __future__ import annotations

import json
import platform
import shutil
import statistics
from pathlib import Path
from typing import Any

import pytest
from _rc_mcp import Served, init_open
from _rc_wheels import ROOT, UV, install_wheels

LAMP_FDM = ROOT / "tests" / "fixtures" / "lamp-fdm"
PART = "parts/LMP-0004/part.toml"
SAVES = 20

pytestmark = [pytest.mark.wheel, pytest.mark.hold_cost, pytest.mark.skipif(UV is None, reason="needs uv")]


def ok(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["status"] == "ok", envelope
    return envelope["payload"]


def knuckle(step: int) -> str:
    """The line of LMP-0004 after `step` changes: the fixture's 9.0, raised by 0.1 for each."""
    return f"knuckle_r = {9.0 + step / 10:.1f}"


def head_holds_ns(log: Path) -> list[int]:
    """The hold of each ``HEAD.lock`` release in the log, in nanoseconds, in the order they were logged."""
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    return [line["unlink_ns"] - line["link_ns"] for line in lines if line["lock"] == "HEAD.lock"]


def run_saves(venv: Path, root: Path, log: Path) -> None:
    """A first save of a copy of lamp-fdm, then `SAVES` saves, each after one change of LMP-0004's `knuckle_r`."""
    project = root / "lamp-fdm"
    shutil.copytree(LAMP_FDM, project)
    home = root / "home"
    home.mkdir()
    served = Served(venv, root, home, {"BENCHHAND_HOLD_LOG": str(log)})
    try:
        ok(init_open(served.call, {"folder": str(project.resolve()), "init": True}))
        ok(served.call("version.save", {"message": "The first lamp", "op_id": "01JH0000000000000000000000"}))
        for step in range(SAVES):
            read = ok(served.call("record.read", {"path": PART}))
            assert knuckle(step) in read["text"], read["text"]
            edit = {
                "path": PART,
                "start": read["sha256"],
                "text": read["text"].replace(knuckle(step), knuckle(step + 1)),
            }
            ok(served.call("record.edit", edit))
            saved = ok(
                served.call(
                    "version.save", {"message": f"Knuckle {step + 1}", "op_id": f"01JH{step + 1:022d}"}
                )
            )
            assert saved["version"] == f"0.1.{step + 1}", saved
        served.close()
    finally:
        served.kill()


def test_twenty_saves_from_installed_wheels_each_log_a_head_lock_hold(tmp_path: Path) -> None:
    """PR-justified: none; it builds and installs every wheel, so it runs with the `wheel` tests, outside PRs."""
    log = tmp_path / "hold.jsonl"
    run_saves(install_wheels(tmp_path), tmp_path, log)

    holds = head_holds_ns(log)
    assert len(holds) == SAVES + 1, (
        "one HEAD.lock hold for the first save and one for each of the 20 measured saves"
    )
    measured = [hold / 1e6 for hold in holds[1:]]
    assert all(hold > 0 for hold in measured)
    print(  # noqa: T201 - the measurement's output, which `pytest -s` shows
        f"HOLD COST {platform.system()} {platform.machine()}: {len(measured)} saves, HEAD.lock held "
        f"median {statistics.median(measured):.1f} ms, max {max(measured):.1f} ms; "
        f"each: {', '.join(f'{hold:.1f}' for hold in measured)}"
    )
