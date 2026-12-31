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
from api.provider_discovery.support import listed, write_manifest
from benchhand_contracts import violations
from benchhand_contracts.models.process.check_result_schema import CheckResult
from benchhand_contracts.models.project.assembly_schema import (
    AssemblyFile,
    ProjectJoint,
    ProjectJointType,
    ProjectMotionCase,
)
from benchhand_contracts.models.project.requirements_schema import RequirementsFile
from benchhand_contracts.models.provider.protocol_schema import DynamicsHoldOutput
from benchhand_core.checks.expected import CheckRegistry, Record, expected_set
from benchhand_core.checks.matching import match
from benchhand_core.checks.motion import (
    DynamicsHold,
    estimated_results,
    hold_input,
    hold_of,
    hold_results,
    moving,
    unsendable,
)
from benchhand_core.config.load import ConfigPaths, load_config
from benchhand_core.kernel.scene import Built, Instance, load_scene
from benchhand_core.project.assembly import load_assembly
from benchhand_core.project.load import load_requirements
from benchhand_core.providers import InputRoots, ProviderHost
from benchhand_core.providers.calls import HookOutcome
from checks_support import build_list
from repo_support import CHECKOUT

FIXTURES = CHECKOUT / "tests" / "fixtures"
HOLD = FIXTURES / "hinge-hold"
STUB = Path(__file__).resolve().parents[1] / "fixtures" / "fake_dynamics_provider.py"
INPUT = "https://benchhand.dev/contracts/provider/protocol.schema.json#/$defs/DynamicsHoldInput"
SUBJECT = "hold-open/j-001"
_SCENE = load_scene(HOLD, "hinge-hold")
assert isinstance(_SCENE, Built), _SCENE
INSTANCES: tuple[Instance, ...] = _SCENE.instances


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


def held(
    host: ProviderHost, asked: ProjectMotionCase, joints: dict[str, ProjectJoint] | None = None
) -> DynamicsHold:
    """``dynamics/hold`` on the stub for ``asked`` over ``joints``, the record's when None, the request checked
    against its contract as the host sends it."""
    body = hold_input(asked, joints if joints is not None else assembly().joint or {})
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


def results(
    asked: ProjectMotionCase,
    hold: DynamicsHold | None,
    joints: dict[str, ProjectJoint] | None = None,
    wanted: RequirementsFile | None = None,
) -> dict[str, CheckResult]:
    """The results of ``asked`` over ``joints`` and the scene's instances, judged by ``wanted``; the record's joints
    and requirements when None."""
    found = hold_results(
        asked,
        joints if joints is not None else assembly().joint or {},
        INSTANCES,
        wanted if wanted is not None else requirements(),
        hold,
    )
    return {each.subject: each for each in found}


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
    longer = case(duration={"value": 4, "units": "s"})

    found = results(longer, held(stub, longer))

    assert {subject: verdict(each) for subject, each in found.items()} == {
        SUBJECT: ("fail", None, 2.0, "deg")
    }
    assert "outside the limit of REQ-001" in found[SUBJECT].message


def test_a_held_joint_with_no_friction_is_unknown_with_friction_missing_and_is_never_sent() -> None:
    """The dispatch guard refuses the case, the wire contract refuses its request, and a pass-looking reply still
    credits nothing."""
    bare = case(joint={"j-001": {"start": 90}})
    joints = assembly().joint or {}

    blocked = unsendable(bare, joints, INSTANCES)
    refused = violations(INPUT, hold_input(bare, joints))
    found = results(bare, DynamicsHold("dynamics-stub", hold_of_output(0.5)))

    assert blocked is not None and blocked.code == "motion.friction_missing"
    assert [each.pointer for each in refused] == ["/joints/0"]
    assert {subject: verdict(each) for subject, each in found.items()} == {
        SUBJECT: ("unknown", "motion.friction_missing", None, None)
    }


def test_hold_with_an_unknown_payload_occurrence_cannot_pass(stub: ProviderHost) -> None:
    """The stub drifts 0.5 deg whatever the payloads, and the request validates: only the scene shows the load
    acts on nothing."""
    loose = case(payload=[{"occurrence": "missing", "mass": {"value": 50, "units": "g"}, "at": [0, 20, 0]}])

    found = results(loose, held(stub, loose))

    assert {subject: verdict(each) for subject, each in found.items()} == {
        SUBJECT: ("unknown", "motion.case_invalid", None, None)
    }
    assert "payload on missing" in found[SUBJECT].message


