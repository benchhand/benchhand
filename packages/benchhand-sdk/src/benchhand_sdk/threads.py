# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The printed-thread helper, in the build123d environment only (spec 016, FR-048; CAD D-3, D-4, D-9, D-16).

``printed_thread`` builds one external thread: a core cylinder with a helical ridge fused to it, along +Z from the
origin. A printed thread needs a flank that prints: the included angle, the angle between the two flanks, comes from
the process profile and is at least 92 degrees, which keeps the flanks inside a 45-degree overhang limit, where a
fixed 90 would break the profile's own flank rule. The radial allowance, how far the printer's fit leaves the thread
inside its nominal diameter, comes from the per-printer calibration. The ridge is a triangle whose base is 0.8 of the
pitch and whose flanks make the included angle, so the major radius is ``diameter_mm / 2`` less the allowance.

The helper's inputs are finite numbers in millimetres and degrees, and every one is checked before any kernel call:

- the included angle of the profile, from 92 up to 180 degrees, excluded;
- the radial allowance of the calibration, 0 or more. A calibration with none is refused as missing;
- the diameter, the pitch and the length, each above 0, and a pitch and angle that leave a core;
- the expected volume change and its tolerance, in mm³, the tolerance above 0.

A missing calibration is ``sdk.thread_calibration_missing``, and any other bad value ``sdk.thread_input_invalid``.

The guard is always on, with no way to turn it off. It accepts the result only when it is one valid solid and its net
volume gain over the core, the ridge it added, lies within the tolerance of the expected volume change. A result with
another solid count, an invalid B-rep or another volume change raises ``sdk.thread_guard_failed`` and is never returned.
That holds when every input was valid: a thread that passes its inputs can still come out wrong.

Importing this module needs build123d. Under CadQuery it fails with a message that says so, because a threaded part
uses build123d (D-9).
"""

# build123d comes from the kernel environment the code runs in; the workspace one holds none.
# pyright: reportMissingImports=false

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

__kernels__ = ("build123d",)

try:
    from build123d import Align, Cylinder, Face, Helix, Location, Plane, Polyline, make_face, sweep
except ImportError as error:
    raise ImportError(
        "benchhand_sdk.threads needs build123d, and this environment has none: the printed-thread helper is in "
        "the build123d environment only, and a threaded part uses build123d, not CadQuery (FR-048)"
    ) from error

from .safe import safe_fuse, safe_intersect

__all__ = [
    "MIN_INCLUDED_ANGLE_DEG",
    "ThreadCalibration",
    "ThreadCalibrationMissingError",
    "ThreadError",
    "ThreadGuardError",
    "ThreadInputError",
    "ThreadProfile",
    "printed_thread",
]

MIN_INCLUDED_ANGLE_DEG = 92.0
"""The smallest included angle of a printed thread, at a 45-degree overhang limit (CAD D-3)."""
CALIBRATION_MISSING = "sdk.thread_calibration_missing"
INPUT_INVALID = "sdk.thread_input_invalid"
GUARD_FAILED = "sdk.thread_guard_failed"
BASE_PITCH_FRACTION = 0.8
"""The ridge's base width as a fraction of the pitch, so the turns never touch."""
OVERLAP_FRACTION = 0.1
"""How far the ridge reaches into the core, as a fraction of its height. Its flanks run on past the core's surface,
so the Boolean joins them across a face. A profile corner on that surface makes OCCT's fuse lose the core."""


class ThreadError(ValueError):
    """A refused thread: ``code`` is the finding's, and the message names the input or the check."""

    code = INPUT_INVALID


class ThreadInputError(ThreadError):
    """An input that isn't a finite number in its range: ``sdk.thread_input_invalid``."""

    code = INPUT_INVALID


class ThreadCalibrationMissingError(ThreadError):
    """No per-printer calibration, or one with no radial allowance: ``sdk.thread_calibration_missing``."""

    code = CALIBRATION_MISSING


class ThreadGuardError(ThreadError):
    """A result the always-on guard refused: ``sdk.thread_guard_failed``."""

    code = GUARD_FAILED


@dataclass(frozen=True)
class ThreadProfile:
    """What the thread takes from the process profile: its included angle in degrees."""

    included_angle_deg: float


@dataclass(frozen=True)
class ThreadCalibration:
    """What the thread takes from the per-printer calibration: the radial allowance in mm, or ``None`` when the
    printer has not been calibrated."""

    radial_allowance_mm: float | None


