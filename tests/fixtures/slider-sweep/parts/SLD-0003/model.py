# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""SLD-0003, the end stop over the rail: its face at x 30 is where the carriage's end, at x 10 when the slide is at
nominal, meets it after 20.0 mm of travel."""

from build123d import Box, Part, Pos

KERNEL = "build123d"

PARAMS = {}


def build(params: dict) -> Part:
    del params
    return Pos(35, 0, 9) * Box(10, 24, 6)
