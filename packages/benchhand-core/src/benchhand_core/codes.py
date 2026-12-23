# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The registry of benchhand's finding codes (ADR-0017; bead bhn-67c).

`CODES` maps each registered code to its fixed one-line summary. The docs site renders its Reference page "Finding
codes" from it (`site/scripts/codes-reference.mjs`), and that build fails when `unregistered()` or `computed()` is
not empty. The registry holds the `flow.*` codes through the flow engine's own catalogue (`flow/findings.py`), and
every other code of the package in `_OWN`.

A code is found where it is emitted, not by the shape of a string. The scan reads each module of the package with
`ast` and takes the value in each code position:

- the `code` argument of a call of `error`, `warning`, `info`, or of any function, method or class of the package
  that has a `code` parameter or field of text type (a call of a method counts by its name, on any object);
- a `code=` keyword, the default of a `code` parameter, a `code =` in a class body, and the value of a `"code"` key
  of a dict.

The provider host derives its codes from a protocol name (FR-065): `finding_code(name, infra=<bool>)` makes
`infra.provider.<name>` or `provider.<name>`, and its wrappers `host_failure(name, …)` (infra) and
`provider_failure(name, …)` take the name as their first argument. A literal, or a module-level name that holds one,
in that position stands for the code derived from it, so `provider.hook_missing` is registered like any other. A
name that is a parameter of the enclosing function passes on, like `code`, and is checked where the function is called.

A literal there is a code. So is a module-level name that holds one (`PATH_REFUSED = "storage.path_refused"`, in this
module or imported), and either branch of a choice between those. What passes on a code already set, `code` itself
as a parameter, `.code`, `["code"]` and `getattr(x, "code")`, adds none, because the code is checked where it is set.
Anything else is computed: an f-string, a table lookup, a call, a loop variable. `computed()` lists each one by file
and line, and the build fails on it: write the code as a literal where it is emitted. A string that stands in no
code position is never read, so a tool name or a limit name that looks like a code needs no listing, and a name in a
code position is a code and has to be registered or renamed.

