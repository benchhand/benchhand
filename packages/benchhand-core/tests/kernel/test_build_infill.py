# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The infill suggestion of an FDM part, built from lamp-fdm-fea's converged load case (design-v8.8 M6.5c, bead
bhn-bn3w.9.17).

The kernel is :class:`~kernel.test_build_process.ProcessFake` and the solver
:class:`~kernel.test_build_fea.FakeSolver`, which answers the three levels of :data:`CONVERGED` with a stress of 5 MPa:
the plate's solid safety factor is 40 MPa over 5 MPa, 8. Each level's bands and nominal section stresses show that no
zone governs, so that factor is the whole part's. Each test reads what the build wrote into the job directory:
``print/hints.json``, ``report/report.json`` and ``checks.json``."""

from __future__ import annotations

import json
import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts import Finding
from benchhand_core.kernel import build_job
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
"""Each held and loaded feature's band, well below 80 % of the 5 MPa peak: no zone governs, so the solid's safety
factor is the whole part's."""
SECTIONS = ((1, 1.0), (2, 1.0), (LOADED_GROUP, 0.5))
"""Each zone's nominal section stress, which the default kt of 3 keeps below the 5 MPa peak."""


def _level(
    displacement: float, stress: float, bands: Sequence[tuple[int, int, float | None]] = BANDS
) -> dict[str, Any]:
    """One level's solve of the lamp's load case: ``solved``, with its one force on the loaded group and ``bands``."""
    reply = solved(displacement, stress, applied=WEIGHT, bands=bands, sections=SECTIONS)
    return {**reply, "forces": [{**force, "group": LOADED_GROUP} for force in reply["forces"]]}


CONVERGED = [_level(1.90, 4.90), _level(1.98, 4.95), _level(2.00, 5.00)]
"""Three levels whose last two differ by 1.0 % in displacement and 1.0 % in stress: converged at level 3, to a safety
factor of 40 / 5 = 8."""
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


def test_a_converged_load_case_gives_the_lowest_infill_that_meets_its_requirement_s_limit(
    tmp_path: Path,
) -> None:
    """REQ-102 asks a safety factor of 2; the solid's is 8, and 40 % gives 8 x 0.4^1.5 = 2.02, 25 % only 1."""
    project, version = _lamp(tmp_path)

    done = _build(project, version, CONVERGED)

    assert _row(done)["infill_suggestion"] == {
        "label": LABEL,
        "outcome": "suggested",
        "infill_pct": 40,
        "message": f"LMP-0001: 40 % infill meets the limit of every converged load case ({LABEL})",
        "cases": [
            {
                "load_case": "head",
                "requirement": "REQ-102",
                "solid_safety_factor": 8.0,
                "limit_min": 2.0,
                "infill_pct": 40,
            }
        ],
    }
    assert "infill_suggestion" not in _json(done, "print/hints.json")["parts"]["LMP-0004"]


@pytest.mark.parametrize(
    ("limit", "infill"),
    [
        pytest.param("0.5", 25, id="a limit the solid's 15 % misses"),
        pytest.param("1", 25, id="a limit that 25 % meets exactly"),
        pytest.param("2", 40, id="REQ-102's own limit"),
        pytest.param("3", 60, id="a limit past 40 %"),
        pytest.param("8", 100, id="a limit only the solid meets"),
    ],
)
def test_the_suggestion_follows_the_limit_of_its_requirement(tmp_path: Path, limit: str, infill: int) -> None:
    project, version = _lamp(tmp_path, f'limit = {{ min = {limit}, unit = "dimensionless" }}')

    suggestion = _row(_build(project, version, CONVERGED))["infill_suggestion"]

    assert (suggestion["outcome"], suggestion["infill_pct"]) == ("suggested", infill)


def test_a_limit_past_the_solid_s_figure_gives_no_infill_meets_the_limit(tmp_path: Path) -> None:
    project, version = _lamp(tmp_path, 'limit = { min = 8.5, unit = "dimensionless" }')

    suggestion = _row(_build(project, version, CONVERGED))["infill_suggestion"]

    assert suggestion == {
        "label": LABEL,
        "outcome": "no infill meets the limit",
        "message": f"LMP-0001: no infill meets the limit ({LABEL})",
        "cases": [
            {"load_case": "head", "requirement": "REQ-102", "solid_safety_factor": 8.0, "limit_min": 8.5}
        ],
    }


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


def test_a_zone_that_may_govern_gives_no_suggestion(tmp_path: Path) -> None:
    """The loaded feature's band carries the peak, so the zone may govern and the whole part gets no strength credit:
    a suggestion that some infill meets the limit would be that credit, so there is none."""
    project, version = _lamp(tmp_path)
    at_the_peak = ((1, 400, 2.0), (2, 300, 1.0), (LOADED_GROUP, 300, 5.0))

    done = _build(project, version, [*CONVERGED[:-1], _level(2.00, 5.00, at_the_peak)])

    assert "infill_suggestion" not in _row(done)
    assert _json(done, "report/report.json")["infill"] == []
    strength = next(
        each
        for each in _json(done, "checks.json")["checks"]
        if (each["check"], each["subject"]) == ("fea.strength", "LMP-0001/head")
    )
    assert (strength["status"], strength["reason"], strength.get("measured")) == (
        "unknown",
        "fea.strength_ineligible",
        None,
    )
    assert strength["report"]["eligibility"]["reason"] == "zone_may_govern"


def test_the_report_lists_the_same_suggestion_as_the_hints(tmp_path: Path) -> None:
    project, version = _lamp(tmp_path)

    done = _build(project, version, CONVERGED)

    assert _json(done, "report/report.json")["infill"] == [
        {"part": "LMP-0001", "suggestion": _row(done)["infill_suggestion"]}
    ]


def test_checks_json_is_the_same_bytes_with_and_without_the_suggestion_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One saved version, built twice: once with the suggestions, once with none. The suggestion reaches the hints and
    the report only, so ``checks.json`` is byte for byte the same, and its FEA results hold no trace of it."""
    project, version = _lamp(tmp_path)

    with_suggestion = _build(project, version, CONVERGED)
    monkeypatch.setattr(build_job, "infill_suggestions", lambda *_: {})
    without = _build(project, version, CONVERGED)

    assert "infill_suggestion" in _row(with_suggestion)
    assert "infill_suggestion" not in _row(without)
    assert (with_suggestion.job.folder / "checks.json").read_bytes() == (
        without.job.folder / "checks.json"
    ).read_bytes()
