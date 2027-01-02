# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""FDM-0016 of ``perf/fdm-many``: a round boss of ``outer_r`` and ``height`` mm on z 0, with a bore of ``bore_r`` and
``spokes`` slots of ``slot_w`` through its wall. Synthetic, for the performance corpus (bead bhn-zgpoc)."""

import build123d as bd

KERNEL = "build123d"


def build(params: dict) -> bd.Part:
    low = (bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN)
    outer, height = params["outer_r"], params["height"]
    boss = bd.Cylinder(outer, height, align=low) - bd.Cylinder(params["bore_r"], height, align=low)
    for index in range(params["spokes"]):
        angle = 360 / params["spokes"] * index
        slot = (
            bd.Rot(0, 0, angle)
            * bd.Pos(outer * 0.75, 0, height / 2)
            * bd.Box(outer, params["slot_w"], height / 2)
        )
        boss -= slot
    return boss.solids()[0]
