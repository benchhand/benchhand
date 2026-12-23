# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The K model of a ``cad-app/unfold`` request: a scalar, a table of K by r/t, or DIN 6935.

The input holds exactly one of ``kFactor``, ``kTable`` and ``kStandard``; a schema that drops unknown properties
can't say so, so it is checked here. flatmat takes all three (``flatmat.bendmodel``): a table is interpolated
between rows and clamped outside them with a ``K_EXTRAPOLATED`` warning, and DIN 6935's ``k`` is halved to K, with a
``K_OUTSIDE_STANDARD`` warning at r/t of 0.65 or less. Both warnings reach the output, which makes the call
``unknown``: a K the model had to guess isn't a pass.
"""

from __future__ import annotations

from typing import Any

from flatmat.bendmodel import KDin6935, KTable

from benchhand_sheet_flatmat.refusals import invalid

K_FIELDS = ("kFactor", "kTable", "kStandard")
TABLE_NAME = "K"
"""flatmat words its warning ``r/t=... outside the <name> table``."""


def k_model(request: dict[str, Any]) -> Any:
    """The K model ``request`` names, flatmat's own: a float, a ``KTable`` or ``KDin6935``. Refused with ``invalid-params`` when it names none or more
    than one, or a table whose rows don't ascend strictly."""
    given = [name for name in K_FIELDS if name in request]
    if len(given) != 1:
        raise invalid(f"the input must give exactly one of {', '.join(K_FIELDS)}; it gives {len(given)}")
    if "kFactor" in request:
        return float(request["kFactor"])
    if "kTable" in request:
        return _table(request["kTable"])
    return KDin6935()


def _table(rows: list[dict[str, float]]) -> KTable:
    ratios = [row["rOverT"] for row in rows]
    if any(later <= earlier for earlier, later in zip(ratios, ratios[1:], strict=False)):
        raise invalid("the input's kTable rows must ascend strictly by rOverT")
    return KTable(tuple(ratios), tuple(row["k"] for row in rows), TABLE_NAME)
