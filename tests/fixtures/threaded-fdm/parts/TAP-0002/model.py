# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""TAP-0002 of ``threaded-fdm``, a block with a modelled tapped bore, in build123d (beads bhn-zoiar, bhn-36kjh).

A square block of ``side``, ``tap_length`` plus an ``end_length`` at each end tall, with a bore of ``bore_radius``
along z through it and a helical V groove 0.6 ``pitch`` deep cut into the bore's wall from ``end_length`` up: the
groove is one B-spline face, as a modelled tap is."""

import build123d as bd

KERNEL = "build123d"


def groove(pitch: float, length: float, radius: float) -> bd.Part:
    """A V ridge 0.6 ``pitch`` deep, swept along a helix of ``pitch`` and ``length`` at ``radius``, from z 0: cut from
    the block, it is the tap's groove."""
    depth = 0.6 * pitch
    profile = bd.Polyline(
        (radius - 0.1, 0, -pitch * 0.4), (radius + depth, 0, 0), (radius - 0.1, 0, pitch * 0.4), close=True
    )
    return bd.sweep(bd.make_face(profile), bd.Helix(pitch, length, radius), is_frenet=True)


def build(params: dict) -> bd.Part:
    side, radius, pitch = params["side"], params["bore_radius"], params["pitch"]
    length, end = params["tap_length"], params["end_length"]
    low = (bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)
    block = bd.Box(side, side, length + 2 * end, align=low)
    bore = bd.Cylinder(radius, length + 2 * end, align=low)
    return (block - bore - bd.Pos(0, 0, end) * groove(pitch, length, radius)).solids()[0]