A summary is what the code means, not the finding's message: a message names the file, the id or the value, and
can't be fixed text. The summaries under the last comment of `_OWN` were written from the messages at the emission
sites, and no owner has reviewed them.
"""

from __future__ import annotations

import ast
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import NamedTuple

from benchhand_core.flow import findings as flow_findings
from benchhand_core.providers.diagnostics import finding_code

__all__ = ["CODES", "UNEMITTED", "computed", "emissions", "main", "unregistered", "used_codes"]

_OWN: Mapping[str, str] = {
    # checks: the build's check results and planned outputs (design-v8.7 §2, M3.2)
    "check.duplicate": "a build has more than one result for one (check, subject) pair, where exactly one is expected",
    "check.excluded": "an applicable check that its flow.toml list leaves out isn't assessed, so no pass, warn or not_applicable credits it and its result is unknown",
    "check.not_applicable_undeclared": "a check reported not_applicable where the check registry declares no such exemption, so its result is unknown",
    "check.not_built": "an applicable check, or one flow.toml lists, isn't built in this benchhand yet, so its result is unknown",
    "check.not_run": "an expected check gave no result for a subject, so its result is unknown",
    "enclosure.not_required": "a made part's resolved material needs no enclosure, so the check registry declares fdm.enclosure not applicable to it",
    "hint.missing": "a part states none of the hints a process check judges, so the check has nothing to assess and its result is unknown",
    "interference.fit_boundary": "an overlap of two parts reaches the face of a fit region within the rounding of the kernel's bounds, so it can't be told inside the region and the result is unknown",
    "interference.fit_unlocalized": "two parts overlap and a fit interface that names them states no region, so the overlap can't be told from a collision and the result is unknown",
    "interference.reply_inconsistent": "the kernel's interference reply for a pair gives an overlap total that isn't the sum of its components, or a component box that is inside out, so the pair can't be judged and the result is unknown",
    "limit.missing": "no source gives a check the limit it judges a figure by, such as a machine field the machine omits, so its result is unknown",
    "machine.exists": "machine.new names an id that the machine library already holds, so nothing is written",
    "machine.field_missing": "machine.new leaves out a field every machine of its process must have, so it returns the missing fields and writes nothing",
    "machine.invalid": "a machine, as the library holds it or as a project's override merges it, breaks the machine contract or lacks a required field, so it isn't resolved or written",
    "machine.library_invalid": "the machine library, machines.toml in the user's benchhand config folder, isn't valid TOML or breaks the machine library contract, so no machine is taken from it and nothing is written to it",
    "machine.layer_range": "a machine's layer range breaks a sanity rule: layer_min_mm must be below layer_max_mm, and layer_max_mm at most 0.8 times the largest nozzle, so it isn't resolved or written",
    "machine.library_unavailable": "benchhand knows no home folder, so it can't find the machine library",
    "machine.library_unreadable": "the machine library can't be read, because it isn't a regular file, is past the size bound or the system refused the read, so no machine is taken from it",
    "machine.material_slots": "a machine holds fewer material_slots than hotends, so it isn't resolved or written",
    "machine.missing": "the project has no machine for a made part's process, so the process checks that need one are unknown",
    "machine.no_project": "machine.show without an id needs the project whose machine is in use, and no project is open in the session",
    "machine.not_found": "a machine id that a call or a project names is in neither the machine library nor the project's machines.toml",
    "material.missing": "a made part has no material sub-table for its process, so the process checks that need one are unknown",
    "measurement.missing": "a check's measurement is missing or isn't a finite number, so the check's result is unknown",
    "orientation.unexact": "a part's rotation isn't a whole number of quarter turns about a coordinate axis, so its extent is only an upper bound and a part that exceeds the build volume by it is unknown, or its rotation can't be applied at all",
    "wall.indeterminate": "a part's wall thickness sampling is indeterminate, because a face went unsampled or fewer than 95 % of its rays hit an opposite face, so no wall limit is judged and the result is unknown until waived",
    "wall.sampled": "a part's wall thickness is only sampled, which bounds nothing between samples, so a wall check that finds no thin sample is unknown and never a pass",
    "output.missing": "a planned output of a build has no bytes in the build tree",
    "output.unplanned": "a process plugin returned an output for a role it didn't plan for that part, so the build doesn't write it and outputs_present fails",
    "process.unsupported": "a made part's process has no plugin, so its process checks are unknown",
    "process.result_unexpected": "a process plugin returned a result for a pair that isn't one of its own expected pairs for the part it ran on, so the result is dropped and credits nothing",
    # check: the check registry (design-v8.7 section 2; the flow loader names a check list entry that isn't in it)
    "check.unknown_id": "a check list of flow.toml names no check of the registry",
    # cli: the CLI's own findings about providers (spec 009, FR-053)
    "cli.provider_name_reserved": "a provider is named like a core command of the CLI, so its cli entries aren't mounted and the core command keeps the name",
    # decisions: the decision files under design/decisions/ and the approvals they record
    "decision.approval_channel": "a gate decision records channel auto where the policy needs a person's approval",
    "decision.approval_missing": "a gate decision has no approval where the policy needs a person's approval",
    "decision.duplicate": "two decision files have the same id",
    "decision.evidence_digest_missing": "a gate decision that approves records no digest of the evidence it approved",
    "decision.file_name": "a decision file isn't named DR-###-<slug>.md, with the slug lowercase words joined by -",
    "decision.id_mismatch": "the id in a decision's front matter doesn't match its file name",
    "decision.ids_exhausted": "no free decision id is left to number a new decision",
    "decision.not_design": "record.write_decision was given a decision that isn't a design decision; gate decisions are written by flow.transition",
    "decision.intervals_version": "a decision accepts intervals of a decision on another version",
    "decision.key_gate_auto": "a gate that needs a person, design freeze or release, is recorded through channel auto",
    "decision.migrated_gate": "a save adds, changes or removes a migrated_gate trace, which only the migration writes",
    "decision.not_approving": "a decision, an anchor, a selection or a verification row cites a decision that doesn't approve",
    "decision.policy_scope": "a change of design/policy.yaml has no decision that names it",
    "decision.reference": "a decision reference names no decision, itself, or a value that isn't a decision id",
    "decision.recheck_not_lower": "a recheck decision doesn't lower recheck_from, the only change it records",
    "decision.recheck_exclusive": "a recheck decision carries accepts, confirms or migrated_gate, and it is audit only",
    "decision.request_blank": "a decision request leaves a required field blank",
    "decision.request_channel": "a decision request names a channel that can't record a person's approval",
    "decision.target_ambiguous": "a transition request matches more than one edge, so it names no one target",
    "decision.transition_missing": "a gate decision names no transition, so it authorises no edge",
    "decision.transition_undeclared": "a decision names an edge through a gate that the loaded flow doesn't declare",
    "decision.void_auto": "a void carries an approval through channel auto",
    "decision.void_unmatched": "a void names no decision to void",
    # migrate: the migration of a prototype record (hw/) to the current record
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
    # part: the part records under design/parts/
    "part.dimension_source_missing": "a part's fidelity needs a source for its dimensions, and has none",
    "part.directory_mismatch": "a part's directory name doesn't match its part number",
    "part.duplicate": "two parts have the same part number",
    "part.envelope_missing": "a part's fidelity needs an envelope, and has none",
    "part.fidelity_envelope": "a part's declared envelope doesn't fit its fidelity",
    "part.parameter_not_integer": "an integer parameter's default, min or max is not a whole number",
    "part.parameter_out_of_range": "a design parameter's default lies outside its min to max",
    "part.parameter_range_reversed": "a design parameter's min is above its max",
    "part.print_modifier_duplicate": "two modifier regions of an FDM operation's print settings share an id",
    "part.print_setting_out_of_range": "an FDM print setting's infill percentage lies outside 0 to 100 percent",
    "part.step_changed": "a part's STEP file changed since its fidelity was recorded",
    "part.step_missing": "a part's fidelity needs a STEP file, and the part has none",
    "part.support_on_cosmetic_face": "an approved pose's support contact lies on a cosmetic face that no trade-off names",
    "part.tradeoff_dangling": "a support trade-off names no cosmetic surface of the part, or no contact region on it",
    "part.tradeoff_duplicate": "two support trade-offs of an operation name one surface and one contact region",
    # profile: recording and checking the project profile
    "profile.answer_conflict": "a project-start question is both answered and accepted as its default",
    "profile.answer_missing": "a project-start question is neither answered nor accepted as its default",
    "profile.conflict": "the project profile turns a check off or light that the record needs, or contradicts it",
    "profile.decision_missing": "the project profile cites no decision",
    "profile.decision_stale": "the project profile no longer holds the answers its cited decision approved",
    "profile.default_changed": "a profile field marked as its accepted default holds another value",
    "profile.layout_unsupported": "product.yaml has a layout the profile can't be recorded into as text",
    "profile.missing": "the product records no project profile: the project-start questions are unanswered",
    "profile.not_asked": "a project-start question that applies to the product has no asked entry",
    "profile.option_skipped": "an answer is given for a question that doesn't apply to the product",
    "profile.storage_superseded": "the product holds a legacy storage yes or no and no storage.sealed_binaries",
    "profile.supersede_unsupported": (
        "the decision a profile recording replaces has front matter it can't mark superseded as text"
    ),
    # record: reading, validating and writing the record
    "record.busy": "another process holds the record's lock",
    "record.changed_on_disk": "a record file changed on disk after an update read it, so nothing was written",
    "record.check_skipped": "a check didn't run, because a document it needs can't be used",
    "record.commit_unconfirmed": "an update is in place, but its commit isn't known to be on disk",
    "record.csv_columns": "a CSV header lacks a required column, or names an unknown or repeated one",
    "record.csv_row_width": "a CSV row has more or fewer fields than its header",
    "record.empty": "a project file has no bytes: it was emptied or never written",
    "record.error": "a record document can't be read or written, with no more specific code",
    "record.evidence_anchor": "a record's evidence anchor doesn't match the evidence it names",
    "record.evidence_anchor_unassessed": "a record's evidence anchor has no assessment to compare with",
    "record.missing": "a required record file is missing",
    "record.no_parts": "the record has no part where its stage needs one",
    "record.path_outside": (
        "a record path leads out of the design/ folder through a link, or design/ is itself a link, so it isn't read"
    ),
    "record.path_refused": "a record file can't be read or written where it is: it resolves outside the project, it is a link, or another file has its name",
    "record.read_inconsistent": "the record changed while it was read, so the read is not consistent",
    "record.recovery_conflict": "an interrupted update can't be completed, because a file changed since",
    "record.schema": "a record document breaks its contract at the pointer shown",
    "record.service_class_downgrade": "the product's service class is lower than in the frozen version",
    "record.too_large": "a record document or folder is past a size limit",
    "record.transaction_open": "an update of the record is still open in another process",
    "record.transaction_recovered": "an interrupted update of the record was completed on this read",
    "record.transaction_too_large": "an update's journal would pass the record's fixed cap, so nothing was written",
    "record.transaction_unrecoverable": "an interrupted update of the record can't be completed or undone",
    "record.unit_dimension_mismatch": "a quantity's unit has a dimension that its field doesn't take",
    "record.unit_incomparable": "two quantities have units that can't be compared",
    "record.unit_overflow": "a quantity is too large to compare",
    "record.unit_unknown": "a quantity's unit isn't on the unit list",
    "record.unreadable": "a record file can't be read as its format",
    "record.unused_part": "a part is in no bill of materials line",
    "record.version_unsupported": "the record's record_version isn't the one this release reads",
    "record.work_limit": "the profile check or the annotation rules stopped at a work bound: the document, or its count of references or part files, is past it, so nothing is judged",
    # project, git: opening and creating a v8 project folder (design-v8.7 §§1, 3, 5 Open)
    "git.enclosing_repo": "the git repository that holds the project folder has its root above it, and this worktree hasn't adopted it yet; project.open with adopt_repository confirms it",
    "git.sparse_checkout": "sparse checkout keeps some of the project folder's tracked paths out of the worktree, so nothing is opened",
    "git.unsupported_repo": "the git repository that holds the project folder is bare, or one libgit2 can't open, such as one with reftable refs, so nothing is opened",
    "project.changed": "benchhand.toml's project id changed while the open waited for the project's lock, so nothing more was written",
    "project.folder_missing": "the project folder doesn't exist or isn't a folder",
    "project.location_ambiguous": "benchhand.toml is missing or names no project id, and more than one of this worktree's location refs names the folder, so which project to recover is unknown, and nothing is written",
    "project.location_invalid": "this worktree's location ref of the project names no location record, or the folder's path can't be recorded as one",
    "project.moved": "this worktree's project lives in another folder, so the one opened is a copy, and nothing is written",
    "project.not_found": "the folder holds no project: it has no benchhand.toml, or one with no [project] id; project.open with init creates one",
    "project.not_opened": "the folder's project isn't opened in this worktree yet",
    "project.old_layout": "the folder holds the prototype's layout, design/ or .benchhand/sealed/, which benchhand no longer opens, so nothing is written",
    "project.pending_recovery": "benchhand.toml is missing while this worktree's location ref names the folder: init is refused, and an open goes on only once a recovered write put the file back",
    "project.session_bound": "the session keeps its project, so another folder isn't opened in it",
    "project.worktree_id_invalid": "the worktree's id file holds no worktree id",
    # store: the version store's records and worktree state (design-v8.7 §§3, 9)
    "gc.root_unreadable": "a root of the store, the worktree list, a live worktree's id file or a ref, can't be read, so the sweep deleted nothing",
    "store.format_unknown": "a record declares a format version this benchhand doesn't read, so nothing was changed",
    "worktree.gone_cleared": "git no longer has a worktree, so benchhand cleared that worktree's state refs",
    # save checks: schema, references and assembly_lint over a project's files (design-v8.7 §2, M2.7)
    "assembly.depth": "a subassembly nests more than three levels below the top assembly, by parent or by an occurrence that places it",
    "assembly.input_invalid": "the assembly isn't readable or breaks its contract, so its structure isn't linted",
    "assembly.reference_unknown": "an assembly entry names a part or a subassembly that the project doesn't hold",
    "assembly.split_suggested": "an assembly file holds more than 40 occurrences",
    "interface.end_unknown": "an interface end names no part of the project and no occurrence of one",
    "joint.mount_not_fixed": "a joint that isn't fixed declares a mount",
    "joint.mount_point_missing": "a joint's mount names no point",
    "parameters.bad_range": "a parameter's min is above its max",
    "parameters.out_of_range": "a parameter's value is above its max or below its min",
    "parameters.unrepresentable": "a parameter's value, min or max is a number that no float holds, so its range isn't checked",
    "part.designation_ineligible": "a bought part's designation names no commodity item: no part standard, a feature standard alone, a size that doesn't fit, or no length",
    "part.input_unknown": "a part binds a model parameter to an input that benchhand.toml's [build.inputs] doesn't hold",
    "part.material_unknown": "a part names a material that materials.toml doesn't hold",
    "part.sourcing_missing": "a bought part has no manufacturer with an mpn and no eligible designation, and states no sourcing",
    "part.sourcing_unresolved": "a bought part states that it isn't orderable yet, or is ordered to a drawing that it lacks",
    "references.input_invalid": "a file that the references check reads breaks its contract, so what it names isn't checked",
    "requirement.bound_one_sided": "a requirement's lower limit is on a quantity that its check reports only as an upper bound",
    "requirement.check_mismatch": "a requirement's verified_by names a check that doesn't establish the requirement's quantity",
    "requirement.check_unknown": "a requirement's verified_by names a check with no declared quantity",
    "requirement.no_limit": "a requirement measures a scalar quantity and states no limit to judge it by",
    "requirement.unit_mismatch": "a requirement's limit is in a unit of another dimension than its quantity",
    # version names: the suggester's bump reasons and the save's refusals of a name (design-v8.7 §4, M2.6)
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
    # write: one-path writes and their slots (design-v8.7 §5, One-path writes and Write plans)
    "write.conflict": "a path a write replaces holds bytes other than the ones the caller read, so they stay in place and nothing moves",
    "write.cross_device": "a path a write replaces is on another file system than .benchhand/, so it can't be moved aside and nothing moves",
    "write.goal_kept": "the file system has no no-replace rename, so a write installed its file by a hard link and keeps the file's other name under .benchhand/recovered/",
    "write.record_invalid": "benchhand's record of an interrupted write, a plan.json or a slot record, can't be read, so nothing was changed",
    "write.recovered": "an editor wrote through a file it held open while benchhand replaced it, and those bytes are kept in a slot under .benchhand/recovered/",
    # codes of other families
    "evidence.version_unbuilt": "a version is not built, or its manifest can't be read",
    "freecad.absent": "no supported FreeCAD is found: no override, no managed install and none on PATH",
    "freecad.install_conflict": "a managed FreeCAD version folder has no valid install record, its executable leads out of its install, or its version lock is a link or not a regular file",
    "freecad.unsupported_version": "the FreeCAD found is a version this release doesn't support",
    "freecad.unusable_override": "FREECADCMD or BENCHHAND_FREECAD_ROOT names no executable FreeCAD that can be probed",
    "freecad.version_deprecated": "the FreeCAD selected is a deprecated version; it still runs",
    "freecad.extract_refused": "a FreeCAD download or an addon archive can't be extracted inside its staging folder within the fixed caps",
    "jobs.executable_not_approved": "a job kind's work runs an executable that its registration doesn't list",
    "jobs.journal_unavailable": "the job journal can't be used, so a start with an idempotency key is refused",
    "jobs.key_conflict": "an idempotency key already belongs to a job with other inputs",
    "jobs.kind_requires_own_tool": "a job kind starts only through its own tool, not jobs.start",
    "jobs.launch_failed": "a job's process couldn't be launched, so the job is recorded failed",
    "jobs.not_finalised": "a job has no kept result yet, because it is queued, running or interrupted",
    "jobs.owned_elsewhere": "a job is owned by another live server process, so it isn't cancelled here",
    "jobs.provider_not_approved": "a job kind's work names a provider that its registration doesn't list",
    "jobs.result_missing": "a job's kept result is gone or unreadable, so it can't be served",
    "jobs.result_too_large": "a job's result is over the result cap, so it is refused or wasn't kept",
    "jobs.start_undetermined": "a job start's commit couldn't be confirmed, and nothing was spawned",
    "jobs.too_many_running": "the service already runs the most jobs it runs at once",
    "jobs.unknown_kind": "no job kind of that name is registered",
    "jobs.unverifiable": "a job's state can't be verified, so its row stays as written",
    "kernel.artifact_unmatched": "a kernel reply's verified artifacts don't match the outputs the request expected, one for one",
    "kernel.build_job_mismatch": "a build's child job doesn't match its kind's stage, its coordinator's running parent build of this server or its provider, so it isn't started",
    "kernel.destination_refused": "a kernel request's output destination is outside its fresh request root or shared by two outputs",
    "kernel.output_alias": "two outputs of a kernel request or build have names that differ only in case, so a case-insensitive volume would keep one",
    "kernel.record_refused": "a part's build record doesn't name the staged outputs it was given, or breaks its contract or bound",
    "kernel.reply_too_large": "a kernel reply advertises an artifact over 1 GiB or artifacts over 4 GiB together, or a staged copy is over 1 GiB",
    "kernel.tree_refused": "a model's product and scene trees can't be built from its record, so nothing is dispatched",
    "obligation.id_collision": "two evidence policy obligations have the same id",
    "save.files_changing": "a source file changed each time capture read it, so nothing was captured",
    "save.input_outside": "a [build.inputs] path is absolute or leads out of the project folder, so no version can bind it",
    "save.invalid": "a project file is unrepresentable: it isn't valid TOML, holds a value RFC 8785 can't, repeats an id, gives a key that can't name a file, or closes an assembly cycle",
    "save.path_alias": "two captured project paths differ only in case or Unicode normalisation, so a case-insensitive volume would hold one and no version can be saved",
    "save.source_ignored": "a named source file that a git ignore rule hides is captured all the same",
    "trial.identity_unverified": "a trial binds to a seal that can't be read, so the trial doesn't count",
    "trial.seal_integrity": "a trial binds to a seal that fails verification, so the trial doesn't count",
    # The codes below were registered when the registry took in every emission site. Their summaries were written from
    # the messages at the sites, and no owner has reviewed them.
    # approval: the provisional approval and the approval scope of a gate decision (spec 012)
    "approval.evidence_changed": "the evidence a decision approved has changed, or can't be formed now, so the approval authorises no advance",
    "approval.evidence_unavailable": "an approval needs the evidence digest of a built version, and the call names none",
    "approval.item_unreadable": "an approved item's fingerprint can't be computed, because a file it relies on isn't read",
    "approval.provisional_approval_given": "a provisional step carries an approval, which only the user's step takes",
    "approval.provisional_check": "a fast check the provisional step requires has no passing, current result",
    "approval.provisional_checks_unknown": "the fast checks a provisional step requires on the version aren't derived",
    "approval.provisional_version_missing": "a provisional step names no built version to decide on",
    "approval.provisional_voided": "a void withdrew the provisional decision of this gate and version",
    "approval.scope_incomplete": "an approval can't fingerprint every item it covers, or its scope wasn't computed",
    "approval.scope_version_mismatch": "a file an approval's scope relies on reads otherwise than the sealed record snapshot of the version it names holds it",
    "approval.selector_failed": "a reapproval_scope expression failed for an item, or gave neither true nor false",
    "approval.unconfirmed": "a freeze step lists an entry, an item, a removal, a migrated decision or an evidence blocker, that its decision doesn't confirm",
    "approval.unproved_intervals": "a staged gate's human step is refused while its version's full sweep has no facts or leaves an interval unproved",
    "approval.view_stale": "an approval names no gate view or one that is not the view of the record now, so it is refused with the fresh view",
    # assembly: the assembly record, its sequence of steps and its build rules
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
    # bom: the bill of materials
    "bom.level": "a bill of materials line's level doesn't start at 0 or 1, or skips a parent depth",
    "bom.mismatch": "a bill of materials cell doesn't match its part record",
    "bom.missing_part": "a part has no bill of materials row",
    "bom.quantity": "a bill of materials quantity differs from the number of times assembly.yaml places the part",
    "bom.unknown_part": "a bill of materials line names a part number that has no part record and isn't an assembly",
    # bundle, objects, staging, state, storage, version: the sealed project store (spec 004)
    "bundle.exists": "something already stands at a bundle's path, so it wasn't published",
    "objects.absent": "a version cites an object whose bytes are absent, so its binaries aren't there",
    "objects.changed": "an object in the store no longer matches its name",
    "objects.collection_deferred": "a seal didn't collect, because a job in staging is running (info)",
    "objects.collection_failed": "garbage collection stopped, or couldn't refresh its index, after the version was published; nothing is lost (warning)",
    "objects.manifest_unreadable": "garbage collection can't read a manifest, so it removed nothing",
    "staging.build_complete": "a staged build is complete, so it takes no more steps",
    "staging.build_exists": "the staging folder of a job already exists",
    "staging.build_gone": "the staging folder of a job is gone, so a result can't be staged",
    "staging.build_incomplete": "a staged build has no valid build.json of its own",
    "staging.build_taken": "a seal took the staged build, so a result can't be staged",
    "staging.manifest_too_large": "a staged build's build.json would pass its byte limit",
    "staging.path_taken": "a path is already an output or a binary of the staged build",
    "staging.result_not_carried": "a result was published, but the seal won't carry it, because the state database is unavailable",
    "state.check_skipped": "a check of the state database didn't run",
    "state.foreign_project": "a state database belongs to another project, so it was left unread",
    "state.kept_table_changed": "a kept table of the state database changed, so it was rebuilt",
    "state.reset": "a state database was moved aside and replaced by a fresh one",
    "state.unavailable": "the state database can't be used, so the work runs without it",
    "storage.budget_exceeded": "a bundle's manifest would pass the byte limit that every reader applies",
    "storage.build_kept": "a seal's cleanup kept a staged build that an interrupted seal left for recovery (info)",
    "storage.busy": "another step holds the project lock",
    "storage.cancelled": "a bundle was cancelled before it was published",
    "storage.cleanup_failed": "a seal's cleanup of staging stopped, but the version is published (warning)",
    "storage.disk_full": "the disk is full, so nothing was written",
    "storage.durability_unconfirmed": "a bundle is published, but its folder couldn't be synced to disk",
    "storage.object_unusable": "an object a bundle names isn't in the object store, so it wasn't linked",
    "storage.path_refused": "a path leaves the project, is a link, or isn't a regular file or folder, so it isn't used",
    "storage.publish_unsupported": "the file system has no no-replace rename, so a bundle wasn't published",
    "storage.setup_changed": "the plan of project setup changed before it was applied, so setup wrote nothing",
    "storage.write_failed": "a file of a seal couldn't be read or written, so the version wasn't published",
    "version.build_changed": "the outputs of a staged build differ from its build.json",
    "version.carry_lost": "a check that an interrupted seal chose to carry changed or is gone, so it isn't assessed",
    "version.check_conflict": "an interrupted seal's version or carried check doesn't match its intent, so nothing changed",
    "version.bytes_absent": "a binary of a version isn't in this clone, so it wasn't assessed",
    "version.file_changed": "a file of a sealed version doesn't match its manifest",
    "version.file_missing": "a file of a sealed version is missing",
    "version.file_unlisted": "a file stands in a bundle and its manifest doesn't list it",
    "version.git_unavailable": "git can't tell the current branch, so a seal is refused",
    "version.hand_back_failed": "the results of a staged build couldn't be handed back, and they stay where they are",
    "version.label_collision": "one version label has more than one different seal",
    "version.label_taken": "something already stands at the version's path, so the bundle wasn't published",
    "version.main_line_unset": "no main line is recorded, so a seal in git is refused",
    "version.no_freeze": "the project has no freeze, so there is no baseline to compare with",
    "version.no_staged_build": "no completed staged build is left to seal",
    "version.not_main_line": "the current branch isn't the main line, so a seal is refused",
    "version.not_sealed": "a version isn't sealed in this project",
    "version.part_unknown": "a sealed version has no part of the name asked for",
    "version.record_changed": "the record changed since the inputs of a build were recorded",
    "version.job_unavailable": "a seal that runs only as a job was called where no job service runs",
    "version.read_failed": "a file of the sealed versions couldn't be read, so their parts weren't listed",
    "version.recovered": "a seal completed the steps an interrupted seal left (info)",
    "version.seal_incomplete": "a seal didn't finish: its version stands with steps left, or its staged build is gone",
    "version.symlink": "a bundle holds a link, which is never followed",
    # cache: the user cache folder of provider environments (spec 010, A-3)
    "cache.dir_not_absolute": "BENCHHAND_CACHE_DIR isn't an absolute path, so it names no cache folder",
    # annotations, calibration, drawing, existing, interface, interfaces, product, requirements, trial, verification: the record's rules
    "annotations.duplicate_id": "an annotation edit repeats the id of an earlier edit in its set",
    "annotations.callout_kind": "a callout names a feature kind the record doesn't give that feature",
    "annotations.dangling_reference": "an annotation edit names a part, occurrence, feature, interface, joint or step the record doesn't hold",
    "annotations.group_member": "an annotation group holds a part or occurrence whose sourcing or role belongs in another group",
    "annotations.material_mismatch": "an annotation states a material that differs from the part record's",
    "annotations.orphan_edit": "an annotation replace or remove names a key that no derived entry holds (warning)",
    "annotations.torque_mismatch": "an annotation restates a torque that differs from its assembly step's",
    "calibration.ambiguous": "calibrations of one tier and one date tie, so none is selected",
    "calibration.not_measured": "a calibration is estimated or calculated, so it is not a measured figure and isn't selected",
    "drawing.datum": "a drawing refers to a datum that drawing/datum_features doesn't declare",
    "drawing.general_tolerance": "general_tolerance is unknown, or doesn't state the tolerance policy the drawing names",
    "drawing.policy": "a drawing names a tolerance policy that product.yaml doesn't declare, or that doesn't apply to the part's process",
    "existing.base": "a bench step names existing equipment as its sub-build's base",
    "existing.equipment_operated": "a step names existing equipment as its part, which the build can't act on",
    "existing.installed": "a step joins, encloses or benches existing equipment, which only a place or a disassemble may move",
    "existing.interface_missing": "existing equipment has no interface joining it to a product part",
    "existing.sub_build_member": "a step of a sub-build names existing equipment",
    "interface.pair": "an interface's ends are one occurrence, or its pair already has a clearance",
    "interface.reference": "an interface end names an occurrence that doesn't resolve",
    "interfaces.axial_retainer_missing": "an interface limit has no axial_retainer to keep its fit from walking along its axis",
    "interfaces.axial_retainer_part": "an axial retainer names parts that don't resolve to one modelled occurrence each, or none",
    "interfaces.axial_retainer_self": "a clearance or transition fit is named as its own press-fit retainer",
    "interfaces.margin_malformed": "an interface's margin or id is malformed",
    "product.commitment_basis_duplicate": "a commitment's basis repeats an item",
    "product.commitment_frozen_mismatch": "the latest freeze commitment and flow/frozen name a different version or decision",
    "requirements.duplicate": "a requirement id is also the id of an earlier requirement",
    "requirements.visibility_binding": "a requirement's visibility parts don't resolve to one modelled occurrence each, or are both window and target",
    "trial.duplicate_id": "a trial repeats the id of an earlier trial",
    "trial.revision_unknown": "a trial binds its revision to a seal that is unknown, so the trial doesn't count",
    "trial.specimen_unknown": "a trial binds its specimen to a seal that is unknown, so the trial doesn't count",
    "trial.text_too_long": "a trial's text is longer than the trials.max_text_length limit",
    "trial.too_many": "the file holds more trials than the trials.max_trials limit, so none counts",
    "verification.criteria_drift": "a verification row's criteria don't start with its requirement's current criteria",
    "verification.duplicate": "a requirement has more than one verification row",
    "verification.evidence_empty": "a verification row states pass with no evidence",
    "verification.evidence_form": "a verification evidence cell is a placeholder, ends in a colon or a slash, or isn't a file name",
    "verification.evidence_location": "a verification evidence cell names a file outside the record or in scratch space",
    "verification.evidence_missing": "a verification evidence cell names a file that doesn't exist",
    "verification.evidence_not_regular": "a verification evidence cell names something that isn't a regular file",
    "verification.evidence_unreadable": "a verification evidence cell names a file that can't be opened",
    "verification.missing": "a requirement has no verification row, or none that meets its contract",
    "verification.unknown_decision": "a verification row names a decision that has no readable record",
    "verification.unknown_requirement": "a verification row names a requirement that isn't in requirements.yaml",
    # cel: the CEL host, its profiles and its presence lint (spec 002)
    "cel.activation.invalid": "an activation lacks a variable that its declaration requires, or holds a wrong one",
    "cel.activation.unrepresentable": "an activation holds a number that its type can't hold without rounding",
    "cel.check.failed": "a CEL expression fails its check",
    "cel.check.output_type": "a CEL expression's output type isn't the one its slot needs",
    "cel.compile.failed": "the compile tool refused a rule list, or published a bundle that isn't the list's",
    "cel.compile.timeout": "the compile tool ran past its fixed time and was killed",
    "cel.descriptor_set.mismatch": "a descriptor set's SHA-256 differs from the one its profile manifest records",
    "cel.dispatch.unknown": 'a dispatch list gave "unknown", so its obligation has no handler and its coverage is unknown',
    "cel.eval.unknown": "a CEL evaluation gave no value, so its result is unknown",
    "cel.extension.unsupported": "a profile names an extension that the CEL engine's inventory lacks",
    "cel.limit.exceeded": "a CEL expression or profile file is past a fixed bound",
    "cel.option.unsupported": "a profile names a checker option that the CEL engine can't set to that value",
    "cel.bundle.malformed": "a rule list's bundle isn't JSON, isn't UTF-8, or breaks its contract",
    "cel.bundle.missing": "a rule list has no bundle",
    "cel.bundle.payload_mismatch": "a payload of a bundle isn't the one its digest names",
    "cel.bundle.stale": "a rule list's bundle isn't of the list, profile or checker as they are now",
    "cel.bundle.wrong_list": "a bundle is of another rule list",
    "cel.parameters.dimension_mismatch": "a design-parameter rule compares, adds or subtracts values of two dimensions",
    "cel.parameters.rule_failed": "a design-parameter rule's condition is false",
    "cel.parameters.unresolved_read": "a design-parameter rule reads parameters through an alias the dimension check can't follow",
    "cel.path.outside_root": "a rule list or bundle path leaves the roots it may be read from",
    "cel.presence.dynamic_receiver": "a select is on a receiver that is neither a message nor a map",
    "cel.presence.has_on_required": "a has() tests a required scalar field",
    "cel.presence.unguarded": "an optional field is selected where no guard decides it is present",
    "cel.profile.invalid": "a CEL profile or scope declaration is unreadable or breaks its contract",
    "cel.profile.not_canonical": "a profile manifest isn't in its canonical form",
    "cel.profile.unknown_type": "a descriptor set has no message of the type a variable names",
    # chain: the middleware chain every tool call runs through (spec 011)
    "chain.arguments_changed": "a step changed the validated arguments in place, so the tool didn't run",
    "chain.audit.not_written": "a call's audit entry isn't written",
    "chain.cache.failed": "the cache step failed, so nothing is stored",
    "chain.dispatch.admin_refused": "an admin command was called as a tool",
    "chain.dispatch.unknown_tool": "the call names no tool that is registered",
    "chain.job.mismatch": "a finished job's tool or arguments digest isn't that of the call that started it",
    "chain.job.not_succeeded": "a job failed or was cancelled, so its output is used only as a failure report",
    "chain.job.output_invalid": "a finished job has no output, or output that isn't the tool's result",
    "chain.policy.failed": "the policy step failed",
    "chain.policy.stage_unknown": "no stage check is available, so a tool with a stage-gate class can't run",
    "chain.provenance.field_invalid": "a stamp field fails its contract and is left out of the stamp",
    "chain.provenance.input_outside_roots": "an input path lies outside the roots a call may read",
    "chain.provenance.not_stamped": "the result carries no provenance stamp",
    "chain.telemetry.failed": "the telemetry step failed",
    "chain.tool.failed": "a tool body raised, so the call ends with status error",
    "chain.validation.argument_invalid": "a call's arguments break the tool's input contract",
    "chain.validation.argument_not_json": "a call's arguments aren't JSON",
    "chain.validation.arguments_too_large": "a call's arguments are past the size or depth limit",
    "chain.validation.failed": "the validation step failed",
    "chain.validation.result_invalid": "a tool's result breaks its output contract and can't be repaired",
    # doctor: the checks of benchhand doctor
    "doctor.freecad.probe_output": "the FreeCAD version probe wrote more than its output cap, so FreeCAD's state is unknown",
    "doctor.freecad.probe_timeout": "the FreeCAD version probe didn't end within its time limit, so FreeCAD's state is unknown",
    "doctor.uv.probe_output": "the uv probe wrote more than its output cap, so uv's state is unknown",
    "doctor.uv.probe_timeout": "the uv probe didn't end within its time limit, so uv's state is unknown",
    # envelope: the result envelope
    "envelope.handle_expired": "a result handle belongs to an ended session, or its saved result was dropped",
    "envelope.handle_not_saved": "a result handle's result wasn't kept, because it was over the store's size or saving it failed",
    "envelope.handle_unknown": "a result handle names no saved result",
    "envelope.part_unshowable": "an item is too large for an empty retrieved part, so a stand-in finding takes its place and the part is lossy",
    "envelope.items_left_out": "a result left items out, so its verdict is held at not assessed or weaker",
    # evidence, intent, joint, packet, waiver: the evidence assessment of a version (spec 006)
    "evidence.acceptance_refused": "an accepted not-verified row is refused: no sealed bundle of that name, no outcome row, or the row isn't unknown",
    "evidence.carry_forward": "an entry cites evidence sealed for another version without an approving impact decision",
    "evidence.csv_unsupported": "a requirement states a result that only a CSV file shows, which isn't evidence",
    "evidence.digest_unavailable": "the acceptance digest of a version can't form, so none is given; the findings before it say why",
    "evidence.hash_mismatch": "an entry cites a file whose hash differs from the one recorded",
    "evidence.input_unreported": "an evidence assessment job opened a file its starting call didn't report before the start, so nothing is credited",
    "evidence.input_unstampable": "an evidence assessment read a file whose name a provenance stamp can't hold, so nothing is credited",
    "evidence.inputs_unresolved": "a packet the version or the ledger cites doesn't resolve before an evidence assessment job starts, so no job starts",
    "evidence.job_unavailable": "an evidence assessment over the job threshold runs only as a job, and the surface starts none",
    "evidence.level": "an entry's evidence level isn't the level its obligation asks",
    "evidence.no_version": "the project has no sealed version for an evidence tool to read",
    "evidence.physical_claim": "a packet claims physical evidence that its check can't give",
    "evidence.physical_fields": "an entry is physical evidence without the fields of the test it reports",
    "evidence.prototype_sealed": "a version was sealed at the prototype's record version, which is no longer read or upgraded, so it forms no evidence digest and lists no parts",
    "evidence.record_decided": "an entry names an obligation that the record decides, so it credits nothing",
    "evidence.refused_dependency": "an entry relies on evidence that the record refuses, so it earns no credit",
    "evidence.result_mismatch": "an entry claims a pass that the packet of the check it cites doesn't show",
    "evidence.scope_table_refused": "the shipped service-class table is malformed or unreadable, so every obligation stays in scope",
    "evidence.scratch_path": "an evidence path is in scratch space, not the record",
    "evidence.snapshot_unreadable": "a version lists a record snapshot whose product.yaml is missing, past the text cap or not YAML, so whether the prototype sealed it can't be told; it forms no evidence digest and lists no parts",
    "evidence.staleness_not_computed": "the staleness of the evidence can't be computed for a version",
    "evidence.subject": "an entry is about another subject than its obligation",
    "evidence.uncited_artifact": "an artifact of a bundle isn't cited by its result",
    "evidence.uncovered_route": "an obligation covers a route kind with no check contract, so it stays unknown",
    "evidence.unexpected_obligation": "an entry names an obligation that the record doesn't expect, so it credits nothing",
    "evidence.unqualified": "an entry records no fingerprint of what it relied on",
    "evidence.unsealed_check_file": "an entry cites a file in a check bundle that no verified check manifest holds, so it earns no credit",
    "evidence.unsealed_version_file": "an entry cites a file in a sealed version folder that its manifest doesn't list, so it earns no credit",
    "evidence.unverified_bundle": "an entry cites a sealed bundle that no check verifies, so it earns no credit",
    "evidence.version_unknown": "a tool call names a version that no sealed label holds",
    "intent.dual_authority": "the operations of an assembly are declared in both assembly.yaml and drawing.operations",
    "intent.guideline": "a guideline file is refused, so it resolves nothing",
    "intent.number": "a fact's quantity is an interval whose lower bound is above its upper",
    "intent.reference": "a fact names an assumption or an open question that requirements.yaml doesn't declare",
    "intent.schema": "manufacturing intent breaks its contract, such as an interval that is reversed",
    "intent.source_artifact": "a fact's source names an artifact that is missing or whose bytes differ from its sha256",
    "joint.coverage": "a joint's retaining place steps hold the part",
    "joint.edge_criterion_invalid": "a joint's edge distance criterion isn't a length bound",
    "joint.edge_distance_missing": "a joint records no edge distance",
    "joint.edge_distance_outside": "a joint's edge distance is outside its criterion",
    "joint.edge_distance_unknown": "a joint's edge distance isn't a known length",
    "joint.engagement_unsourced": "a thread's engagement isn't a sourced fact",
    "joint.host_limit_invalid": "a joint's host temperature limit isn't a valid temperature",
    "joint.host_limit_unknown": "a joint's host temperature limit is unknown",
    "joint.host_limit_unqualified": "a joint's host temperature limit isn't qualified",
    "joint.host_no_material": "a joint's host part has no resolved material profile",
    "joint.host_no_part": "a joint's host resolves to no part",
    "joint.host_temperature_exceeded": "the use-case temperature is above a joint's host temperature limit",
    "joint.ledger_entry": "an evidence ledger entry is about a joint",
    "joint.retention_unsourced": "a joint's retention isn't a sourced fact",
    "joint.torque_unsourced": "a thread's torque isn't a sourced fact",
    "joint.unretained": "a joint has no retaining step",
    "joint.use_case_temperature_unknown": "the use-case temperature is unknown",
    "packet.invalid": "a result packet can't be used, so it is refused",
    "packet.unupgradable": "a result packet of the prototype's form is no longer upgraded, so it is refused",
    "packet.unexpected": "a packet gives an outcome the record doesn't expect, for a route with no check contract or at another level",
    "waiver.expired": "a waiver's valid_until is unreadable or has passed",
    "waiver.forbidden": "an obligation forbids waivers",
    "waiver.scope": "a waiver names another subject than the one it waives",
    "waiver.unapproved": "a waiver's decision is missing or isn't the user's approval",
    # freecad: the FreeCAD runtime (spec 015)
    "freecad.addon_digest_mismatch": "a FreeCAD addon's commit archive doesn't hash to the sha256 its provider's lock pins, so nothing of it was extracted",
    "freecad.addon_extract_refused": "a FreeCAD addon's commit archive can't be extracted inside its staging folder",
    "freecad.addon_fetch_failed": "a FreeCAD addon's commit archive couldn't be fetched within its bounds",
    "freecad.download_digest_mismatch": "a FreeCAD download doesn't hash to the sha256 the version list pins, so nothing of it was unpacked",
    "freecad.download_failed": "a FreeCAD download couldn't be fetched or installed, and its staging was removed",
    "freecad.download_limit": "a FreeCAD download passed the fixed time or byte limit of the download step, or the step waited past its deadline for another installer",
    "freecad.install_unconfirmed": "a FreeCAD download was published in the managed folder, but the folder couldn't be synced after it, so the install may not survive a system crash",
    "freecad.lock_abi_mismatch": "a FreeCAD provider's lock pins a distribution with no wheel that FreeCAD's Python accepts",
    "freecad.staging_left": "a staging folder of the FreeCAD download step couldn't be removed, or its version lock is a link, so it was left",
    "freecad.version_list_invalid": "the FreeCAD version list breaks its contract or lists a version or a platform twice, so it offers nothing",
    # guide: the guide tool
    "guide.fragment_invalid": "a guide fragment or tool-notes path is outside the guide folder, or its heading is missing",
    "guide.role_unknown": "the flow names no such role",
    "guide.unit_ambiguous": "a unit names more than one item of the record",
    "guide.unit_nothing_open": "no open gate or next action concerns a unit's item",
    "guide.unit_unknown": "the record holds no item of the unit's name",
    # ignores: the managed ignore files of the project
    "ignores.case_collision": "two record paths differ only in case, so the record's own ignore rules can't be judged",
    "ignores.converted": "Git would convert files that a version tracks at checkout",
    "ignores.record_document_ignored": "the record's own ignore rules exclude a record document the reader opens",
    "ignores.restored": "a managed file differed from its managed content and was restored",
    "ignores.shadowed": "Git ignores files that a version would track, despite the managed exceptions",
    # impact: the impact comparison of two versions
    "impact.affected_parts_unresolved": "an affected part names no part of the side that is compared",
    "impact.version_unknown": "a version named for a comparison isn't a sealed version or a version label",
    # infra: a tool that benchhand needs but can't trust or run
    "infra.celcheck.missing": "no trusted compile tool: the distribution isn't installed and no development build is selected",
    "infra.celcheck.version": "the compile tool isn't a checker of record for the list's scope",
    # jobs: the job service
    "jobs.journal_busy": "the job journal is busy, and the call can be made again",
    "jobs.journal_reset": "the jobs in a reset state database were lost to the job journal, or couldn't be checked",
    "jobs.unknown_job": "no job of that id is known",
    # kernel: the kernel tools and their reuse keys (spec 016)
    "kernel.agreement_unknown": "the check of a part's GLB against its STEP read-back couldn't judge it, so the part passed with agreement unknown",
    "kernel.assembly_failed": "a model's product or scene file couldn't be written, or doesn't read back as its tree, so the assemble request wrote nothing",
    "kernel.features_invalid": "a part's drawing_features hook isn't callable, or its result breaks the features contract, so the part failed and left no output",
    "kernel.font_outside_project": "a build's pinned font doesn't resolve beneath the project root, so no part of the request reads it",
    "kernel.font_refused": "a part's model draws text with no explicit font file, or the request pins no font, so no system font is used",
    "kernel.font_unusable": "a build's pinned font is missing, unreadable, differs from its sha256 or doesn't load, or a text call names another font file than its verified copy",
    "kernel.geometry_mismatch": "an input file of a kernel request hashes to another sha256 than the request names",
    "kernel.glb_disagrees": "a part's GLB doesn't depict the shape its STEP file reads back as, so the part failed and left no output",
    "kernel.glb_invalid": "a GLB a kernel provider wrote or read has a node, a mesh or an accessor that doesn't hold, so it isn't used",
    "kernel.header_incompatible": "a part's inline header asks for a Python or a pin that the chosen provider's lock doesn't satisfy",
    "kernel.header_invalid": "a part's model.py has no single inline script header that names one kernel",
    "kernel.input_missing": "an input file of a kernel request is missing, so nothing that needs it could be judged",
    "kernel.input_too_large": "an input file of a kernel request is over the 1 GiB bound, so it isn't read",
    "kernel.input_unreadable": "an input file of a kernel request isn't a regular file, can't be read or doesn't read as the shape it should be",
    "kernel.inventory_refused": "the record's assembly inventory is refused with no finding that names why, so the build checks no completeness and dispatches nothing",
    "kernel.kernel_mismatch": "the kernel a call names isn't the kernel a part's header names",
    "kernel.manufacture_failed": "a part's manufacturing state is invalid, holds no solid or other solids than the installed state, or its volume is out of tolerance",
    "kernel.manufacture_refused": "a part's model and its record disagree on a different manufacturing state, so no hook runs",
    "kernel.model_failed": "a part's model, its kernel or its STEP write raised, so the part failed and left no output",
    "kernel.part_stopped": "a part's worker was still running it when the run's deadline passed, so the worker was killed and the part got no result",
    "kernel.part_unreached": "no worker took a part before the run's deadline, so the part never ran",
    "kernel.query_invalid": "an inspection names a part, occurrence or face the request doesn't hold, or a plane or placement that isn't one, or asks for a measurement the kernel couldn't finish",
    "kernel.reuse_unkeyed": "no environment key covers a kernel provider's code, so nothing it built is reused",
    "kernel.scratch_failed": "a part's scratch folder couldn't be made, so that part failed alone without running",
    "kernel.step_invalid": "a part's STEP file reads back as an invalid shape, or with another number of solids than its record declares, so the part failed and left no output",
    "kernel.coverage_unknown": "a kernel hook judged only part of a request, so its coverage is unknown and the result carries the reason",
    "kernel.declaration_moved": "a part's record changed since a staged build read it, so its colour, material, process and mass are left out of a kernel tool's request",
    "kernel.export_refused": "a staged build's job id reads as a version label, so its exports would share a folder with that version",
    "kernel.geometry_missing": "a version holds no built STEP and GLB for a part a kernel tool needs, or their bytes aren't in this clone, so nothing is sent for it",
    "kernel.reply_invalid": "a kernel hook's reply breaks its contract, answers another operation than the one asked, or fails with no finding that names why",
    "kernel.step_unreadable": "the STEP file a model.inspect query names can't be opened or is over 1 GiB, so it isn't sent to the provider",
    "kernel.version_unknown": "a staged build has no complete build.json, or a sealed version's record snapshot doesn't read, so a kernel tool has no version to read",
    "kernel.export_failed": "a kernel provider couldn't tessellate or write the meshes of an export, so it wrote none",
    "kernel.export_mesh_failed": "an exported mesh is open, wound inward or cracked, or has no mesh check, so its file isn't kept",
    "kernel.export_empty": "an exported mesh file is empty, 0 bytes or a mesh with no triangle, so it isn't kept",
    "kernel.job_required": "a kernel call is estimated to run over spec 011's 30 s long-call threshold, so it runs only as a job, and no job service runs yet: nothing is sent",
    "kernel.placements_moved": "a staged build's assembly or a part record its placements come from changed since the build read it, or the build read none, so no occurrence is placed",
    "kernel.worker_died": "the kernel worker running a part died, so that part failed and its siblings ran on a new worker",
    # recheck: the recheck of a record against its stamp
    "recheck.baseline_unreadable": "the product record of the baseline commit can't be read as a valid record",
    "recheck.comparison_incomplete": "a comparison could not read a path, so the stages it affects need a recheck",
    "recheck.decision_not_staged": "the decision of a stamp isn't staged",
    "recheck.git_unavailable": "Git isn't installed, so no record file can be read",
    "recheck.malformed": "the product or a decision record in the judged tree can't be read",
    "recheck.no_target": "HEAD has no commit yet, so there is no committed record to judge",
    "recheck.packet_refused": "the packet stamped isn't the evidence assessment, version or manifest that decision approved",
    "recheck.read_limit": "the record is larger than the read limit a recheck allows",
    "recheck.snapshot_moved": "HEAD moved while a snapshot was captured, so nothing was read",
    "recheck.snapshot_unavailable": "a snapshot of the record can't be read from Git",
    "recheck.stamp_missing": "a recheck is required at the stage, and the record has no recheck stamp",
    "recheck.stamp_stage": "the recheck stamp's stage is below flow.recheck_from, or isn't the stage or the one before",
    "recheck.stamp_stale": "the recheck stamp binds another transition than its decision, or predates record files",
    "recheck.stray_file": "untracked files stand under design/",
    "recheck.threshold_missing": "flow.recheck_from is missing or names no stage",
    "recheck.threshold_raised": "flow.recheck_from is later than the baseline's",
    # rules: the rules.compile tool (spec 009, FR-043)
    "rules.compile.kind_unknown": "a rule list's file name isn't one of the four rule-list kinds, so no compile can say its kind",
    "rules.compile.manifest_unreported": "a scope's profile manifest lies under no root of the call, so its lists aren't compiled",
    "rules.compile.no_lists": "the root holds no rule list, so nothing was compiled",
    "rules.compile.root_invalid": "the root of a rules compile isn't a directory under design/rules/, the package or the provider",
    # selection: the selection of a design choice
    "selection.assessment_stale": "the recorded selection assessment isn't of the current inputs",
    "selection.choice_eliminated": "the recorded final choice is eliminated by a mandatory constraint",
    "selection.confirm_ineligible": "a confirmation names a candidate that isn't final under its part, or whose recommendation is conditional",
    "selection.confirm_stale": "a confirmation's reviewed report isn't the report of the current record",
    "selection.occurrence_unresolved": "a selection names an occurrence that doesn't resolve",
    "selection.refresh_conflict": "the selection or its inputs changed since a refresh was planned, so nothing was written",
    # settings: benchhand.toml and the settings layers
    "settings.invalid_value": "a settings value is invalid, or too large or too deep to check",
    "settings.limit_out_of_range": "a limit given on the command line is out of its range",
    "settings.limit_unknown": "a limit given on the command line isn't a limit",
    "settings.no_project": "a config command names a project, or targets its file, where there is no project with a design/ folder",
    "settings.outside_roots": "a settings file leads outside the roots it may be read from, so it isn't read",
    "settings.parse_error": "a settings file isn't valid TOML",
    "settings.provider_not_selectable": "providers.select names a provider that no authorized provider has",
    "settings.provider_outside_root": "a provider manifest leaves its root through .., so the provider stays unstarted",
    "settings.provider_pin_ignored": "a provider manifest names a pin that is no longer checked",
    "settings.provider_unauthorized": "a provider manifest of the project isn't one the user's settings authorize",
    "settings.provider_unresolved": "a provider manifest's path can't be resolved, so the provider stays unstarted",
    "settings.retired_key": "a settings key is retired and has no effect",
    "settings.unknown_key": "a settings key is unknown",
    "settings.unreadable": "a settings file can't be read",
    # provider: the provider host (spec 010, FR-065). `infra.provider.<name>` is a start or transport failure and
    # `provider.<name>` a provider's own error or a host reason; the name is a protocol section 10 name with
    # its hyphens written as underscores.
    "infra.provider.busy": "the host can't start a call, because the provider is busy with another",
    "infra.provider.declaration_mismatch": "the provider's declaration of its hooks differs from its manifest's",
    "infra.provider.environment_failed": "the provider's environment can't be made ready, so it isn't started",
    "infra.provider.exited": "the provider's process ended, or its connection closed, before the call finished",
    "infra.provider.inputs_unopened": "the call didn't open the provider's settings and manifest files through the step interface, so the provider isn't started",
    "infra.provider.manifest_changed": "a settings or manifest file differs from the one discovery validated, so the call is refused until a restart",
    "infra.provider.manifest_invalid": "a provider's manifest breaks the manifest schema, so the provider stays out of use",
    "infra.provider.out_dir_refused": "the folder that would hold a provider call's outDir lies outside the cache or inside the project, so no provider is started",
    "infra.provider.outside_root": "a provider's manifest lies outside the root it may be read from, so it isn't read or started",
    "infra.provider.output_invalid": "a provider's output, such as an artifact it lists, fails the host's checks",
    "infra.provider.platform_unsupported": "providers don't run natively on this platform, so none is started; the fix is the container",
    "infra.provider.protocol_version_unsupported": "the provider and the host have no protocol version in common",
    "infra.provider.protocol_violation": "a message of the provider breaks the protocol or its schema",
    "infra.provider.required_feature_missing": "the provider requires a protocol feature the host lacks",
    "infra.provider.spawn_failed": "the provider's process can't be started",
    "infra.provider.timeout": "the provider didn't answer in time",
    "infra.provider.unauthorized": "no runnable provider serves the hook, and a project's file names provider locations that stay unstarted",
    "provider.cli_access_mismatch": "a provider's cli entry declares an access other than the tool it was run under allows",
    "provider.cli_admin_shared_env": "an admin cli entry of a provider whose environment the host builds isn't run: environment-changing admin commands aren't supported yet",
    "provider.cli_name_taken": "two cli entries of one provider manifest share a name, so neither is mounted",
    "provider.cli_out_dir_kept": "part of a provider call's outDir couldn't be removed after the call, so it stays in the cache",
    "provider.external_missing": "the provider needs something outside it that is missing, and says how to fix it",
    "provider.freecad_unlisted": "the FreeCAD a provider runs under isn't known to be supported or deprecated, so its verdicts are UNKNOWN",
    "provider.hook_missing": "no provider declares the hook a call names, so its outcome is UNKNOWN",
    "provider.input_unsupported": "the provider can't process this input, so its outcome is UNKNOWN",
    "provider.internal_error": "the provider, or the host reading its message, failed unexpectedly",
    "provider.invalid_params": "the params of a request break the hook's schema",
    "provider.invalid_request": "the provider received a request that is not valid",
    "provider.message_too_large": "a message is over the limit of message bytes the connection agreed",
    "provider.name_collision": "two providers share a name, so the one of lower precedence, or every tied one, is refused",
    "provider.method_not_found": "the provider has no method of the name a request gives",
    "provider.not_initialized": "a request reached the provider before its initialize completed",
    "provider.parse_error": "the provider couldn't parse a message as JSON",
    "provider.protocol_version_unsupported": "the provider answered that it supports no protocol version the host offers",
    "provider.request_cancelled": "a request was cancelled before the provider answered it",
    "provider.required_feature_missing": "the provider answered that the host lacks a feature it requires",
    "provider.unavailable": "a resident provider crashed twice in the session, so its hooks are UNKNOWN",
    "provider.unselected": "no runnable provider serves the hook, and a provider that does isn't named in providers.select",
    # setup: project setup
    "setup.consent_missing": "setup changes nothing without consent to the plan",
    "setup.freecad_declined": "the FreeCAD download was declined, so what needs FreeCAD stays unavailable",
    "setup.no_main_line": "no main line is recorded, because the project isn't on a git branch",
    "setup.plan_changed": "the plan changed after it was reviewed, so no step ran",
    "setup.source_failed": "a step source, or the project folder, can't be resolved, so setup made no complete plan",
    "setup.step_failed": "a step of setup failed",
    # tool: the tool registry and the tool descriptors
    "tool.admin_name_is_mcp": "an admin command's name equals an MCP tool's",
    "tool.body_without_descriptor": "a tool body has no registry entry",
    "tool.contract_unavailable": "a contract that the tool registry names can't be read",
    "tool.entry_without_body": "a registry entry has no tool body",
    "tool.flag_unknown": "a descriptor names a flag that flags.yaml doesn't define",
    "tool.kernel_flag_missing": "a model.* descriptor doesn't carry the flag kernel-tools",
    "tool.key_field_missing": "a descriptor's idempotency key isn't a field of its input contract",
    "tool.name_duplicate": "two descriptors have the same name",
    "tool.not_built": "the tool isn't built yet",
    "tool.payload_missing": "a descriptor names no payload contract",
    "tool.read_class_not_none": "a read tool doesn't have the stage-gate class none",
    "tool.read_destructive": "a read tool is destructive",
    "tool.read_not_idempotent": "a read tool isn't idempotent",
    "tool.read_not_read_only": "a read tool isn't read-only",
    "tool.registry_invalid": "the tool registry is invalid and refuses to load",
    "tool.schema_contract_mismatch": "a bundled schema's header differs from its registry entry",
    "tool.schema_id_fragment": "a bundled schema's $id or file name holds a URI fragment",
    "tool.schema_id_mismatch": "a bundled schema's $id isn't the one its registry entry names",
    "tool.schema_missing": "a bundled schema is missing",
    "tool.schema_outside_package": "a bundled schema lies outside the installed package",
    "tool.schema_unreadable": "a bundled schema can't be read",
    "tool.schema_version_mismatch": "a bundled schema's x-version differs from its registry entry",
    "tool.write_read_only": "a write tool is read-only",
    "chain.audit.failed": "the audit step failed",
    "chain.provenance.failed": "the provenance step failed",
    "chain.result.already_cut": "a tool body returned a result that already carries the cut's marks, so the result is withheld",
    "chain.result.over_bound": "a result is over its size bound, so the fallback result stands",
    "chain.result.cut_failed": "the cut of a result to its size bound failed, so the call ends with an error and no part of the result",
    "chain.provenance.stamp_saved": "the provenance stamp doesn't fit the fallback result, so it stays in the saved result",
}

CODES: Mapping[str, str] = {**flow_findings.SUMMARIES, **_OWN}

# Registered codes with no emission site that names them. A constant of the chain's findings
# (`middleware/findings.py`) that spec 011 names, and nothing raises. The `provider.<name>` of a
# protocol error that arrives in a provider's reply: `provider_error_failure` takes the name from `data["code"]`, so
# no site names it. A code the kernel provider sets (`providers/kernel`, outside this package's scan), which reaches
# the host in a part's result, an inspection's output, a warning or a coverage reason; `test_codes.py` scans the
# provider for them. When one gets a site, take it out of this list.
UNEMITTED: frozenset[str] = frozenset(
    {
        "chain.audit.failed",
        "chain.provenance.failed",
        "kernel.agreement_unknown",
        "kernel.assembly_failed",
        "kernel.features_invalid",
        "kernel.font_outside_project",
        "kernel.font_refused",
        "kernel.font_unusable",
        "kernel.geometry_mismatch",
        "kernel.glb_disagrees",
        "kernel.glb_invalid",
        "kernel.input_missing",
        "kernel.input_too_large",
        "kernel.input_unreadable",
        "kernel.manufacture_failed",
        "kernel.manufacture_refused",
        "kernel.model_failed",
        "kernel.part_stopped",
        "kernel.part_unreached",
        "kernel.scratch_failed",
        "kernel.step_invalid",
        "kernel.worker_died",
        "provider.input_unsupported",
        "provider.invalid_request",
        "provider.method_not_found",
        "provider.not_initialized",
        "provider.parse_error",
        "provider.protocol_version_unsupported",
        "provider.required_feature_missing",
    }
)


class Emission(NamedTuple):
    """One code position of a source file: where it is, and the code there, or None when the code is computed."""

    path: Path
    line: int
    code: str | None


# The wrappers that derive a finding code from a protocol name, with whether the code is `infra.provider.<name>`.
_DERIVING: Mapping[str, bool] = {"host_failure": True, "provider_failure": False}

# The functions that take a finding's code as their first argument, wherever a module gets them from.
_EMITTERS: Mapping[str, int] = {"error": 0, "warning": 0, "info": 0}


def _is_text(annotation: ast.expr | None) -> bool:
    """Whether an annotation allows text: a `code` that is `int`, such as an exit code, is no finding code."""
    return annotation is None or "str" in ast.unparse(annotation)


def _parameter_index(function: ast.FunctionDef | ast.AsyncFunctionDef) -> int | None:
    """Where a call passes the `code` parameter of a function, or None when it has none or it isn't text."""
    params = [*function.args.posonlyargs, *function.args.args]
    names = [arg.arg for arg in params]
    if "code" not in names or not _is_text(params[names.index("code")].annotation):
        return None
    return names.index("code") - (1 if names[0] in {"self", "cls"} else 0)