def test_the_request_carries_the_case_s_duration_in_seconds_and_each_payload_s_mass_in_grams(
    stub: ProviderHost,
) -> None:
    """The record states a duration and a mass in any unit of their dimension; the wire carries s and g. Two minutes
    at the stub's 0.5 deg/s drift 60 deg."""
    longer = case(
        duration={"value": 2, "units": "min"},
        payload=[{"occurrence": "moving", "mass": {"value": 0.05, "units": "kg"}, "at": [0, 20, 0]}],
    )

    body = hold_input(longer, assembly().joint or {})
    found = results(longer, held(stub, longer))

    assert (body["duration_s"], [each["mass_g"] for each in body["payloads"]]) == (120, [50])
    assert {subject: verdict(each) for subject, each in found.items()} == {
        SUBJECT: ("fail", None, 60.0, "deg")
    }


def test_hold_rejects_an_out_of_range_nominal_when_start_is_omitted(stub: ProviderHost) -> None:
    """Without ``start`` the request sends ``nominal``, so the guard judges that same start."""
    joints = {
        name: joint.model_copy(update={"nominal": 120.0}) if name == "j-001" else joint
        for name, joint in (assembly().joint or {}).items()
    }
    unstarted = case(joint={"j-001": {"friction_nm": {"value": 0.2, "source": "torque gauge"}}})

    found = results(unstarted, held(stub, unstarted, joints), joints)

    assert {subject: verdict(each) for subject, each in found.items()} == {
        SUBJECT: ("unknown", "motion.case_invalid", None, None)
    }
    assert "j-001 at its nominal 120" in found[SUBJECT].message


def test_zero_prismatic_drift_fails_a_positive_micrometre_minimum() -> None:
    """``5e-324 um`` is the least positive float; scaled to mm by a float factor it rounds to zero."""
    joints = {
        name: joint.model_copy(update={"type": ProjectJointType.prismatic})
        for name, joint in (assembly().joint or {}).items()
    }
    wanted = RequirementsFile.model_validate(
        {
            "REQ-001": {
                "text": "The slide moves at least a hair.",
                "priority": "must",
                "quantity": "drift",
                "limit": {"min": 5e-324, "unit": "um"},
                "verified_by": [{"check": "motion.hold", "subject": SUBJECT}],
            }
        }
    )
    zero = DynamicsHoldOutput.model_validate(
        {"case": "hold-open", "drift": [{"joint": "j-001", "unit": "mm", "value": 0}]}
    )

    found = results(case(), DynamicsHold("dynamics-stub", zero), joints, wanted)

    assert {subject: verdict(each) for subject, each in found.items()} == {SUBJECT: ("fail", None, 0.0, "mm")}


def test_a_drift_no_requirement_limits_is_unknown_with_its_measurement_kept() -> None:
    hold = DynamicsHold("dynamics-stub", hold_of_output(0.5))

    found = hold_results(case(), assembly().joint or {}, INSTANCES, None, hold)

    assert [verdict(each) for each in found] == [("unknown", "limit.missing", 0.5, "deg")]


CHECK_RESULT = "https://benchhand.dev/contracts/process/check-result.schema.json"


def drift_requirements(*limits: dict[str, Any]) -> RequirementsFile:
    """One drift requirement on SUBJECT for each of ``limits``, a mapping with no limit for {}."""
    return RequirementsFile.model_validate(
        {
            f"REQ-{number:03d}": {
                "text": "The plate stays open.",
                "priority": "must",
                "quantity": "drift",
                "verified_by": [{"check": "motion.hold", "subject": SUBJECT}],
                **({"limit": limit} if limit else {}),
            }
            for number, limit in enumerate(limits, 1)
        }
    )


def typed_limit(result: CheckResult) -> Any:
    document = result.model_dump(mode="json", exclude_none=True)
    assert violations(CHECK_RESULT, document) == []
    return document.get("limit")


@pytest.mark.parametrize(
    ("drift", "limit", "status", "typed"),
    [
        (0.5, {"max": 1, "unit": "deg"}, "pass", {"comparison": "at_most", "value": 1.0, "unit": "deg"}),
        (2.0, {"max": 1, "unit": "deg"}, "fail", {"comparison": "at_most", "value": 1.0, "unit": "deg"}),
        (0.5, {"min": 1, "unit": "deg"}, "fail", {"comparison": "at_least", "value": 1.0, "unit": "deg"}),
        (
            0.5,
            {"min": 0, "max": 0.01, "unit": "rad"},
            "pass",
            {"comparison": "within", "lower": 0.0, "upper": 0.01, "unit": "rad"},
        ),
        (0.5, {"max": 1, "unit": "mm"}, "unknown", None),  # a unit that can't bound a revolute drift
    ],
)
def test_motion_hold_types_the_limit_of_the_one_drift_requirement_it_was_judged_by(
    drift: float, limit: dict[str, Any], status: str, typed: dict[str, Any] | None
) -> None:
    hold = DynamicsHold("dynamics-stub", hold_of_output(drift))

    found = results(case(), hold, wanted=drift_requirements(limit))[SUBJECT]

    assert found.status.value == status
    assert typed_limit(found) == ({"quantity": "drift", **typed} if typed is not None else None)


