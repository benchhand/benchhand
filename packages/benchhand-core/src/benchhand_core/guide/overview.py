# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent map (bead bhn-4nv94): one short index of the flow and the tools, which ``flow.guide`` with ``overview``
returns whole and the server's ``initialize`` instructions give in brief.

The map is ``guides/map.md`` with its made parts filled in. ``{{stages}}`` becomes the shipped flow's stages in
order, each with the stages ``flow.advance`` may move to from it, and ``{{topics}}`` the topics
(:mod:`~benchhand_core.guide.topics`). The tool families list keeps one line for each
family of the tools the server serves an agent on a v8 project
(:func:`~benchhand_core.middleware.registry.served_tool_names`: a tool behind a feature flag the run has off is
none of them), with that family's tools added to it: a family the guide has no line for still gets one, and a line
for a family that has no served tool is dropped, so the family lines name only tools that ``tools/list`` gives. The rest is
filled as every guide fragment is (:func:`~benchhand_core.guide.generated.fill`), which marks a tool the prose names
that a flag the run has off leaves out, and says how to turn it on."""

from __future__ import annotations

import errno
import re
import tomllib
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence

from benchhand_core.guide.fragments import FragmentInvalid, GuideReader
from benchhand_core.guide.generated import fill
from benchhand_core.guide.topics import CROSS_TOPICS, topic_list

__all__ = ["MAP", "brief", "overview"]

MAP = "guides/map.md"
_REUSE_HEADER = re.compile(r"\A\s*<!--.*?-->\s*", re.DOTALL)
_FAMILY_LINE = re.compile(r"^- `(?P<family>[a-z_]+)`: (?P<purpose>.+)$", re.MULTILINE)
_FLOW_SUBJECT = "shipped flow"
_FLOW_UNREADABLE = "The shipped flow could not be read ({errno})."
_FLOW_INVALID = "The shipped flow holds no stages and transitions the map can list."
_BRIEF = (
    "Stages, in order: {stages}. Tool families: {families}. Call `flow.guide` with `overview` for the map: what each "
    "family is for, where the examples are, how to show the user a version in the viewer, how to read a reply that "
    "came back in part, the checks that measure a requirement, and the topics to read before a task."
)


def _flow(reader: GuideReader) -> tuple[list[str], dict[str, list[str]]]:
    """The shipped flow's stage ids in order, and the stages each may move to, in flow order."""
    try:
        data = tomllib.loads(reader.flow().decode("utf-8"))
    except OSError as failure:
        name = errno.errorcode.get(failure.errno or 0, "OSError")
        raise FragmentInvalid(_FLOW_SUBJECT, _FLOW_UNREADABLE.format(errno=name)) from None
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise FragmentInvalid(_FLOW_SUBJECT, _FLOW_INVALID) from None
    try:
        stages = [str(each["id"]) for each in data["stages"]]
        moves: dict[str, list[str]] = defaultdict(list)
        for edge in data.get("transitions", ()):
            moves[str(edge["from"])].append(str(edge["to"]))
    except (KeyError, TypeError):
        raise FragmentInvalid(_FLOW_SUBJECT, _FLOW_INVALID) from None
    return stages, moves


def _families(served: Collection[str]) -> dict[str, list[str]]:
    """The ``served`` tools by family, the part of a name before its first dot, each sorted."""
    found: dict[str, list[str]] = defaultdict(list)
    for name in sorted(served):
        found[name.partition(".")[0]].append(name)
    return dict(sorted(found.items()))


def _stage_lines(stages: Sequence[str], moves: Mapping[str, Sequence[str]]) -> str:
    lines = []
    for number, stage in enumerate(stages, start=1):
        targets = ", ".join(f"`{each}`" for each in moves.get(stage, ()))
        lines.append(f"{number}. `{stage}`" + (f" → {targets}" if targets else ", the last"))
    return "\n".join(lines)


def _family_lines(text: str, families: Mapping[str, Sequence[str]]) -> str:
    """``text`` with each family line carrying its tools, a line added for a family it lacks, after the last, and
    the line of a family the registry doesn't hold dropped."""
    written = {match["family"]: match["purpose"] for match in _FAMILY_LINE.finditer(text)}
    last = list(_FAMILY_LINE.finditer(text))
    if not last:
        return text
    lines = [
        f"- `{family}`: "
        + (f"{written[family]} " if family in written else "")
        + ", ".join(f"`{t}`" for t in tools)
        for family, tools in families.items()
    ]
    start, end = last[0].start(), last[-1].end()
    return text[:start] + "\n".join(lines) + text[end:]


def _topic_lines(reader: GuideReader) -> str:
    """One line for the stage topics together, then one for each cross-cutting topic with when to read it."""
    stages = [each.topic for each in topic_list(reader) if each.stage]
    lines = [f"- {', '.join(f'`{each}`' for each in stages)}: each stage's guide."]
    lines.extend(f"- `{each.topic}`: {each.before}." for each in CROSS_TOPICS)
    return "\n".join(lines)


def overview(reader: GuideReader) -> str:
    """The agent map's Markdown, naming the tools ``reader`` says are served and no other."""
    stages, moves = _flow(reader)
    text = _REUSE_HEADER.sub("", reader.fragment(MAP), count=1)
    text = text.replace("{{stages}}", _stage_lines(stages, moves))
    # The topic lines take the form of a family line, so they go in once the family lines are made.
    text = _family_lines(text, _families(reader.served)).replace("{{topics}}", _topic_lines(reader))
    return fill(reader, text)


def brief(reader: GuideReader) -> str:
    """The map in brief, for the server's instructions: the stages in order, the families of the tools ``reader`` says are served,
    and the call that gives the whole map."""
    stages, _ = _flow(reader)
    return _BRIEF.format(
        stages=", ".join(stages), families=", ".join(f"`{family}`" for family in _families(reader.served))
    )