def _field_index(cls: ast.ClassDef) -> int | None:
    """Where a call passes the `code` field of a dataclass or named tuple, or None when it has none."""
    fields = [
        node for node in cls.body if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
    ]
    names = [node.target.id for node in fields if isinstance(node.target, ast.Name)]
    if "code" not in names or not _is_text(fields[names.index("code")].annotation):
        return None
    return names.index("code")


def _init_index(cls: ast.ClassDef) -> int | None:
    """Where a call passes the `code` parameter of a class's `__init__`, or None."""
    for member in cls.body:
        if isinstance(member, ast.FunctionDef) and member.name == "__init__":
            return _parameter_index(member)
    return None


def _positions(tree: ast.Module) -> dict[str, int]:
    """The functions and classes of a module that take a `code`, with where a call passes it."""
    found: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            index = _parameter_index(node)
        elif isinstance(node, ast.ClassDef):
            index = _init_index(node)
            index = _field_index(node) if index is None else index
        else:
            continue
        if index is not None and index >= 0:
            found[node.name] = index
    return found


def _methods(tree: ast.Module) -> dict[str, int]:
    """The methods of a module's classes that take a `code`, with where a call passes it."""
    found: dict[str, int] = {}
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef):
            for member in cls.body:
                if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef):
                    index = _parameter_index(member)
                    if index is not None and index >= 0 and member.name != "__init__":
                        found[member.name] = index
    return found


