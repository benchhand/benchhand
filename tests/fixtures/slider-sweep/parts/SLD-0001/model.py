# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""SLD-0001, the rail: a 10 mm square bar along X, from -60 to 60 mm."""

from build123d import Box, Part

KERNEL = "build123d"

PARAMS = {"length": 120.0, "side": 10.0}


def build(params: dict) -> Part:
    return Box(params["length"], params["side"], params["side"])
