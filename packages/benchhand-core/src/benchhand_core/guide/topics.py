# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The guide's topics (bead bhn-ve3j8): one text to read before one kind of task, which ``flow.guide`` with a
``topic`` serves and ``benchhand prime <topic>`` prints, and which the agent map lists.

Every stage of the shipped flow is a topic, whose text is the stage's lead guide, as ``flow.guide`` with that
``stage`` gives its steps. The cross-cutting topics of :data:`CROSS_TOPICS` follow, each made of guide fragments: its
own file under ``guides/topics/``, or sections of the guides that already hold what it says, so nothing is written
twice. A cross-cutting topic named like a stage, such as ``parts``, adds its fragments after the stage's guide.
Every fragment is rendered as a stage guide is, with its made parts filled in
(:func:`~benchhand_core.guide.generated.fill`): its contract examples and the checks' table, so a topic can't go stale.

Each topic has a budget in UTF-8 bytes: a stage topic :data:`STAGE_TOPIC_BUDGET_BYTES`, as its guide is served whole
within the result bound, and any other :data:`TOPIC_BUDGET_BYTES`, a page to read before one task."""

from __future__ import annotations

import errno
import re
import tomllib
from dataclasses import dataclass

from benchhand_core.guide.fragments import FragmentInvalid, GuideReader
from benchhand_core.guide.generated import fill

__all__ = [
    "CROSS_TOPICS",
    "STAGE_TOPIC_BUDGET_BYTES",
    "TOPIC_BUDGET_BYTES",
    "CrossTopic",
    "TopicEntry",
    "lead_goal",
    "render",
    "topic_list",
    "topic_text",
]

STAGE_TOPIC_BUDGET_BYTES = 12_288
"""The most a stage's topic may hold: its lead guide, and the fragments a cross-cutting topic of its name adds."""
TOPIC_BUDGET_BYTES = 4_096
"""The most any other topic may hold: a page read before one task."""


@dataclass(frozen=True)
class CrossTopic:
    """A cross-cutting topic: its id, when to read it, and its guide fragments in order."""

    topic: str
    before: str
    fragments: tuple[str, ...]


CROSS_TOPICS = (
    CrossTopic(
        "requirements",
        "before you write `requirements.toml`, or bind a requirement to the check that measures it",
        ("guides/topics/requirements.md",),
    ),
    CrossTopic(
        "parts",
        "before you write a part's `part.toml` or `model.py`: the parts stage, then the part designer's guide and the kernels",
        ("guides/parts-units.md#part-unit",),
    ),
    CrossTopic(
        "drawings",
        "before you request a part sheet or read a drawing check",
        ("guides/topics/drawings.md",),
    ),
    CrossTopic("fits", "before you record a fit on an interface", ("guides/topics/fits.md",)),
    CrossTopic(
        "fea",
        "before you give a part a load case, or bind a requirement to `fea.*`",
        ("guides/topics/fea.md",),
    ),
    CrossTopic(
        "motion",
        "before you add a joint or a motion case, or bind a requirement to `joint_sweep` or `motion.hold`",
        ("guides/topics/motion.md",),
    ),
    CrossTopic(
        "plates",
        "before you read the build's print-bed layouts or the build volume check",
        ("guides/topics/plates.md",),
    ),
    CrossTopic(
        "companion", "before you show the user a version in the viewer", ("guides/topics/companion.md",)
    ),
    CrossTopic("paging", "when a reply comes back in part, or a job runs", ("guides/topics/paging.md",)),
    CrossTopic(
        "performance",
        "when a build is slow, or you need where its time went",
        ("guides/topics/performance.md",),
    ),
)
"""The cross-cutting topics, in the order the map and ``--list`` give them."""

_REUSE_HEADER = re.compile(r"\A\s*<!--.*?-->\s*", re.DOTALL)
_HEADING = re.compile(r"#{1,6}\s")
_GOAL = "Goal: "
_NO_GOAL = "A lead guide fragment holds no paragraph after its opening heading to give the stage's goal."
_FLOW_SUBJECT = "shipped flow"
_FLOW_UNREADABLE = "The shipped flow could not be read ({errno})."
_FLOW_INVALID = "The shipped flow holds no stages with a lead guide the topics can list."


@dataclass(frozen=True)
class TopicEntry:
    """One topic as the list gives it: its id, when to read it, and whether it is a stage's."""

    topic: str
    summary: str
    stage: bool


def render(reader: GuideReader, fragment: str) -> str:
    """The Markdown of ``fragment`` with its made parts filled in, without a whole file's REUSE comment header."""
    return fill(reader, _REUSE_HEADER.sub("", reader.fragment(fragment), count=1))


def lead_goal(lead: str) -> str:
    """The first paragraph after the opening heading of a lead fragment, of any level, without its ``Goal:``
    label (research R15). A whole file opens with its title, and a section with its own heading."""
    lines = lead.splitlines()
    first = next((index for index, line in enumerate(lines) if line.strip()), len(lines))
    if first < len(lines) and _HEADING.match(lines[first]):
        lines = lines[first + 1 :]
    paragraph: list[str] = []
    for line in lines:
        if line.strip():
            paragraph.append(line.strip())
        elif paragraph:
            break
    goal = " ".join(paragraph).removeprefix(_GOAL).strip()
    if not goal:
        raise FragmentInvalid("guide fragment", _NO_GOAL)
    return goal


def _stage_leads(reader: GuideReader) -> dict[str, str]:
    """The shipped flow's stage ids in order, each with its lead guide fragment."""
    try:
        data = tomllib.loads(reader.flow().decode("utf-8"))
    except OSError as failure:
        name = errno.errorcode.get(failure.errno or 0, "OSError")
        raise FragmentInvalid(_FLOW_SUBJECT, _FLOW_UNREADABLE.format(errno=name)) from None
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise FragmentInvalid(_FLOW_SUBJECT, _FLOW_INVALID) from None
    try:
        return {str(each["id"]): str(each["guides"]["lead"]) for each in data["stages"]}
    except (KeyError, TypeError):
        raise FragmentInvalid(_FLOW_SUBJECT, _FLOW_INVALID) from None


def _cross(topic: str) -> CrossTopic | None:
    return next((each for each in CROSS_TOPICS if each.topic == topic), None)


def topic_list(reader: GuideReader) -> list[TopicEntry]:
    """Every topic: the stages in flow order, each with its guide's goal, or with when to read it when a
    cross-cutting topic has its name, then the other cross-cutting topics."""
    leads = _stage_leads(reader)
    entries = []
    for stage, lead in leads.items():
        cross = _cross(stage)
        summary = cross.before if cross is not None else lead_goal(render(reader, lead))
        entries.append(TopicEntry(topic=stage, summary=summary, stage=True))
    entries.extend(
        TopicEntry(each.topic, each.before, stage=False) for each in CROSS_TOPICS if each.topic not in leads
    )
    return entries


def topic_text(reader: GuideReader, topic: str) -> str | None:
    """The Markdown of ``topic``, its fragments rendered and joined by a blank line, or None for a name that is no
    topic."""
    leads = _stage_leads(reader)
    cross = _cross(topic)
    fragments = ((leads[topic],) if topic in leads else ()) + (cross.fragments if cross is not None else ())
    if not fragments:
        return None
    return "\n\n".join(render(reader, fragment).strip() for fragment in fragments) + "\n"
