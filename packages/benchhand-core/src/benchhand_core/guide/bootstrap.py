# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bootstrap message (spec 008, FR-029, FR-030; ADR-0011; design plan §9): the server instructions, which the
MCP server delivers byte for byte as its ``initialize`` result's ``instructions`` (spec 014, FR-010). The message
fits in its first 512 characters, so a host that cuts the instructions there keeps all of it."""

from __future__ import annotations

__all__ = ["BOOTSTRAP_MESSAGE", "SERVER_INSTRUCTIONS", "SKILL_NAME", "render_skill"]

BOOTSTRAP_MESSAGE = (
    "This project uses benchhand. Call `flow.guide` before starting and whenever unsure; follow its next action; "
    "ask the user at gates as instructed."
)
"""The one message the server instructions and the bootstrap skill both carry (FR-029, FR-030)."""

SERVER_INSTRUCTIONS = BOOTSTRAP_MESSAGE
"""The server instructions: the bootstrap message and nothing else."""

SKILL_NAME = "benchhand"
"""The folder and the ``name`` of the bootstrap skill."""

_SKILL_DESCRIPTION = (
    "Use in a project that uses benchhand, before starting work and whenever unsure what to do next."
)
_SKILL_POINTER = (
    "`flow.guide` is the one source of guidance. It names the stage the project is in, the next action, the open "
    "gates and the tools to use.\n\nThis file holds none of that guidance. It only points you at the call."
)


def render_skill() -> str:
    """The text of the bootstrap skill (FR-030): a ``name`` and a ``description`` as its header, ``BOOTSTRAP_MESSAGE``
    as its body and a note that the guidance is ``flow.guide``'s. It holds no process steps, and the message is
    never written out a second time: this function is the only place the skill's text is made, so a host's install
    writes it unchanged."""
    return (
        f"---\nname: {SKILL_NAME}\ndescription: {_SKILL_DESCRIPTION}\n---\n\n"
        f"# {SKILL_NAME}\n\n{BOOTSTRAP_MESSAGE}\n\n{_SKILL_POINTER}\n"
    )
