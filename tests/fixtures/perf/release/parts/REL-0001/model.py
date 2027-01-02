# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""REL-0001 of ``perf/release``: a spacer ring of ``outer_r`` and ``height`` on z 0 with a bore of ``bore_r``.
Synthetic, for the performance corpus (bead bhn-zgpoc)."""

import cadquery as cq

KERNEL = "cadquery"


def build(params: dict) -> cq.Shape:
    ring = cq.Workplane("XY").circle(params["outer_r"]).circle(params["bore_r"]).extrude(params["height"])
    return ring.val()