def _defined(tree: ast.Module) -> set[str]:
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    }


def _constants(tree: ast.Module) -> dict[str, str]:
    """The module-level names that hold a string literal."""
    found: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            targets, value = node.targets, node.value.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.value, ast.Constant):
            targets, value = [node.target], node.value.value
        else:
            continue
        if isinstance(value, str):
            found.update({t.id: value for t in targets if isinstance(t, ast.Name)})
    return found


class _Module:
    """What one module can name: the constants and the code-taking functions it defines and imports, and the
    modules it imports."""

    def __init__(self, path: Path, dotted: str, tree: ast.Module) -> None:
        self.path = path
        self.dotted = dotted
        self.tree = tree
        self.constants = _constants(tree)
        self.positions = {name: index for name, index in _EMITTERS.items() if name not in _defined(tree)}
        self.positions.update(_positions(tree))
        self.modules: dict[str, _Module] = {}

    def _source(self, node: ast.ImportFrom) -> str:
        if node.level == 0:
            return node.module or ""
        package = self.dotted.split(".") if self.path.name == "__init__.py" else self.dotted.split(".")[:-1]
        base = package[: len(package) - (node.level - 1)]
        return ".".join([*base, *([node.module] if node.module else [])])

    def link(self, package: Mapping[str, _Module]) -> bool:
        """Take what the module's imports bring from the modules they name; whether that changed anything."""
        before = (len(self.constants), len(self.positions), len(self.modules))
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ImportFrom):
                self._take_from(node, package)
        return (len(self.constants), len(self.positions), len(self.modules)) != before

    def _take_from(self, node: ast.ImportFrom, package: Mapping[str, _Module]) -> None:
        source = self._source(node)
        for alias in node.names:
            name = alias.asname or alias.name
            if f"{source}.{alias.name}" in package:
                self.modules[name] = package[f"{source}.{alias.name}"]
            elif source in package:
                origin = package[source]
                if alias.name in origin.constants:
                    self.constants.setdefault(name, origin.constants[alias.name])
                if alias.name in origin.positions and name not in _defined(self.tree):
                    self.positions.setdefault(name, origin.positions[alias.name])