def test_motion_hold_types_no_limit_when_several_requirements_or_none_bound_its_subject() -> None:
    """Two limits have no one bound to show beside the drift, so each stays its requirement's."""
    hold = DynamicsHold("dynamics-stub", hold_of_output(0.5))
    several = drift_requirements({"max": 1, "unit": "deg"}, {"max": 2, "unit": "deg"})

    assert [
        (each.status.value, typed_limit(each)) for each in results(case(), hold, wanted=several).values()
    ] == [("pass", None)]
    unlimited = results(case(), hold, wanted=drift_requirements({}))[SUBJECT]
    assert (unlimited.status.value, typed_limit(unlimited)) == ("unknown", None)


def test_an_estimated_mass_keeps_the_typed_limit_beside_the_drift_it_withholds() -> None:
    hold = DynamicsHold("dynamics-stub", hold_of_output(0.5))
    judged = list(results(case(), hold).values())

    found = estimated_results(judged, None, ["LMP-0002"])

    assert [(each.status.value, each.reason, typed_limit(each)) for each in found] == [
        (
            "unknown",
            "motion.mass_estimated",
            {"quantity": "drift", "comparison": "at_most", "value": 1.0, "unit": "deg"},
        )
    ]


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
        (
            HookOutcome(
                "pass", result={"output": {**OK, "drift": [{**OK["drift"][0], "value": float("nan")}]}}
            ),
            "motion.not_run",
        ),
    ],
    ids=["other-case", "in-mm", "other-joint", "json-true", "coverage-unknown", "no-output", "nan"],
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
        ({"duration": {"value": 2, "units": "mm"}}, "its duration 2 mm is no single value of a time"),
        ({"duration": {"lower": 1, "upper": 2, "units": "s"}}, "its duration 1 to 2 s is no single value"),
        (
            {"payload": [{"occurrence": "moving", "mass": {"value": 50, "units": "N"}, "at": [0, 20, 0]}]},
            "has the mass 50 N, no single value of a mass",
        ),
    ],
    ids=["unknown-joint", "start-out-of-range", "duration-in-mm", "duration-interval", "mass-in-newtons"],
)
def test_a_case_the_record_can_t_run_is_unknown_with_case_invalid(
    changes: dict[str, Any], problem: str
) -> None:
    found = hold_results(case(**changes), assembly().joint or {}, INSTANCES, requirements(), None)

    assert [(each.status.value, each.reason) for each in found] == [("unknown", "motion.case_invalid")]
    assert problem in found[0].message


def test_each_held_joint_of_a_motion_case_is_one_expected_pair_unknown_not_built_with_no_result() -> None:
    expected = expected_set(CheckRegistry(), Record({}, assembly()), build_list("motion.hold"))

    matched = [each for each in match(expected, []).results if each.check == "motion.hold"]

    assert [(each.subject, each.status.value, each.reason) for each in matched] == [
        (SUBJECT, "unknown", "check.not_built")
    ]


def _joint(parent: str, child: str, kind: str = "revolute") -> ProjectJoint:
    return ProjectJoint.model_validate(
        {
            "type": kind,
            "parent": parent,
            "child": child,
            "axis": [0, 1, 0],
            "origin": [0, 0, 0],
            "nominal": 0,
            "range": [0, 0] if kind == "fixed" else [-90, 90],
        }
    )


def test_what_moves_with_a_held_joint_follows_fixed_joints_and_never_the_world_or_a_parent() -> None:
    """The arm rides j-001, and its ring rides it through the fixed j-002 and as a path below arm; the base and a
    part fixed to it stay, and so does the upper link j-003 swings from without j-003 being held. A table that loops
    counts as moving, so no mass is hidden by it."""
    joints = {
        "j-001": _joint("base", "arm"),
        "j-002": _joint("arm", "ring", "fixed"),
        "j-003": _joint("arm", "tip"),
        "j-004": _joint("base", "foot", "fixed"),
    }
    held = case(held=["j-001"], joint={"j-001": {"friction_nm": {"value": 1.0, "source": "test"}}})
    paths = ["base", "foot", "arm", "arm/screw", "ring", "tip"]

    assert moving(held, joints, paths) == {"arm", "arm/screw", "ring", "tip"}
    assert moving(
        case(held=["j-003"], joint={"j-003": {"friction_nm": {"value": 1.0, "source": "test"}}}),
        joints,
        paths,
    ) == {"tip"}
    looped = {"j-005": _joint("b", "a", "fixed"), "j-006": _joint("a", "b", "fixed")}
    assert moving(held, looped, ["a"]) == {"a"}
