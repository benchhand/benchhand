# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the host tests share: the edge ``benchhand`` builds from this checkout in a project of the user's, and a
build job directory of one part in that project, as the core credits a build from."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand_contracts import violations
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from benchhand_core.topopt import BuildSource

RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
CHECKS = "https://benchhand.dev/contracts/store/checks.schema.json"
PRODUCER = "kernel-build123d"


def checkout_edge(root: Path, monkeypatch: pytest.MonkeyPatch, *, v8: bool = False) -> Edge:
    """The edge ``benchhand`` builds from this checkout in a project of the user's: ``Host.current()``, given no
    built-in folder or manifest, with the user's folders, the environment cache and the project in ``root``, all
    fresh. It reads the user's file as it is, so nothing lists the manifest. With ``v8`` the project is a new v8 one,
    opened, and the edge is the server's, which binds it, so a build job directory in it is the core's to read."""
    project = root / "project"
    project.mkdir(parents=True)
    if v8:
        opened = open_project(project, init=True)
        assert isinstance(opened, Opened), opened
    else:
        (project / "design").mkdir()
    monkeypatch.setenv("HOME", str(root / "home"))
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(root / "home" / name.lower()))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(root / "cache"))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_WHEELHOUSE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(project)
    return build_edge(None, Host.current(), server=v8)


def hand_built(project: Path, pn: str, step: bytes, features: bytes) -> BuildSource:
    """A build job directory of the part ``pn`` in the open project folder ``project``, as ``model.build`` leaves
    one: the part's STEP at its made role, its features document in its kernel's folder, an
    empty ``checks.json`` and the receipt that lists both files, each by its sha256 and size. The version commit is
    one no save made: the core holds the build to its receipt, not to the repository."""
    opened = open_project(project)
    assert isinstance(opened, Opened), opened
    job_id, commit = new_ulid(), hashlib.sha1(pn.encode()).hexdigest()  # noqa: S324 - an id, not a digest
    folder = project / ".benchhand" / "tmp" / f"job-{job_id}"
    files = {f"step/{pn}.step": step, f"kernel/build123d/parts/{pn}/features.json": features}
    for role, data in files.items():
        (folder / role).parent.mkdir(parents=True, exist_ok=True)
        (folder / role).write_bytes(data)
    checks = json.dumps({"format": "benchhand.checks/1", "version_commit": commit, "checks": []}).encode()
    assert violations(CHECKS, json.loads(checks)) == []
    (folder / "checks.json").write_bytes(checks)
    receipt = {
        "job_id": job_id,
        "project_id": opened.project_id,
        "checks_sha256": hashlib.sha256(checks).hexdigest(),
        "recipe": {"version_commit": commit, "inputs": {}},
        "expected": [],
        "outputs": [
            {
                "role": role,
                "subject": pn,
                "sha256": hashlib.sha256(data).hexdigest(),
                "size": len(data),
                "producer": PRODUCER,
            }
            for role, data in files.items()
        ],
    }
    assert violations(RECEIPT, receipt) == []
    (folder / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    return BuildSource(job_id, commit, pn)
