# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of selection: the selection of a design choice.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "selection.assessment_stale": "the recorded selection assessment isn't of the current inputs",
    "selection.choice_eliminated": "the recorded final choice is eliminated by a mandatory constraint",
    "selection.confirm_ineligible": "a confirmation names a candidate that isn't final under its part, or whose recommendation is conditional",
    "selection.confirm_stale": "a confirmation's reviewed report isn't the report of the current record",
    "selection.occurrence_unresolved": "a selection names an occurrence that doesn't resolve",
    "selection.refresh_conflict": "the selection or its inputs changed since a refresh was planned, so nothing was written",
}
