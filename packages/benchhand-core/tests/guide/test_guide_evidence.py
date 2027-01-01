# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the served guides tell an agent to read as evidence, judged against what the core gives (PR #1711 review r1;
bead bhn-8riz8).

- The served specify example, `REQ-004`, is judged by the release's own `requirements_met`: a measured pass within
  its limit credits it, and a pass beside an in-range `unknown` pair credits nothing. The release's `build_checks`
  covers only the unknown pair, with its reason, and leaves the passing pair out. The served guides read the credit
  from `requirements_met` and each covered pair's `reasons` (release/checks.py, release/requirements.py).
- A `[drawing]` table requests a sheet: a build of a part that has one, in a project with no part-sheet defaults,
  plans no sheet, and the served detail guide says so (kernel/test_build_sheets.py).

The served guides and their tools judged over MCP are packages/benchhand/tests/api/test_served_guides.py."""

from __future__ import annotations

import dataclasses
import tomllib
from collections.abc import Mapping
from pathlib import Path

import tomlkit
from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultMeasured,
    CheckResultMilestone,
    CheckResultStatus,
)
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.models.record.common_schema import Stage
from benchhand_contracts.models.release.view_schema import ReleaseResult, RequirementCredit
from benchhand_core.project.load import REQUIREMENTS, judge
from benchhand_core.release.checks import release_checks
from kernel.test_build_sheets import _build, _project, _sheets, _version
from release.test_release_checks import _FULL_FLOW, _facts

from .test_guide_content import fences, one_line
from .test_guide_service import call, stage_state

REACH, SIDE = "LMP-0003/reach", "LMP-0003/side"
TWO_CASES = [{"check": "fea.stiffness", "subject": REACH}, {"check": "fea.stiffness", "subject": SIDE}]


def _served(stage: str, role: str = "lead") -> Mapping[str, object]:
    return call(stage_state(Stage.concept), stage=stage, role=role).payload


def _steps(stage: str) -> str:
    return one_line(str(_served(stage)["steps"]))


def _served_requirement(pairs: list[dict[str, str]] | None = None) -> RequirementsFile:
    """The served specify example, `REQ-004`, loaded as a save loads `requirements.toml`, with its `verified_by`
    replaced by ``pairs`` when given."""
    examples = {fence.info.split()[1]: fence for fence in fences(str(_served("specify")["steps"]))}
    body = examples["https://benchhand.dev/contracts/project/requirements.schema.json"].body
    if pairs is not None:
        document = tomllib.loads(body)
        assert "verified_by" in document["REQ-004"]
        document["REQ-004"]["verified_by"] = pairs
        body = tomlkit.dumps(document)
    loaded = judge("requirements.toml", body, REQUIREMENTS)
    assert loaded.model is not None, loaded.findings
    return loaded.model


def _stiffness(subject: str, mm: float, status: CheckResultStatus, reason: str | None = None) -> CheckResult:
    return CheckResult(
        milestone=CheckResultMilestone.build,
        check="fea.stiffness",
        subject=subject,
        status=status,
        reason=reason,
        measured=CheckResultMeasured(quantity="displacement", value=mm, unit=Units("mm")),
        message=f"{mm} mm",
    )


def _released(requirements: RequirementsFile, *results: CheckResult) -> dict[tuple[str, str], ReleaseResult]:
    """The release checks of a build whose results are ``results``, by check and subject."""
    facts = dataclasses.replace(_facts(_FULL_FLOW, list(results)), requirements=requirements)
    return {(each.check.value, each.subject): each for each in release_checks(facts)}


def _credit(requirements: RequirementsFile, *results: CheckResult) -> tuple[str, str | None, object]:
    found = _released(requirements, *results)[("requirements_met", "REQ-004")]
    return found.status.value, found.reason, found.credit


def test_the_served_specify_example_is_credited_only_by_a_measured_pass_within_its_limit() -> None:
    """1.2 mm of the 2 mm limit is measured and met, 2.5 mm fails, and a reading the solve left `unknown` credits
    nothing."""
    requirement = _served_requirement()

    met = _credit(requirement, _stiffness(REACH, 1.2, CheckResultStatus.pass_))
    over = _credit(requirement, _stiffness(REACH, 2.5, CheckResultStatus.pass_))
    unsure = _credit(requirement, _stiffness(REACH, 1.2, CheckResultStatus.unknown, "fea.not_converged"))

    assert met == ("pass", None, RequirementCredit.measured)
    assert over[:2] == ("fail", "requirement.not_met")
    assert unsure == ("unknown", "requirement.pair_unknown", RequirementCredit.none)


def test_one_passing_pair_beside_an_in_range_unknown_pair_leaves_the_requirement_uncredited() -> None:
    """PR #1711 review r1, P0: one case passes at 1.2 mm and the other, in range at 1.5 mm, is `unknown` with its
    own reason. `requirements_met` credits nothing; `build_checks` covers the unknown pair alone, its reason kept in
    `reasons`, and leaves the passing pair out. The served guides read exactly these: the credit from
    `requirements_met`, each covered pair with its `reasons`, and a passing pair absent from `covers`."""
    checks = _released(
        _served_requirement(TWO_CASES),
        _stiffness(REACH, 1.2, CheckResultStatus.pass_),
        _stiffness(SIDE, 1.5, CheckResultStatus.unknown, "fea.not_converged"),
    )

    credit = checks[("requirements_met", "REQ-004")]
    assert (credit.status.value, credit.reason, credit.credit) == (
        "unknown",
        "requirement.pair_unknown",
        RequirementCredit.none,
    )
    covers = checks[("build_checks", "project")].covers
    assert [(pair.subject, pair.status, pair.reasons) for pair in covers] == [
        (SIDE, CheckResultStatus.unknown, ["fea.not_converged"])
    ]
    analysis = _steps("analysis")
    assert "One pair in range beside a pair that is `unknown` credits nothing" in analysis
    assert "its own `requirements_met` result" in analysis
    assert "Read each pair that `release.prepare` covers with its status and its `reasons`" in analysis
    notes = {str(tool["tool"]): str(tool["note"]) for tool in _served("analysis")["tools"]}  # type: ignore[attr-defined]
    assert (
        "list in `covers` only the pairs that aren't `pass` or `not_applicable`" in notes["release.prepare"]
    )
    assert "a pair that passed or doesn't apply is left out" in notes["release.prepare"]


def test_a_part_whose_drawing_table_requests_a_sheet_gets_none_without_the_project_s_sheet_defaults(
    tmp_path: Path,
) -> None:
    """PR #1711 review r1, P0: both bracket parts have a `[drawing]` table and the project's `benchhand.toml` has
    none, so the build plans no sheet and each `drawing.sheet` reads `unknown` with `drawing.unsupported`. The served
    detail guide calls the table a request, and reads whether a part got its sheet from that result."""
    project = _project(tmp_path)
    config = project.folder / "benchhand.toml"
    text = config.read_text()
    config.write_text(text[: text.index("# The part-sheet defaults")])
    for pn in ("BRK-0001", "BRK-0002"):
        assert "[drawing]" in (project.folder / "parts" / pn / "part.toml").read_text()
    version, _ = _version(project)

    done, kernel = _build(project, version)

    assert kernel.drawings == []
    assert not any(role.startswith("drawings/") for role in done.planned)
    assert set(_sheets(done).values()) == {("unknown", "drawing.unsupported")}
    detail = _steps("detail")
    assert "A `[drawing]` table in a made part's `part.toml` requests a part sheet" in detail
    assert "the part's `drawing.sheet` reads `unknown` with `drawing.unsupported`" in detail
    assert "Read whether a part got its sheet from its `drawing.sheet` result, never from its table" in detail
    assert "the build draws it" not in detail
