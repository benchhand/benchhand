# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The fillet rule: ``fillet_edge`` rounds one edge, and a refusal costs a functional edge its build and a
cosmetic edge its radius (spec 016, FR-047).

A *functional* edge, one the part needs, has the one radius it was given, however many ``retries`` are passed. When
the kernel refuses it, the kernel's failure is raised as it is, so the build fails with a finding and the model is left
as it was. A *cosmetic* edge, ``functional=False``, may take a smaller radius: ``retries`` halvings after the
requested radius, each tried in turn. A round made smaller than requested logs a warning with the radius it got. A
cosmetic edge that every attempt refuses is logged and left sharp, and the shape comes back unchanged.
``min_radius`` declares the smallest radius the design permits a cosmetic edge: the halving stops above it, its last
try is the minimum itself, and none goes below it.

Only the kernel's own refusal counts as a refusal: OCCT's ``StdFail_NotDone``, which CadQuery raises, or the
``ValueError`` that build123d raises from it. Any other exception, such as a wrong call, passes through at once. Every warning goes to the ``benchhand_sdk.fillets`` logger, which
:func:`benchhand_sdk.warnings.carry_warnings` carries into the part's result (FR-046).
"""

# OCP comes from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

import logging
import math
from typing import Any

__all__ = ["fillet_edge"]

LOG = logging.getLogger("benchhand_sdk.fillets")


def _is_not_done(error: BaseException) -> bool:
    """Whether ``error`` is OCCT's ``StdFail_NotDone``, found by name first so that no kernel is imported for a
    caller that has none."""
    if type(error).__name__ == "StdFail_NotDone":
        return True
    try:
        from OCP.StdFail import StdFail_NotDone
    except ImportError:
        return False
    return isinstance(error, StdFail_NotDone)


def _is_refusal(error: BaseException) -> bool:
    """Whether the kernel refused the fillet: OCCT's ``StdFail_NotDone`` itself, as CadQuery raises it, or a
    ``ValueError`` that has it as its cause, as build123d 0.13 raises it ("Failed creating a fillet with radius of
    ...")."""
    if _is_not_done(error):
        return True
    cause = error.__cause__
    return isinstance(error, ValueError) and cause is not None and _is_not_done(cause)


def _radii(radius: float, min_radius: float | None, retries: int) -> list[float]:
    """The radii a cosmetic edge tries, largest first.

    With no range it halves ``retries`` times. With ``min_radius`` the halving stops above it and the last retry is
    the minimum itself, tried once, so no radius inside the range is skipped and none outside it is tried."""
    if min_radius is None:
        return [radius / 2**attempt for attempt in range(retries + 1)]
    radii = [radius]
    for attempt in range(1, retries + 1):
        halved = radius / 2**attempt
        if attempt == retries or halved <= min_radius:
            break
        radii.append(halved)
    if retries and min_radius < radius:
        radii.append(min_radius)
    return radii


def _refuse_non_number(name: str, value: object) -> None:
    """Refuse ``value`` unless it is an ``int`` or a ``float``: a ``bool``, a string or any other type, named by the
    argument it came in."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"fillet {name} must be an int or a float, got {type(value).__name__}")


def _refuse_bad_arguments(radius: float, min_radius: float | None, retries: int, functional: bool) -> None:
    _refuse_non_number("radius", radius)
    if min_radius is not None:
        _refuse_non_number("min_radius", min_radius)
    if not math.isfinite(radius) or radius <= 0:
        raise ValueError("fillet radius must be finite and positive")
    if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
        raise ValueError("fillet retries must be a non-negative integer")
    if min_radius is not None and not (math.isfinite(min_radius) and 0 < min_radius <= radius):
        raise ValueError("fillet min_radius must be finite, positive and no larger than the radius")
    if functional and min_radius is not None:
        raise ValueError("a functional fillet has its one radius, so it takes no min_radius")


def fillet_edge(  # noqa: PLR0913 - the shape, the edge, the radius and the rule's four keyword-only options
    shape: Any,
    edge: Any,
    radius: float,
    *,
    functional: bool = False,
    min_radius: float | None = None,
    retries: int = 2,
    name: str = "edge",
) -> Any:
    """``shape`` with ``edge`` rounded by ``radius`` mm, through ``shape.fillet(radius, [edge])``.

    A functional edge that the kernel refuses re-raises the kernel failure. A cosmetic one is retried at smaller
    radii (see the module) and, when every attempt fails, is logged as skipped and ``shape`` is returned itself.
    ``name`` names the edge in the warnings. A bad radius, ``retries`` or ``min_radius`` is a ``ValueError`` that names
    it, before the kernel is called: its type first (an ``int`` or a ``float``, never a ``bool``), then its value."""
    _refuse_bad_arguments(radius, min_radius, retries, functional)
    candidates = [radius] if functional else _radii(radius, min_radius, retries)
    last_error: Exception | None = None
    for candidate in candidates:
        try:
            result = shape.fillet(candidate, [edge])
        except Exception as error:
            if not _is_refusal(error):
                raise
            last_error = error
            continue
        if candidate != radius:
            LOG.warning(
                "%s filleted at %.6g mm, not the requested %.6g mm, after the kernel refused larger radii",
                name,
                candidate,
                radius,
            )
        return result
    if functional and last_error is not None:
        raise last_error
    LOG.warning(
        "skipped non-functional fillet on %s after %d attempts (requested radius %.6g mm)",
        name,
        len(candidates),
        radius,
    )
    return shape
