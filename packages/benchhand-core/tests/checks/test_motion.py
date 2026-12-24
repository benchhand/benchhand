# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``motion.hold`` check (design-v8.8 M6.9a; O29 (c)). The record is the ``hinge-hold`` fixture, through the
production loader: its case ``hold-open`` holds the hinge ``j-001`` open at 90 deg for 1 s, and REQ-001 limits the
drift to at most 1 deg. The drift comes from ``fake_dynamics_provider.py``, the stub ``dynamics`` provider, started by
the real provider host from a resident manifest, so the module starts it once: it drifts each held joint 0.5 per
second of the case, so the fixture's 1 s case gives 0.5 deg and a 4 s case 2 deg. The replies the stub doesn't give
are hook outcomes read by the same ``hold_of``."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from api.host_support import call_report
from api.test_provider_discovery import listed, write_manifest
from benchhand_contracts import violations
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.assembly_schema import AssemblyFile, ProjectMotionCase
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.models.provider.protocol_schema import DynamicsHoldOutput
from benchhand_core.checks.expected import CheckRegistry, Record, expected_set
from benchhand_core.checks.matching import match
from benchhand_core.checks.motion import DynamicsHold, hold_input, hold_of, hold_results
from benchhand_core.config.load import ConfigPaths, load_config
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.load import load_requirements
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.calls import HookOutcome
from checks_support import build_list

FIXTURES = Path(__file__).resolve().parents[4] / "tests" / "fixtures"
HOLD = FIXTURES / "hinge-hold"
STUB = Path(__file__).resolve().parents[1] / "fixtures" / "fake_dynamics_provider.py"
INPUT = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/DynamicsHoldInput"
SUBJECT = "hold-open/j-001"


def assembly() -> AssemblyFile:
    loaded = load_assembly(HOLD)
    assert loaded.model is not None, loaded.findings
    return loaded.model


def requirements() -> RequirementsFile:
    loaded = load_requirements(HOLD)
    assert loaded.model is not None, loaded.findings
    return loaded.model


def case(**changes: Any) -> ProjectMotionCase:
    """The fixture's one case, with ``changes`` to its fields, validated by the generated contract."""
    cases = assembly().motion_case or []
    return ProjectMotionCase.model_validate(
        {**cases[0].model_dump(mode="json", exclude_none=True), **changes}
    )


def _host(root: Path) -> ProviderHost:
    user = root / "user"
    write_manifest(
        user / "dynamics-stub",
        "dynamics-stub",
        hooks=(("dynamics", "hold"),),
        command=(sys.executable, str(STUB)),
        resident=True,
    )
    (user / "benchhand.toml").write_text(listed("dynamics-stub/benchhand-provider.toml"))
    for name in ("site", "builtin", "home", "project"):
        (root / name).mkdir(exist_ok=True)
    paths = ConfigPaths(
        user_file=user / "benchhand.toml", project_file=root / "none.toml", home=root / "home"
    )
    roots = InputRoots(
        project=root / "project", user_config=user, package=(root / "builtin",), provider=(root / "site",)
    )
    return ProviderHost(
        load_config(paths),
        project_root=root / "project",
        builtin_root=root / "builtin",
        roots=[root / "site"],
        input_roots=roots,
    )


@pytest.fixture(scope="module")
def stub(tmp_path_factory: pytest.TempPathFactory) -> Iterator[ProviderHost]:
    """A host of the stub provider, its process resident, so the module starts it once."""
    host = _host(tmp_path_factory.mktemp("stub"))
    yield host
    host.close()


def held(host: ProviderHost, asked: ProjectMotionCase) -> DynamicsHold:
    """``dynamics/hold`` on the stub for ``asked``, the request checked against its contract as the host sends it."""
    body = hold_input(asked, assembly().joint or {})
    assert violations(INPUT, body) == []
    report = call_report(host)
    lease = host.lease("dynamics-stub", report=report, inputs=host.open_inputs(report, ["dynamics-stub"]))
    assert lease.failure is None, lease.failure
    out = host.project_root / "out"
    out.mkdir(exist_ok=True)
    with lease:
        pending = lease.call(
            "dynamics/hold", {"projectRoot": str(host.project_root), "outDir": str(out), "input": body}
        )
        outcome = pending.result(30)
    return hold_of("dynamics-stub", outcome)


def results(asked: ProjectMotionCase, hold: DynamicsHold | None) -> dict[str, CheckResult]:
    return {each.subject: each for each in hold_results(asked, assembly().joint or {}, requirements(), hold)}


