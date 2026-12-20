# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The opt-in guard of ``safe_cut`` and ``safe_fuse`` (spec 016, FR-045; RULE-43).

A guard is off unless the caller passes it, so an unguarded call keeps the generic contract of FR-044: the volume
bounds alone. The caller declares what it expects of the edit, and a result that breaks it is refused with a finding
that names the broken condition:

- ``single_solid`` (``safe_fuse`` only): the result holds exactly one solid, so a tool that stays a second solid is
  refused;
- ``require_change``: the result's volume differs from the source's by more than :func:`volume_slack`, so a silent
  no-op is refused;
- ``expected_net_mm3`` with ``tolerance_mm3``: the net change lies within the tolerance of the expected value. The net
  is the source's volume less the result's for a cut (the removal) and the result's less the source's for a fuse
  (the gain), so a correct edit has a positive expectation.

The conditions are checked in that order and the first that breaks is reported. The numbers are mm^3 of occupied
volume (overlapping members count once).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from numbers import Real

from ._occ import volume_slack

__all__ = ["Guard", "mm3"]


def mm3(volume: float) -> str:
    """A volume as a refusal states it: six significant digits, a half rounded away from zero, once the float noise
    past the twelfth digit is dropped, so 1.0156249999999998 reads 1.01563."""
    cleaned = Decimal(f"{volume:.12g}")
    if not cleaned:
        return "0"
    step = Decimal(1).scaleb(cleaned.adjusted() - 5)
    return f"{cleaned.quantize(step, rounding=ROUND_HALF_UP).normalize():f}"


def _number(name: str, value: object) -> None:
    """Refuse a ``value`` that is no number (a bool is none), naming the argument."""
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} must be a number of mm^3, got {value!r}")


@dataclass(frozen=True)
class Guard:
    """What the caller expects of one edit. Every field off or ``None`` is no guard at all."""

    single_solid: bool = False
    require_change: bool = False
    expected_net_mm3: float | None = None
    tolerance_mm3: float | None = None

    def __post_init__(self) -> None:
        for name in ("single_solid", "require_change"):
            value = getattr(self, name)
            if not isinstance(value, bool):
                raise ValueError(f"{name} must be True or False, got {value!r}")
        expected, tolerance = self.expected_net_mm3, self.tolerance_mm3
        if (expected is None) != (tolerance is None):
            raise ValueError("expected_net_mm3 and tolerance_mm3 go together: pass both or neither")
        if expected is not None and tolerance is not None:
            _number("expected_net_mm3", expected)
            _number("tolerance_mm3", tolerance)
            if not math.isfinite(expected):
                raise ValueError(f"expected_net_mm3 must be a finite number of mm^3, got {expected!r}")
            if not (math.isfinite(tolerance) and tolerance > 0):
                raise ValueError(f"tolerance_mm3 must be a finite number of mm^3 above 0, got {tolerance!r}")

    def broken(self, edit: str, *, solids: int, source: float, result: float) -> str | None:
        """The finding for the first broken condition, or ``None`` when the result meets the guard. ``source`` and
        ``result`` are the occupied volumes of the source and of the result; a cut's net is the removal, a fuse's
        the gain."""
        net = source - result if edit == "safe_cut" else result - source
        name = f"{edit} guard"
        if self.single_solid and solids != 1:
            return f"{name} single_solid failed: the result holds {solids} solids, not one"
        if self.require_change and abs(result - source) <= volume_slack(source, result):
            return (
                f"{name} require_change failed: the result's volume {mm3(result)} mm^3 is the source's "
                f"{mm3(source)} mm^3, so the edit changed nothing"
            )
        expected, tolerance = self.expected_net_mm3, self.tolerance_mm3
        if expected is not None and tolerance is not None and abs(net - expected) > tolerance:
            kind = "removal" if edit == "safe_cut" else "gain"
            return (
                f"{name} expected_net_mm3 failed: the net {kind} {mm3(net)} mm^3 is not within "
                f"{mm3(tolerance)} mm^3 of the expected {mm3(expected)} mm^3"
            )
        return None
