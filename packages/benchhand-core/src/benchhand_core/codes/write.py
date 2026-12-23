# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of write: one-path writes and their slots (design-v8.7 §5, One-path writes and Write plans)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "write.conflict": "a path a write replaces holds bytes other than the ones the caller read, so they stay in place and nothing moves",
    "write.cross_device": "a path a write replaces is on another file system than .benchhand/, so it can't be moved aside and nothing moves",
    "write.goal_kept": "the file system has no no-replace rename, so a write installed its file by a hard link and keeps the file's other name under .benchhand/recovered/",
    "write.record_invalid": "benchhand's record of an interrupted write, a plan.json or a slot record, can't be read, so nothing was changed",
    "write.recovered": "an editor wrote through a file it held open while benchhand replaced it, and those bytes are kept in a slot under .benchhand/recovered/",
}
