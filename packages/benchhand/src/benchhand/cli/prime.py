# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand prime [TOPIC] [--list]`` (bead bhn-ve3j8): the guidance an MCP host gives an agent, for a host or a
session that reads no server instructions, as ``slopvac prime`` does for prose.

The command runs ``flow.guide`` through the chain, on the project folder ``--project DIR`` names or the working
directory, so it prints what an MCP client of that project reads, from the same source:

- with no topic, the agent map (``overview``) and the stage the open project is at, then, from a second call, that
  stage's topic, which is its guide: for a stage of the project's own flow that the shipped flow doesn't hold
  (``flow_stage``), the shipped stage's topic that stands in. A second call that fails prints its own result and
  gives its exit code, so a missing guide is never a silent success;
- with a topic, that topic's text (``topic``), or the refusal ``guide.topic_unknown`` with exit 1;
- with ``--list``, the topics the map lists, each with when to read it.

``--json`` prints one envelope: the overview's, with its ``topics``, ``stage`` and ``flow_stage``, for no topic and
for ``--list``, with no second call and so no stage guide, else the topic's. The text holds the Markdown whole. The
tool holds the work; the command only parses its arguments."""

from __future__ import annotations

import json
from typing import Annotated, Any

import typer
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus

from benchhand.cli.edge import Edge, JsonOption, LimitOption, ProjectOption
from benchhand.cli.output import print_envelope

TOOL = "flow.guide"
_OVERVIEW = {"overview": True}
_TOPIC_AND_LIST = "give a topic or --list, not both"

TopicArgument = Annotated[
    str | None,
    typer.Argument(
        metavar="TOPIC",
        help="The topic to print, such as requirements, fits or a stage's id. --list names them all.",
        show_default=False,
    ),
]
ListOption = Annotated[bool, typer.Option("--list", help="List the topics, each with when to read it.")]


def _payload(envelope: Envelope) -> dict[str, Any]:
    return envelope.payload if isinstance(envelope.payload, dict) else {}


def _listed(envelope: Envelope) -> str:
    return "".join(f"{each['topic']}: {each['summary']}\n" for each in _payload(envelope).get("topics", []))


def _topic(envelope: Envelope) -> str:
    return str(_payload(envelope).get("text", ""))


def _map(envelope: Envelope) -> str:
    """The map, then the stage the open project is at and the topic that is its guide."""
    payload = _payload(envelope)
    text = str(payload.get("overview", "")).rstrip("\n") + "\n"
    stage, own = payload.get("stage"), payload.get("flow_stage")
    if stage is None:
        return text
    if own is None:
        return f"{text}\nThe project is at the `{stage}` stage. Its guide follows.\n"
    return f"{text}\nThe project is at `{own}`, a stage of its own flow. The `{stage}` guide stands in, and follows.\n"


def prime(  # noqa: PLR0913 - the context, the topic, then each option
    ctx: typer.Context,
    topic: TopicArgument = None,
    list_topics: ListOption = False,
    limit: LimitOption = None,
    project: ProjectOption = None,
    json_output: JsonOption = False,
) -> None:
    """Print the guidance an agent reads: the agent map and the current stage's guide, or one topic.

    With no TOPIC, prints the agent map, then the guide of the stage the project in the working folder, or in
    --project, is at. With TOPIC, prints that topic: a stage's guide, or one to read before a task, such as
    requirements, fits or paging. --list lists the topics. The text is what the MCP server's flow.guide returns
    with overview or topic."""
    edge = ctx.find_object(Edge)
    if edge is None:
        raise typer.Exit(2)
    if topic is not None and list_topics:
        raise typer.BadParameter(_TOPIC_AND_LIST)
    arguments = _OVERVIEW if topic is None else {"topic": topic}
    envelope = edge.call(TOOL, json.dumps(arguments).encode())
    if list_topics or topic is not None or json_output:
        show = _listed if list_topics else _topic if topic is not None else _map
        raise typer.Exit(
            print_envelope(envelope, command="prime", as_json=json_output, home=edge.home, show=show)
        )
    code = print_envelope(envelope, command="prime", as_json=False, home=edge.home, show=_map)
    stage = _payload(envelope).get("stage") if envelope.status is EnvelopeStatus.ok else None
    if stage is not None:
        guide = edge.call(TOOL, json.dumps({"topic": stage}).encode())
        code = print_envelope(guide, command="prime", as_json=False, home=edge.home, show=_topic) or code
    raise typer.Exit(code)
