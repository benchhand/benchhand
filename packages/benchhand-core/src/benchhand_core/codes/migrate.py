# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of migrate: the migration of a prototype record (hw/) to the current record."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "migrate.bench_sub_build": "a bench step names no sub-build, which record version 3 requires",
    "migrate.cleanup_failed": "the migration is done, but a file it replaced couldn't be removed",
    "migrate.copy_failed": "the dry run's validation copy of the record couldn't be made: a file couldn't be read or written, isn't a regular file, or the temporary folder couldn't be created",
    "migrate.copy_too_large": "the dry run's validation copy of the record would pass its byte budget",
    "migrate.csv_number_spacing": "the migration removed white space around numbers of a CSV file",
    "migrate.csv_number_unreadable": "a CSV cell that was a number to the prototype isn't one the record reads",
    "migrate.current": "the record is already at the current record version, so there is nothing to migrate",
    "migrate.decision_title": "a decision body has no '# ' heading to take as its title",
    "migrate.deprecated": "record migrate is deprecated: only its dry run is available",
    "migrate.deprecated_status": "a decision has the deprecated status, which the current record doesn't have",
    "migrate.fit_limits_mm": "a fit holds limits_mm, which record version 3 has no field for",
    "migrate.frozen_anchor": "the record is frozen, and a migrated record can't keep its freeze anchor",
    "migrate.gate_decision": "a prototype gate decision stays a design decision, with a trace that grants no consent",
    "migrate.gate_unreadable": "a decision's gate key isn't a from and to pair of flow stages",
    "migrate.gates_now_ask": "the prototype's human_approval setting is gone, and every gate now asks the user",
    "migrate.key_conflict": "a file holds both a prototype key and the key that replaces it",
    "migrate.migrated_gate_reserved": "a prototype decision holds a migrated_gate key, which only the migration writes",
    "migrate.place_interface_end": "a place step of the migrated record cites an interface without the placed occurrence at either end (for a unit, its base), so it needs a hand edit",
    "migrate.placement_unchecked": "the dry run couldn't read the assembly as its hand edits would leave it, so it checked no place step",
    "migrate.retained_by_scalar": "a step gives retained_by as one step id, and record version 3 reads a list",
    "migrate.scan_failed": "a directory under hw/ can't be listed",
    "migrate.scan_incomplete": "the files the migration read differ from its validation copy",
    "migrate.sub_build_alias": "assembly.yaml uses a YAML anchor or alias, so the bench-unit conversion refuses and changes nothing",
    "migrate.sub_build_final_assembly": "a bench-unit conversion would move a member out of the final assembly, so it refuses and changes nothing",
    "migrate.sub_build_id_clash": "the key derived for a bench step's unit is the id of a step or an occurrence",
    "migrate.sub_build_id_invalid": "the key derived for a bench step's unit is not a lowercase name",
    "migrate.sub_build_id_taken": "the key derived for a bench step's unit is already another subassembly's or unit's",
    "migrate.sub_build_installer": "the step that would install a bench unit isn't a place or joining step, so the conversion refuses and changes nothing",
    "migrate.sub_build_joint_end": "after the bench conversion, a joining step of a unit names no joint whose child is the unit's base, so it needs a hand edit",
    "migrate.sub_build_move": "a bench-unit conversion can't prove a moved member keeps its placement, so it refuses and changes nothing",
    "migrate.sub_build_nested": "a step installs a bench unit into another unit that is still open",
    "migrate.sub_build_reference": "a bench step names an occurrence the conversion can't resolve to one member, so it refuses and changes nothing",
    "migrate.symlink_hw": "hw/ is a symbolic link, and the migration reads the record of this project only",
    "migrate.symlink_outside": "a symbolic link under hw/ resolves outside the project",
    "migrate.unsupported_layout": "a file or link has a layout the migration doesn't move",
}
