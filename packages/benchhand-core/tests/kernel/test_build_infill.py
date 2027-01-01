# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The infill suggestion of an FDM part, built from lamp-fdm-fea's converged load case (design-v8.8 M6.5c, bead
bhn-bn3w.9.17; bead bhn-1n1pz).

The kernel is :class:`~kernel.test_build_process.ProcessFake` and the solver
:class:`~kernel.test_build_fea.FakeSolver`, which answers the three levels of :data:`CONVERGED` with a stress of 5 MPa
outside the zones: the region's safety factor is 40 MPa over 5 MPa, 8. FEA reads no stress inside the zones, so that
factor is the region's, never the whole part's, and a suggestion scaled from it would be whole-part credit: the build
gives none. Each test reads what the build wrote into the job directory: ``print/hints.json``,
``report/report.json`` and ``checks.json``."""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_core.kernel.build_job import BuildCall, BuildDone, build_version
from benchhand_core.kernel.process_stage import Processes
from benchhand_core.process.fdm.plugin import FdmPlugin
from benchhand_core.process.registry import ProcessRegistry
from benchhand_core.project.ulid import new_ulid
from project.save_support import World, saved, world
from repo_support import CHECKOUT

from kernel.test_build_fea import FakeSolver, solved
from kernel.test_build_process import ProcessFake

LAMP_FDM_FEA = CHECKOUT / "tests" / "fixtures" / "lamp-fdm-fea"
REQUIREMENTS = "requirements.toml"
LIMIT = 'limit = { min = 2, unit = "dimensionless" }'
WEIGHT = (0, 0, -7.85)
"""The head's weight on the pivot bore: the force the fixture's load case applies."""
LOADED_GROUP = 3
"""The mesh group of that force: the two held features, ``mount_slots`` and ``mount_counterbores``, come first."""
BANDS = ((1, 400, 2.0), (2, 300, 1.0), (LOADED_GROUP, 300, 1.0))
"""Each held and loaded feature's band, well below 80 % of the 5 MPa peak: the stress rises toward no zone, which
still shows nothing of the stress inside one."""


def _level(
    displacement: float, stress: float, bands: Sequence[tuple[int, int, float | None]] = BANDS
) -> dict[str, Any]:
    """One level's solve of the lamp's load case: ``solved``, with its one force on the loaded group and ``bands``."""
    reply = solved(displacement, stress, applied=WEIGHT, bands=bands)
    return {**reply, "forces": [{**force, "group": LOADED_GROUP} for force in reply["forces"]]}


CONVERGED = [_level(1.90, 4.90), _level(1.98, 4.95), _level(2.00, 5.00)]
"""Three levels whose last two differ by 1.0 % in displacement and 1.0 % in stress: converged at level 3, to a regional
safety factor of 40 / 5 = 8."""
EXCEEDED = [_level(1.90, 49.0), _level(1.98, 49.5), _level(2.00, 50.0)]
"""The same convergence at ten times the stress, 50 MPa outside the zones: a regional safety factor of 0.8."""
GROWING = [_level(2.0, stress) for stress in (10.0, 12.0, 14.4, 17.3, 20.7)]
"""Five levels whose stress grows by 20 % each: ``fea.not_converged``."""
LABEL = "suggestion; unvalidated scaling"


def _lamp(tmp_path: Path, limit: str = LIMIT) -> tuple[World, str]:
    """A saved copy of lamp-fdm-fea whose REQ-102 states ``limit``."""
    source = tmp_path / "lamp-fdm-fea"
    shutil.copytree(LAMP_FDM_FEA, source)
    text = (source / REQUIREMENTS).read_text(encoding="utf-8")
    assert text.count(LIMIT) == 1
    (source / REQUIREMENTS).write_text(text.replace(LIMIT, limit), encoding="utf-8")
    (tmp_path / "w").mkdir()
    project = world(tmp_path / "w", source=source)
    return project, saved(project.save("the lamp")).version


def _build(project: World, version: str, levels: Sequence[dict[str, Any] | str]) -> BuildDone:
    kernel = ProcessFake()
    call = BuildCall(version, new_ulid(), processes=Processes(ProcessRegistry.of(FdmPlugin()), kernel))
    done = build_version(project.open(), kernel, call, solver=FakeSolver(levels))
    assert isinstance(done, BuildDone), done
    assert not isinstance(done, Finding)
    return done


def _json(done: BuildDone, role: str) -> Any:
    return json.loads((done.job.folder / role).read_bytes())


def _row(done: BuildDone) -> dict[str, Any]:
    """LMP-0001's row of ``print/hints.json``."""
    return _json(done, "print/hints.json")["parts"]["LMP-0001"]


