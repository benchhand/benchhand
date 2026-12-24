# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of assembly: the assembly record, its sequence of steps and its build rules.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "assembly.bench_misplaced": "a sub-build has a second bench step, or a bench step that isn't its first",
    "assembly.bench_subassembly_unknown": "a bench step's sub_build names no subassembly of the record",
    "assembly.category_ambiguous": "an occurrence maps to no filter category, or to more than one",
    "assembly.closed_before_install": "a step reaches a part that an earlier step encloses",
    "assembly.context_group_without_context": "an occurrence states a context group, but its role isn't context",
    "assembly.coupling": "the couplings of the joints form a cycle",
    "assembly.cure_unsourced": "a hold's cure time or temperature isn't a known fact with a datasheet source",
    "assembly.customer_group": "customer-furnished equipment is in a scene group, where it is existing or reference and has none",
    "assembly.envelope_conflict": "a tool_access entry has both envelope and envelope_part",
    "assembly.envelope_part_unknown": "a tool_access entry's envelope_part names no part of the record",
    "assembly.final_assembly_repeated": "more than one subassembly is marked final_assembly",
    "assembly.hold_short": "a hold lasts less than the cure time of its adhesive or potting",
    "assembly.installed_twice": "the sequence installs the same occurrence twice",
    "assembly.into_absent": "a step puts a part into a part that isn't in place yet",
    "assembly.joint_limits": "a joint's minimum exceeds its maximum, or its nominal is outside them",
    "assembly.joint_reference": "a joint end names an occurrence that doesn't resolve, or a joint's parent and child are one occurrence",
    "assembly.joint_tree": "a joint's child is already the child of another joint",
    "assembly.model_frame": "a part placed more than once is modelled in assembly_zero, where it needs part_local",
    "assembly.never_installed": "an occurrence is in a build, but no step ever installs it",
    "assembly.occurrence": "an occurrence id is used twice, or an occurrence belongs to more than one subassembly or to none",
    "assembly.order_impossible": "a step comes before its predecessor in the sequence",
    "assembly.part_absent": "a step needs a part that isn't in place",
    "assembly.place_interface_end": "the interface a place step cites doesn't have the placed part at either end",
    "assembly.place_interface_unknown": "a place step cites an interface id that isn't in the record's interfaces",
    "assembly.place_unretained": "a place step names no step that retains what it places",
    "assembly.predecessor_unknown": "a step names a predecessor that is no operation",
    "assembly.retained_by_not_joining": "retained_by names a step that isn't a later joining step of the place's build",
    "assembly.retained_by_unknown": "retained_by names a step that isn't in the assembly",
    "assembly.retained_part_absent": "a place step's retaining step comes once a step has removed the part it placed",
    "assembly.role_conflict": "an existing part has the role product or kit",
    "assembly.step_reference": "a step's references can't be resolved against the inventory",
    "assembly.sub_build_base_absent": "a step installs a unit whose base occurrence isn't in place in its sub-build",
    "assembly.sub_build_base_removed": "a step disassembles the base of an installed unit while other parts are on it",
    "assembly.sub_build_joint_end": "a step names no joint that shows its unit's base to be the joint's part end",
    "assembly.sub_build_nested": "a step installs a unit into a sub-build that is still open",
    "assembly.sub_build_not_installed": "no step installs a sub-build that a step ends",
    "assembly.sub_build_part_kind": "a step names a sub-build id as its part, where only a place or joining step may",
    "assembly.sub_build_shared": "one occurrence is used in more than one build",
    "assembly.sub_build_unfinished": "a step installs its sub-build before the unit's own steps are done",
    "assembly.sub_build_unknown": "a step installs a sub-build that no step belongs to",
    "assembly.subassembly_cycle": "the parents of the subassemblies form a cycle",
    "assembly.subassembly_duplicate": "a subassembly id is defined more than once",
    "assembly.subassembly_parent_unknown": "a subassembly's parent names no subassembly",
    "assembly.too_large": "assembly.yaml is past a size bound, so it isn't checked",
    "assembly.torque_path_joining": "a weld, braze or solder torque path has no operation of that kind on the route of either joined part",
    "assembly.torque_path_missing": "a fixed joint declared transmitted names no torque_path",
    "assembly.torque_path_part": "a torque path names parts that don't resolve to one modelled occurrence each, or none",
    "assembly.torque_undeclared": "a revolute, or a fixed joint in a drive train, declares no torque",
    "assembly.unknown_part": "an occurrence names a part number that has no part",
}
