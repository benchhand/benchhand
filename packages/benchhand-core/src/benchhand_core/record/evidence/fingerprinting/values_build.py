# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the assembly steps give a subject: the build state, the access and order inputs (see `record.evidence.fingerprints`)."""

from __future__ import annotations

from collections.abc import Mapping
from functools import cached_property
from typing import Any

from pydantic import ValidationError

from benchhand_core.record.evidence.fingerprinting.artifacts import (
    _interface_ends_of,
    _without,
)
from benchhand_core.record.evidence.fingerprinting.canonical import digest
from benchhand_core.record.evidence.fingerprinting.domains import JOINT
from benchhand_core.record.evidence.fingerprinting.values_parts import _Parts
from benchhand_core.record.model import Assembly, Part
from benchhand_core.record.rules import assembly_steps, roles


class _Build(_Parts):
    """What the assembly steps give a subject: the build state, and the inputs of the access and order rules."""

    @cached_property
    def _typed(self) -> tuple[Assembly, dict[str, Part]] | None:
        """The assembly and part records as the rules read them, validated back from the view. None when they don't
        validate: nothing the rules resolve from them is then known, and each input that needs it fails closed."""
        try:
            assembly = Assembly.model_validate(self.record.assembly)
            parts = {pn: Part.model_validate(part) for pn, part in self.record.parts.items()}
        except ValidationError:
            return None
        return assembly, parts

    @cached_property
    def _resolved(self) -> Mapping[str, roles.ResolvedOccurrence] | None:
        """Each occurrence's role, sourcing and product-tree path (`roles.resolve_occurrences`); None with no
        inventory, a refused one or records that don't validate."""
        placed, typed = self.inventory, self._typed
        if placed is None or placed.refused or typed is None:
            return None
        return roles.resolve_occurrences(typed[0], typed[1], placed)

    @cached_property
    def _facts(self) -> assembly_steps.BuildFacts | None:
        """What the build rules read of the rest of the record, formed as validate forms it
        (`assembly_steps.build_facts`): the existing occurrences, in place from the start of every build (FR-007),
        among them. None with no inventory, a refused one or records that don't validate."""
        placed, typed = self.inventory, self._typed
        if placed is None or placed.refused or typed is None:
            return None
        return assembly_steps.build_facts(typed[0], typed[1], placed)

    @cached_property
    def _normalized(self) -> assembly_steps.Operations | None:
        """The steps as the order and access rules read them (`assembly_steps.normalize`), or None when they don't
        normalize."""
        try:
            return assembly_steps.normalize(self.record.assembly)
        except assembly_steps.OperationsError:
            return None

    @cached_property
    def _state(self) -> assembly_steps.AssemblyState | None:
        """The build state the order and access rules read, with the existing occurrences validate gives them
        (`_facts`), or None when it can't be formed: no inventory, a refused one, records that don't validate, or
        steps that don't normalize."""
        placed, facts, operations = self.inventory, self._facts, self._normalized
        if placed is None or facts is None or operations is None:
            return None
        try:
            return assembly_steps.sequence(operations, placed, facts.existing)
        except assembly_steps.OperationsError:
            return None

    @cached_property
    def _steps(self) -> dict[str, assembly_steps.StepState]:
        """Each step id -> its first step state."""
        found: dict[str, assembly_steps.StepState] = {}
        for step in self._state.steps if self._state is not None else ():
            found.setdefault(step.operation.id, step)
        return found

    @cached_property
    def _placed(self) -> dict[str, str]:
        """Each occurrence id -> the digest of what the access check reads of it, filled as it is asked for."""
        return {}

    def _occurrence(self, ident: str) -> str:
        """The digest of occurrence `ident` as the access check places it: its part, the part's model frame and
        geometry domain, and its composed placement (FR-012), the subassemblies above it
        included. An id that names no occurrence is named as unresolved."""
        if ident not in self._placed:
            self._placed[ident] = digest(self._occurrence_value(ident))
        return self._placed[ident]

    def _occurrence_value(self, ident: str) -> Any:
        placed = self.inventory
        occurrence = None if placed is None else placed.occurrences.get(ident)
        if placed is None or occurrence is None:
            return {"unresolved": ident}
        chain = placed.placements.get(ident)
        pn = occurrence.pn
        return {
            "PN": pn,
            "model_frame": self._frame(pn),
            "geometry": self._part_geometry(pn),
            "placement": None if chain is None else [p.model_dump(mode="json") for p in chain],
            "incomplete_ancestry": ident in placed.incomplete_ancestry,
        }

    def _part_geometry(self, pn: str) -> Any:
        """The geometry domain of `pn` with its bought STEP as read (`_envelope_geometry`), since the access check
        places a bought part by its STEP; read once per part. A PN with no part record is named as missing."""
        if pn not in self._geometries:
            known = pn in self.record.parts
            self._geometries[pn] = self._envelope_geometry(pn) if known else {"missing": pn}
        return self._geometries[pn]

    @cached_property
    def _geometries(self) -> dict[str, Any]:
        return {}

    def _operated(self, step: assembly_steps.StepState) -> Any:
        """The operated occurrence of a step, or for a step whose part is a unit, every member of that unit."""
        if not step.operation.names_unit:
            return self._occurrence(step.part)
        state = self._state
        build = None if state is None else state.builds.get(step.part)
        if build is None:
            return {"unit": step.part, "unknown": True}
        members = build.members | build.installed | build.moved
        return {
            "unit": step.part,
            "base": self._resolved_base(step.part),
            "members": {ref: self._occurrence(ref) for ref in sorted(members)},
        }

    def _resolved_base(self, unit: str) -> Any:
        """The base of sub-build `unit` as the access check resolves it (`assembly_steps.unit_base`), with the
        occurrence it names: a bench part that is a bare id gives no base, whatever `Build.base` holds, and a base
        that names no occurrence is unresolved."""
        state = self._state
        base = None if state is None else assembly_steps.unit_base(state, unit)
        return "unresolved" if base is None else {"id": base, "occurrence": self._occurrence(base)}

    def _access_inputs(self, ident: str) -> Any:
        """What the access check of step `ident` reads of the build (`assembly_steps.access_plan`): the operated
        occurrence (a unit's members), the receiving one and every other occurrence present once the step is done,
        the obstacles, each through `_occurrence`; how the planner resolved each reference the step names
        (`_references`); and the joint the step verifies (`_access_joint`). A step the build state doesn't hold gives
        the whole assembly without its steps, and every part's frame and geometry, so any change to them stales the
        step's access evidence (fail closed)."""
        step = self._steps.get(ident)
        if step is None:
            return {
                "unresolved": _without(self.assembly, "operations"),
                "parts": {
                    pn: {"model_frame": self._frame(pn), "geometry": self._part_geometry(pn)}
                    for pn in sorted(self.record.parts)
                },
            }
        return {
            "operated": self._operated(step),
            "receiving": None if step.into is None else self._occurrence(step.into),
            # the obstacles: every occurrence present but the operated one
            "present": self._present(step.present),
            "operated_present": step.part in step.present,
            "references": self._references(step),
            **self._access_joint(step),
        }

    def _references(self, step: assembly_steps.StepState) -> dict[str, Any]:
        """Each reference the step names as the planner resolved it (`assembly_steps.sequence`): its part, its
        receiver and each part it closes, as occurrence ids, one that doesn't resolve standing for itself, and the
        planner's reason when one doesn't (it names no occurrence, or is ambiguous: its PN is placed more than once).
        That reason makes the step's access unknown (`assembly_steps._access_unknowns`), and an implicit occurrence's
        id is its PN, so the resolved ids alone don't show it."""
        state = self._state
        return {
            "part": step.part,
            "into": step.into,
            "closes": list(step.closes),
            "unresolved": "unresolved" if state is None else state.unresolved.get(step.operation.id),
        }

    def _access_joint(self, step: assembly_steps.StepState) -> dict[str, Any]:
        """The joint the step verifies, as the access check reads it (FR-028: a fasten's direction against the joint
        axis), for every step that names one; nothing for one that doesn't, so its digests don't move."""
        named = step.operation.verify_joint
        return {} if named is None else {"verified_joint": self._verified_joint(step.operation.id, named)}

    def _present(self, present: assembly_steps.Present) -> str:
        """The digest of the occurrences in `present`, each through `_occurrence`, formed once per snapshot: steps
        that share their build's state share it (`assembly_steps.MAX_STEP_STATE`)."""
        kept = self._presents.get(id(present))
        if kept is None or kept[0] is not present:
            kept = (present, digest({ref: self._occurrence(ref) for ref in sorted(present)}))
            self._presents[id(present)] = kept
        return kept[1]

    @cached_property
    def _presents(self) -> dict[int, tuple[assembly_steps.Present, str]]:
        return {}

    @cached_property
    def _placements(self) -> Mapping[str, assembly_steps.Placement] | None:
        """Each place step's retention as validate and the assessor resolve it, with the same build facts
        (`_facts`); None when they can't be formed."""
        placed, facts = self.inventory, self._facts
        if placed is None or facts is None:
            return None
        return assembly_steps.placements(self.record.assembly, placed, facts)

    def _retention(self, ident: str) -> Any:
        """FR-018 on place step `ident`: the ids its `retained_by` names that the order rule accepts, which record
        order decides (a later joining step of the place's build, before its unit's first install). A place the
        build state doesn't hold gives every step id in record order, so any move stales it (fail closed)."""
        found = (self._placements or {}).get(ident)
        if found is not None:
            return {"accepted": list(found.retainers)}
        return {"record_order": [op.get("id") for op in self.operations]}

    def _verified_joint(self, ident: str, named: str) -> dict[str, Any]:
        """The joint `verify_joint` names on step `ident`, as the access check reads it (FR-028: a fasten's direction
        against the joint axis): its record with its driver chain (`_joint_inputs`), the occurrence its child resolves
        to and, for a step whose part is a unit, that unit's base. What can't be resolved is named as unresolved."""
        facts = self._facts
        found: dict[str, Any] = {
            **self._joint_of(f"{JOINT}{named}"),
            "child": "unresolved" if facts is None else facts.joint_children.get(named),
            "parent": "unresolved" if facts is None else facts.joint_parents.get(named),
        }
        step = self._steps.get(ident)
        if step is None or step.operation.names_unit:
            found["base"] = "unresolved" if step is None else self._resolved_base(step.part)
        return found

    @cached_property
    def _sequence(self) -> str:
        """The digest of the whole sequence as the order rule reads it (`assembly_steps.check_order`), formed once
        per view and held by every step's order values (`_step_view`): any reorder, membership or resolution change
        anywhere stales every step's order evidence. Over-staling is accepted: the rule reads other steps through
        positions, closures, units still pending and retainers, and only the whole sequence closes that input set."""
        return digest(self._sequence_inputs())

    def _sequence_inputs(self) -> dict[str, Any]:
        """Every step entry in record order, which holds each step's id, kind, position, part, receiver, `closes`,
        `retained_by`, `predecessors` and sub-build; what the rule resolves references and builds from
        (`_order_inventory`); every joint a step verifies, with its driver chain (FR-024); and every interface a place
        step cites (FR-016), as the rule reads it: the `from`, `to` and `pair` of the first entry of a repeated id
        (`record.first_interfaces`), and nothing else of the entry."""
        joints = sorted({n for op in self.operations if isinstance(n := op.get("verify_joint"), str)})
        places = (op.get("interface") for op in self.operations if op.get("kind") == "place")
        cited = sorted({i for i in places if isinstance(i, str)})
        first = self.record.first_interfaces
        return {
            "operations": self.assembly.get("operations"),
            "inventory": self._order_inventory(),
            "joints": {name: self._joint_of(f"{JOINT}{name}") for name in joints},
            "interfaces": {i: _interface_ends_of(first.get(i)) for i in cited},
        }

    def _order_inventory(self) -> Any:
        """What the order rule resolves references, builds, members and bases from: every occurrence in inventory
        order with its PN and whether it is listed, the subassembly each belongs to in that order, the PNs with a part
        record, and the build facts (`_facts`): the subassembly ids, each occurrence's role and the existing ones.
        Without an inventory, None; when the facts can't be formed, every part record (fail closed)."""
        placed, facts = self.inventory, self._facts
        if placed is None:
            return None
        return {
            "refused": placed.refused,
            "occurrences": [[ident, o.pn, o.explicit] for ident, o in placed.occurrences.items()],
            "subassembly_of": list(map(list, placed.subassembly_of.items())),
            "part_numbers": sorted(placed.part_numbers),
            "facts": {"parts": self.record.parts} if facts is None else self._order_facts(facts),
        }

    @staticmethod
    def _order_facts(facts: assembly_steps.BuildFacts) -> dict[str, Any]:
        return {
            "subassemblies": sorted(facts.subassemblies),
            "roles": {ident: role.value for ident, role in facts.roles.items()},
            "existing": sorted(facts.existing),
        }