def _strength(done: BuildDone) -> dict[str, Any]:
    """The ``fea.strength`` row of LMP-0001's load case in ``checks.json``."""
    return next(
        each
        for each in _json(done, "checks.json")["checks"]
        if (each["check"], each["subject"]) == ("fea.strength", "LMP-0001/head")
    )


@pytest.mark.parametrize(
    "limit",
    [
        pytest.param(
            'limit = { min = 2, unit = "dimensionless" }', id="a limit 40 % would meet in the region"
        ),
        pytest.param('limit = { min = 8.5, unit = "dimensionless" }', id="a limit past the region's factor"),
    ],
)
def test_a_regional_strength_only_gives_no_suggestion(tmp_path: Path, limit: str) -> None:
    """The region's factor of 8 is no whole-part figure, so neither "40 % meets the limit" nor "no infill meets the
    limit" is said: the hints and the report hold no suggestion."""
    project, version = _lamp(tmp_path, limit)

    done = _build(project, version, CONVERGED)

    assert "infill_suggestion" not in _row(done)
    assert _json(done, "report/report.json")["infill"] == []
    strength = _strength(done)
    assert (strength["status"], strength["reason"], strength.get("measured")) == (
        "unknown",
        "fea.strength_regional",
        None,
    )
    assert strength["report"]["regional_safety_factor"] == pytest.approx(8.0)


def test_the_build_report_holds_the_regional_figures_and_the_matched_strength_check(tmp_path: Path) -> None:
    """The review's P2 (bead bhn-1n1pz, r1): the published report holds each load case's solve, with its regional
    safety factor and no whole-part one, and the build's own ``fea.strength`` result, not ``check.not_built``."""
    project, version = _lamp(tmp_path)

    done = _build(project, version, CONVERGED)

    (case,) = [
        each
        for each in _json(done, "report/report.json")["analyses"]
        if (each["part"], each["load_case"]) == ("LMP-0001", "head")
    ]
    assert case["solve"]["regional_safety_factor"] == pytest.approx(8.0)
    assert "safety_factor" not in case["solve"]
    assert (case["strength"]["status"], case["strength"]["reason"]) == ("unknown", "fea.strength_regional")
    # The lamp states no displacement requirement, so a converged displacement credits no stiffness (bhn-s25t2).
    assert (case["stiffness"]["status"], case["stiffness"]["reason"]) == ("unknown", "limit.missing")


def test_a_failing_regional_safety_factor_fails_the_part_and_gives_no_suggestion(tmp_path: Path) -> None:
    project, version = _lamp(tmp_path)

    done = _build(project, version, EXCEEDED)

    assert "infill_suggestion" not in _row(done)
    assert _json(done, "report/report.json")["infill"] == []
    strength = _strength(done)
    assert (strength["status"], strength["measured"]["value"]) == ("fail", pytest.approx(0.8))


def test_an_unconverged_case_gives_no_suggestion(tmp_path: Path) -> None:
    project, version = _lamp(tmp_path)

    done = _build(project, version, GROWING)

    assert "infill_suggestion" not in _row(done)
    assert _json(done, "report/report.json")["infill"] == []
    strength = next(
        each
        for each in _json(done, "checks.json")["checks"]
        if (each["check"], each["subject"]) == ("fea.strength", "LMP-0001/head")
    )
    assert (strength["status"], strength["reason"]) == ("unknown", "fea.not_converged")
