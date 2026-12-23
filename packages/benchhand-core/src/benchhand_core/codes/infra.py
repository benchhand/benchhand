# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of infra: a tool that benchhand needs but can't trust or run.

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "infra.celcheck.missing": "no trusted compile tool: the distribution isn't installed and no development build is selected",
    "infra.celcheck.version": "the compile tool isn't a checker of record for the list's scope",
}
