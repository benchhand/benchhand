# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of decisions: the decision files under decisions/ (design/decisions/ on the old layout) and the
approvals they record."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "decision.approval_missing": "a decision states, or a write requests, accepted or rejected without the required user approval, or a call names no by and no configured or git name fills it",
    "decision.approval_stale": "an accepted or rejected decision's approval names another digest or status than the file, so it reads as proposed",
    "decision.duplicate": "two decision files have the same id",
    "decision.file_name": "a decision file isn't named DR-###-<slug>.md, with the slug lowercase words joined by -",
    "decision.id_changed": "a decision's front matter names another id than its file name, and a decision's id never changes",
    "decision.id_taken": "a file took the number given to a new decision before its install, so nothing was installed",
    "decision.no_project": "a decision tool was called with no open project, so there is no decisions/ folder",
    "decision.numbers_exhausted": "decisions/ holds DR-999, so no number is left for a new decision",
    "decision.outcome_unknown": "a kill hid whether a decision write was installed, so a retry of its op_id is refused rather than run again",
    "decision.reference": "a decision reference names no decision, itself, or a value that isn't a decision id",
    "decision.review_unsaved": "a reviewer's verdict names a version this project saved no mainline tag of, or a version_commit other than the commit that version's tag names, so nothing was written",
    "decision.stale": "an approval names a digest that isn't the decision's content as it reads now",
    "decision.unread": "an approval over MCP names a digest that no record.read reply delivered to this session with the decision's whole text, so the decision wasn't read through it",
}
