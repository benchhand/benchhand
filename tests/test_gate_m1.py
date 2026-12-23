# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The M1 gate's owner scenario (design-v8.7 §14, "The M1 gate's records"; release-gate.toml's `gate-m1`): the
installed wheels serve `benchhand mcp` on a copy of `gate-test`, the owner's test project.

`gate-test` is private: its records and geometry are never committed. The lead names its folder in
BENCHHAND_GATE_TEST when running the gate. Without it the test fails as "not run", never skips and never passes, so
no gate credit is possible without the real record. `gate-mount`, the same project's mount, isn't named yet (O5),
so the gate runs on `gate-test` alone. The full release gate runs this as `pytest -m m1_gate`; the default test run
and CI's `--commands-only` gate leave it out.

The record is copied outside this checkout, without its `.git/` and benchhand's local state, so the source folder is
never written. A scripted stdio client then lists the tools, opens the copy (with `init` when the copy holds no
project id yet, as `project.not_found`'s next action says), takes the guide, reads `benchhand.toml` and each part's
`part.toml` as written, and runs `env.doctor`."""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

import pytest
from _rc_mcp import INSTRUCTIONS, M1_TOOLS, Served, installed_contracts, v8_view
from _rc_wheels import UV, install_wheels

GATE_RECORD = "BENCHHAND_GATE_TEST"
PROJECT_FILE = "benchhand.toml"
SMOKE_PREFIX = "LMP-"
"""The part-number prefix of the committed lamp fixtures, M1.7's smoke test, which never earns the gate."""
NOT_RUN = (
    f"not run: {GATE_RECORD} names no gate-test record; set it to the folder of the owner's gate-test project to run "
    "the M1 gate"
)

pytestmark = [pytest.mark.m1_gate]


def _gate_record() -> Path:
    """The gate-test folder BENCHHAND_GATE_TEST names; the test fails as not run when it names none."""
    given = os.environ.get(GATE_RECORD, "")
    if not given:
        pytest.fail(NOT_RUN, pytrace=False)
    folder = Path(given).expanduser().resolve()
    if not (folder / PROJECT_FILE).is_file():
        pytest.fail(f"not run: {GATE_RECORD} names {folder}, which holds no {PROJECT_FILE}", pytrace=False)
    parts = sorted(path.parent.name for path in folder.glob("parts/*/part.toml"))
    if not 3 <= len(parts) <= 5:
        pytest.fail(
            f"not run: gate-test holds 3 to 5 parts (design §14), {folder} holds {len(parts)}", pytrace=False
        )
    if any(part.startswith(SMOKE_PREFIX) for part in parts):
        pytest.fail(
            f"not run: {folder} holds the lamp smoke fixture's parts, not the owner's gate-test",
            pytrace=False,
        )
    return folder


def _open(served: Served, project: Path) -> dict:
    """``project.open`` on ``project``, with ``init`` only when the refusal is ``project.not_found`` and names it."""
    opened = served.call("project.open", {"folder": str(project)})
    if opened["status"] == "refused" and [f["code"] for f in opened["findings"]] == ["project.not_found"]:
        assert [(a["tool"], a["arguments"]) for a in opened["next_actions"]] == [
            ("project.open", {"folder": str(project), "init": True})
        ]
        opened = served.call("project.open", {"folder": str(project), "init": True})
    return opened


def test_the_installed_server_opens_and_reads_a_copy_of_the_gate_test_record(tmp_path: Path) -> None:
    """PR-justified: none; the lead runs it from the full release gate on the private record."""
    record = _gate_record()
    assert UV is not None, "the M1 gate installs the wheels with uv"
    venv = install_wheels(tmp_path)
    contracts = installed_contracts(venv)
    project = (tmp_path / "gate-test").resolve()
    shutil.copytree(record, project, symlinks=True, ignore=shutil.ignore_patterns(".git", ".benchhand"))
    parts = sorted(path.relative_to(project).as_posix() for path in project.glob("parts/*/part.toml"))
    served = Served(venv, tmp_path, tmp_path)
    try:
        tools = served.request("tools/list", {})["tools"]
        opened = _open(served, project)
        guide = served.call("flow.guide", {})
        read = {path: served.call("record.read", {"path": path}) for path in [PROJECT_FILE, *parts]}
        doctor = served.call("env.doctor", {})
        served.close()
    finally:
        served.kill()

    assert served.initialized["instructions"] == INSTRUCTIONS
    assert [tool["name"] for tool in tools] == v8_view(contracts)
    assert M1_TOOLS <= set(v8_view(contracts))
    assert opened["status"] == "ok", opened["findings"]
    assert opened["payload"]["root"] == str(project)
    assert guide["status"] == "ok", guide["findings"]
    assert guide["next_actions"], "the guide names no next action on the gate record"
    assert parts, "the gate record holds no parts/*/part.toml"
    for path, envelope in read.items():
        assert envelope["status"] == "ok", (path, envelope["findings"])
        data = (project / path).read_bytes()
        expected = {"path": path, "text": data.decode("utf-8"), "sha256": hashlib.sha256(data).hexdigest()}
        assert envelope["payload"] == expected
    assert doctor["status"] == "ok", doctor["findings"]
