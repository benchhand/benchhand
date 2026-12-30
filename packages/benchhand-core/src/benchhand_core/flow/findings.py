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
CONTRACT = "flow.load.contract"
EXPRESSION = "flow.load.expression_invalid"
NOT_BOOLEAN = "flow.load.expression_not_bool"
CEL_UNAVAILABLE = "flow.load.cel_unavailable"

# flow/loader.py, for flow.toml
DUPLICATE_STAGE = "flow.load.duplicate_stage"
TRANSITION_UNKNOWN_STAGE = "flow.load.transition_unknown_stage"
TRANSITIONS_WITHOUT_STAGES = "flow.load.transitions_without_stages"
RULE_FILE_MISSING = "flow.load.rule_file_missing"

# flow/limits.py
LIMIT_EXCEEDED = "flow.load.limit_exceeded"
TOO_MANY_ISSUES = "flow.load.too_many_issues"

# flow/merge.py

# flow/migration.py, flow/migration_surface.py, tools/flow_migrate.py
NO_PROJECT = "flow.migration.no_project"

# flow/boundary.py
CONFLICT = "flow.write.conflict"

# flow/decisions.py

# flow/decision_request.py

# flow/transition.py

# flow/files.py
OUTSIDE_ROOT = "flow.file.outside_root"
NOT_REGULAR = "flow.file.not_regular"

# flow/records.py
UNVALIDATED = "flow.record.unvalidated"

# flow/policy.py

# flow/invariant.py

# flow/obligations.py

# flow/advisory.py, project/stage_moves.py: the advisory flow engine (design-v8.7 §5 Flow graph)
CONDITION_UNMET = "flow.condition_unmet"
NO_TRANSITION = "flow.no_transition"
REASON_MISSING = "flow.reason_missing"
NOT_EARLIER = "flow.not_earlier"

# Every value is a plain string literal, never an f-string, a concatenation or a call.
SUMMARIES: Mapping[str, str] = {
    CONTRACT: "a value of the file breaks its contract",
    EXPRESSION: "an expression doesn't check",
    NOT_BOOLEAN: "an expression doesn't give bool",
    CEL_UNAVAILABLE: "no CEL checker is available, so the flow's expressions can't be checked",
    DUPLICATE_STAGE: "two stages have the same id",
    TRANSITION_UNKNOWN_STAGE: "a transition names a stage the flow doesn't declare",
    TRANSITIONS_WITHOUT_STAGES: "a flow gives transitions but no stages of its own",
    RULE_FILE_MISSING: "a rule list's file doesn't exist",
    LIMIT_EXCEEDED: "the file is over a size or depth bound, so it isn't parsed",
    TOO_MANY_ISSUES: "more issues were found than one load reports",
    NO_PROJECT: "the call names no project",
    CONFLICT: "a file changed or conflicts with the flow write",
    OUTSIDE_ROOT: "a path leaves its root or passes through a symbolic link",
    NOT_REGULAR: "a path names something other than a regular file",
    UNVALIDATED: "the record can't be validated, so no evaluation reads it",
    CONDITION_UNMET: "a condition of a transition out of the current stage fails or is unknown; it only warns",
    NO_TRANSITION: "no transition out of the current stage leads to the stage asked for",
    REASON_MISSING: "a loop back needs a reason that isn't blank",
    NOT_EARLIER: "a loop back goes only to a stage earlier in the flow than the current one",
}


def summary(code: str) -> str:
    """The fixed one-line text of the catalogued `code`."""
    return SUMMARIES[code]
