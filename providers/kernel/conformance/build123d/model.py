# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The conformance part of ``kernel-build123d``: a 10 by 20 by 30 mm box (spec 016, FR-007)."""

from build123d import Box

PARAMS = {}


def build(params):
    return Box(10, 20, 30)
