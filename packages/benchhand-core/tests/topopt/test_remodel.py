# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The remodel loop's part saved and built like any part (design-v8.7 §6 Topology optimisation, §14 M3.22; bead
bhn-ni4ib.23).

``topopt-cantilever-remodel`` is ``TRUSS-0001``, a part modelled by hand from the density field of M3.21's
``topopt-cantilever``, with the same ``tip`` case. It is saved and built through a job directory by ``build_version``
with ``kernel/test_build_fea.py``'s stand-ins for the kernel and for ``solver-calculix``'s ``solver/mesh`` and
``solver/solve``, the port ``model.build`` fills with ``HostSolver``. The project's topology cache holds a field of
the design space, as a run of ``analysis.topopt`` leaves it, so the test can tell that the build reads none of it:
the part's ``fea.strength`` and ``fea.stiffness`` come from its own solid's solves, and neither its checks nor its
report nor its receipt cite the field."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.project.ulid import new_ulid
from kernel.test_build_fea import BeamKernel, FakeSolver, solved
from project.save_support import saved, world
from repo_support import CHECKOUT

from topopt.test_run import FIELD

REMODEL = CHECKOUT / "tests" / "fixtures" / "topopt-cantilever-remodel"
SUBJECT = "TRUSS-0001/tip"
FIELD_SHA256 = hashlib.sha256(FIELD).hexdigest()
TIP = (0, -100, 0)
LEVELS = [solved(0.90, 9.10, applied=TIP), solved(0.98, 9.62, applied=TIP), solved(1.00, 9.70, applied=TIP)]
"""Three levels of the ``tip`` force whose last two differ by 2.0 % in displacement and 0.8 % in stress: converged."""


def _strings(value: Any) -> Iterator[str]:
    """Every string of the JSON ``value``, its keys included."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def test_the_remodelled_part_gets_regional_fea_strength_and_stiffness_from_its_solves_and_its_report_cites_no_field(
    tmp_path: Path,
) -> None:
    source = tmp_path / "topopt-cantilever-remodel"
    shutil.copytree(REMODEL, source)
    (source / "spec.md").write_text(
        "# The truss\n\nThe cantilever, remodelled from its field.\n", encoding="utf-8"
    )
    (tmp_path / "w").mkdir()
    project = world(tmp_path / "w", source=source)
    run = project.folder / ".benchhand" / "cache" / "topopt" / new_ulid()
    run.mkdir(parents=True)
    (run / "density.vtu").write_bytes(FIELD)
    (run / "density.record.json").write_text(
        json.dumps({"field": {"sha256": FIELD_SHA256}}), encoding="utf-8"
    )
    version = saved(project.save("the truss")).version
    solver = FakeSolver(LEVELS)

    done = build_version(project.open(), BeamKernel(), BuildCall(version, new_ulid()), solver=solver)

    assert isinstance(done, BuildDone) and not done.failed, done
    found = {each.check: each for each in done.checks if each.subject == SUBJECT}
    stiffness, strength = found["fea.stiffness"], found["fea.strength"]
    assert stiffness.measured is not None
    assert (stiffness.status.value, stiffness.measured.quantity, stiffness.measured.value) == (
        "pass",
        "displacement",
        1.0,
    )
    # FEA credits only regional strength (owner's option (a), bhn-1n1pz): unknown, with the region's factor
    assert (strength.status.value, strength.reason, strength.measured) == (
        "unknown",
        "fea.strength_regional",
        None,
    )
    assert (strength.report or {})["regional_safety_factor"] == 40 / 9.70
    assert (stiffness.report or {})["status"] == "converged"
    meshed = [Path(each[2]["step"]) for each in solver.calls if each[0] == "solver/mesh"]
    assert meshed and all(
        path.is_relative_to(done.job.folder / "fea" / "TRUSS-0001" / "tip") for path in meshed
    )
    documents = ["checks.json", "receipt.json", "report/report.json"]
    assert (done.job.folder / "report" / "report.json").is_file()
    for name in documents:
        cited = [
            text
            for text in _strings(json.loads((done.job.folder / name).read_bytes()))
            if "topopt" in text or ".benchhand/cache" in text or FIELD_SHA256 in text
        ]
        assert cited == [], name
    assert (run / "density.vtu").read_bytes() == FIELD  # the build left the cache as it was
