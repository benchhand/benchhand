# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The activations of the four rule-list scopes, built from a validated record with the engine's own builders
(`flow.activation.record_facts`, `record.evidence.obligations.required_checks`, `flow.item_states.human_approvals`).

Where the scope reads a fact that no Phase 2 producer gives, the value is fixed and named here: the version's
joint and commit facts, the unit's facts and the stale families of `checks_by_iteration`. They are the values
`flow.facts.NoLateFacts` and the activation stubs give when nothing has said."""

from __future__ import annotations

from collections.abc import Mapping
from importlib.resources import files
from typing import Any

from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_contracts.models.record.policy_schema import Rigor
from benchhand_core.flow.activation import bindings, record_facts
from benchhand_core.flow.facts import NoLateFacts
from benchhand_core.flow.item_states import human_approvals
from benchhand_core.record.evidence.obligations import required_checks
from benchhand_core.record.evidence.view import view
from benchhand_core.record.formats import parse_yaml
from benchhand_core.record.model import Record

Activation = dict[str, Any]

ITERATIONS = ("inner", "commit", "provisional", "full", "design_freeze", "release")
"""Each iteration the shipped checks_by_iteration list names."""
OWNED_PREFIXES = ("process.", "purchase.", "route.")
OWNED_FAMILIES = frozenset({"optical.route"})
"""The obligation families the prototype's process-check producer dispatches (its dispatch.py `OWNED_PREFIXES`
and `OWNED_FAMILIES`, as `test_shipped_rule_lists.py` ports them), minus the `physically_validated` ones (a
printed trial). The dispatch list sees only these."""
PHYSICALLY_VALIDATED = "physically_validated"

FIXED_UNIT = {"moving_pairs_changed": False, "role": "cad-part-designer"}
FIXED_VERSION = {"has_independent_joint": False, "git_commit": False}
FIXED_STALE: dict[str, list[object]] = {"items": []}


def shipped_flow() -> Mapping[str, Any]:
    text = files("benchhand_core.flow").joinpath("data", "flow.yaml").read_text(encoding="utf-8")
    document = parse_yaml(text)
    if not isinstance(document, dict):
        raise ValueError("the shipped flow.yaml isn't a mapping")
    return document


def stage_order(flow: Mapping[str, Any]) -> Activation:
    """The shipped flow's stages in order, as `StageOrderEntries`."""
    return {"entries": {stage: index for index, stage in enumerate(flow["stages"])}}


def _gates(record: Record, flow: Mapping[str, Any]) -> Activation:
    """Each gate the shipped flow declares, approved when an effective person's approval names it."""
    approved = {front.gate for front in human_approvals(record)}
    return {"entries": {gate["id"]: {"approved": gate["id"] in approved} for gate in flow["gates"]}}


def _operation(record_view: Any, subject: Mapping[str, Any]) -> Activation:
    """The dispatch `operation`: the kind of the route operation the obligation's subject names, else `{}`."""
    part = record_view.parts.get(subject.get("PN")) if isinstance(subject.get("PN"), str) else None
    if part is None or subject.get("operation") is None:
        return {}
    intent = part.get("intent")
    route = intent.get("route") if isinstance(intent, Mapping) else None
    for operation in route if isinstance(route, list) else ():
        if not isinstance(operation, Mapping):
            continue
        if operation.get("id") == subject["operation"] and isinstance(operation.get("kind"), str):
            return {"kind": operation["kind"]}
    return {}


def _dispatch(record: Record) -> list[Activation]:
    """One activation per obligation the dispatch list owns (`OWNED_PREFIXES`, `OWNED_FAMILIES`, not
    `physically_validated`)."""
    record_view = view(record)
    activations = []
    for obligation in required_checks(record_view).obligations:
        if obligation.family not in OWNED_FAMILIES and not obligation.family.startswith(OWNED_PREFIXES):
            continue
        if obligation.level.value == PHYSICALLY_VALIDATED:
            continue
        bound = obligation.model_dump(mode="json", by_alias=True, exclude_none=True)
        activations.append({"obligation": bound, "operation": _operation(record_view, bound["subject"])})
    return activations


def record_activations(record: Record) -> dict[RuleListKind, list[Activation]]:
    """The activations of each rule-list kind for `record`: one for fidelity and rigor, one per iteration for
    checks_by_iteration, and one per obligation the record implies for dispatch."""
    flow = shipped_flow()
    stage = record.product.flow.stage.value
    order = stage_order(flow)
    # No open profile findings and no freeze: the smoke measures rule-list evaluation, not the profile gate (spec 005,
    # FR-059) or the sealed reader that credits a freeze.
    facts = bindings(record_facts(record, NoLateFacts(), (), frozen=False))
    rigor = (record.policy.rigor if record.policy is not None else Rigor.standard).value
    checks = [
        {
            "iteration": iteration,
            "stage": stage,
            "stage_order": order,
            "gates": _gates(record, flow),
            "version": FIXED_VERSION,
            "unit": FIXED_UNIT,
            "stale": FIXED_STALE,
            "record": facts,
        }
        for iteration in ITERATIONS
    ]
    return {
        RuleListKind.checks_by_iteration: checks,
        RuleListKind.dispatch: _dispatch(record),
        RuleListKind.fidelity: [{"stage": stage, "stage_order": order}],
        RuleListKind.rigor: [{"policy": {"rigor": rigor}, "record": facts}],
    }
