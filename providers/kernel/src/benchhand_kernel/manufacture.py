# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's manufacturing state (spec 016, FR-026; ``contracts/record/part.tsp`` ``manufacture``; prototype
``cadmodel.manufacture``).

A part whose record declares a manufacturing state that differs from the installed one, such as a strap printed flat
and installed bent, is built twice: ``build`` gives the installed shape, and the ``build_manufacture`` hook that
``model.py`` declares gives the manufactured one. The request carries the declaration, the state's name and its
volume tolerance, so:

- a hook with no declaration, or a declaration with no callable hook, refuses the part with
  ``kernel.manufacture_refused`` before the hook or a kernel call runs;
- a declaration with no tolerance never arrives: the contract requires one, and the provider refuses the request as
  ``invalid-params`` before any worker starts;
- the hook's own shape is checked with OCCT's ``BRepCheck_Analyzer`` before it is written: OCCT's STEP reader can
  heal an invalid solid, such as an extruded bow tie, so the read-back alone would pass it. The part fails with
  ``kernel.manufacture_failed`` when that shape is invalid;
- the manufactured shape is then written as its own STEP file and read back, and the part fails with
  ``kernel.manufacture_failed`` when the read-back is invalid, holds no solid or another number of solids than
  the installed one, or when its volume differs from the installed volume by more than the tolerance allows:
  ``max(rel * installed, absMm3)``.

The hook gets the same parameters as ``build``, the pinned font among them (``benchhand_kernel.fonts``)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import ModuleType
from typing import Any

from benchhand_kernel import step

HOOK = "build_manufacture"
CODE_REFUSED = "kernel.manufacture_refused"
CODE_FAILED = "kernel.manufacture_failed"


class ManufactureRefused(Exception):
    """A declaration and a model that don't agree, or a request with no place for the state's file."""

    code = CODE_REFUSED


class ManufactureFailed(Exception):
    """A manufactured state the record can't credit."""

    code = CODE_FAILED


def hook_for(
    module: ModuleType, declared: Mapping[str, Any] | None, destination: str | None
) -> Callable[..., Any] | None:
    """The ``build_manufacture`` hook to run, or None when the record declares no different state. ``ManufactureRefused``
    when a hook has no declaration, a declaration has no callable hook, or the request names no file for the state."""
    present = hasattr(module, HOOK)
    name = module.__file__
    if declared is None:
        if present:
            raise ManufactureRefused(
                f"{name} defines {HOOK}, but the record declares no different manufacturing state"
            )
        return None
    hook = getattr(module, HOOK, None)
    if not present:
        raise ManufactureRefused(
            f"{name} defines no {HOOK}, which the record's {declared['state']!r} state needs"
        )
    if not callable(hook):
        raise ManufactureRefused(f"{name}: {HOOK} is not callable")
    if not destination:
        raise ManufactureRefused(f"the request names no file for the {declared['state']!r} state")
    return hook


def allowed_mm3(tolerance: Mapping[str, Any], installed_mm3: float) -> float:
    """The most the manufactured volume may differ from the installed volume: the relative tolerance of the installed
    volume, or the absolute floor, whichever is larger."""
    return max(float(tolerance.get("rel", 0.0)) * abs(installed_mm3), float(tolerance.get("absMm3", 0.0)))


def check_made(state: str, shape: Any) -> None:
    """``ManufactureFailed`` when the hook's own ``shape`` of the manufactured ``state`` fails OCCT's
    ``BRepCheck_Analyzer``, before its STEP export can heal it."""
    if not step.is_valid(shape):
        raise ManufactureFailed(
            f"identity: the {state!r} state's own shape is invalid (BRepCheck), before its STEP export"
        )


def check_state(
    state: str, installed: step.ReadBack, made: step.ReadBack, tolerance: Mapping[str, Any]
) -> None:
    """``ManufactureFailed`` unless the ``made`` read-back of the manufactured ``state`` is a valid shape with the
    installed part's solids and a volume within ``tolerance`` of its volume (FR-026)."""
    if made.solids < 1:
        raise ManufactureFailed(f"identity: the {state!r} state holds no solid")
    if not made.valid:
        raise ManufactureFailed(f"identity: the {state!r} state reads back as an invalid shape (BRepCheck)")
    if made.solids != installed.solids:
        raise ManufactureFailed(
            f"identity: same_solids: the {state!r} state has {made.solids} solids, the installed state has {installed.solids}"
        )
    difference = abs(made.volume_mm3 - installed.volume_mm3)
    allowed = allowed_mm3(tolerance, installed.volume_mm3)
    if difference > allowed:
        raise ManufactureFailed(
            f"identity: volume_within_tolerance: the {state!r} state's volume differs from the installed state's "
            f"by {difference:.6g} mm3, over the {allowed:.6g} mm3 allowed"
        )
