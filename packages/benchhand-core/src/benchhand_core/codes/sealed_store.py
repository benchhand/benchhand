# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of storage that the kept storage helpers emit: the project and store locks, and the no-replace
rename. The sealed project store's own codes (bundle, objects, staging, state, version) went with it (M5.7 slice (f)).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "storage.busy": "another step holds the project lock",
    "storage.publish_unsupported": "the file system has no no-replace rename, so a file wasn't published",
}
