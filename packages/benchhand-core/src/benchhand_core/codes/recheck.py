# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of recheck: the recheck of a record against its stamp.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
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
}
