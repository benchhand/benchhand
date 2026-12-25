# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of record.write_exploration: the writes of explorations/EX-nnn-<slug>/ (M6.10b). The codes the
writes share with the save's exploration checks, such as the sketch codes, are the save checks' (save_checks.py)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "exploration.fate_missing": "a new round leaves a concept of the previous round open, as the call gives it no fate",
    "exploration.fate_unknown": "a fate names no concept the previous round left open, or names one twice",
    "exploration.id_taken": "a folder took the number given to a new exploration before its install, so nothing was installed",
    "exploration.numbers_exhausted": "explorations/ holds EX-999, so no number is left for a new exploration",
    "exploration.outcome_unknown": "a kill hid whether an exploration write was installed, so a retry of its op_id is refused rather than run again",
    "exploration.reference": "a write names an exploration that no folder or more than one folder holds, or a round it doesn't have",
    "exploration.round_closed": "a round update names a round that a later round follows, and only the latest round is updated",
    "exploration.rounds_exhausted": "the exploration holds round 99, so no round can follow",
    "exploration.sketch_concept": "a sketch import names a concept the round doesn't have, or a concept twice",
    "exploration.sketch_name": "a sketch import's concept makes a file name too long to stage, so nothing is written",
}
