# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of profile: recording and checking the project profile."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "profile.answer_conflict": "a project-start question is both answered and accepted as its default",
    "profile.answer_missing": "a project-start question is neither answered nor accepted as its default",
    "profile.conflict": "the project profile turns a check off or light that the record needs, or contradicts it",
    "profile.decision_missing": "the project profile cites no decision",
    "profile.decision_stale": "the project profile no longer holds the answers its cited decision approved",
    "profile.default_changed": "a profile field marked as its accepted default holds another value",
    "profile.layout_unsupported": "product.yaml has a layout the profile can't be recorded into as text",
    "profile.missing": "the product records no project profile: the project-start questions are unanswered",
    "profile.not_asked": "a project-start question that applies to the product has no asked entry",
    "profile.option_skipped": "an answer is given for a question that doesn't apply to the product",
    "profile.storage_superseded": "the product holds a legacy storage yes or no and no storage.sealed_binaries",
    "profile.supersede_unsupported": (
        "the decision a profile recording replaces has front matter it can't mark superseded as text"
    ),
}
