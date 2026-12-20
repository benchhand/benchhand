# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Finding routing and the owner's questions (spec 001, FR-070, as the owner amended it on 2026-12-20), over the
shipped profiles as the flow loader loads them. Routing follows the phase replay's `_route`
(`tools/replay/phase_replay/replay.py`); for 0.3.0 no attempt is counted across versions, so every open finding that
fails or reads unknown asks the owner (counting is bead `bhn-mol-g7o.25`)."""

from __future__ import annotations

from importlib.resources import files

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.flow.activation_schema import FindingFacts, VersionFindings
from benchhand_contracts.models.flow.flow_schema import FindingRoute
from benchhand_contracts.models.record.common_schema import Outcome, Severity
from benchhand_contracts.models.record.manufacturing_findings_schema import FindingStatus, ProducerBundle
from benchhand_core.flow.definition import Flow
from benchhand_core.flow.limits import FlowLimits
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.routing import finding_activity, route_findings

from .conftest import SyntaxOnlyCel, shipped_rule_lists

_SHIPPED = files("benchhand_core.flow") / "data"
_ACTIVATION = "https://benchhand.github.io/benchhand/contracts/flow/activation.schema.json"


def _shipped(name: str) -> Flow:
    load = load_flow((_SHIPPED / name).read_bytes(), cel=SyntaxOnlyCel(), rule_lists=shipped_rule_lists())
    assert load.flow is not None, load.issues
    return load.flow.flow


@pytest.fixture(scope="module")
def hybrid() -> Flow:
    return _shipped("hybrid.yaml")


@pytest.fixture(scope="module")
def legacy() -> Flow:
    return _shipped("flow.yaml")


def _facts(
    code: str = "assembly.access_unknown",
    *,
    outcome: Outcome = Outcome.unknown,
    status: FindingStatus = FindingStatus.open,
    bundle: str = ".benchhand/sealed/checks/v4/assembly-access",
) -> FindingFacts:
    return FindingFacts(
        id="access_op_1",
        code=code,
        severity=Severity.major,
        outcome=outcome,
        producer=ProducerBundle(bundle=bundle, manifest_sha256="a" * 64),
        status=status,
    )


@pytest.mark.parametrize(
    ("code", "activity"),
    [
        ("assembly.access_unknown", "detail/cad-part-designer"),
        ("process.fdm.overhang", "parts/cad-dfm-reviewer"),
        ("purchase.lead_time", "parts/cad-sourcing-researcher"),
        ("motion.collision", "layout/lead"),
        ("engineering.fea.stress", "analysis/cad-analyst"),
        ("validate.schema", None),
    ],
)
def test_the_hybrid_route_table_gives_the_owning_activity(
    hybrid: Flow, code: str, activity: str | None
) -> None:
    assert finding_activity(hybrid, code) == activity


def test_the_legacy_profile_routes_no_finding(legacy: Flow) -> None:
    assert legacy.finding_routes is None
    assert finding_activity(legacy, "process.fdm.overhang") is None


def test_the_first_matching_route_in_profile_order_wins(hybrid: Flow) -> None:
    routes = [
        FindingRoute(prefix="engineering.", activity="analysis/cad-analyst"),
        FindingRoute(prefix="engineering.fea", activity="detail/cad-part-designer"),
    ]
    flow = hybrid.model_copy(update={"finding_routes": routes})
    assert finding_activity(flow, "engineering.fea.stress") == "analysis/cad-analyst"
    reversed_flow = hybrid.model_copy(update={"finding_routes": routes[::-1]})
    assert finding_activity(reversed_flow, "engineering.fea.stress") == "detail/cad-part-designer"


@pytest.mark.parametrize("outcome", [Outcome.fail, Outcome.unknown])
def test_every_open_failing_or_unknown_finding_goes_to_chat_with_no_count(
    hybrid: Flow, outcome: Outcome
) -> None:
    found = _facts(outcome=outcome)
    routed = route_findings(hybrid, VersionFindings(items=[found]))
    (only,) = routed.findings.items
    assert (only.activity, only.attempts) == ("detail/cad-part-designer", None)
    assert routed.escalated == (only,)


@pytest.mark.parametrize(
    ("outcome", "status"),
    [
        (Outcome.pass_, FindingStatus.open),
        (Outcome.not_applicable, FindingStatus.open),
        (Outcome.fail, FindingStatus.accepted_waiver),
        (Outcome.fail, FindingStatus.resolved),
        (Outcome.unknown, FindingStatus.declined),
    ],
)
def test_only_an_open_failing_or_unknown_finding_escalates(
    hybrid: Flow, outcome: Outcome, status: FindingStatus
) -> None:
    routed = route_findings(hybrid, VersionFindings(items=[_facts(outcome=outcome, status=status)]))
    assert routed.escalated == ()


def test_the_routed_findings_meet_the_published_activation_schema(hybrid: Flow) -> None:
    # The wire form, as the contracts' serializer gives it: exclude_unset, by alias, in JSON mode. A finding given
    # an `attempts` keeps none, as 0.3.0 counts none.
    routed_one = _facts().model_copy(update={"attempts": 3})
    unrouted = _facts("validate.schema", bundle=".benchhand/sealed/checks/v4/validate")
    given = unrouted.model_copy(update={"activity": "layout/lead"})
    routed = route_findings(hybrid, VersionFindings(items=[routed_one, given]))
    wire = routed.findings.model_dump(mode="json", by_alias=True, exclude_unset=True)
    assert violations(f"{_ACTIVATION}#/$defs/VersionFindings", wire) == []
    first, second = wire["items"]
    assert first["activity"] == "detail/cad-part-designer"
    assert "attempts" not in first
    assert not {"activity", "attempts", "obligation", "decision"} & second.keys()
    for finding in routed.escalated:
        escalated = finding.model_dump(mode="json", by_alias=True, exclude_unset=True)
        assert violations(f"{_ACTIVATION}#/$defs/FindingFacts", escalated) == []


def test_routing_copies_the_findings(hybrid: Flow) -> None:
    found = _facts()
    findings = VersionFindings(items=[found])
    routed = route_findings(hybrid, findings)
    assert (found.activity, found.attempts) == (None, None)
    assert routed.findings.items[0] is not found
    assert routed.escalated[0] is not routed.findings.items[0]


def test_the_escalation_bound_is_from_one_to_its_ceiling() -> None:
    # The registry entry stays, as `benchhand.toml` 0.21.0 ships the key; 0.3.0 reads it nowhere (FR-070, amended).
    assert FlowLimits().escalate_after_attempts == 3
    assert FlowLimits.ceiling("escalate_after_attempts") == 48
    for value in (0, 49):
        with pytest.raises(ValueError, match=r"flow\.escalate_after_attempts"):
            FlowLimits(escalate_after_attempts=value)
