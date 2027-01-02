# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of check: the check registry (design-v8.7 section 2; the flow loader names a check list entry that isn't in it, and a save an applicable check the lists leave out)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "check.unknown_id": "a check list of flow.toml names no check of the registry",
    "check.unlisted": "a save's flow.toml lists leave out a check the record's parts, joints or assembly make applicable, so it reads unknown with check.excluded; the warning names each check with the list to add it to",
}
