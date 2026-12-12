# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The hard constraints of a candidate part's route (spec 013 FR-007; RULE-34): the material profile's form against
the shaping route, each step's capability and the capability's approval of the material, and the coverage of each
route kind. Each is one result: a fail eliminates the candidate and an unknown keeps it conditional, so a
capability, material, coating or thickness the record doesn't state is never assumed."""

from __future__ import annotations

from benchhand_contracts.models.record import common_schema
from benchhand_contracts.models.record import manufacturing_capabilities_schema as capabilities_schema
from benchhand_contracts.models.record import manufacturing_materials_schema as materials_schema

from benchhand_core.record.evidence.obligations import ADDITIVE_KINDS, KNOWN_ROUTE_KINDS
from benchhand_core.record.selection.rules.context import (
    CapabilityProfile,
    Context,
    MaterialProfile,
    PartView,
    Step,
)
from benchhand_core.record.selection.rules.identity import (
    SHEET_CUTTING_KINDS,
    Reach,
    approval_gaps,
    prohibition_reach,
    recorded_stock,
)
from benchhand_core.record.selection.rules.purchase import purchase_result
from benchhand_core.record.selection.rules.results import (
    CAPABILITY,
    MATERIAL_APPROVAL,
    MATERIAL_FORM,
    PROCESS_COVERAGE,
    Judged,
    Outcome,
    constraint_result,
)

SECONDARY_KINDS = frozenset(
    {"drilling", "reaming", "tapping", "finishing", "coating", "joining", "inspection"}
)
NOT_ASSUMED = "unavailable tooling is never assumed"


def shaping_kind(view: PartView) -> str | None:
    """The kind that gives the part its shape: the first primary kind, `purchased` when it is only bought."""
    kinds = [step.kind.root for step in view.cpart.route]
    primary = [kind for kind in kinds if kind not in SECONDARY_KINDS and kind != "purchased"]
    if primary:
        return primary[0]
    return "purchased" if "purchased" in kinds else kinds[0] if kinds else None


def _form_verdict(profile: MaterialProfile, kind: str | None) -> tuple[Outcome, str]:
    form = profile.form
    additive = kind in ADDITIVE_KINDS
    if form is materials_schema.Form.unknown:
        return Outcome.unknown, f"{profile.id} does not state its form"
    if additive and form is not materials_schema.Form.printed:
        return Outcome.unknown, (
            f"{profile.id} holds {form.value} properties, which do not describe a {kind} printed part; "
            "select a printed-form profile"
        )
    if not additive and form is materials_schema.Form.printed:
        return Outcome.unknown, f"{profile.id} holds printed properties, which do not describe {kind} stock"
    return Outcome.pass_, f"{profile.id} is {form.value} material for a {kind} route"


def material_form(ctx: Context, view: PartView) -> Judged:
    """The material profile's form against the route that shapes the part."""
    material = view.cpart.material_profile
    pn = view.cpart.pn
    if not isinstance(material, str):
        applicable = material.status == "not_applicable"
        outcome = Outcome.not_applicable if applicable else Outcome.unknown
        return constraint_result(MATERIAL_FORM, outcome, f"{pn} names no material profile: {material.reason}")
    profile = ctx.materials.get(material)
    if profile is None:
        return constraint_result(MATERIAL_FORM, Outcome.unknown, f"{material} is not declared")
    outcome, reason = _form_verdict(profile, shaping_kind(view))
    return constraint_result(MATERIAL_FORM, outcome, reason)


def _capability_verdict(ctx: Context, step: Step, profile: CapabilityProfile) -> tuple[Outcome, str]:
    kind = step.kind.root
    if profile.template is not None:
        return Outcome.unknown, f"{profile.id} is a template, not a capability; {NOT_ASSUMED}"
    if profile.process.root != kind:
        return Outcome.fail, f"{profile.id} is a {profile.process.root} capability; the step is {kind}"
    provider = profile.provider.value
    if step.provider is not None and step.provider.value != provider:
        return Outcome.unknown, (
            f"the step says {step.provider.value}, but {profile.id} is a {provider} capability: "
            "another provider's capability is never credited"
        )
    if provider == "local" and ctx.equipment is None:
        return Outcome.unknown, (
            f"use_case.capability.equipment states no available equipment, so {profile.id} is not known to be "
            f"available; {NOT_ASSUMED}"
        )
    if provider == "local" and ctx.equipment is not None and profile.id not in ctx.equipment:
        return Outcome.unknown, f"{profile.id} is not listed in use_case.capability.equipment; {NOT_ASSUMED}"
    return Outcome.pass_, f"{profile.id} is a {kind} capability ({provider})"


def capability(ctx: Context, step: Step) -> tuple[Judged, CapabilityProfile | None]:
    """The result for the capability a step names, and its profile when one exists."""
    named = step.capability
    if not isinstance(named, str):
        reason = f"no capability profile: {named.reason}; {NOT_ASSUMED}"
        return constraint_result(CAPABILITY, Outcome.unknown, reason), None
    profile = ctx.capabilities.get(named)
    if profile is None:
        return constraint_result(CAPABILITY, Outcome.unknown, f"{named} is not declared"), None
    outcome, reason = _capability_verdict(ctx, step, profile)
    return constraint_result(CAPABILITY, outcome, reason), profile


