# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which requirements are on which candidate part (spec 013 FR-007). A requirement is on a part when a subject
resolves to it (the occurrence resolver's `RequirementParts`), when the part's own intent (including its
components and the loads its service names), an interface that ends at it, or a proposed part's declared
functions name it, when the candidate declares an interface the requirement is about, or when it is on the
product: it names no subject and nothing links it, or a subject is the product or an assembly operation.
Candidates for different parts are therefore separate decisions."""

from __future__ import annotations

from benchhand_contracts.models.record import requirements_schema

from benchhand_core.record.selection.rules.context import Candidate, Context, PartView
from benchhand_core.record.selection.rules.links import function_links


def _on_the_product(requirement: requirements_schema.Requirement, linked: frozenset[str]) -> bool:
    subjects = requirement.subjects or []
    if any(
        getattr(subject, "product", None) or getattr(subject, "assembly_operation", None)
        for subject in subjects
    ):
        return True
    return not subjects and requirement.id not in linked


def _proposed_links(candidate: Candidate) -> set[str]:
    """The requirement ids the candidate's own proposed parts name. They are the candidate's alone: another
    candidate's requirements don't change because this one proposes a part."""
    found: set[str] = set()
    for cpart in candidate.parts:
        found |= function_links(cpart.proposed.functions if cpart.proposed is not None else None)
    return found


def _named_on_part(ctx: Context, view: PartView) -> frozenset[str]:
    if view.part is not None:
        return ctx.part_requirements.get(view.cpart.pn, frozenset())
    return frozenset(
        function_links(view.cpart.proposed.functions if view.cpart.proposed is not None else None)
    )


def _on_a_declared_interface(
    ctx: Context, requirement: requirements_schema.Requirement, candidate: Candidate
) -> bool:
    """Whether the candidate declares that it changes an interface the requirement is about: one a subject names,
    or whose functional contract names the requirement. That holds whichever parts it names."""
    subject_interfaces = {getattr(subject, "interface", None) for subject in requirement.subjects or []}
    return any(
        ident in subject_interfaces or requirement.id in ctx.interface_requirements.get(ident, ())
        for ident in candidate.interfaces or []
    )


def applies(ctx: Context, requirement: requirements_schema.Requirement, view: PartView) -> bool:
    """Whether `requirement` is on the candidate part `view`."""
    if view.cpart.pn in ctx.requirement_parts.parts.get(requirement.id, ()):
        return True
    if requirement.id in _named_on_part(ctx, view) or _on_a_declared_interface(
        ctx, requirement, view.candidate
    ):
        return True
    return _on_the_product(requirement, ctx.linked | _proposed_links(view.candidate))


def scope_unknown(ctx: Context, requirement: requirements_schema.Requirement, view: PartView) -> bool:
    """Whether a part `requirement` names can't be resolved: a reference that scopes it names no occurrence.
    Such a requirement is never dropped, and its parts are not all known, so it has an unknown result on every
    candidate part, whether or not another subject makes it apply there (fail closed)."""
    del view  # the unresolved reference may name this part or another; either way the scope isn't known
    return requirement.id in ctx.requirement_parts.unresolved
