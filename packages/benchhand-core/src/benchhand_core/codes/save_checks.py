# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of save checks: schema, references and assembly_lint over a project's files (design-v8.7 §2, M2.7),
assembly_operations over its assembly steps (M4.8), and assembly_order over their order and access (M4.9); the exploration
checks inside schema and references (M6.10a)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "assembly.depth": "a subassembly nests more than three levels below the top assembly, by parent or by an occurrence that places it",
    "assembly.input_invalid": "the assembly isn't readable or breaks its contract, so its structure isn't linted",
    "assembly.occurrence_id_implicit": "an occurrence's id is its own part number in lower case, which is the id of that part's implicit occurrence, so the build refuses it",
    "assembly.reference_unknown": "an assembly entry names a part or a subassembly that the project doesn't hold",
    "assembly.split_suggested": "an assembly file holds more than 40 occurrences",
    "exploration.carry_missing": "a carried concept isn't in the next numbered round, by its id or in a concept's from",
    "exploration.choice_unapproved": "a concept is chosen in a round whose decision isn't accepted with a valid approval, so it reads as recommended",
    "exploration.chosen_without_decision": "a concept is chosen in a round that names no decision",
    "exploration.date_order": "a round is dated before the previous round",
    "exploration.decision_missing": "a round names a decision that no file of decisions/ holds",
    "exploration.duplicate_id": "a round holds a criterion id or a concept id twice, so what names it is ambiguous",
    "exploration.folder_linked": "explorations/ or a folder of it is a link, so what it holds isn't read through it",
    "exploration.folder_name": "an exploration's folder isn't named EX-nnn-<slug> with the id its exploration.toml holds",
    "exploration.from_missing": "a concept grows from a concept that no concept of its round or an earlier one is",
    "exploration.merge_target": "a merged concept names a concept that isn't in its round or the next numbered one",
    "exploration.requirement_missing": "a round's criterion names a requirement that requirements.toml doesn't hold",
    "exploration.round_number": "a round's number differs from its file name's, its file isn't named round-NN.toml, or a round number is skipped",
    "exploration.round_open": "a round that a later round follows still holds an open concept",
    "exploration.score_criterion": "a concept's score names a criterion its round doesn't have",
    "exploration.score_range": "a concept's score is above its exploration's scale",
    "exploration.sketch_missing": "a concept's sketch isn't in its exploration's folder, or can't be read",
    "exploration.sketch_outside": "a concept's sketch is a link or lies below one, so it may lead outside its exploration's folder",
    "exploration.sketch_too_large": "a concept's sketch is past the 2 MiB limit of one sketch",
    "exploration.sketch_type": "a concept's sketch isn't a PNG, JPEG or WebP image by its bytes",
    "interface.end_unknown": "an interface end names no part of the project and no occurrence of one",
    "joint.mount_not_fixed": "a joint that isn't fixed declares a mount",
    "joint.mount_point_missing": "a joint's mount names no point",
    "operation.fields": "an assembly step breaks its kind's field rules: a field it needs is missing, one it can't carry is there, or a value has the wrong shape",
    "operation.input_invalid": "the assembly isn't one readable document, so its operations aren't judged",
    "operation.part_unread": "an assembly step's part has a part.toml that states no supply of make, buy or existing, so whether it is existing isn't known",
    "operation.placements_unknown": "an assembly step names a part number, an @ and an occurrence id, or a unit, bare or at one placement, whose instances can't be counted, since a container on its way to the top names no subassembly, so whether the step's build holds it once isn't known",
    "operation.reference_ambiguous": "an assembly step names a part number, an @ and an occurrence id, or a bare unit that its build holds more than once as the assembly expands (within one instance of a sub-build's unit for that sub-build's steps), so which instance it acts on isn't known",
    "operation.reference_unknown": "an assembly step's part, receiver or closed part names no occurrence of a part, or no subassembly, of the project, or a unit it installs names no instance in the step's own build: a bare unit sits only in another build, or a unit@placement names no occurrence that places that unit in the step's own build",
    "operation.role_unknown": "a place step without retained_by places a part whose role isn't known, since the assembly or a part record it names doesn't load",
    "operation.unit_not_installing": "an assembly step of a kind that installs no unit names a sub-build's unit as its part",
    "order.input_invalid": "the assembly or a part record it places doesn't load, or it can't be expanded, so the order of its steps isn't judged",
    "order.steps_unread": "the assembly's steps can't be read as one sequence: a step breaks its kind's rules, or an operation isn't an array of tables",
    "order.undecided": "the declared sequence doesn't decide a step or the product: a reference names no one occurrence, a hold's time isn't known, a place's retained_by is an open fact, or a fact it needs is open",
    "parameters.bad_range": "a parameter's min is above its max",
    "parameters.out_of_range": "a parameter's value is above its max or below its min",
    "parameters.unrepresentable": "a parameter's value, min or max is a number that no float holds, so its range isn't checked",
    "part.designation_ineligible": "a bought part's designation names no commodity item: no part standard, a feature standard alone, a size that doesn't fit, or no length",
    "part.input_unknown": "a part binds a model parameter to an input that benchhand.toml's [build.inputs] doesn't hold",
    "part.load_case_duplicate": "a part holds two [[load_case]] tables with the same id, so the subject <PN>/<id> of their checks is ambiguous",
    "part.material_unknown": "a part names a material that materials.toml doesn't hold",
    "part.sourcing_missing": "a bought part has no manufacturer with an mpn and no eligible designation, and states no sourcing",
    "part.sourcing_unresolved": "a bought part states that it isn't orderable yet, or is ordered to a drawing that it lacks",
    "references.input_invalid": "a file that the references check reads breaks its contract, so what it names isn't checked",
    "requirement.bound_one_sided": "a requirement's lower limit is on a quantity that its check reports only as an upper bound",
    "requirement.check_mismatch": "a requirement's verified_by names a check that doesn't establish the requirement's quantity",
    "requirement.check_unknown": "a requirement's verified_by names a check with no declared quantity",
    "requirement.field_not_check": "a requirement's verified_by names topopt, a topology field, which is a suggestion to model from and never a check",
    "requirement.no_limit": "a requirement measures a scalar quantity and states no limit to judge it by",
    "requirement.suggestion_not_check": "a requirement's verified_by names the infill suggestion, which is a hint for the person who slices and never a check",
    "requirement.unit_mismatch": "a requirement's limit is in a unit of another dimension than its quantity",
}
