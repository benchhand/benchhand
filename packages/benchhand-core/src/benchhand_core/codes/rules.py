# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of rules: the rules.compile tool (spec 009, FR-043).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "rules.compile.kind_unknown": "a rule list's file name isn't one of the four rule-list kinds, so no compile can say its kind",
    "rules.compile.list_unstampable": "a rule list resolves to a path the provenance stamp can't carry, so it isn't compiled",
    "rules.compile.manifest_unreported": "a scope's profile manifest lies under no root of the call, so its lists aren't compiled",
    "rules.compile.no_lists": "the root holds no rule list, so nothing was compiled",
    "rules.compile.not_policy_provider": "the root of a rules compile lies in the installed packages, outside benchhand's shipped rule lists and the folder of every policy provider discovered, so nothing is written",
    "rules.compile.provider_unreported": "a file the provider discovery of a rules compile read lies under no root of the call, so the stamp can't name what authorized the write, and nothing is written",
    "rules.compile.provider_unstampable": "a file the provider discovery of a rules compile read lies at a path the stamp can't carry, so the stamp can't name what authorized the write, and nothing is written",
    "rules.compile.root_invalid": "the root of a rules compile isn't a directory under rules/, benchhand's shipped rule lists or a policy provider's folder",
}
