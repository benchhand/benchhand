# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""ART-0004 of ``perf/articulated``, the envelope of the pin punch: a rod of ``radius`` on the X axis from the
pin's end at x ``start`` for ``length``, in the pin's frame at the pressed pose. Synthetic, for the performance
corpus (bead bhn-zgpoc)."""

import build123d as bd

KERNEL = "build123d"


def build(params: dict) -> bd.Part:
    start, length = params["start"], params["length"]
    rod = bd.Rot(0, 90, 0) * bd.Cylinder(params["radius"], length)
    return (bd.Pos(start + length / 2, 0, 0) * rod).solids()[0]
