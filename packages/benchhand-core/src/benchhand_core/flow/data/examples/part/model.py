# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The lamp head housing: a 40 by 30 by 20 mm shell, open at the bottom, its walls `wall` mm thick."""

from build123d import Box, Part, Pos


def build(params: dict[str, float]) -> Part:
    wall = params["wall"]
    outer = Box(40, 30, 20)
    inner = Pos(0, 0, -wall) * Box(40 - 2 * wall, 30 - 2 * wall, 20)
    return outer - inner
