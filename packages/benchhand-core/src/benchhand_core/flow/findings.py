# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The catalogue of the flow engine's finding codes (spec 001; ADR-0017).

Each `flow.*` code is defined here and only here: a module that raises one imports its constant. An entry in
`SUMMARIES` is the code's fixed one-line text, a plain string literal that quotes no record value, host path, CEL
literal, engine text or raw OS error text (spec 001, findings rules). A call site may word its own message more
specifically, but it interpolates only a position (a line, a column, an index or a count) or a value from a closed
set the code defines, such as an enum member or a commitment kind; `tests/flow/test_findings_catalogue.py` holds
that line.

The summaries are provisional until the owner's copy review (bead `bhn-dktw`).
"""

from __future__ import annotations

from collections.abc import Mapping

__all__ = ["SUMMARIES", "summary"]

# flow/loader.py
NOT_YAML = "flow.load.not_yaml"
DUPLICATE_KEY = "flow.load.duplicate_key"
CONTRACT = "flow.load.contract"
DUPLICATE_GATE = "flow.load.duplicate_gate"
UNDECLARED_GATE = "flow.load.undeclared_gate"
UNKNOWN_SLOT = "flow.load.unknown_slot"
RESERVED_ROOT = "flow.load.reserved_root"
EXPRESSION = "flow.load.expression_invalid"
NOT_BOOLEAN = "flow.load.expression_not_bool"
CEL_UNAVAILABLE = "flow.load.cel_unavailable"
LOAD_FIDELITY_NONE = "flow.load.fidelity_none"
BUNDLE_UNVERIFIED = "flow.load.bundle_unverified"
PHASE_MISSING_STAGE = "flow.load.phase_missing_stage"
PHASE_REPEATED_STAGE = "flow.load.phase_repeated_stage"
OPTIONAL_PHASE_STAGES = "flow.load.optional_phase_stages"
COMMITMENTS_MISSING = "flow.load.commitments_missing"
COMMITMENT_MOVED = "flow.load.commitment_moved"
COMMITMENT_UNDECLARED_GATE = "flow.load.commitment_undeclared_gate"
COMMITMENT_NOT_ASKING = "flow.load.commitment_not_asking"
ASKS_USER_MISSING = "flow.load.asks_user_missing"
SWEEP_RULE_MISSING = "flow.load.sweep_rule_missing"
FREEZE_EDGE_STAGED = "flow.load.freeze_edge_staged"
ROUTE_ACTIVITY_UNDECLARED = "flow.load.route_activity_undeclared"
FULL_SWEEP_REMAPPED = "flow.load.full_sweep_remapped"
COMMITMENT_UNBOUND = "flow.load.commitment_unbound"
COMMITMENT_KIND = "flow.load.commitment_kind"
CHECK_UNKNOWN = "flow.load.check_unknown"
CHECK_EVIDENCE_REMAPPED = "flow.load.check_evidence_remapped"
CONTRIBUTION_LAST_CHOICE = "flow.load.contribution_last_choice"
CONTRIBUTION_UNDECLARED_GATE = "flow.load.contribution_undeclared_gate"
CONTRIBUTION_NO_STEP = "flow.load.contribution_no_step"

# flow/loader.py, for flow.toml
DUPLICATE_STAGE = "flow.load.duplicate_stage"
TRANSITION_UNKNOWN_STAGE = "flow.load.transition_unknown_stage"
TRANSITIONS_WITHOUT_STAGES = "flow.load.transitions_without_stages"
RULE_FILE_MISSING = "flow.load.rule_file_missing"

# flow/limits.py
LIMIT_EXCEEDED = "flow.load.limit_exceeded"
TOO_MANY_ISSUES = "flow.load.too_many_issues"
ALIAS_NOT_ALLOWED = "flow.load.alias_not_allowed"

# flow/merge.py
FIDELITY_OUT_OF_RANGE = "flow.merge.fidelity_out_of_range"
MERGE_FIDELITY_NONE = "flow.merge.fidelity_none"
OUTPUT_TYPE = "flow.merge.output_type"
NO_VALUE = "flow.merge.no_value"

# flow/migration.py, flow/migration_surface.py, tools/flow_migrate.py
SECTION_NOT_AVAILABLE = "flow.migration.not_available"
PREVIEW_CHANGED = "flow.migration.preview_changed"
OTHER_PROFILE = "flow.migration.other_profile"
OTHER_PROJECT = "flow.migration.other_project"
MOVED = "flow.migration.moved"
TRACE_UNGATED = "flow.migration.trace_ungated"
INVALID_RESULT = "flow.migration.invalid_result"
PROFILE_UNAVAILABLE = "flow.migration.profile_unavailable"
NO_PROJECT = "flow.migration.no_project"

# flow/boundary.py
CONFLICT = "flow.write.conflict"
MIGRATED_GATE = "flow.write.migrated_gate"
KIND_CHANGED = "flow.write.kind_changed"

# flow/decisions.py
UNKNOWN_DECISION = "flow.decision.unknown"
READ_BACK = "flow.decision.read_back"

# flow/decision_request.py
TRANSITION_TARGET_AMBIGUOUS = "flow.transition.target_ambiguous"

# flow/transition.py
STAGE_UNAPPROVED = "flow.stage.unapproved"
REFRESH_FAILED = "flow.transition.refresh_failed"
VOID_UNRECORDED = "flow.transition.void_unrecorded"
VOID_NOT_ACTIVE = "flow.transition.void_not_active"
RECHECK_INCOMPLETE = "flow.transition.recheck_incomplete"

# flow/files.py
OUTSIDE_ROOT = "flow.file.outside_root"
NOT_REGULAR = "flow.file.not_regular"

# flow/records.py
UNVALIDATED = "flow.record.unvalidated"

# flow/policy.py
POLICY_UNDECLARED_GATE = "flow.policy.undeclared_gate"
OVERRIDE_UNDECLARED_GATE = "flow.policy.override_undeclared_gate"
KEY_GATE_AUTO = "flow.policy.key_gate_auto"
RELAXATION_UNCITED = "flow.policy.relaxation_uncited"
RELAXATION_NOT_APPROVING = "flow.policy.relaxation_not_approving"
POLICY_UNREADABLE = "flow.policy.unreadable"

# flow/invariant.py
FACTS_ABSENT = "flow.invariant.facts_absent"
VERSION_UNSEALED = "flow.invariant.version_unsealed"
CHECK_FAILED = "flow.invariant.check_failed"
CHECK_MISSING = "flow.invariant.check_missing"
CASE_MISSING = "flow.invariant.case_missing"
CHECK_UNBOUND = "flow.invariant.check_unbound"
CHECK_SEAL_UNVERIFIED = "flow.invariant.check_seal_unverified"
CHECK_INCOMPLETE = "flow.invariant.check_incomplete"
RESULT_NOT_PASSED = "flow.invariant.result_not_passed"
OUTPUT_UNSEALED = "flow.invariant.output_unsealed"

# flow/obligations.py
OBLIGATION_FAILED = "flow.obligation.failed"
OBLIGATION_UNRESOLVED = "flow.obligation.unresolved"
OBLIGATION_NOT_ASSESSED = "flow.obligation.not_assessed"
OBLIGATION_ACCEPTED_NOT_VERIFIED = "flow.obligation.accepted_not_verified"
OBLIGATION_OUT_OF_SCOPE = "flow.obligation.out_of_scope"
OBLIGATION_NOT_DUE = "flow.obligation.not_due"
OBLIGATION_CONCEPT_OVERLAY = "flow.obligation.concept_overlay"
OBLIGATION_ACCEPTANCE_REFUSED = "flow.obligation.acceptance_refused"

# flow/advisory.py, project/stage_moves.py: the advisory flow engine (design-v8.7 §5 Flow graph)
CONDITION_UNMET = "flow.condition_unmet"
NO_TRANSITION = "flow.no_transition"
REASON_MISSING = "flow.reason_missing"
NOT_EARLIER = "flow.not_earlier"

# Every value is a plain string literal, never an f-string, a concatenation or a call.
SUMMARIES: Mapping[str, str] = {
    NOT_YAML: "the file can't be read as YAML",
    DUPLICATE_KEY: "a mapping of the file gives the same key twice",
    CONTRACT: "a value of the file breaks its contract",
    DUPLICATE_GATE: "two gates have the same id",
    UNDECLARED_GATE: "an edge names a gate the flow doesn't declare",
    UNKNOWN_SLOT: "no slot of the flow takes an expression here",
    RESERVED_ROOT: "a rule list of the flow is in the folder reserved for policy providers",
    EXPRESSION: "an expression doesn't check",
    NOT_BOOLEAN: "an expression doesn't give bool",
    CEL_UNAVAILABLE: "no CEL checker is available, so the flow's expressions can't be checked",
    LOAD_FIDELITY_NONE: "a fidelity output is the no-match value only a contributed list may give",
    BUNDLE_UNVERIFIED: "a rule list has no bundle that the host verified for its file and bytes",
    PHASE_MISSING_STAGE: "a stage sits in no phase",
    PHASE_REPEATED_STAGE: "a stage sits in more than one phase",
    OPTIONAL_PHASE_STAGES: "an optional phase lists a stage",
    COMMITMENTS_MISSING: "a flow with phases names no gate for its commitments",
    COMMITMENT_MOVED: "a commitment is on another gate than its own",
    COMMITMENT_UNDECLARED_GATE: "a commitment names a gate the flow doesn't declare",
    COMMITMENT_NOT_ASKING: "a commitment gate's human step doesn't ask the user",
    ASKS_USER_MISSING: "a human step of a flow with phases doesn't say whether it asks the user",
    SWEEP_RULE_MISSING: "a staged gate's human step doesn't read the full sweep's unproved intervals",
    FREEZE_EDGE_STAGED: "the design freeze edge goes through a staged gate, and only a single human gate may guard it",
    ROUTE_ACTIVITY_UNDECLARED: "a finding route names a stage or a role the flow doesn't declare",
    FULL_SWEEP_REMAPPED: "the full sweep's evidence isn't its pinned bundle identity",
    COMMITMENT_UNBOUND: "a commitment's gate doesn't guard the transition the commitment protects",
    COMMITMENT_KIND: "a commitment's gate is of another kind than the commitment needs",
    CHECK_UNKNOWN: "a check_evidence key is no pinned check id",
    CHECK_EVIDENCE_REMAPPED: "a check's evidence isn't its pinned bundle identity",
    CONTRIBUTION_LAST_CHOICE: "the last choice of a contributed rule list isn't its no-match value",
    CONTRIBUTION_UNDECLARED_GATE: "a contribution gives requirements for a gate the flow doesn't declare",
    CONTRIBUTION_NO_STEP: "a contribution gives requirements for a step its gate doesn't have",
    DUPLICATE_STAGE: "two stages have the same id",
    TRANSITION_UNKNOWN_STAGE: "a transition names a stage the flow doesn't declare",
    TRANSITIONS_WITHOUT_STAGES: "a flow gives transitions but no stages of its own",
    RULE_FILE_MISSING: "a rule list's file doesn't exist",
    LIMIT_EXCEEDED: "the file is over a size or depth bound, so it isn't parsed",
    TOO_MANY_ISSUES: "more issues were found than one load reports",
    ALIAS_NOT_ALLOWED: "the file uses an alias to a collection, so it isn't parsed",
    FIDELITY_OUT_OF_RANGE: "a fidelity list gave a value that isn't a fidelity",
    MERGE_FIDELITY_NONE: "a fidelity list gave the reserved no-match value where a fidelity is needed",
    OUTPUT_TYPE: "a rule list gave a value that isn't its kind's type",
    NO_VALUE: "a rule list or a gate requirement gave no usable value",
    SECTION_NOT_AVAILABLE: "a section of the migration preview isn't available yet",
    PREVIEW_CHANGED: "the record changed after the preview",
    OTHER_PROFILE: "the record runs under a flow profile the migration doesn't move from",
    OTHER_PROJECT: "the preview is of another project",
    MOVED: "the project folder was replaced while the call read it",
    TRACE_UNGATED: "a decision's prototype gate is on an edge the hybrid profile puts no gate on",
    INVALID_RESULT: "the migrated record would break a record rule",
    PROFILE_UNAVAILABLE: "the hybrid profile can't be loaded here",
    NO_PROJECT: "the call names no project",
    CONFLICT: "a file changed or conflicts with the flow write",
    MIGRATED_GATE: "only record migrate writes a migrated_gate trace",
    UNKNOWN_DECISION: "no decision file holds the id the call names",
    READ_BACK: "a decision update was committed, but the file read back after it differs from what it wrote",
    TRANSITION_TARGET_AMBIGUOUS: "a provisional request without `to` matches a recorded step and another candidate",
    KIND_CHANGED: "a decision update changes the decision's kind",
    STAGE_UNAPPROVED: "the stage is past a gate that no decision approves",
    REFRESH_FAILED: "the selection refresh stopped after the advance was committed, which stands",
    VOID_UNRECORDED: "a pending VOID the engine can't record holds its gate, or this step would hide it, so it is refused",
    VOID_NOT_ACTIVE: "a VOID names a version its gate's active decision is not on, so it withdraws nothing",
    RECHECK_INCOMPLETE: "the latest comparison couldn't read every input, so a gate over its window doesn't pass",
    OUTSIDE_ROOT: "a path leaves its root or passes through a symbolic link",
    NOT_REGULAR: "a path names something other than a regular file",
    UNVALIDATED: "the record can't be validated, so no evaluation reads it",
    POLICY_UNDECLARED_GATE: "the policy names a gate the flow doesn't declare",
    OVERRIDE_UNDECLARED_GATE: "the test-only mode override names a gate the flow doesn't declare",
    KEY_GATE_AUTO: "a commitment gate always needs the user, so its mode can't be auto",
    RELAXATION_UNCITED: "a mode other than ask needs the decision that records the relaxation",
    RELAXATION_NOT_APPROVING: "a relaxation cites a decision that doesn't approve, so the gate's mode stays as without it",
    POLICY_UNREADABLE: "the policy file can't be read, so no policy is taken in its place",
    FACTS_ABSENT: "the expected checks of the version weren't derived",
    VERSION_UNSEALED: "the version isn't sealed",
    CHECK_FAILED: "an expected check has a failed result on the version",
    CHECK_MISSING: "an expected check has no result on the version",
    CASE_MISSING: "an applicable analysis case has no bundle of its expected check",
    CHECK_UNBOUND: "a bundle of an expected check isn't bound to the version's manifest",
    CHECK_SEAL_UNVERIFIED: "a bundle of an expected check has a seal that doesn't verify",
    CHECK_INCOMPLETE: "a bundle of an expected check lacks an outcome for an expected obligation",
    RESULT_NOT_PASSED: "an applicable result of an expected check isn't a pass or an accepted unknown",
    OUTPUT_UNSEALED: "an applicable output isn't sealed in the version",
    OBLIGATION_FAILED: "an obligation failed, so the gate doesn't pass",
    OBLIGATION_UNRESOLVED: "an obligation is unknown, stale or planned, so the gate doesn't pass",
    OBLIGATION_NOT_ASSESSED: "an obligation is not assessed; it is open and never a pass",
    OBLIGATION_ACCEPTED_NOT_VERIFIED: "an unknown obligation is accepted, not verified; it still reads unknown",
    OBLIGATION_OUT_OF_SCOPE: "an obligation is out of scope for the service class, so it blocks no gate",
    OBLIGATION_NOT_DUE: "an obligation isn't due at this gate's stage, so this gate doesn't judge it",
    OBLIGATION_CONCEPT_OVERLAY: "an obligation rests on a concept overlay, which is no record geometry",
    OBLIGATION_ACCEPTANCE_REFUSED: "an accepted-not-verified row covers an obligation that doesn't read unknown",
    CONDITION_UNMET: "a condition of a transition out of the current stage fails or is unknown; it only warns",
    NO_TRANSITION: "no transition out of the current stage leads to the stage asked for",
    REASON_MISSING: "a loop back needs a reason that isn't blank",
    NOT_EARLIER: "a loop back goes only to a stage earlier in the flow than the current one",
}


def summary(code: str) -> str:
    """The fixed one-line text of the catalogued `code`."""
    return SUMMARIES[code]
