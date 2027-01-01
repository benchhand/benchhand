# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""M2.11's acceptance through the installed server (design-v8.7 §14; bead bhn-gp6tx.12): create a machine, save,
change one parameter, save again; the diff shows the old and new values with the bump reason, and the first
version's snapshot is unchanged.

The wheels are installed into a fresh venv (tests/_rc_wheels.py), and tests/_rc_mcp.py's scripted stdio client
starts that venv's `benchhand mcp` beside a copy of `tests/fixtures/lamp-fdm` outside this checkout, with a home
folder of its own for the machine library. The client opens the copy with `init`, creates the lamp's printer `h2d`
with `machine.new`, saves, raises LMP-0004's `knuckle_r` from 9.0 to 9.5 with `record.read` and `record.edit`, saves
again and asks `version.diff` for the change. The first version's `.benchhand/version/` tree is read from the copy's
repository before and after the second save."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pygit2
import pytest
from _rc_mcp import Served, init_open
from _rc_wheels import ROOT, UV, install_wheels

LAMP_FDM = ROOT / "tests" / "fixtures" / "lamp-fdm"
PART = "parts/LMP-0004/part.toml"
OLD, NEW = "knuckle_r = 9.0", "knuckle_r = 9.5"
H2D = {"build_volume_mm": [325, 320, 325], "nozzle_mm": [0.4], "hotend_max_c": 350, "bed_max_c": 120}
VERSION_DIR = ".benchhand/version"
PARAMETER = f"{VERSION_DIR}/entities/parameter/LMP-0004/knuckle_r.json"
CHANGED = {"code": "semver.parameter_changed", "bump": "patch", "subject": "LMP-0004/knuckle_r"}
TOUCHED = {"code": "semver.interface_part_touched", "bump": "patch", "ambiguous": True}
"""LMP-0004 is the head that the fit interfaces IF-003, IF-005 and IF-006 name, so its parameter change also
touches an interface part, which the agent confirms."""

pytestmark = [pytest.mark.wheel, pytest.mark.skipif(UV is None, reason="needs uv")]


def version_tree(project: Path, tag: str) -> dict[str, bytes]:
    """Every file under `.benchhand/version/` in the tree of the version `tag`, by its path."""
    repo = pygit2.Repository(str(project))
    tree = repo.revparse_single(f"{tag}^{{commit}}").peel(pygit2.Tree)
    files: dict[str, bytes] = {}
    pending = [(VERSION_DIR, tree[VERSION_DIR])]
    while pending:
        base, folder = pending.pop()
        assert isinstance(folder, pygit2.Tree)
        for entry in folder:
            path = f"{base}/{entry.name}"
            if isinstance(entry, pygit2.Tree):
                pending.append((path, entry))
            else:
                files[path] = repo[entry.id].peel(pygit2.Blob).data
    return files


def ok(envelope: dict[str, Any]) -> dict[str, Any]:
    assert envelope["status"] == "ok", envelope
    return envelope["payload"]


def run_scenario(venv: Path, root: Path) -> None:
    """The acceptance on a copy of lamp-fdm under `root`, through the `benchhand mcp` of `venv`."""
    project = root / "lamp-fdm"
    shutil.copytree(LAMP_FDM, project)
    project = project.resolve()
    home = root / "home"
    home.mkdir()
    served = Served(venv, root, home)
    try:
        ok(init_open(served.call, {"folder": str(project), "init": True}))
        ok(served.call("machine.new", {"process": "fdm", "id": "h2d", "fields": H2D}))
        first = ok(
            served.call("version.save", {"message": "The first lamp", "op_id": "01JH0000000000000000000001"})
        )
        snapshot = version_tree(project, "v0.1.0")
        read = ok(served.call("record.read", {"path": PART}))
        assert OLD in read["text"]
        edit = {"path": PART, "start": read["sha256"], "text": read["text"].replace(OLD, NEW)}
        ok(served.call("record.edit", edit))
        second = ok(
            served.call(
                "version.save", {"message": "A larger knuckle", "op_id": "01JH0000000000000000000002"}
            )
        )
        diff = ok(served.call("version.diff", {"from": "0.1.0", "to": "0.1.1"}))
        served.close()
    finally:
        served.kill()

    assert (first["version"], second["version"], second["suggestion"]["bump"]) == ("0.1.0", "0.1.1", "patch")
    assert diff["changes"] == [
        {
            "kind": "parameter",
            "key": "LMP-0004/knuckle_r",
            "field": "value",
            "op": "changed",
            "before": 9,
            "after": 9.5,
            "reasons": [{**TOUCHED, "subject": "LMP-0004/knuckle_r"}, CHANGED],
        }
    ]
    assert (diff["machines"], diff["reasons"], diff["bump"]) == (
        [],
        [{**TOUCHED, "subject": "LMP-0004"}, CHANGED],
        "patch",
    )
    assert version_tree(project, "v0.1.0") == snapshot
    assert json.loads(snapshot[PARAMETER])["value"] == 9
    assert json.loads(snapshot[f"{VERSION_DIR}/machines/fdm.json"])["machine"]["hotend_max_c"] == 350


def test_through_the_installed_server_the_diff_of_two_saves_shows_the_parameter_change_and_its_reason(
    tmp_path: Path,
) -> None:
    """PR-justified: none; it builds and installs every wheel, so it runs with the `wheel` tests, outside PRs."""
    run_scenario(install_wheels(tmp_path), tmp_path)