def _scope_free_approval(
    profile: CapabilityProfile,
    materials: common_schema.FactUnknown | common_schema.FactNotApplicable,
    kind: str,
) -> Judged:
    if isinstance(materials, common_schema.FactNotApplicable) and kind not in SHEET_CUTTING_KINDS:
        reason = f"{profile.id} has no material scope: {materials.reason}"
        return constraint_result(MATERIAL_APPROVAL, Outcome.pass_, reason)
    reason = f"{profile.id}'s approved materials are {materials.status.replace('_', ' ')}"
    return constraint_result(MATERIAL_APPROVAL, Outcome.unknown, f"{reason}: {materials.reason}")


def _credit(
    view: PartView,
    index: int,
    profile: CapabilityProfile,
    approved: list[capabilities_schema.MaterialApproval],
) -> Judged:
    """The first approved entry that covers the step is the pass; otherwise every entry's gaps are the reasons."""
    kind = view.cpart.route[index].kind.root
    stock = recorded_stock(view, index)
    material = str(view.cpart.material_profile)
    label = f"{profile.id}'s approval of {material}"
    reasons: list[str] = []
    for number, entry in enumerate(approved, start=1):
        gaps = approval_gaps(label, kind, entry, stock)
        if not gaps:
            return constraint_result(MATERIAL_APPROVAL, Outcome.pass_, f"{profile.id} approves {material}")
        reasons += [f"approval {number}: {gap}" if len(approved) > 1 else gap for gap in gaps]
    return constraint_result(MATERIAL_APPROVAL, Outcome.unknown, "; ".join(reasons))


def _prohibition(
    view: PartView,
    index: int,
    profile: CapabilityProfile,
    entries: list[capabilities_schema.MaterialApproval],
) -> Judged | None:
    """The result of the forbidden entries that are about this step, or None when none is. An entry for another
    operation or other stock is not about it. A prohibition that may be about it, but whose scope the record
    doesn't resolve, leaves the step unknown rather than approved."""
    kind = view.cpart.route[index].kind.root
    stock = recorded_stock(view, index)
    label = f"{profile.id}'s prohibition of {view.cpart.material_profile}"
    unresolved: list[str] = []
    for entry in entries:
        if entry.status is not capabilities_schema.Status.forbidden:
            continue
        reach, reason = prohibition_reach(label, kind, entry, stock)
        if reach is Reach.applies:
            text = f"{profile.id} forbids {view.cpart.material_profile}: {entry.reason}"
            return constraint_result(MATERIAL_APPROVAL, Outcome.fail, text)
        if reach is Reach.unknown:
            unresolved.append(reason)
    if unresolved:
        return constraint_result(MATERIAL_APPROVAL, Outcome.unknown, "; ".join(unresolved))
    return None


def material_approval(view: PartView, index: int, profile: CapabilityProfile) -> Judged:
    """Whether the capability the step names approves the part's material for this step. An approval of another
    capability, another operation or other stock is never credited, and a forbidden entry fails the step."""
    material = view.cpart.material_profile
    kind = view.cpart.route[index].kind.root
    if not isinstance(material, str):
        return constraint_result(
            MATERIAL_APPROVAL,
            Outcome.unknown,
            f"no material selected, so {profile.id}'s approval can't be checked",
        )
    approvals = profile.materials
    if not isinstance(approvals, capabilities_schema.Materials):
        return _scope_free_approval(profile, approvals, kind)
    entries = [entry for entry in approvals.root if entry.material == material]
    prohibited = _prohibition(view, index, profile, entries)
    if prohibited is not None:
        return prohibited
    approved = [entry for entry in entries if entry.status is capabilities_schema.Status.approved]
    if not approved:
        reason = f"{profile.id} does not list {material}: an unlisted material is never assumed approved"
        return constraint_result(MATERIAL_APPROVAL, Outcome.unknown, reason)
    return _credit(view, index, profile, approved)


def _with_step(judged: Judged, index: int, kind: str) -> Judged:
    """`judged` with its reason led by the route step it is about, as a constraint holds one result per step."""
    result = judged.result.model_copy(
        update={"reason": f"route step {index + 1} ({kind}): {judged.result.reason}"}
    )
    return Judged(result, judged.mandatory)


def step_results(ctx: Context, view: PartView, index: int) -> list[Judged]:
    """The results of one route step: its coverage, else its capability and, when that passes, its approval."""
    step = view.cpart.route[index]
    kind = step.kind.root
    if kind not in KNOWN_ROUTE_KINDS:
        reason = f"{kind} has no check contract: its manufacturability coverage is unknown, never a pass"
        return [_with_step(constraint_result(PROCESS_COVERAGE, Outcome.unknown, reason), index, kind)]
    judged, profile = capability(ctx, step)
    found = [judged]
    if profile is not None and judged.result.outcome is Outcome.pass_:
        found.append(material_approval(view, index, profile))
    else:
        reason = f"not checked, as the step's capability is not established: {judged.result.reason}"
        found.append(constraint_result(MATERIAL_APPROVAL, Outcome.unknown, reason))
    return [_with_step(item, index, kind) for item in found]


def route_results(ctx: Context, view: PartView) -> list[Judged]:
    """The material form and every step's results. A made step is checked against its capability. A purchase has
    no capability; a part the candidate proposes is checked against its own purchase criteria, and a part the
    record holds against its record."""
    found = [material_form(ctx, view)]
    for index, step in enumerate(view.cpart.route):
        if step.kind.root != "purchased":
            found.extend(step_results(ctx, view, index))
        elif view.cpart.proposed is not None:
            found.append(_with_step(purchase_result(view, step), index, "purchased"))
    return found
