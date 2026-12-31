# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent profiles ``benchhand install`` writes for Codex, OpenCode and Kiro (bead bhn-spbi9; design plan §9 and
§10; ADR-0011).

A profile is a role the flow names (``flow.toml``'s ``guides``) with the host's file format around it. Its body is
the role and one instruction: call ``flow.guide`` for that role, because the guide, not the profile, holds the
steps (ADR-0011). The capabilities of the prototype's profiles (read, write, shell and web) survive as what the host can limit: Kiro lists the
tools a role may use, OpenCode denies edit and shell to a read-only role, and Codex has no per-agent limit, since its
custom agents inherit the parent's sandbox and permissions (https://developers.openai.com/codex/subagents).

The formats are the hosts' own, from their documentation:

- Codex, https://developers.openai.com/codex/subagents ("Custom agents"): a standalone TOML file in ``agents/`` with
  the required ``name``, ``description`` and ``developer_instructions``.
- OpenCode, https://opencode.ai/docs/agents ("Markdown"): ``<name>.md`` in ``agents/``, whose frontmatter holds
  ``description``, ``mode: subagent`` and ``permissions`` (``action``, ``resource`` and ``effect``), and whose body is
  the system prompt. The agent's ID is its file name.
- Kiro, https://kiro.dev/docs/custom-agents/configuration-reference/: ``<name>.json`` with ``name``,
  ``description``, ``prompt``, ``mcpServers`` and ``tools`` (``read``, ``write``, ``shell``, ``web`` and ``@<server>``
  for all of an MCP server's tools). The profile starts the same ``benchhand`` entry as the registration."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass

import tomlkit
from benchhand_contracts.models.harness.install_schema import Harness

from benchhand_core.harness.hosts import SERVER_KEY

__all__ = ["PROFILES", "Profile", "profile_file", "render"]


@dataclass(frozen=True)
class Profile:
    """One role: the name the flow gives it, what it does, and what it may touch (``write``, ``shell`` and ``web``;
    every role reads)."""

    name: str
    description: str
    write: bool = False
    shell: bool = False
    web: bool = False

    @property
    def read_only(self) -> bool:
        return not (self.write or self.shell)


PROFILES: tuple[Profile, ...] = (
    Profile(
        "cad-analyst",
        "Runs one analysis case (sweep, FreeCAD assembly, stack-up, static FEA or motion) on an integrated version, "
        "read-only on the design record, and proposes verification rows.",
        write=True,
        shell=True,
    ),
    Profile(
        "cad-clerk",
        "Does mechanical bookkeeping for the lead (BOM rows, record bookkeeping, check summaries, sourcing "
        "extraction) and issues no verdicts or gate decisions.",
        write=True,
        shell=True,
    ),
    Profile(
        "cad-concept-designer",
        "Drafts one assigned concept variant as a checked scene in its work directory, and never edits the design "
        "record.",
        write=True,
        shell=True,
    ),
    Profile(
        "cad-dfm-reviewer",
        "Challenges declared manufacturing routes with scoped capability and evidence. Read-only.",
    ),
    Profile(
        "cad-mech-reviewer",
        "Challenges mechanical design premises using scoped load, interface and simulation evidence. Read-only.",
    ),
    Profile(
        "cad-part-designer",
        "Designs one assigned unit's parts in an isolated scratch copy, checks them and delivers only its own part "
        "directories.",
        write=True,
        shell=True,
    ),
    Profile(
        "cad-sourcing-researcher",
        "Verifies purchased-part identity, ratings and supplier evidence. Read-only; invents no properties or prices.",
        web=True,
    ),
)
"""The roles the shipped flow names, in the order of their names. ``tests/harness`` checks each against the flow."""


def _body(profile: Profile) -> str:
    """The profile's instructions: the role, and the one call that holds the rest (ADR-0011)."""
    return (
        f"You are the {profile.name} role of a benchhand project. {profile.description}\n\n"
        f'The lead assigns you one unit. Call `flow.guide` with `role` set to "{profile.name}" and `unit` set to that '
        "unit before you start and whenever you are unsure, and follow its next action. The guide says what you may "
        "do; the lead owns the record, the verdicts and the gates."
    )


def _codex(profile: Profile, _entry: Mapping[str, object]) -> str:
    return tomlkit.dumps(
        {
            "name": profile.name,
            "description": profile.description,
            "developer_instructions": tomlkit.string(_body(profile) + "\n", multiline=True),
        }
    )


def _opencode(profile: Profile, _entry: Mapping[str, object]) -> str:
    """Markdown with YAML frontmatter; a JSON string is a YAML double-quoted string, so ``json.dumps`` quotes the
    description."""
    lines = [f"description: {json.dumps(profile.description)}", "mode: subagent"]
    if profile.read_only:
        denied = ("edit", "shell")
        lines.append("permissions:")
        for action in denied:
            lines += [f"  - action: {action}", '    resource: "*"', "    effect: deny"]
    return "---\n" + "\n".join(lines) + "\n---\n\n" + _body(profile) + "\n"


def _kiro(profile: Profile, entry: Mapping[str, object]) -> str:
    tools = [
        "read",
        *(
            name
            for name, allowed in (("write", profile.write), ("shell", profile.shell), ("web", profile.web))
            if allowed
        ),
        f"@{SERVER_KEY}",
    ]
    document = {
        "name": profile.name,
        "description": profile.description,
        "prompt": _body(profile),
        "mcpServers": {SERVER_KEY: dict(entry)},
        "tools": tools,
    }
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


_RENDER: Mapping[Harness, tuple[str, Callable[[Profile, Mapping[str, object]], str]]] = {
    Harness.codex: (".toml", _codex),
    Harness.opencode: (".md", _opencode),
    Harness.kiro: (".json", _kiro),
}


def profile_file(harness: Harness, profile: Profile) -> str | None:
    """The file name of ``profile`` for ``harness``, or None for a host that gets no profiles."""
    found = _RENDER.get(harness)
    return None if found is None else profile.name + found[0]


def render(harness: Harness, profile: Profile, entry: Mapping[str, object]) -> str:
    """The text of ``profile``'s file for ``harness``. ``entry`` is the ``benchhand`` server entry the registration
    holds, which Kiro's profile carries as its own ``mcpServers``. A host that gets no profiles raises ``KeyError``."""
    return _RENDER[harness][1](profile, entry)
