# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A saved version of one part with a build job directory of it, as the core credits a build from, made by the
functions the build itself uses (``open_job``, ``write_receipt``) and no kernel. The topopt-scikit host tests build
their job directory with it (``providers/topopt-scikit/host_tests``), and a core test reads the same directory
through the evidence reader on every pull request, with no gmsh or FreeCAD, so a change to what the core binds a
part row to (bead bhn-vtrqj) breaks the pull request that makes it, not a qualification run after the merge (bead
bhn-1ha4o). The tests the root pytest config collects reach this module through its ``pythonpath``."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from benchhand_contracts import violations
from benchhand_contracts.schema_ids import contract_id
from benchhand_core.project.job import Job, open_job, write_receipt
from benchhand_core.project.named_save import Saved, SaveRequest, save_version
from benchhand_core.project.open import Opened, open_project
from benchhand_core.project.ulid import new_ulid
from benchhand_core.topopt import BuildSource

RECEIPT = contract_id("store/receipt.schema.json")
CHECKS = contract_id("store/checks.schema.json")
PRODUCER = "kernel-build123d"
MATERIALS = '[petg]\nname = "PETG"\ndensity_g_cm3 = 1.27\n\n[petg.mechanical]\ne_mpa = 2000\nnu = 0.35\n'
"""PETG with the elastic data the run takes from the saved version: 2000 MPa and 0.35."""
PART_FILE = 'title = "Block"\nsupply = "make"\nmaterial = "petg"\nprocess = "fdm"\nmodel = "model.py"\n'


def hand_built(project: Path, pn: str, files: tuple[bytes, bytes], load_cases: str) -> BuildSource:
    """A saved version of the made part ``pn``, whose ``part.toml`` holds the TOML ``load_cases``, in the open project
    folder ``project``, and a build job directory of it, as ``model.build`` leaves one: the version's source staged by
    ``open_job``, as the build stages it, the part's STEP and features document, ``files``, at its made role and in
    its kernel's folder, an empty ``checks.json``, and the receipt ``write_receipt`` publishes, listing both files,
    each by its sha256 and size, and the part as built with no key. The core holds the build to its receipt, the
    part's row to the staged source the version commit gives (bead bhn-vtrqj), and the load cases to the version
    commit's ``part.toml``."""
    version, commit = _saved(project, pn, load_cases)
    opened = open_project(project)
    assert isinstance(opened, Opened), opened
    job = open_job(opened, version)
    assert isinstance(job, Job), job
    outputs = {f"step/{pn}.step": files[0], f"kernel/build123d/parts/{pn}/features.json": files[1]}
    for role, data in outputs.items():
        (job.folder / role).parent.mkdir(parents=True, exist_ok=True)
        (job.folder / role).write_bytes(data)
    checks = json.dumps({"format": "benchhand.checks/1", "version_commit": commit, "checks": []}).encode()
    assert violations(CHECKS, json.loads(checks)) == []
    (job.folder / "checks.json").write_bytes(checks)
    rows = [
        {
            "role": role,
            "subject": pn,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "producer": PRODUCER,
        }
        for role, data in outputs.items()
    ]
    receipt = write_receipt(
        job,
        checks_sha256=hashlib.sha256(checks).hexdigest(),
        outputs=rows,
        parts=[{"pn": pn, "source": "built"}],
    )
    assert isinstance(receipt, Path), receipt
    assert violations(RECEIPT, json.loads(receipt.read_bytes())) == []
    return BuildSource(job.job_id, commit, pn)


def _saved(project: Path, pn: str, load_cases: str) -> tuple[str, str]:
    """The name and version commit of a save of ``project`` with the made part ``pn``, printed in PETG. The project's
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
    return saved.version, str(saved.version_commit)