def _package(source: Path) -> dict[str, _Module]:
    """The modules of the `.py` files under `source`, except this module, by dotted name, with their imports linked."""
    package: dict[str, _Module] = {}
    for path in sorted(source.rglob("*.py")):
        if path == Path(__file__):
            continue
        parts = [source.name, *path.relative_to(source).with_suffix("").parts]
        dotted = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        package[dotted] = _Module(path, dotted, tree)
    # An import brings what its source has taken in turn, so link until nothing changes.
    while any([module.link(package) for module in package.values()]):
        pass
    return package


def _assigned(function: ast.AST) -> list[ast.expr]:
    """The values a function assigns to a local named `code`."""
    return [
        node.value
        for node in ast.walk(function)
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "code" for t in node.targets)
    ]


def _parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    args = function.args
    return {arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)}


def _own_code(node: ast.expr) -> bool:
    """Whether an expression reads the `code` an object already has: `.code`, `["code"]` or `getattr(x, "code")`."""
    if isinstance(node, ast.Attribute):
        return node.attr == "code"
    if isinstance(node, ast.Subscript):
        return isinstance(node.slice, ast.Constant) and node.slice.value == "code"
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr":
        return len(node.args) > 1 and isinstance(node.args[1], ast.Constant) and node.args[1].value == "code"
    return False


