# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of rules: the rules.compile tool (spec 009, FR-043).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "rules.compile.kind_unknown": "a rule list's file name isn't one of the four rule-list kinds, so no compile can say its kind",
    "rules.compile.manifest_unreported": "a scope's profile manifest lies under no root of the call, so its lists aren't compiled",
    "rules.compile.no_lists": "the root holds no rule list, so nothing was compiled",
    "rules.compile.root_invalid": "the root of a rules compile isn't a directory under design/rules/, the package or the provider",
}
