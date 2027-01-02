# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The tools relevant now, each with its note from ``tools.md`` (spec 008, B5; FR-014, FR-018, FR-032; research R15).

The tools relevant now are three sets joined, in this order and each tool once: the check tools that the
checks-by-iteration rule list selects now, the tools under the fragment's Tools heading, and the tools of the next
actions. A check that the approved profile or the policy turns off is left out of all three (FR-018). Each tool
gets the body of its heading in ``tools.md`` as its note (FR-032). A tool that has no heading there gives
``guide.fragment_invalid`` through the reader.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence

import pydantic
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction
from benchhand_contracts.models.flow.guide_schema import GuideTool

from benchhand_core.guide.fragments import FragmentInvalid, GuideReader, section
from benchhand_core.guide.generated import mark_off

__all__ = ["listed_tools", "relevant_tools"]

_TOOLS_ANCHOR = "tools"
_NOTE_SUBJECT = "tool notes"
_NOTE_INVALID = "A tool's note in the tool notes is not text the guide contract takes, such as an empty note."
_LISTED_TOOL = re.compile(r"^- `([^`]+)`$", re.MULTILINE)


def listed_tools(fragment: str) -> list[str]:
    """The tools a fragment lists: the bullets of the form ``- `tool.name` `` under its first Tools heading."""
    return _LISTED_TOOL.findall(section(fragment, _TOOLS_ANCHOR) or "")


def relevant_tools(
    reader: GuideReader,
    *,
    checks: Iterable[str],
    fragment: str,
    next_actions: Sequence[EnvelopeNextAction],
    checks_off: Collection[str],
) -> list[GuideTool]:
    """The tools relevant now, each with its note: ``checks``, the fragment's listed tools and the tools of
    ``next_actions``, each once, without any of ``checks_off`` and without a tool the server doesn't serve
    (not one of ``reader.served``: one an agent can't call on a v8 project, or one behind a flag the run has off),
    whose note would recommend a tool no call reaches."""
    names = dict.fromkeys([*checks, *listed_tools(fragment), *(action.tool for action in next_actions)])
    kept = [name for name in names if name not in checks_off and name in reader.served]
    try:
        return [GuideTool(tool=name, note=_note(reader, name)) for name in kept]
    except pydantic.ValidationError:
        raise FragmentInvalid(_NOTE_SUBJECT, _NOTE_INVALID) from None


def _note(reader: GuideReader, tool: str) -> str:
    """The text under ``tool``'s heading in ``tools.md``, without the heading line, with each tool it names that a
    flag the run has off leaves out marked off (:func:`~benchhand_core.guide.generated.mark_off`)."""
    return mark_off(reader.off, reader.tool_note(tool).partition("\n")[2].strip()).strip()
