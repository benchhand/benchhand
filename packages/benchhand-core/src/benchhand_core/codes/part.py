# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of part: the part records under design/parts/."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "part.directory_mismatch": "a part's directory name doesn't match its part number",
    "part.duplicate": "two parts have the same part number",
}
