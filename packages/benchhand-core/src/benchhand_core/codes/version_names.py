# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of version names: the suggester's bump reasons, the save's refusals of a name, the entity
diff's refusal of a damaged side, and version.list's and version.diff's findings (design-v8.7 §4, M2.6, M2.11)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "machine.changed": "a machine snapshot differs from the previous version's, which is a patch the agent confirms, as it can flip the process checks",
    "save.no_change": "the captured source and the machine snapshots equal the previous version's, so nothing changed and no version is made",
    "save.previous_damaged": "the previous version's name or one of its entity documents isn't what a save writes, a bounded valid semver and bounded RFC 8785 JSON, so no version is suggested after it",
    "save.version_order": "a chosen version isn't a valid semver above the previous version on its line, or carries a suffix the line doesn't, so no version is made",
    "save.version_too_long": "the previous version's bump would give a name longer than a version name may be, so no version is suggested after it",
    "semver.asset_changed": "a file under assets/ that no [build.inputs] entry names changed, which is a minor bump",
    "semver.capability_not_assessed": "no build of the previous version was read, so whether this host has an optional capability that build lacked isn't assessed and capability.changed isn't applied",
    "semver.decision_changed": "a decision was added, removed or changed, which is a patch on its own; the agent confirms it, since the change the decision records carries its own bump",
    "semver.drawing_changed": "a part's [drawing] table changed, which is a patch",
    "semver.entity_added": "an entity of a kind the suggester doesn't know was added, which is a minor bump, never less",
    "semver.entity_changed": "an entity of a kind the suggester doesn't know changed, which is a minor bump, never less",
    "semver.entity_removed": "an entity of a kind the suggester doesn't know was removed, which is a minor bump, never less",
    "semver.file_changed": "a captured file that no row of the bump table names changed, which is a minor bump, never less",
    "semver.fit_material_changed": "the material of a part a fit or contact interface names changed, which is a minor bump the agent confirms, as the fit may change",
    "semver.flow_changed": "flow.toml or a rule list changed, which is a patch",
    "semver.format_changed": "the bytes of a project file changed and its entities didn't, which is a patch",
    "semver.hints_changed": "a part's [hints.<process>] table was added, removed or changed, which is a patch",
    "semver.input_changed": "a [build.inputs] entry was added, removed or moved, or its file's bytes changed, which is a minor bump, as geometry may change",
    "semver.interface_added": "an interface was added, which is a major bump",
    "semver.interface_changed": "a field of an interface changed, which is a major bump",
    "semver.interface_fit_moved": "an interface's ends may sit otherwise, as a regroup or a placement moved the instances an end names or put another part there, which is a patch the agent confirms, as the fit may change",
    "semver.interface_part_touched": "a parameter, an input or the model of a part an interface names changed, so the mating geometry may have changed and the agent confirms the bump",
    "semver.interface_removed": "an interface was removed, which is a major bump",
    "semver.joint_added": "a joint was added, which is a minor bump",
    "semver.joint_changed": "a joint changed: its type, axis, parent or child is a minor bump, its origin, nominal, range or mount a patch",
    "semver.joint_removed": "a joint was removed, which is a minor bump",
    "semver.kit_line_added": "a kit line was added, which is a minor bump",
    "semver.kit_line_changed": "a kit line changed: its qty or note is a patch, its part a minor bump",
    "semver.kit_line_removed": "a kit line was removed, which is a minor bump",
    "semver.lib_changed": "a file under lib/ changed, which is a minor bump",
    "semver.load_case_changed": "a part's [[load_case]] was added, removed or changed, which is a patch",
    "semver.machine_override_changed": "an entry of the project's machines.toml was added, removed or changed, which is a patch",
    "semver.material_changed": "a material was added or removed, or a property of one changed, its [<id>.mechanical] table included, which is a patch",
    "semver.model_changed": "a part's model.py, STEP or another file below its folder changed, which is a minor bump",
    "semver.occurrence_added": "an occurrence was added, which is a minor bump",
    "semver.occurrence_changed": "an occurrence changed: its at, rot or parent is a patch, its role or what it places a minor bump, as is a regroup that changes how many of its instances take each effective role, and one that moves a role among its placements a minor the agent confirms",
    "semver.occurrence_removed": "an occurrence was removed, which is a minor bump",
    "semver.operation_changed": "an assembly operation, or another top-level table of an assembly file, was added, removed, reordered or changed, which is a patch",
    "semver.parameter_added": "a part's parameter or input binding was added, which is a minor bump",
    "semver.parameter_changed": "a part's parameter value or range changed, which is a patch, or an input binding names another input, which is a minor bump",
    "semver.parameter_removed": "a part's parameter or input binding was removed, which is a minor bump",
    "semver.part_added": "a part was added, which is a minor bump",
    "semver.part_changed": "a part's field changed: material, process, supply, model, step or kernel is a minor bump, title, finish, mass target, density, sourcing or supplier a patch",
    "semver.part_removed": "a part was removed: a major bump when an interface names the part at an end or among its fasteners, else a minor bump the agent confirms, as a BOM consumer may take it as breaking",
    "semver.requirement_added": "a requirement was added, which is a major bump",
    "semver.requirement_changed": "a requirement changed: its text, priority, criteria, limit or a status of waived is a major bump, its rationale or another status a patch",
    "semver.requirement_removed": "a requirement was removed, which is a major bump",
    "semver.settings_changed": "benchhand.toml changed, which is a patch",
    "semver.spec_changed": "spec.md changed, which is a patch",
    "semver.subassembly_added": "a subassembly was added, which is a minor bump",
    "semver.subassembly_changed": "a subassembly changed: its title or parent is a patch, its role a minor bump",
    "semver.subassembly_removed": "a subassembly was removed, which is a minor bump",
    "version.entities_damaged": "an entity document of a version compared isn't what a save writes, bounded RFC 8785 JSON with the schema and key of its path, so the versions aren't compared",
    "version.snapshot_damaged": "a machine snapshot of a version compared isn't what a save writes, a bounded snapshot of the process its manifest names, with the sha256 its manifest records, so the versions aren't compared",
    "version.tag_damaged": "a tag names this project and isn't a version a save of it wrote, or was saved from a folder no record names, so version.list leaves it out",
    "version.unknown": "no saved version of this project has the name the call asks for, so nothing was compared",
}
