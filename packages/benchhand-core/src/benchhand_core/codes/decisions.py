# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of decisions: the decision files under design/decisions/ and the approvals they record."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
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
}
