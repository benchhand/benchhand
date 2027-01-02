# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The numbers a ``joint_sweep`` request may hold: the one admission rule the kernel's sweep
(``benchhand_kernel.sweep``) refuses a whole request by, and the core's result cache
(``benchhand_core.kernel.sweep_cache``) reads before it offers a reused side, so a request the kernel would refuse
is never answered from the cache (#1917 review).

It is a rule of the kernel's admission, not of the wire: the contract bounds none of these numbers. A request whose
occurrence placements, or whose joints' ``axis``, ``origin``, ``range`` or ``nominal``, hold a number beyond
``MAX_MAGNITUDE`` in magnitude is refused whole."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any, Final

__all__ = ["MAX_MAGNITUDE", "beyond", "why_refused"]

MAX_MAGNITUDE: Final = 1e6
"""The largest magnitude, in mm or deg, of a number of a placement or of a joint's ``axis``, ``origin``, ``nominal``
or ``range`` that a sweep admits. A float's spacing there is about 1e-10, many orders under the 1/64 mm or deg a
sweep resolves."""


def beyond(values: Iterable[float], what: str) -> str | None:
    """Why ``values`` are refused, naming ``what`` holds them, when a number is beyond ``MAX_MAGNITUDE`` in magnitude
    or isn't a number the comparison reads (NaN); None when every one is admitted."""
    if all(abs(each) <= MAX_MAGNITUDE for each in values):
        return None
    return f"{what} holds a number beyond {MAX_MAGNITUDE:g} in magnitude, the most a sweep admits"


def why_refused(request: Any) -> str | None:
    """Why the kernel refuses ``request``, a ``joint_sweep`` input, whole, as its first number past the rule gives
    it; None when it admits every number."""
    checked: list[tuple[Sequence[float], str]] = [
        (each.placement, f"the placement of {each.occurrence}") for each in request.occurrences
    ]
    for each in request.joints:
        checked.extend(
            (getattr(each, name), f"the {name} of joint {each.joint}") for name in ("axis", "origin", "range")
        )
        checked.append(((each.nominal,), f"the nominal of joint {each.joint}"))
    return next((why for values, what in checked if (why := beyond(values, what)) is not None), None)
