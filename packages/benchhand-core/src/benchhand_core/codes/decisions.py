# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of decisions: the decision files under decisions/ (design/decisions/ on the old layout) and the
approvals they record."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "decision.approval_missing": "an accepted or rejected status, or a gate decision, has no approval of the user's where one is needed",
    "decision.approval_stale": "an accepted or rejected decision's approval names another digest or status than the file, so it reads as proposed",
    "decision.duplicate": "two decision files have the same id",
    "decision.file_name": "a decision file isn't named DR-###-<slug>.md, with the slug lowercase words joined by -",
    "decision.id_changed": "a decision's front matter names another id than its file name, and a decision's id never changes",
    "decision.id_mismatch": "the id in a decision's front matter doesn't match its file name",
    "decision.id_taken": "a file took the number given to a new decision before its install, so nothing was installed",
    "decision.ids_exhausted": "no free decision id is left to number a new decision",
    "decision.intervals_version": "a decision accepts intervals of a decision on another version",
    "decision.key_gate_auto": "a gate that needs a person, design freeze or release, is recorded through channel auto",
    "decision.migrated_gate": "a save adds, changes or removes a migrated_gate trace, which only the migration writes",
    "decision.no_project": "a decision tool was called with no open project, so there is no decisions/ folder",
    "decision.not_approving": "a decision, an anchor, a selection or a verification row cites a decision that doesn't approve",
    "decision.numbers_exhausted": "decisions/ holds DR-999, so no number is left for a new decision",
    "decision.outcome_unknown": "a kill hid whether a decision write was installed, so a retry of its op_id is refused rather than run again",
    "decision.policy_scope": "a change of design/policy.yaml has no decision that names it",
    "decision.recheck_exclusive": "a recheck decision carries accepts, confirms or migrated_gate, and it is audit only",
    "decision.reference": "a decision reference names no decision, itself, or a value that isn't a decision id",
    "decision.stale": "an approval names a digest that isn't the decision's content as it reads now",
    "decision.void_auto": "a void carries an approval through channel auto",
}
