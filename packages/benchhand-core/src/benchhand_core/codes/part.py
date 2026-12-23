# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of part: the part records under design/parts/."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "part.dimension_source_missing": "a part's fidelity needs a source for its dimensions, and has none",
    "part.directory_mismatch": "a part's directory name doesn't match its part number",
    "part.duplicate": "two parts have the same part number",
    "part.envelope_missing": "a part's fidelity needs an envelope, and has none",
    "part.fidelity_envelope": "a part's declared envelope doesn't fit its fidelity",
    "part.parameter_not_integer": "an integer parameter's default, min or max is not a whole number",
    "part.parameter_out_of_range": "a design parameter's default lies outside its min to max",
    "part.parameter_range_reversed": "a design parameter's min is above its max",
    "part.print_modifier_duplicate": "two modifier regions of an FDM operation's print settings share an id",
    "part.print_setting_out_of_range": "an FDM print setting's infill percentage lies outside 0 to 100 percent",
    "part.step_changed": "a part's STEP file changed since its fidelity was recorded",
    "part.step_missing": "a part's fidelity needs a STEP file, and the part has none",
    "part.support_on_cosmetic_face": "an approved pose's support contact lies on a cosmetic face that no trade-off names",
    "part.tradeoff_dangling": "a support trade-off names no cosmetic surface of the part, or no contact region on it",
    "part.tradeoff_duplicate": "two support trade-offs of an operation name one surface and one contact region",
}
