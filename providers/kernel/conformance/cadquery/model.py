# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The conformance part of ``kernel-cadquery``: a 10 by 20 by 30 mm box (spec 016, FR-007)."""

import cadquery as cq

PARAMS = {}


def build(params):
    return cq.Workplane("XY").box(10, 20, 30)
