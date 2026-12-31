# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the host tests share: the edge ``benchhand`` builds from this checkout in a project of the user's, and a
saved version of one part in that project with a build job directory of it, as the core credits a build from."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pygit2
import pytest
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand_contracts import violations
from benchhand_core.project.manifest import MANIFEST_FILE
from benchhand_core.project.named_save import Saved, SaveRequest, save_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.store import Store, find_store
from benchhand_core.project.ulid import new_ulid
from benchhand_core.project.versions import tree_prefix
from benchhand_core.topopt import BuildSource

RECEIPT = "https://benchhand.dev/contracts/store/receipt.schema.json"
CHECKS = "https://benchhand.dev/contracts/store/checks.schema.json"
PRODUCER = "kernel-build123d"
MATERIALS = '[petg]\nname = "PETG"\ndensity_g_cm3 = 1.27\n\n[petg.mechanical]\ne_mpa = 2000\nnu = 0.35\n'
"""PETG with the elastic data the run takes from the saved version: 2000 MPa and 0.35."""
PART_FILE = 'title = "Block"\nsupply = "make"\nmaterial = "petg"\nprocess = "fdm"\nmodel = "model.py"\n'


def checkout_edge(root: Path, monkeypatch: pytest.MonkeyPatch, *, server: bool = False) -> Edge:
    """The edge ``benchhand`` builds from this checkout in a project of the user's: ``Host.current()``, given no
    built-in folder or manifest, with the user's folders, the environment cache and the project in ``root``, all
    fresh. It reads the user's file as it is, so nothing lists the manifest. The project is a new v8 one, opened.
    Without ``server`` the edge is a one-shot command's, run in the project folder. With it, the edge is the server's,
    started on the project as ``benchhand mcp --project`` does: a server binds its project from that option or a
    client's roots, never from the working folder, so a build job directory in it is the core's to read."""
    project = root / "project"
    project.mkdir(parents=True)
    opened = open_project(project, init=True)
    assert isinstance(opened, Opened), opened
    monkeypatch.setenv("HOME", str(root / "home"))
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(root / "home" / name.lower()))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(root / "cache"))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_WHEELHOUSE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(project)
    return build_edge(project if server else None, Host.current(), server=server)


def hand_built(project: Path, pn: str, files: tuple[bytes, bytes], load_cases: str) -> BuildSource:
    """A saved version of the made part ``pn``, whose ``part.toml`` holds the TOML ``load_cases``, in the open project
    folder ``project``, and a build job directory of it, as ``model.build`` leaves one: the part's STEP and features
    document, ``files``, at its made role and in its kernel's folder, an empty ``checks.json``, the version's manifest
    in its staged ``source``, and the receipt that lists both files, each by its sha256 and size, and the part as
    built. The core holds the build to its receipt, and the load cases to the version commit's ``part.toml``."""
    commit = _saved(project, pn, load_cases)
    opened = open_project(project)
    assert isinstance(opened, Opened), opened
    job_id = new_ulid()
    folder = project / ".benchhand" / "tmp" / f"job-{job_id}"
    store = find_store(project)
    assert isinstance(store, Store)
    tree = store.repo.revparse_single(commit).peel(pygit2.Tree)
    staged = {f"source/{MANIFEST_FILE}": tree[tree_prefix(opened.project_path) + MANIFEST_FILE].data}
    outputs = {f"step/{pn}.step": files[0], f"kernel/build123d/parts/{pn}/features.json": files[1]}
    for role, data in (staged | outputs).items():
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
            for role, data in outputs.items()
        ],
        "parts": [{"pn": pn, "source": "built"}],
    }
    assert violations(RECEIPT, receipt) == []
    (folder / "receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    return BuildSource(job_id, commit, pn)


def _saved(project: Path, pn: str, load_cases: str) -> str:
    """The version commit of a save of ``project`` with the made part ``pn``, printed in PETG. The project's
    ``benchhand.toml`` is left as the edge read it, so its providers stay the ones discovery found."""
    (project / "materials.toml").write_text(MATERIALS, encoding="utf-8")
    part = project / "parts" / pn
    part.mkdir(parents=True)
    (part / "part.toml").write_text(PART_FILE + load_cases, encoding="utf-8")
    (part / "model.py").write_text("# the block's model\n", encoding="utf-8")
    opened = open_project(project)
    assert isinstance(opened, Opened), opened
    saved = save_version(opened, SaveRequest("the block", new_ulid()))
    assert isinstance(saved, Saved), saved
    return str(saved.version_commit)