class _Walker(ast.NodeVisitor):
    """Finds the code positions of one module."""

    def __init__(self, module: _Module, methods: Mapping[str, set[int]]) -> None:
        self.module = module
        self.methods = methods
        self.found: list[Emission] = []
        self.stack: list[ast.AST] = []

    def _codes(self, node: ast.expr) -> list[str | None]:
        """The codes an expression in a code position stands for, with None for each part that is computed. A
        literal, a module-level name or `module.NAME` that holds one, and a choice between those are explicit. A
        `code` parameter, and the `code` an object already has, pass on a code that is checked where it is set. A
        local `code` stands for what the function assigns it. No code (None) is none."""
        match node:
            case ast.Constant(value=str() as text):
                return [text]
            case ast.Constant(value=None):
                return []
            case ast.Call(
                func=ast.Name(id="finding_code"), args=[name], keywords=[ast.keyword("infra", infra)]
            ):
                return self._derived(name, infra)
            case ast.Name(id="code"):
                return self._local_codes()
            case _ if _own_code(node):
                return []
            case ast.Name(id=name) if name in self.module.constants:
                return [self.module.constants[name]]
            case ast.Attribute(value=ast.Name(id=base), attr=name) if name in self._constants_of(base):
                return [self._constants_of(base)[name]]
            case ast.IfExp():
                return self._codes(node.body) + self._codes(node.orelse)
            case ast.BoolOp():
                return [code for value in node.values for code in self._codes(value)]
            case _:
                return [None]

    def _derived(self, name: ast.expr, infra: ast.expr) -> list[str | None]:
        """The codes `finding_code(name, infra=infra)` stands for: none for a parameter of the enclosing function, which
        passes on a name checked where the function is called, and a computed one unless `infra` is a literal."""
        function = next(
            (n for n in reversed(self.stack) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)), None
        )
        if isinstance(name, ast.Name) and function is not None and name.id in _parameters(function):
            return []
        if not (isinstance(infra, ast.Constant) and isinstance(infra.value, bool)):
            return [None]
        return [None if code is None else finding_code(code, infra=infra.value) for code in self._codes(name)]

    def _constants_of(self, alias: str) -> Mapping[str, str]:
        module = self.module.modules.get(alias)
        return module.constants if module else {}

    def _local_codes(self) -> list[str | None]:
        function = next(
            (n for n in reversed(self.stack) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)), None
        )
        if function is None:
            return [None]
        if "code" in _parameters(function):
            return []
        assigned = _assigned(function)
        return [code for value in assigned for code in self._codes(value)] if assigned else [None]

    def _take(self, node: ast.expr) -> None:
        for code in self._codes(node):
            self.found.append(Emission(self.module.path, node.lineno, code))

    def _indexes(self, func: ast.expr) -> set[int]:
        """Where a call of `func` passes a code, when it calls a function, class or method that takes one."""
        if isinstance(func, ast.Name):
            index = self.module.positions.get(func.id)
            return set() if index is None else {index}
        if isinstance(func, ast.IfExp):
            return self._indexes(func.body) | self._indexes(func.orelse)
        if isinstance(func, ast.Attribute):
            module = self.module.modules.get(func.value.id) if isinstance(func.value, ast.Name) else None
            if module is not None:
                index = module.positions.get(func.attr)
                return set() if index is None else {index}
            # A method of any object: what a class of the package takes under that name.
            return set(self.methods.get(func.attr, ()))
        return set()

    def _in_class(self) -> bool:
        return bool(self.stack) and isinstance(self.stack[-1], ast.ClassDef)

    def visit(self, node: ast.AST) -> None:
        scoped = isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda)
        if isinstance(node, ast.Assign | ast.AnnAssign) and self._in_class():
            self._take_class_code(node)
        if scoped:
            self.stack.append(node)
        super().visit(node)
        if scoped:
            self.stack.pop()

    def _take_doctor_fact(self, node: ast.Call) -> None:
        """A `DoctorFact` named by the literal `"code"` holds a code as its value."""
        func = node.func
        if (func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)) != "DoctorFact":
            return
        named = {keyword.arg: keyword.value for keyword in node.keywords}
        for index, field in enumerate(("name", "value")):
            if field not in named and index < len(node.args):
                named[field] = node.args[index]
        name = named.get("name")
        if isinstance(name, ast.Constant) and name.value == "code" and "value" in named:
            self._take(named["value"])

    def _take_derived(self, node: ast.Call) -> None:
        """The first argument of `host_failure` or `provider_failure` is a name that a code derives from."""
        func = node.func
        if isinstance(func, ast.Name) and func.id in _DERIVING and node.args:
            infra = ast.Constant(value=_DERIVING[func.id])
            for code in self._derived(node.args[0], infra):
                self.found.append(Emission(self.module.path, node.lineno, code))

    def visit_Call(self, node: ast.Call) -> None:
        self._take_doctor_fact(node)
        self._take_derived(node)
        for keyword in node.keywords:
            if keyword.arg == "code":
                self._take(keyword.value)
        for index in sorted(self._indexes(node.func)):
            if index < len(node.args):
                self._take(node.args[index])
        self.generic_visit(node)

    def _take_defaults(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """A default of a parameter named `code`."""
        args = node.args
        positional = [*args.posonlyargs, *args.args]
        pairs = [*zip(reversed(positional), reversed(args.defaults), strict=False)]
        pairs += [
            (arg, default) for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True) if default
        ]
        for arg, default in pairs:
            if arg.arg == "code" and _is_text(arg.annotation):
                self._take(default)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._take_defaults(node)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._take_defaults(node)
        self.generic_visit(node)

    def _take_class_code(self, node: ast.Assign | ast.AnnAssign) -> None:
        """The value a class body gives its `code`."""
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if node.value is not None and any(isinstance(t, ast.Name) and t.id == "code" for t in targets):
            self._take(node.value)

    def visit_Dict(self, node: ast.Dict) -> None:
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant) and key.value == "code":
                self._take(value)
        self.generic_visit(node)


