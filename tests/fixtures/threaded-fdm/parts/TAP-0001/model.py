# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""TAP-0001 of ``threaded-fdm``, a rod with a modelled V thread, in build123d (beads bhn-zoiar, bhn-36kjh).

A core cylinder of ``core_radius`` along z from 0, ``thread_length`` plus an ``end_length`` at each end long, and a
helical ridge 0.6 ``pitch`` deep swept along a helix of that pitch from ``end_length`` up: the ridge is one B-spline
face, as a modelled thread is."""

import build123d as bd

KERNEL = "build123d"


def ridge(pitch: float, length: float, radius: float) -> bd.Part:
    """A V ridge 0.6 ``pitch`` deep, swept along a helix of ``pitch`` and ``length`` at ``radius``, from z 0."""
    depth = 0.6 * pitch
    profile = bd.Polyline(
        (radius - 0.1, 0, -pitch * 0.4), (radius + depth, 0, 0), (radius - 0.1, 0, pitch * 0.4), close=True
    )
    return bd.sweep(bd.make_face(profile), bd.Helix(pitch, length, radius), is_frenet=True)


def build(params: dict) -> bd.Part:
    radius, pitch = params["core_radius"], params["pitch"]
    length, end = params["thread_length"], params["end_length"]
    low = (bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)
    core = bd.Cylinder(radius, length + 2 * end, align=low)
    return (core + bd.Pos(0, 0, end) * ridge(pitch, length, radius)).solids()[0]
