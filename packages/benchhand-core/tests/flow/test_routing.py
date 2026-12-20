# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Finding routing and bounded escalation (spec 001, FR-070), over the shipped profiles as the flow loader loads
them. The cases are the phase replay's (`tools/replay/phase_replay/replay.py`, `_route` and `_count`, and
`tests/test_phase_replay.py`): the prototype at the reference commit routes no finding."""

from __future__ import annotations

from importlib.resources import files
from pathlib import Path

import pytest
from benchhand_contracts import violations
from benchhand_contracts.models.flow.activation_schema import FindingFacts, VersionFindings
from benchhand_contracts.models.flow.flow_schema import FindingRoute
from benchhand_contracts.models.record.common_schema import Outcome, Severity
from benchhand_contracts.models.record.manufacturing_findings_schema import FindingStatus, ProducerBundle
from benchhand_core.flow.definition import Flow
from benchhand_core.flow.limits import FlowLimits
from benchhand_core.flow.loader import load_flow
from benchhand_core.flow.routing import (
    FindingKey,
    FindingObservation,
    VersionObservation,
    count_attempts,
    finding_activity,
    finding_ref,
    route_findings,
)
from phase_replay.evidence import current
from phase_replay.profile import load_profile
from phase_replay.record import Bundle
from phase_replay.record import Finding as ReplayFinding
from phase_replay.replay import Replay
from pydantic import ValidationError

from .conftest import SyntaxOnlyCel, shipped_rule_lists

_SHIPPED = files("benchhand_core.flow") / "data"
_RUN = "assembly-access"
_SUBJECT = {"assembly_operation": "op-1"}
_ACCESS = FindingKey(_RUN, "assembly.access_unknown", "assembly_operation=op-1")  # gitleaks:allow (no secret)
_INPUTS, _CHANGED, _THIRD = "1" * 64, "2" * 64, "3" * 64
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


def _seen(
    *findings: tuple[FindingKey, str | None], runs: tuple[str, ...] = (), outcome: Outcome = Outcome.unknown
):
    return VersionObservation(
        frozenset((run, None) for run in runs),
        tuple(FindingObservation(key, outcome, digest) for key, digest in findings),
    )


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


def _bundle(
    path: str,
    inputs: str,
    outcome: Outcome | None = None,
    *,
    kind: str = _RUN,
    replaces: str | None = None,
) -> Bundle:
    """A replay bundle of `kind` at `path`, giving the access finding with `outcome`, or no finding. `inputs`
    stands in for the inputs digest the replay derives from the record."""
    findings = () if outcome is None else (ReplayFinding(_ACCESS.code, _SUBJECT, "", outcome.value),)
    status = outcome.value if outcome in (Outcome.fail, Outcome.unknown) else "pass"
    return Bundle(
        top="checks",
        kind=kind,
        path=f"checks/{path}/{kind}",
        producer="test",
        status=status,
        bound_sha="",
        identity="",
        replaces=replaces,
        recipe={},
        seal=(),
        result="present",
        complete=True,
        missing_outcomes=0,
        outcomes=(),
        findings=findings,
        dependencies={"inputs": inputs},
    )


def _sealed(bundle: Bundle) -> str:
    return f".benchhand/sealed/{bundle.path}"


class _ReplayOracle(Replay):
    """The phase replay's own routing over given bundles. Each bundle's `inputs` stands in for the replay's
    fingerprint, which `finding_inputs` derives from the sealed version."""

    versions: dict[str, tuple[Bundle, ...]]

    def bundles(self, label: str) -> tuple[Bundle, ...]:
        return self.versions[label]

    def fingerprint(self, label: str, finding: ReplayFinding, bundle: Bundle) -> str:
        return bundle.dependencies["inputs"]


def _observed(bundles: tuple[Bundle, ...]) -> VersionObservation:
    """The version as routing sees it: the current bundles' findings in bundle order. Only a run with no finding
    is named in `runs`, so a run that gave a finding counts as ran from its finding alone."""
    live = current(bundles)
    findings = tuple(
        FindingObservation(
            FindingKey(bundle.kind, found.code, found.subject_text),
            Outcome(found.outcome),
            bundle.dependencies["inputs"],
        )
        for bundle in live
        for found in bundle.findings
    )
    return VersionObservation(
        frozenset((bundle.kind, None) for bundle in live if not bundle.findings), findings
    )


def _against_the_replay(
    tmp_path: Path, versions: dict[str, tuple[Bundle, ...]]
) -> list[dict[FindingKey, int]]:
    """Each version's attempts by `count_attempts`, after checking them against the replay's own counts."""
    oracle = _ReplayOracle(tmp_path, load_profile())
    oracle.versions = versions
    history: list[VersionObservation] = []
    counts: list[dict[FindingKey, int]] = []
    for label, bundles in versions.items():
        history.append(_observed(bundles))
        ours = count_attempts(history)
        replay = {FindingKey(r.kind, r.code, r.subject): r.attempts for r in oracle._route(label)}
        assert ours == replay, label
        counts.append(ours)
    return counts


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


def test_a_rerun_on_unchanged_inputs_is_not_an_attempt(hybrid: Flow, tmp_path: Path) -> None:
    # The replay's case: v2 gives the finding, v3 is a candidate on the same inputs, and v4 changes a part the
    # operation joins. With K at 2 the finding goes to chat on v4, and keeps its activity.
    versions = {
        "v2": (_bundle("v2", _INPUTS, Outcome.unknown),),
        "v3": (_bundle("v3", _INPUTS, Outcome.unknown),),
        "v4": (_bundle("v4", _THIRD, Outcome.unknown),),
    }
    counts = _against_the_replay(tmp_path, versions)
    assert counts == [{_ACCESS: 1}, {_ACCESS: 1}, {_ACCESS: 2}]
    found = _facts()
    routed = route_findings(
        hybrid,
        VersionFindings(items=[found]),
        {finding_ref(found): counts[-1][_ACCESS]},
        FlowLimits(escalate_after_attempts=2),
    )
    assert [(f.activity, f.attempts) for f in routed.findings.items] == [("detail/cad-part-designer", 2)]
    assert routed.escalated == tuple(routed.findings.items)


def test_of_one_key_on_a_version_the_last_finding_counts_as_in_the_replay(tmp_path: Path) -> None:
    # Two current bundles of one run give the finding with digests B and then A: A counts, so v2 is a rerun.
    versions = {
        "v1": (_bundle("v1", _INPUTS, Outcome.unknown),),
        "v2": (_bundle("v2", _CHANGED, Outcome.unknown), _bundle("v2/again", _INPUTS, Outcome.unknown)),
    }
    assert _against_the_replay(tmp_path, versions) == [{_ACCESS: 1}, {_ACCESS: 1}]
    versions["v2"] = versions["v2"][::-1]
    assert _against_the_replay(tmp_path, versions) == [{_ACCESS: 1}, {_ACCESS: 2}]


def test_a_replaced_bundle_is_no_attempt_but_its_finding_stays_in_the_output(
    hybrid: Flow, tmp_path: Path
) -> None:
    first = _bundle("v2", _CHANGED, Outcome.unknown)
    rerun = _bundle("v2/rerun", _INPUTS, Outcome.unknown, replaces=first.path)
    versions = {"v1": (_bundle("v1", _INPUTS, Outcome.unknown),), "v2": (first, rerun)}
    counts = _against_the_replay(tmp_path, versions)
    assert counts == [{_ACCESS: 1}, {_ACCESS: 1}]
    replaced, current_one = _facts(bundle=_sealed(first)), _facts(bundle=_sealed(rerun))
    findings = VersionFindings(items=[replaced, current_one])
    routed = route_findings(hybrid, findings, {finding_ref(current_one): counts[-1][_ACCESS]})
    assert [f.attempts for f in routed.findings.items] == [None, 1]


def test_a_pass_after_the_finding_ends_its_attempts_as_in_the_replay(tmp_path: Path) -> None:
    # unknown on A, pass on B, unknown on C: the pass shows the run ran, so C starts a new run of attempts.
    versions = {
        "v1": (_bundle("v1", _INPUTS, Outcome.unknown),),
        "v2": (_bundle("v2", _CHANGED, Outcome.pass_),),
        "v3": (_bundle("v3", _THIRD, Outcome.unknown),),
    }
    assert _against_the_replay(tmp_path, versions) == [{_ACCESS: 1}, {}, {_ACCESS: 1}]


def test_a_version_without_the_run_leaves_the_attempts_as_in_the_replay(tmp_path: Path) -> None:
    versions = {
        "v1": (_bundle("v1", _INPUTS, Outcome.unknown),),
        "v2": (_bundle("v2/static", _CHANGED, kind="static"),),
        "v3": (_bundle("v3", _THIRD, Outcome.unknown),),
    }
    assert _against_the_replay(tmp_path, versions) == [{_ACCESS: 1}, {}, {_ACCESS: 2}]


def test_each_change_of_inputs_is_one_more_attempt() -> None:
    history = [_seen((_ACCESS, digest)) for digest in (_INPUTS, _CHANGED, _THIRD)]
    assert count_attempts(history) == {_ACCESS: 3}


def test_an_unknown_inputs_digest_leaves_the_count_absent_until_a_run_ends_it() -> None:
    # Lead ruling, fix3: two unknown digests never count as two attempts; an unknown one latches the streak.
    unknown, known = _seen((_ACCESS, None)), _seen((_ACCESS, _INPUTS))
    assert count_attempts([unknown]) == {}
    assert count_attempts([unknown, unknown]) == {}
    assert count_attempts([known, unknown]) == {}
    assert count_attempts([unknown, known]) == {}
    assert count_attempts([known, unknown, _seen((_ACCESS, _CHANGED))]) == {}
    gone = _seen(runs=(_ACCESS.run,))
    assert count_attempts([unknown, gone, known]) == {_ACCESS: 1}


def test_of_one_key_on_a_version_the_last_digest_counts() -> None:
    first = _seen((_ACCESS, _INPUTS))
    assert count_attempts([first, _seen((_ACCESS, _CHANGED), (_ACCESS, _INPUTS))]) == {_ACCESS: 1}
    assert count_attempts([first, _seen((_ACCESS, _INPUTS), (_ACCESS, _CHANGED))]) == {_ACCESS: 2}


def test_a_run_that_ran_without_the_finding_ends_its_attempts_in_a_row() -> None:
    gone = _seen(runs=(_ACCESS.run,))
    assert count_attempts([_seen((_ACCESS, _INPUTS)), gone, _seen((_ACCESS, _CHANGED))]) == {_ACCESS: 1}


def test_a_passing_finding_ends_its_attempts_in_a_row() -> None:
    # No run is named: the passing observation alone shows the run ran. C differs from A, so only a reset gives 1.
    passed = _seen((_ACCESS, _CHANGED), outcome=Outcome.pass_)
    assert count_attempts([_seen((_ACCESS, _INPUTS)), passed, _seen((_ACCESS, _THIRD))]) == {_ACCESS: 1}


def test_a_version_whose_run_did_not_run_leaves_the_attempts() -> None:
    other = _seen(runs=("checks/static",))
    assert count_attempts([_seen((_ACCESS, _INPUTS)), other, _seen((_ACCESS, _CHANGED))]) == {_ACCESS: 2}


def test_only_findings_on_the_judged_version_are_counted() -> None:
    other = FindingKey("checks/static", "process.fdm.overhang", "part=SYN-0001")
    assert count_attempts([_seen((other, _INPUTS), (_ACCESS, _INPUTS)), _seen((_ACCESS, _CHANGED))]) == {
        _ACCESS: 2
    }
    assert count_attempts([]) == {}


@pytest.mark.parametrize(("attempts", "escalated"), [(2, False), (3, True), (4, True)])
def test_a_finding_goes_to_chat_after_three_attempts_by_default(
    hybrid: Flow, attempts: int, escalated: bool
) -> None:
    found = _facts()
    routed = route_findings(hybrid, VersionFindings(items=[found]), {finding_ref(found): attempts})
    assert bool(routed.escalated) is escalated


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
    found = _facts(outcome=outcome, status=status)
    routed = route_findings(hybrid, VersionFindings(items=[found]), {finding_ref(found): 5})
    assert routed.escalated == ()
    assert routed.findings.items[0].attempts == 5


def test_a_finding_without_counted_attempts_keeps_them_absent_stays_routed_and_goes_to_chat(
    hybrid: Flow,
) -> None:
    # Lead ruling 1 on review fix7 of PR #782: a count that can't be established escalates, as one at K does.
    found = _facts("process.fdm.overhang", outcome=Outcome.fail)
    other = _facts(bundle=".benchhand/sealed/checks/v3/assembly-access")
    routed = route_findings(hybrid, VersionFindings(items=[found, other]), {finding_ref(other): 9})
    first, second = routed.findings.items
    assert (first.activity, first.attempts) == ("parts/cad-dfm-reviewer", None)
    assert routed.escalated == (first, second)


def test_the_routed_findings_meet_the_published_activation_schema(hybrid: Flow) -> None:
    # The wire form, as the contracts' serializer gives it: exclude_unset, by alias, in JSON mode.
    routed_one = _facts()
    unrouted = _facts("validate.schema", bundle=".benchhand/sealed/checks/v4/validate")
    given = unrouted.model_copy(update={"activity": "layout/lead"})
    routed = route_findings(hybrid, VersionFindings(items=[routed_one, given]), {finding_ref(routed_one): 3})
    wire = routed.findings.model_dump(mode="json", by_alias=True, exclude_unset=True)
    assert violations(f"{_ACTIVATION}#/$defs/VersionFindings", wire) == []
    first, second = wire["items"]
    assert (first["activity"], first["attempts"]) == ("detail/cad-part-designer", 3)
    assert not {"activity", "attempts", "obligation", "decision"} & second.keys()
    for finding in routed.escalated:
        escalated = finding.model_dump(mode="json", by_alias=True, exclude_unset=True)
        assert violations(f"{_ACTIVATION}#/$defs/FindingFacts", escalated) == []


def test_routing_copies_the_findings(hybrid: Flow) -> None:
    found = _facts()
    findings = VersionFindings(items=[found])
    routed = route_findings(hybrid, findings, {finding_ref(found): 3})
    assert (found.activity, found.attempts) == (None, None)
    assert routed.findings.items[0] is not found
    assert routed.escalated[0] is not routed.findings.items[0]


def test_a_count_below_zero_is_refused_by_the_contract(hybrid: Flow) -> None:
    found = _facts()
    with pytest.raises(ValidationError):
        route_findings(hybrid, VersionFindings(items=[found]), {finding_ref(found): -1})


def test_the_escalation_bound_is_from_one_to_its_ceiling() -> None:
    assert FlowLimits().escalate_after_attempts == 3
    assert FlowLimits.ceiling("escalate_after_attempts") == 48
    for value in (0, 49):
        with pytest.raises(ValueError, match=r"flow\.escalate_after_attempts"):
            FlowLimits(escalate_after_attempts=value)


def _unread(*runs: str) -> VersionObservation:
    return VersionObservation(frozenset(), (), frozenset(runs))


def test_an_unread_run_withholds_its_findings_count_until_it_ends_their_attempts() -> None:
    first = _seen((_ACCESS, _INPUTS))
    ended = _seen(runs=(_ACCESS.run,))

    assert count_attempts([first, _unread(_ACCESS.run), _seen((_ACCESS, _CHANGED))]) == {}
    assert count_attempts([first, _unread(_ACCESS.run), ended, _seen((_ACCESS, _CHANGED))]) == {_ACCESS: 1}


def test_an_unread_run_withholds_a_finding_it_first_gives_later() -> None:
    assert count_attempts([_unread(_ACCESS.run), _seen((_ACCESS, _INPUTS))]) == {}


def test_another_runs_unread_bundle_leaves_the_count() -> None:
    other = VersionObservation(frozenset({_ACCESS.stream}), (), frozenset({"checks/static"}))
    assert count_attempts([_seen((_ACCESS, _INPUTS)), other, _seen((_ACCESS, _CHANGED))]) == {_ACCESS: 1}
    assert count_attempts(
        [_seen((_ACCESS, _INPUTS)), _unread("checks/static"), _seen((_ACCESS, _CHANGED))]
    ) == {_ACCESS: 2}


def test_a_version_none_of_whose_runs_read_withholds_every_count() -> None:
    nothing = VersionObservation(frozenset(), (), None)
    ended = _seen(runs=(_ACCESS.run,))

    assert count_attempts([_seen((_ACCESS, _INPUTS)), nothing, _seen((_ACCESS, _CHANGED))]) == {}
    assert count_attempts([nothing, ended, _seen((_ACCESS, _CHANGED))]) == {_ACCESS: 1}


def test_two_checks_of_one_bundle_keep_their_own_streaks() -> None:
    # Review fix8 of PR #782, rule 4: fea.all_cases and fea.stale_cases match one bundle identity, so a streak is
    # keyed by the check its run ran as too. Neither check's run adds to the other's count, nor ends it.
    every = FindingKey("case-1", "fea.stress", "PN=LMP-0001", "fea.all_cases")
    stale = FindingKey("case-1", "fea.stress", "PN=LMP-0001", "fea.stale_cases")
    first = _seen((every, _INPUTS), outcome=Outcome.fail)
    other = _seen((stale, _CHANGED), outcome=Outcome.fail)
    again = _seen((every, _CHANGED), outcome=Outcome.fail)
    other_ran = VersionObservation(frozenset({stale.stream}), ())
    own_ran = VersionObservation(frozenset({every.stream}), ())

    assert count_attempts([first, other]) == {stale: 1}
    assert count_attempts([first, other, again]) == {every: 2}
    assert count_attempts([first, other_ran, again]) == {every: 2}
    assert count_attempts([first, own_ran, again]) == {every: 1}


def test_a_stale_bundle_withholds_the_count_of_every_check_of_that_bundle() -> None:
    # Review fix8 of PR #782, rule 4: a stale bundle names no check, so it may have been either one's run.
    every = FindingKey("case-1", "fea.stress", "PN=LMP-0001", "fea.all_cases")

    assert count_attempts([_unread("case-1"), _seen((every, _INPUTS), outcome=Outcome.fail)]) == {}


def test_a_partial_run_ends_only_the_streaks_of_the_obligations_it_gave_a_result_for() -> None:
    # Review fix8 of PR #782, rule 5: a partial run that gives no result for the finding's obligation neither
    # ends nor counts its streak, so its count is absent until a run that establishes the result ends it.
    def fail(digest: str) -> VersionObservation:
        return VersionObservation(
            frozenset(), (FindingObservation(_ACCESS, Outcome.fail, digest, "op-1.access"),)
        )

    def partial(*covered: str) -> VersionObservation:
        return VersionObservation(
            frozenset({_ACCESS.stream}), (), partial={_ACCESS.stream: frozenset(covered)}
        )

    assert count_attempts([fail(_INPUTS), partial(), fail(_CHANGED)]) == {}
    assert count_attempts([fail(_INPUTS), partial("other.obligation"), fail(_CHANGED)]) == {}
    assert count_attempts([fail(_INPUTS), partial("op-1.access"), fail(_CHANGED)]) == {_ACCESS: 1}
    assert count_attempts([fail(_INPUTS), partial(), _seen(runs=(_ACCESS.run,)), fail(_CHANGED)]) == {
        _ACCESS: 1
    }
