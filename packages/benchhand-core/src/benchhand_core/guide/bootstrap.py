# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The bootstrap message (spec 008, FR-029, FR-030; ADR-0011; design plan §9): the server instructions, which the
MCP server delivers byte for byte as its ``initialize`` result's ``instructions`` (spec 014, FR-010). The instructions
open with the message, so a host that cuts them at 512 characters keeps all of it, and then give the agent map in brief
(bead bhn-4nv94): the stages in order, the tool families, and the call that gives the whole map."""

from __future__ import annotations

import functools
from collections.abc import Collection

from benchhand_core.guide.fragments import GuidePackage, GuideReader
from benchhand_core.guide.overview import brief
from benchhand_core.middleware.registry import served_tool_names

__all__ = [
    "BOOTSTRAP_MESSAGE",
    "INSTRUCTIONS_BUDGET_BYTES",
    "SKILL_NAME",
    "render_skill",
    "server_instructions",
]

BOOTSTRAP_MESSAGE = (
    "This project uses benchhand. Call `flow.guide` before starting and whenever unsure; follow its next action; "
    "ask the user at gates as instructed."
)
"""The one message the server instructions and the bootstrap skill both carry (FR-029, FR-030)."""

INSTRUCTIONS_BUDGET_BYTES = 1_024
"""The most the server instructions may hold, in UTF-8 bytes: a host loads them into every session's context."""


def server_instructions(enabled_flags: Collection[str]) -> str:
    """The server instructions of a run whose edge turned on ``enabled_flags``: the bootstrap message, then the agent
    map in brief, made from the shipped flow and the tools the run serves so it can't go stale."""
    return _instructions(frozenset(enabled_flags))


@functools.cache
def _instructions(enabled_flags: frozenset[str]) -> str:
    reader = GuideReader(GuidePackage.shipped(), lambda _read: None, served_tool_names(enabled_flags))
    return f"{BOOTSTRAP_MESSAGE}\n\n{brief(reader)}"


SKILL_NAME = "benchhand"
"""The folder and the ``name`` of the bootstrap skill."""

_SKILL_DESCRIPTION = (
    "Use in a project that uses benchhand, before starting work and whenever unsure what to do next."
)
_SKILL_POINTER = (
    "`flow.guide` is the one source of guidance. It names the stage the project is in, the next action, the open "
    "gates and the tools to use. Without the benchhand tools in this session, `benchhand prime` in the project's "
    "folder prints the same guidance.\n\nThis file holds none of that guidance. It only points you at the call."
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
