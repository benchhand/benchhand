# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bootstrap message (spec 008, FR-029, FR-030; ADR-0011; design plan §9): the server instructions, which the
MCP server delivers byte for byte as its ``initialize`` result's ``instructions`` (spec 014, FR-010). The message
fits in its first 512 characters, so a host that cuts the instructions there keeps all of it."""

from __future__ import annotations

__all__ = ["BOOTSTRAP_MESSAGE", "SERVER_INSTRUCTIONS"]

BOOTSTRAP_MESSAGE = (
    "This project uses benchhand. Call `flow.guide` before starting and whenever unsure; follow its next action; "
    "ask the user at gates as instructed."
)
"""The one message the server instructions and the bootstrap skill both carry (FR-029, FR-030)."""

SERVER_INSTRUCTIONS = BOOTSTRAP_MESSAGE
"""The server instructions: the bootstrap message and nothing else."""
