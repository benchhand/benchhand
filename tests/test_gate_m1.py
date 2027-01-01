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
import shutil
from pathlib import Path
from typing import Any

import pytest
from _rc_mcp import (
    INSTRUCTIONS,
    M1_TOOLS,
    PROJECT_FILE,
    Served,
    gate_record,
    installed_contracts,
    open_or_init,
    v8_view,
)
from _rc_wheels import UV, install_wheels

pytestmark = [pytest.mark.m1_gate]

MAX_PAGES = 512


def read_whole(served: Served, path: str) -> dict[str, Any]:
    """The first ``record.read`` envelope of ``path`` with the texts of every page it gives joined into one payload
    of its path, text and whole-file sha256, following ``next_offset`` (bead bhn-j971k): a part.toml past the result
    bound reads in pages. A page whose sha256 differs from the first's, a file changed meanwhile, stays visible as a
    second digest."""
    first = served.call("record.read", {"path": path})
    if first["status"] != "ok":
        return first
    payloads = [first["payload"]]
    while "next_offset" in payloads[-1]:
        assert len(payloads) < MAX_PAGES, path
        offset = payloads[-1]["next_offset"]
        page = served.call("record.read", {"path": path, "offset": offset})
        assert page["status"] == "ok", (path, page["findings"])
        payloads.append(page["payload"])
    digests = sorted({payload["sha256"] for payload in payloads})
    text = "".join(payload["text"] for payload in payloads)
    return {
        **first,
        "payload": {"path": path, "text": text, "sha256": digests[0] if len(digests) == 1 else digests},
    }


def test_the_installed_server_opens_and_reads_a_copy_of_the_gate_test_record(tmp_path: Path) -> None:
    """PR-justified: none; the lead runs it from the full release gate on the private record."""
    record = gate_record()
    assert UV is not None, "the M1 gate installs the wheels with uv"
    venv = install_wheels(tmp_path)
    contracts = installed_contracts(venv)
    project = (tmp_path / "gate-test").resolve()
    shutil.copytree(record, project, symlinks=True, ignore=shutil.ignore_patterns(".git", ".benchhand"))
    parts = sorted(path.relative_to(project).as_posix() for path in project.glob("parts/*/part.toml"))
    served = Served(venv, tmp_path, tmp_path)
    try:
        tools = served.request("tools/list", {})["tools"]
        opened = open_or_init(served, project)
        guide = served.call("flow.guide", {})
        read = {path: read_whole(served, path) for path in [PROJECT_FILE, *parts]}
        doctor = served.call("env.doctor", {})
        served.close()
    finally:
        served.kill()

    assert served.initialized["instructions"].startswith(INSTRUCTIONS)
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
        digest = hashlib.sha256(data).hexdigest()
        assert envelope["payload"] == {"path": path, "text": data.decode("utf-8"), "sha256": digest}, path
    assert doctor["status"] == "ok", doctor["findings"]
