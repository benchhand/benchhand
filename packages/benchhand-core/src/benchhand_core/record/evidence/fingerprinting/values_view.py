# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The values each domain of a subject depends on (see `record.evidence.fingerprints`)."""

from __future__ import annotations

from collections.abc import Mapping
from functools import cached_property
from typing import Any

from benchhand_core.record.evidence.fingerprinting.artifacts import (
    _get,
    _with_export_steps,
    _without,
    citations_as_read,
)
from benchhand_core.record.evidence.fingerprinting.canonical import Canonical
from benchhand_core.record.evidence.fingerprinting.domains import (
    CONCEPT,
    DOMAINS,
    ENVELOPE,
    EXPORT_FIELDS,
    JOINT,
    OPT_IN,
    PRODUCT,
    SHIPPED,
)
from benchhand_core.record.evidence.fingerprinting.values_build import _Build
from benchhand_core.record.evidence.view import items, mapping
from benchhand_core.record.rules import roles


class _Values(_Build):
    """The values each domain of a subject depends on (impact.py:263 `_Record`)."""

    def values(self, key: str, *, access: bool = False) -> dict[str, Any]:
        """impact.py:427. With `access`, the values of the subject as its family projection reads them
        (`reads_projection`): for a step, its access projection, where the parts its tool access cites as envelope
        join its members, each member's geometry through `_envelope_geometry` (a bought part's STEP with it), and the
        occurrences the access check reads join its geometry (`_access_inputs`); for the product, its export
        projection (`_export_inputs`). No other family reads them (FR-053)."""
        if key in self.record.parts:
            return self.part_values(key)
        access = access and key.startswith("op:")
        envelope = self.envelope_parts(key) if access else set()
        members = {pn: self.part_values(pn) for pn in sorted({*self.members(key), *envelope})}
        combined: dict[str, Any] = {d: {pn: v.get(d) for pn, v in members.items()} for d in DOMAINS}
        if access:
            combined["geometry"] = {pn: self._envelope_geometry(pn) for pn in members}
        combined["use_case"] = _without(self.use_case, "status", "decision")
        own = self._subject_view(key, combined, access)
        # the subject's own criterion and operation cite files directly, not only through its member parts
        cited = self.record.cited_files
        combined.update(own if cited is None else citations_as_read(own, cited))
        for domain in ("lot", *OPT_IN):
            combined.pop(domain, None)
        heat_sets = self.heat_set_inputs(key) if key in self.record.interfaces else None
        if heat_sets is not None:
            combined["occurrences"] = heat_sets
        # cad.product_exports places every delivered occurrence where the record does (impact.py:481). Stated
        # limit: the value covers every occurrence, so moving a context or tooling placement stales the row
        # too; role-aware narrowing is later work. That fails toward stale.
        if key == "product":
            combined["occurrences"] = self._product_occurrences()
        if access:
            combined["geometry"] = {"parts": combined["geometry"], "access": self._access_inputs(key[3:])}
        return combined

    def _product_occurrences(self) -> dict[str, Any]:
        """The assembly and each part's sourcing, as the product's occurrences."""
        return {
            "assembly": self.canonical_assembly,
            "sourcing": {pn: (part or {}).get("make_buy") for pn, part in sorted(self.record.parts.items())},
        }

    def projection(self, key: str, *, export: bool = True) -> dict[str, Any]:
        """The family projection of subject `key`: a step's access projection, or the product's export projection,
        where each shipped part's geometry holds its bought STEP as read (`_export_geometry`), since an export writes a
        bought part as its STEP, and the occurrences add what the export groups, labels and places each shipped
        occurrence by (`_export_inputs`). With `export`, the product's steps leave out the fields no export reads
        (`_export_steps`); without it, they stay, for evidence that names no family (`viewed_fingerprints`)."""
        if key != PRODUCT:
            return self.values(key, access=True)
        combined = self.values(key)
        combined["geometry"] = self._export_geometry()
        combined["occurrences"] = {**combined["occurrences"], "export": self._export_inputs()}
        if export:
            self._export_steps(combined)
        return combined

    def _export_steps(self, combined: dict[str, Any]) -> None:
        """The product's steps in `combined`, as its sequence, its member parts and its assembly hold them, without
        `EXPORT_UNREAD_STEP_FIELDS`. Every other step field stays, so a step edit that could change what ships still
        stales the export."""
        interface = combined["interface"]
        parts = {pn: _with_export_steps(value, "operations") for pn, value in interface["parts"].items()}
        narrowed = {**_with_export_steps(interface, "assembly_sequence"), "parts": parts}
        combined["interface"] = narrowed
        combined["occurrences"]["assembly"] = self._export_assembly

    @cached_property
    def _export_assembly(self) -> Canonical:
        """The projected assembly (`canonical_assembly`) with each step's `EXPORT_UNREAD_STEP_FIELDS` left out."""
        return Canonical(_with_export_steps(self.assembly, "operations"))

    def _export_geometry(self) -> dict[str, Any]:
        """Each part's geometry domain, with its bought STEP beside it (`_envelope_geometry`) when a product or kit
        occurrence of it resolves (`SHIPPED`): only those parts are in a product file (FR-035), so a STEP of a part
        that is only context or tooling is no input of the export. A record whose occurrences don't resolve gives
        every part's STEP (fail closed)."""
        resolved = self._resolved
        shipped = None if resolved is None else {f.pn for f in resolved.values() if f.role in SHIPPED}
        return {
            pn: self._envelope_geometry(pn)
            if shipped is None or pn in shipped
            else self.part_values(pn).get("geometry")
            for pn in sorted(self.record.parts)
        }

    def _export_inputs(self) -> Any:
        """What a product export reads of each occurrence it ships (a product or kit one, `SHIPPED`) besides its
        geometry and placement, as `roles.resolve_occurrences` resolves it: its `PN@occurrence` identity and its
        group path in the product tree (its sourcing and purchased class, `other` when it states none), its part's
        title and revision (its label) and the frame the part is modelled in (`_frame`). A context or tooling
        occurrence ships in no product export, so its part's labels are not read. A record whose occurrences don't
        resolve gives every part's export fields as stated, so any edit to one stales the evidence (fail closed)."""
        resolved = self._resolved
        if resolved is None:
            return {
                "unresolved": {
                    pn: {field: mapping(part).get(field) for field in EXPORT_FIELDS}
                    for pn, part in sorted(self.record.parts.items())
                }
            }
        return {
            ident: self._shipped(found) for ident, found in sorted(resolved.items()) if found.role in SHIPPED
        }

    def _shipped(self, found: roles.ResolvedOccurrence) -> dict[str, Any]:
        part = mapping(self.record.parts.get(found.pn))
        return {
            "identity": found.identity,
            "role": found.role.value,
            "stowed": found.stowed,
            "product_path": None if found.product_path is None else list(found.product_path),
            "title": part.get("title"),
            "rev": part.get("rev"),
            "model_frame": self._frame(found.pn),
        }

    def _step_view(self, ident: str, combined: Mapping[str, Any], access: bool) -> dict[str, Any]:
        """Step `ident`'s entry, with each step its `retained_by` names and which of them record order accepts
        (FR-018), and, for its order values, the whole sequence (`_sequence`). The access projection reads no other
        step: what it reads of the build state is in its geometry (`_access_inputs`)."""
        operation = self._step_named(ident)
        retaining = self._retaining(operation) if operation is not None else []
        if operation is not None and retaining:
            operation = {
                **operation,
                "retaining": [self._with_joint(r) for r in retaining],
                "retention": self._retention(ident),
            }
        found: dict[str, Any] = {"operation": operation, "parts": combined["interface"]}
        if not access:
            found["sequence"] = self._sequence
        return {"interface": found}

    def _subject_view(self, key: str, combined: Mapping[str, Any], access: bool = False) -> dict[str, Any]:
        policy = _get(self.use_case, "evidence_policy")
        requirements = self.record.requirements
        if key in self.record.interfaces:
            interface = self.record.interfaces[key]
            return {
                "interface": {
                    "interface": interface,
                    "operations": self._steps_by_interface.get(key, []),
                },
                "criterion": {
                    "acceptance": _get(interface, "functional", "acceptance"),
                    "requirements": [
                        requirements[r]
                        for r in items(_get(interface, "functional", "requirements"))
                        if r in requirements
                    ],
                    "policy": policy,
                },
            }
        if key.startswith("op:"):
            return self._step_view(key[3:], combined, access)
        if key.startswith(JOINT):
            return {"interface": {"joint": self._joint_of(key), "parts": combined["interface"]}}
        if key in requirements:
            return {"criterion": {"requirement": requirements[key], "policy": policy}}
        view = {"criterion": {"requirements": [r for _, r in sorted(requirements.items())], "policy": policy}}
        if key == "product":
            view["interface"] = {
                "parts": combined["interface"],
                "assembly_sequence": self.operations,
                "assembly_inventory": _without(self.assembly, "operations"),
            }
        return view

    def item_values(self, key: str) -> dict[str, Any]:
        """The values of an item subject: the concept, the envelope or a joint."""
        if key == CONCEPT:
            return self.concept_values()
        if key == ENVELOPE:
            return self.envelope_values()
        if key.startswith(JOINT) and self.joints(key):
            return self.values(key)
        raise KeyError(key)

    def item_keys(self) -> list[str]:
        return [CONCEPT, ENVELOPE, *(f"{JOINT}{ident}" for ident in sorted(self._joints_by_id))]