def emissions(source: Path = Path(__file__).parent) -> list[Emission]:
    """Every code position of the `.py` files under `source`, except this module's: the `code` argument of a call
    to `error`, `warning`, `info` or a function or class that takes a `code`, a `code=` keyword, a value assigned
    to `code` in a class body and a `"code"` key of a dict."""
    found: list[Emission] = []
    package = _package(source)
    methods: dict[str, set[int]] = {}
    for module in package.values():
        for name, index in _methods(module.tree).items():
            methods.setdefault(name, set()).add(index)
    for module in package.values():
        walker = _Walker(module, methods)
        walker.visit(module.tree)
        found.extend(walker.found)
    return found


def used_codes(source: Path = Path(__file__).parent) -> set[str]:
    """Every code a `.py` file under `source` uses, except this module."""
    return {found.code for found in emissions(source) if found.code is not None}


def computed(source: Path = Path(__file__).parent) -> list[str]:
    """Where a code position holds a computed value, as `file:line` below `source`, in file and line order."""
    places = sorted(
        (found.path.relative_to(source).as_posix(), found.line)
        for found in emissions(source)
        if found.code is None
    )
    return [f"{path}:{line}" for path, line in places]


def unregistered(source: Path = Path(__file__).parent) -> list[str]:
    """The codes that `.py` files under `source` use and `CODES` doesn't hold, sorted: by default, this package."""
    return sorted(used_codes(source) - CODES.keys())


def main(argv: Sequence[str] = ()) -> None:
    """Print the registry, the unregistered codes and the computed code positions as JSON, for the docs site's
    generator. `--source DIR` scans DIR in place of this package, which the generator's own test uses."""
    args = list(argv)
    source = Path(args[args.index("--source") + 1]) if "--source" in args else Path(__file__).parent
    report = {"codes": CODES, "unregistered": unregistered(source), "computed": computed(source)}
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
