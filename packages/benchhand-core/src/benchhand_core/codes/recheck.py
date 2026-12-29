# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of recheck: the recheck of a record against its stamp.

The stamp and its verify went with ``recheck/`` (design-v8.7 §14, M5.7c), and their codes with them. What is left is
the change-impact comparison's code, which ``record/impact/`` emits until slice M5.7e removes it.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "recheck.comparison_incomplete": "a comparison could not read a path, so the stages it affects need a recheck",
}
