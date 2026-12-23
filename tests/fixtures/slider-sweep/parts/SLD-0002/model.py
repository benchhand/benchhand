# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""SLD-0002, the carriage: a 20 by 16 by 16 mm block on the rail, its square hole 0.01 mm under the rail on each
side, so the two overlap in a thin intended sleeve inside the fit region of IF-001."""

from build123d import Box, Part

KERNEL = "build123d"

PARAMS = {"length": 20.0, "side": 16.0, "hole": 9.98}


def build(params: dict) -> Part:
    p = params
    return Box(p["length"], p["side"], p["side"]) - Box(p["length"], p["hole"], p["hole"])
