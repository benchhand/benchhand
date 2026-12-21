# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The printed-thread helper (spec 016, FR-048; analyze, security review S6, task review T6).

The helper exists in the build123d environment only. Its cases run there: ``just kernel-test build123d --
packages/benchhand-sdk/tests/test_threads.py``. Under CadQuery, and in the workspace environment, which holds no
kernel, the one case that runs shows the helper is absent and says why.

Every thread below is a 10 mm thread of 1.5 mm pitch and 12 mm length on a printer calibrated to a 0.2 mm radial
allowance, at the profile's 92 degrees unless said otherwise. Its ridge adds 77.1289 mm³ to its core, which Pappus's
theorem gives as the area of the ridge's triangle, 0.8 x 1.5 x 0.5794 / 2, times the path of its centroid.
"""

# build123d comes from the kernel environment the code runs in; the workspace one holds none.
# The helper's names exist only where build123d does, and the tests that use them run only there.
# pyright: reportMissingImports=false, reportPossiblyUnboundVariable=false

from __future__ import annotations

import importlib
import importlib.util
import inspect
from typing import Any

import pytest

HAS_BUILD123D = importlib.util.find_spec("build123d") is not None
needs_build123d = pytest.mark.skipif(
    not HAS_BUILD123D, reason="the thread helper is in the build123d environment only"
)

GAIN = 77.1289
"""The volume the 92 degree ridge adds to the core at a 0.2 mm allowance, in mm³."""


@pytest.mark.skipif(HAS_BUILD123D, reason="build123d is here, so the helper is too")
def test_the_helper_is_absent_without_build123d_and_the_error_says_why() -> None:
    with pytest.raises(ImportError) as caught:
        importlib.import_module("benchhand_sdk.threads")
    assert str(caught.value) == (
        "benchhand_sdk.threads needs build123d, and this environment has none: the printed-thread helper is in the "
        "build123d environment only, and a threaded part uses build123d, not CadQuery (FR-048)"
    )


if HAS_BUILD123D:
    from benchhand_sdk import threads
    from benchhand_sdk.threads import (
        ThreadCalibration,
        ThreadCalibrationMissingError,
        ThreadError,
        ThreadGuardError,
        ThreadInputError,
        ThreadProfile,
        printed_thread,
    )

    def thread(angle: Any = 92.0, allowance: Any = 0.2, **changes: Any) -> Any:
        """The 10 mm thread, with its profile's ``angle``, its calibration's ``allowance`` (``"none"`` for no
        calibration at all, ``None`` for one with no allowance) and ``changes`` to its other keyword inputs."""
        inputs: dict[str, Any] = {
            "profile": ThreadProfile(angle),
            "calibration": None if allowance == "none" else ThreadCalibration(allowance),
            "expected_volume_change_mm3": GAIN,
            "tolerance_mm3": 0.01,
        }
        return printed_thread(10.0, 1.5, 12.0, **{**inputs, **changes})


@needs_build123d
def test_a_calibrated_thread_builds_one_valid_solid() -> None:
    part = thread()
    assert len(part.solids()) == 1
    assert part.is_valid
    assert part.volume == pytest.approx(748.6764, abs=1e-3)
    box = part.bounding_box()
    assert (box.min.Z, box.max.Z) == (pytest.approx(0.0, abs=1e-6), pytest.approx(12.0, abs=1e-6))
    assert box.max.X == pytest.approx(4.8, abs=1e-3)


@needs_build123d
@pytest.mark.parametrize("allowance", ["none", None])
def test_a_missing_calibration_is_refused_before_the_kernel(
    allowance: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def kernel(*_: Any, **__: Any) -> Any:
        raise AssertionError("a kernel call was made")

    for name in ("_rod", "_cylinder", "_ridge", "safe_fuse", "safe_intersect"):
        monkeypatch.setattr(threads, name, kernel)
    with pytest.raises(ThreadCalibrationMissingError) as caught:
        thread(allowance=allowance)
    assert caught.value.code == "sdk.thread_calibration_missing"
    assert (
        str(caught.value)
        == "the printer has no thread calibration: a printed thread needs its radial allowance"
    )


@needs_build123d
@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"allowance": -0.1}, "radial allowance must be 0 or more, got -0.1"),
        (
            {"allowance": float("nan")},
            "radial allowance must be a finite number, got nan",
        ),
        (
            {"allowance": float("inf")},
            "radial allowance must be a finite number, got inf",
        ),
        ({"allowance": "0.2"}, "radial allowance must be a finite number, got '0.2'"),
        ({"allowance": True}, "radial allowance must be a finite number, got True"),
        ({"tolerance_mm3": 0.0}, "tolerance must be above 0, got 0"),
        ({"tolerance_mm3": -1.0}, "tolerance must be above 0, got -1"),
        ({"tolerance_mm3": float("nan")}, "tolerance must be a finite number, got nan"),
        (
            {"expected_volume_change_mm3": float("inf")},
            "expected volume change must be a finite number, got inf",
        ),
        ({"expected_volume_change_mm3": None}, "expected volume change must be a finite number, got None"),
        (
            {"angle": 91.99},
            "included angle must be at least 92 and under 180 degrees, got 91.99",
        ),
        (
            {"angle": 90.0},
            "included angle must be at least 92 and under 180 degrees, got 90",
        ),
        (
            {"angle": 180.0},
            "included angle must be at least 92 and under 180 degrees, got 180",
        ),
        ({"angle": float("nan")}, "included angle must be a finite number, got nan"),
    ],
)
def test_a_non_finite_or_negative_input_is_refused(
    changes: dict[str, Any], message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threads, "_rod", lambda *_: pytest.fail("a kernel call was made"))
    with pytest.raises(ThreadInputError) as caught:
        thread(**changes)
    assert caught.value.code == "sdk.thread_input_invalid"
    assert str(caught.value) == message


@needs_build123d
@pytest.mark.parametrize(
    ("sizes", "message"),
    [
        ((0.0, 1.5, 12.0), "diameter must be above 0, got 0"),
        ((10.0, -1.5, 12.0), "pitch must be above 0, got -1.5"),
        ((10.0, 1.5, float("nan")), "length must be a finite number, got nan"),
        (
            (1.0, 1.5, 12.0),
            "a pitch of 1.5 mm at 92 degrees on a 1 mm diameter with an allowance of 0.2 mm leaves no core",
        ),
    ],
)
def test_a_size_that_is_no_positive_finite_number_or_leaves_no_core_is_refused(
    sizes: tuple[float, float, float], message: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(threads, "_rod", lambda *_: pytest.fail("a kernel call was made"))
    with pytest.raises(ThreadInputError, match=f"^{message}$"):
        printed_thread(
            *sizes,
            profile=ThreadProfile(92.0),
            calibration=ThreadCalibration(0.2),
            expected_volume_change_mm3=GAIN,
            tolerance_mm3=0.01,
        )


@needs_build123d
def test_a_changed_calibration_changes_the_radial_allowance() -> None:
    tighter = thread(allowance=0.3, expected_volume_change_mm3=75.3794)
    assert tighter.bounding_box().max.X == pytest.approx(4.7, abs=1e-3)
    assert tighter.volume == pytest.approx(715.4814, abs=1e-3)
    assert thread().bounding_box().max.X == pytest.approx(4.8, abs=1e-3)
    uncalibrated_fit = thread(allowance=0.0, expected_volume_change_mm3=80.6221)
    assert uncalibrated_fit.bounding_box().max.X == pytest.approx(5.0, abs=1e-3)


@needs_build123d
def test_the_included_angle_comes_from_the_profile_passed_in() -> None:
    flatter = thread(angle=100.0, expected_volume_change_mm3=67.7855)
    assert flatter.volume == pytest.approx(763.7208, abs=1e-3)
    assert thread().volume == pytest.approx(748.6764, abs=1e-3)
    with pytest.raises(ThreadGuardError):
        thread(angle=100.0)  # the 92 degree gain is not the 100 degree one


@needs_build123d
def test_a_thread_under_92_degrees_is_refused() -> None:
    with pytest.raises(
        ThreadInputError, match="^included angle must be at least 92 and under 180 degrees, got 91$"
    ):
        thread(angle=91.0)


@needs_build123d
def test_a_wrong_solid_count_or_volume_change_is_refused_with_valid_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ThreadGuardError) as wrong_volume:
        thread(expected_volume_change_mm3=GAIN + 1.0)
    assert wrong_volume.value.code == "sdk.thread_guard_failed"
    assert str(wrong_volume.value) == (
        "the thread changes the volume by 77.1289 mm3, not the expected 78.1289 mm3 within 0.01 mm3; "
        "it was not accepted"
    )

    from build123d import Box, Part, Pos

    two_solids = Part([thread(), Pos(30, 0, 0) * Box(1, 1, 1)])
    assert len(two_solids.solids()) == 2
    monkeypatch.setattr(threads, "_rod", lambda *_: two_solids)
    with pytest.raises(ThreadGuardError) as wrong_count:
        thread()
    assert str(wrong_count.value) == "the thread came out with 2 solids, not one; it was not accepted"


@needs_build123d
def test_the_guard_runs_on_every_call_and_has_no_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    assert list(inspect.signature(printed_thread).parameters) == [
        "diameter_mm",
        "pitch_mm",
        "length_mm",
        "profile",
        "calibration",
        "expected_volume_change_mm3",
        "tolerance_mm3",
    ]
    guarded: list[float] = []
    real = threads._guard

    def spy(result: Any, core_volume: float, geometry: Any) -> None:
        guarded.append(geometry.expected)
        real(result, core_volume, geometry)

    monkeypatch.setattr(threads, "_guard", spy)
    thread()
    thread()
    with pytest.raises(ThreadGuardError):
        thread(expected_volume_change_mm3=0.0)
    assert guarded == [GAIN, GAIN, 0.0]


@needs_build123d
def test_every_refusal_is_a_thread_error_and_a_value_error() -> None:
    assert issubclass(ThreadInputError, ThreadError)
    assert issubclass(ThreadCalibrationMissingError, ThreadError)
    assert issubclass(ThreadGuardError, ThreadError)
    assert issubclass(ThreadError, ValueError)