def _number(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise ThreadInputError(f"{name} must be a finite number, got {value!r}")
    return float(value)


def _above(name: str, value: Any, floor: float) -> float:
    number = _number(name, value)
    if number <= floor:
        raise ThreadInputError(f"{name} must be above {floor:g}, got {number:g}")
    return number


@dataclass(frozen=True)
class _Geometry:
    """The checked inputs, as the geometry reads them."""

    diameter: float
    pitch: float
    length: float
    angle: float
    allowance: float
    expected: float
    tolerance: float

    @property
    def base(self) -> float:
        return self.pitch * BASE_PITCH_FRACTION

    @property
    def height(self) -> float:
        return (self.base / 2) / math.tan(math.radians(self.angle / 2))

    @property
    def major(self) -> float:
        return self.diameter / 2 - self.allowance

    @property
    def root(self) -> float:
        return self.major - self.height


def _allowance(calibration: ThreadCalibration | None) -> float:
    if calibration is None or calibration.radial_allowance_mm is None:
        raise ThreadCalibrationMissingError(
            "the printer has no thread calibration: a printed thread needs its radial allowance"
        )
    allowance = _number("radial allowance", calibration.radial_allowance_mm)
    if allowance < 0:
        raise ThreadInputError(f"radial allowance must be 0 or more, got {allowance:g}")
    return allowance


def _angle(profile: ThreadProfile) -> float:
    angle = _number("included angle", profile.included_angle_deg)
    if not MIN_INCLUDED_ANGLE_DEG <= angle < 180:
        raise ThreadInputError(
            f"included angle must be at least {MIN_INCLUDED_ANGLE_DEG:g} and under 180 degrees, got {angle:g}"
        )
    return angle


def _checked(  # noqa: PLR0913 - the helper's own inputs, each keyword-only
    diameter_mm: float,
    pitch_mm: float,
    length_mm: float,
    *,
    profile: ThreadProfile,
    calibration: ThreadCalibration | None,
    expected_volume_change_mm3: float,
    tolerance_mm3: float,
) -> _Geometry:
    """Every input, checked, or the refusal that names it. No kernel call is made here."""
    allowance = _allowance(calibration)
    geometry = _Geometry(
        diameter=_above("diameter", diameter_mm, 0),
        pitch=_above("pitch", pitch_mm, 0),
        length=_above("length", length_mm, 0),
        angle=_angle(profile),
        allowance=allowance,
        expected=_number("expected volume change", expected_volume_change_mm3),
        tolerance=_above("tolerance", tolerance_mm3, 0),
    )
    if geometry.root <= geometry.height * OVERLAP_FRACTION:
        raise ThreadInputError(
            f"a pitch of {geometry.pitch:g} mm at {geometry.angle:g} degrees on a {geometry.diameter:g} mm "
            f"diameter with an allowance of {allowance:g} mm leaves no core"
        )
    return geometry


def _cylinder(radius: float, length: float, z: float) -> Any:
    """A cylinder of ``radius`` along +Z, from ``z`` for ``length``."""
    return Cylinder(radius, length, align=(Align.CENTER, Align.CENTER, Align.MIN)).moved(Location((0, 0, z)))


def _ridge(geometry: _Geometry) -> Any:
    """The helical ridge, one pitch longer than the thread at each end."""
    pitch, base, major, root, height = (
        geometry.pitch,
        geometry.base,
        geometry.major,
        geometry.root,
        geometry.height,
    )
    sunk = height * OVERLAP_FRACTION
    half = (base / 2) * (height + sunk) / height
    start = -pitch
    helix = Helix(pitch, geometry.length + 2 * pitch, root, center=(0, 0, start))
    corners = [(root - sunk, start - half), (major, start), (root - sunk, start + half)]
    profile: Face = make_face(Polyline(*corners, close=True).moved(Plane.XZ.location))
    return sweep(profile, path=helix, is_frenet=True)


def _rod(geometry: _Geometry) -> Any:
    """The threaded rod: the ridge fused to a core that is as long, then both clipped to the thread's length. The core
    and the ridge run past the length, so no end face of the one lies in the plane of the other's: OCCT's fuse loses
    the core, or makes an invalid solid, when they do."""
    pitch, length = geometry.pitch, geometry.length
    long_rod = safe_fuse(_cylinder(geometry.root, length + 2 * pitch, -pitch), _ridge(geometry))
    return safe_intersect(long_rod, _cylinder(geometry.major + 1, length, 0))


def _guard(result: Any, core_volume: float, geometry: _Geometry) -> None:
    """The always-on guard: one valid solid, whose net volume change is the expected one, within the tolerance."""
    solids = len(result.solids())
    if solids != 1:
        raise ThreadGuardError(f"the thread came out with {solids} solids, not one; it was not accepted")
    if not result.is_valid:
        raise ThreadGuardError("the thread is not a valid solid; it was not accepted")
    change = result.volume - core_volume
    if abs(change - geometry.expected) > geometry.tolerance:
        raise ThreadGuardError(
            f"the thread changes the volume by {change:.4f} mm3, not the expected {geometry.expected:g} mm3 "
            f"within {geometry.tolerance:g} mm3; it was not accepted"
        )


def printed_thread(  # noqa: PLR0913 - the helper's own inputs, each keyword-only after the three sizes
    diameter_mm: float,
    pitch_mm: float,
    length_mm: float,
    *,
    profile: ThreadProfile,
    calibration: ThreadCalibration | None,
    expected_volume_change_mm3: float,
    tolerance_mm3: float,
) -> Any:
    """A printed external thread of ``diameter_mm`` and ``pitch_mm`` over ``length_mm``, along +Z from the origin.

    The included angle comes from ``profile`` and the radial allowance from ``calibration``. ``expected_volume_change_mm3``
    is the volume the ridge adds to the core, and ``tolerance_mm3`` how far the result may be from it. Raises a
    :class:`ThreadError` for a bad input before any kernel call, or when the guard refuses the result."""
    geometry = _checked(
        diameter_mm,
        pitch_mm,
        length_mm,
        profile=profile,
        calibration=calibration,
        expected_volume_change_mm3=expected_volume_change_mm3,
        tolerance_mm3=tolerance_mm3,
    )
    result = _rod(geometry)
    _guard(result, _cylinder(geometry.root, geometry.length, 0).volume, geometry)
    return result