def verdict(result: CheckResult) -> tuple[str, str | None, float | None, str | None]:
    measured = result.measured
    return (
        result.status.value,
        result.reason,
        measured.value if measured is not None else None,
        measured.unit.value if measured is not None else None,
    )


def test_the_stub_s_drift_of_half_a_degree_within_a_limit_of_one_degree_passes_measured(
    stub: ProviderHost,
) -> None:
    found = results(case(), held(stub, case()))

    assert {subject: verdict(each) for subject, each in found.items()} == {
        SUBJECT: ("pass", None, 0.5, "deg")
    }
    measured = found[SUBJECT].measured
    assert measured is not None and measured.quantity == "drift"


def test_the_stub_s_drift_of_two_degrees_past_a_limit_of_one_degree_fails_measured(
    stub: ProviderHost,
) -> None:
    longer = case(duration_s=4)

    found = results(longer, held(stub, longer))

    assert {subject: verdict(each) for subject, each in found.items()} == {
        SUBJECT: ("fail", None, 2.0, "deg")
    }
    assert "outside the limit of REQ-001" in found[SUBJECT].message


def test_a_held_joint_with_no_friction_is_unknown_with_friction_missing_and_is_never_sent() -> None:
    bare = case(joint={"j-001": {"start": 90}})

    found = results(bare, None)

    assert {subject: verdict(each) for subject, each in found.items()} == {
        SUBJECT: ("unknown", "motion.friction_missing", None, None)
    }


def test_a_drift_no_requirement_limits_is_unknown_with_its_measurement_kept() -> None:
    hold = DynamicsHold("dynamics-stub", hold_of_output(0.5))

    found = hold_results(case(), assembly().joint or {}, None, hold)

    assert [verdict(each) for each in found] == [("unknown", "limit.missing", 0.5, "deg")]


def hold_of_output(value: float) -> DynamicsHoldOutput:
    return DynamicsHoldOutput.model_validate(
        {"case": "hold-open", "drift": [{"joint": "j-001", "unit": "deg", "value": value}]}
    )


OK = {"case": "hold-open", "drift": [{"joint": "j-001", "unit": "deg", "value": 0.5}]}


@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        (HookOutcome("pass", result={"output": {**OK, "case": "another-case"}}), "motion.reply_inconsistent"),
        (
            HookOutcome("pass", result={"output": {**OK, "drift": [{**OK["drift"][0], "unit": "mm"}]}}),
            "motion.reply_inconsistent",
        ),
        (
            HookOutcome("pass", result={"output": {**OK, "drift": [{**OK["drift"][0], "joint": "j-002"}]}}),
            "motion.reply_inconsistent",
        ),
        (
            HookOutcome("pass", result={"output": {**OK, "drift": [{**OK["drift"][0], "value": True}]}}),
            "motion.not_run",
        ),
        (HookOutcome("unknown", "motion.timeout: past its bound", result={"output": OK}), "motion.not_run"),
        (HookOutcome("pass", result={}), "motion.not_run"),
    ],
    ids=["other-case", "in-mm", "other-joint", "json-true", "coverage-unknown", "no-output"],
)
def test_a_reply_that_contradicts_the_case_or_has_no_usable_output_credits_nothing(
    outcome: HookOutcome, code: str
) -> None:
    found = results(case(), hold_of("dynamics-stub", outcome))

    assert {subject: verdict(each) for subject, each in found.items()} == {
        SUBJECT: ("unknown", code, None, None)
    }


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"held": ["j-009"]}, "it holds j-009, which is no joint of the assembly"),
        (
            {"joint": {"j-001": {"start": 120, "friction_nm": {"value": 0.2, "source": "gauge"}}}},
            "outside its range",
        ),
    ],
)
def test_a_case_the_record_can_t_run_is_unknown_with_case_invalid(
    changes: dict[str, Any], problem: str
) -> None:
    found = hold_results(case(**changes), assembly().joint or {}, requirements(), None)

    assert [(each.status.value, each.reason) for each in found] == [("unknown", "motion.case_invalid")]
    assert problem in found[0].message


def test_each_held_joint_of_a_motion_case_is_one_expected_pair_unknown_not_built_with_no_result() -> None:
    expected = expected_set(CheckRegistry(), Record({}, assembly()), build_list("motion.hold"))

    matched = [each for each in match(expected, []).results if each.check == "motion.hold"]

    assert [(each.subject, each.status.value, each.reason) for each in matched] == [
        (SUBJECT, "unknown", "check.not_built")
    ]
