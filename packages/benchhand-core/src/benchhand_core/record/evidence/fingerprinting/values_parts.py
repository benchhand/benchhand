# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The values of a part, a joint, the concept and the envelope (see `record.evidence.fingerprints`)."""

from __future__ import annotations

from collections.abc import Mapping
from functools import cached_property
from typing import Any

from benchhand_core.record.evidence.fingerprinting.artifacts import (
    _get,
    _recorded,
    _without,
    artifacts_named,
    citations_as_read,
)
from benchhand_core.record.evidence.fingerprinting.domains import (
    DEFAULT_FRAME,
    JOINT,
)
from benchhand_core.record.evidence.fingerprinting.values_base import _Base
from benchhand_core.record.evidence.guidelines import digests_for
from benchhand_core.record.evidence.view import JsonMap, items, mapping


class _Parts(_Base):
    """The values of a part, a joint, the concept and the envelope."""

    def part_values(self, pn: str) -> dict[str, Any]:
        """A part's values, formed once and read by every subject that has it as a member."""
        if pn not in self._parts:
            self._parts[pn] = self._part_values(pn)
        return self._parts[pn]

    def _part_values(self, pn: str) -> dict[str, Any]:
        part = self.record.parts.get(pn)
        if part is None:
            return {}
        values = self._making_values(pn, part)
        values.update(self._use_values(pn, part))
        sources = artifacts_named(
            [values["material"], values["capability"], part.get("procurement"), values["criterion"]]
        )
        values["source"] = {path: self._source(path, sha) for path, sha in sorted(sources.items())}
        values["source"].update(self._guideline_sources(pn))
        self._existing_values(values, part)
        mounting = self.mounting_inputs(pn)
        if mounting is not None:
            values["occurrences"] = mounting
        return values

    def _existing_values(self, values: dict[str, Any], part: JsonMap) -> None:
        """An existing part's `existing.dimensions` joins its geometry values, without its cited sources, and those
        sources join `source` (FR-006), each cited sha256 through `citations_as_read`: a cited file removed or
        changed with no record edit then changes the part's `source` digest. A part without `existing` is left as
        it was, so its digests don't move."""
        dimensions = mapping(part.get("existing")).get("dimensions")
        if dimensions is None:
            return
        values["geometry"]["existing"] = _without(dimensions, "sources")
        sources = items(mapping(dimensions).get("sources"))
        cited = self.record.cited_files
        values["source"]["existing.dimensions"] = (
            sources if cited is None else citations_as_read(sources, cited)
        )

    def _guideline_sources(self, pn: str) -> dict[str, str]:
        """`guideline:<id@revision>` -> sha256 of every guideline set a capability profile of the part's
        route resolves through for its own materials, or for every material when one is undecided
        (impact.py:343-351)."""
        intent = self.intent(pn)
        components = [mapping(c) for c in items(intent.get("components"))]
        declared = [intent.get("material_profile")]
        declared += [c.get("material_profile") for c in components if c.get("material_profile") is not None]
        undecided = any(
            not isinstance(m, str) and mapping(m).get("status") != "not_applicable" for m in declared
        )
        names = [] if undecided else self.profiles(pn)
        found: dict[str, str] = {}
        for op in self.route(pn):
            profile = op.get("capability")
            if isinstance(profile, str):
                chosen = digests_for(self.record.guideline_digests.get(profile), names)
                found.update({f"guideline:{ref}": sha for ref, sha in chosen.items()})
        return found

    def _making_values(self, pn: str, part: JsonMap) -> dict[str, Any]:
        intent, route = self.intent(pn), self.route(pn)
        materials = [self._profile(self.record.materials, name) for name in self.profiles(pn)]
        capabilities = [
            self._profile(self.record.capabilities, op["capability"])
            for op in route
            if isinstance(op.get("capability"), str)
        ]
        state_keys = ("id", "material_state_in", "material_state_out", "input_state", "output_state")
        return {
            "material": {
                "declared": part.get("material"),
                "profile": intent.get("material_profile"),
                "profiles": materials,
            },
            "condition": {
                "profiles": [mapping(m).get("process_state") for m in materials],
                "route": [{k: op.get(k) for k in state_keys} for op in route],
            },
            "process": {
                "process": part.get("process"),
                "make_buy": part.get("make_buy"),
                "procurement": _get(part, "procurement", "mode"),
                "kinds": [op.get("kind") for op in route],
                "route": None if route else intent.get("route"),
            },
            "route": [
                _without(op, "setup", "orientation", "supports", "post_processing", "allowances")
                for op in route
            ],
            "capability": {
                "profiles": capabilities,
                "facts": [op.get("capability") for op in route if isinstance(op.get("capability"), Mapping)],
            },
            "setup": [{"id": op.get("id"), "setup": op.get("setup")} for op in route],
            "orientation": [
                {"id": op.get("id"), "orientation": op.get("orientation"), "supports": op.get("supports")}
                for op in route
            ],
            "finish": {
                "finish": part.get("finish"),
                "operations": [
                    {
                        "id": op.get("id"),
                        "post_processing": op.get("post_processing"),
                        "allowances": op.get("allowances"),
                    }
                    for op in route
                ],
            },
        }

    def _use_values(self, pn: str, part: JsonMap) -> dict[str, Any]:
        intent = self.intent(pn)
        service = intent.get("service")
        wanted = service.get("loads") if isinstance(service, Mapping) else None
        loads = _get(self.use_case, "loads")
        if isinstance(loads, list) and wanted:
            loads = [load for load in loads if isinstance(load, Mapping) and load.get("id") in wanted]
        return {
            "use_case": _without(self.use_case, "status", "decision"),
            "load": {
                "loads": loads,
                "motion": _get(self.use_case, "motion"),
                "service": _without(service, "environment"),
            },
            "environment": {
                "product": _get(self.use_case, "environment"),
                "part": _get(service, "environment"),
            },
            "geometry": {
                "model": self.geometry.get(pn),
                "manufacture": part.get("manufacture"),
                "components": intent.get("components"),
                "critical_surfaces": intent.get("critical_surfaces"),
            },
            "appearance": {"color": intent.get("color")},
            "interface": {
                "interfaces": [self.record.interfaces[i] for i in sorted(self.interfaces_of(pn))],
                "operations": self._steps_by_end.get(pn, []),
                "datums": _get(part, "drawing", "datum_features"),
            },
            "criterion": {
                "requirements": self.requirements_for(pn),
                "policy": _get(self.use_case, "evidence_policy"),
            },
        }

    def mounting_inputs(self, pn: str) -> Any:
        """The occurrences domain of a part (impact.py:357): a bought part's explicit occurrences, the
        operations naming them and its model_frame (impact.py:240-267); a made part, all of assembly.yaml with
        its model frame."""
        frame = self._frame(pn)
        if any(op.get("kind") == "purchased" for op in self.route(pn)):
            if self.inventory is None:
                return {"inventory": "unresolved", "model_frame": frame}
            mine = sorted(self.inventory.of(pn), key=lambda occurrence: occurrence.id)
            if not any(occurrence.explicit for occurrence in mine):
                return None
            explicit = {
                o.get("id"): o
                for o in items(self.record.assembly.get("occurrences"))
                if isinstance(o, Mapping)
            }
            occurrences = [
                {
                    "id": occurrence.id,
                    "ref": occurrence.ref,
                    "occurrence": explicit.get(occurrence.id),
                    "operations": sorted(
                        str(op.get("id")) for op in self._steps_by_end.get(occurrence.ref, ())
                    ),
                }
                for occurrence in mine
            ]
            return {"model_frame": frame, "occurrences": occurrences}
        if not self.record.made(pn):
            return None
        # assembly_zero, stated or omitted, is one frame: it hashes as the omitted default did, so stating the default
        # changes no digest
        stated = None if frame == DEFAULT_FRAME else frame
        return {"assembly": self.canonical_assembly, "model_frame": stated}

    def heat_set_inputs(self, if_id: str) -> Any:
        """impact.py:376."""
        if not _get(self.record.interfaces.get(if_id), "limits", "heat_set"):
            return None
        return {
            "interfaces": [self.record.interfaces[i] for i in sorted(self.record.interfaces)],
            "assembly": self.canonical_assembly,
            "geometry": {pn: self.part_values(pn).get("geometry") for pn in sorted(self.record.parts)},
        }

    def members(self, key: str) -> list[str]:
        """impact.py:413; a joint's members are the parts its parent and child name."""
        parts = self.record.parts
        if key in self.record.interfaces:
            return sorted(self._interface_ends(self.record.interfaces[key]))
        if key.startswith("op:"):
            return sorted(self._step_members(key[3:]))
        if key.startswith(JOINT):
            ends = [end for joint in self.joints(key) for end in (joint.get("parent"), joint.get("child"))]
            return sorted({pn for pn in map(self._end_part, ends) if pn is not None})
        if key in self.record.requirements:
            linked = sorted(pn for pn in parts if any(r.get("id") == key for r in self.requirements_for(pn)))
            return linked or sorted(parts)
        return sorted(parts)

    def _with_joint(self, retainer: JsonMap) -> JsonMap:
        """A retaining step with the joint record its `verify_joint` names, so a change to that joint stales the
        held placement's evidence (FR-020). A step that names no joint is as it was; a name no joint carries is
        named as missing."""
        named = retainer.get("verify_joint")
        if not isinstance(named, str):
            return retainer
        return {**retainer, "joint": self._joint_of(f"{JOINT}{named}")}

    def envelope_parts(self, key: str) -> set[str]:
        """The project parts the `tool_access` entries of step `key` (`op:<id>`) cite as `envelope_part` (FR-053).
        Empty for any other subject."""
        if not key.startswith("op:"):
            return set()
        cited = (
            mapping(e).get("envelope_part")
            for e in items((self._step_named(key[3:]) or {}).get("tool_access"))
        )
        return {pn for pn in cited if isinstance(pn, str) and pn in self.record.parts}

    @cached_property
    def _joint_values(self) -> dict[str, dict[str, Any]]:
        return {}

    def _joint_of(self, key: str) -> dict[str, Any]:
        """`_joint_inputs` of joint subject `key`, formed once per view: every step that verifies or is retained
        through the joint, and the joint's own subject, share it."""
        if key not in self._joint_values:
            self._joint_values[key] = self._joint_inputs(key)
        return self._joint_values[key]

    def _joint_inputs(self, key: str) -> dict[str, Any]:
        """A joint's entry. A coupled joint follows a driver joint through a profile or a mechanism, so it
        also depends on its driver chain: each driver joint in turn, and the profile or mechanism each coupling
        names. One that is missing is named as missing."""
        mine = self.joints(key)
        if all(joint.get("coupling") is None for joint in mine):
            return {"joints": mine}
        return {"joints": mine, "kinematics": self._driver_chain(mine)}

    @cached_property
    def _mechanisms(self) -> dict[str, JsonMap]:
        return {str(m.get("id")): m for m in items(self.assembly.get("mechanisms")) if isinstance(m, Mapping)}

    def _driver_chain(self, mine: list[JsonMap]) -> dict[str, dict[str, Any]]:
        """The driver joints, profiles and mechanisms the couplings of `mine` follow, through each driver's own
        coupling, each visited once."""
        profiles, mechanisms = mapping(self.assembly.get("profiles")), self._mechanisms
        chain: dict[str, dict[str, Any]] = {"joints": {}, "profiles": {}, "mechanisms": {}}
        todo = [mapping(joint.get("coupling")) for joint in mine]
        while todo:
            coupling = todo.pop()
            driver = coupling.get("driver")
            profile, mechanism = coupling.get("profile"), coupling.get("mechanism")
            if isinstance(profile, str):
                chain["profiles"][profile] = self._profile(profiles, profile)
            if isinstance(mechanism, str):
                chain["mechanisms"][mechanism] = self._profile(mechanisms, mechanism)
                driver = mapping(mechanisms.get(mechanism)).get("driver")
            if isinstance(driver, str) and driver not in chain["joints"]:
                chain["joints"][driver] = self.joints(f"{JOINT}{driver}")
                todo += [mapping(joint.get("coupling")) for joint in chain["joints"][driver]]
        return chain

    def concept_values(self) -> dict[str, Any]:
        """The concept: the record's concept selection (manufacturing/selection.yaml), with the use case and the
        requirements it was proposed against and each file the three cite (a use-case fact's or an acceptance
        criterion's source as well as the selection's)."""
        selection = self.record.selection
        use_case = _without(self.use_case, "status", "decision")
        requirements = [r for _, r in sorted(self.record.requirements.items())]
        cited = artifacts_named([selection, use_case, requirements])
        return {
            "use_case": use_case,
            "process": {"selection": selection},
            "criterion": {
                "requirements": requirements,
                "policy": _get(self.use_case, "evidence_policy"),
            },
            "source": {path: self._source(path, sha) for path, sha in sorted(cited.items())},
        }

    def _envelope_geometry(self, pn: str) -> Any:
        """A part's geometry domain, with its STEP beside it when it is a bought part that has one."""
        geometry = self.part_values(pn).get("geometry")
        step = self._step(self.record.parts.get(pn))
        return geometry if step is None else {**mapping(geometry), "step": step}

    def envelope_values(self) -> dict[str, Any]:
        """The envelope: the product's space claim, every part's geometry (a bought part's STEP with it) and where
        the assembly places it."""
        parts = self.record.parts
        return {
            "geometry": {pn: self._envelope_geometry(pn) for pn in sorted(parts)},
            "occurrences": {
                "assembly": _without(self.assembly, "operations"),
                "model_frames": {pn: (part or {}).get("model_frame") for pn, part in sorted(parts.items())},
            },
        }

    def envelope_held(self) -> bool:
        """Whether the envelope holds anything the record states, by what `envelope_values` reads: the assembly
        places a part the record holds (fail closed when no inventory is given), or a part has recorded geometry,
        a model source or a bought STEP."""
        if self.inventory is None:
            return True
        if any(occurrence.pn in self.record.parts for occurrence in self.inventory.occurrences.values()):
            return True
        return any(
            _recorded(value)
            for pn in sorted(self.record.parts)
            for value in mapping(self._envelope_geometry(pn)).values()
        )
