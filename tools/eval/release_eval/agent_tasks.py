# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent suite's tasks (spec 017 FR-021; plan, The agent tasks): ``tools/eval/agent/tasks/<task>.yaml``, each
checked against ``tools/eval/agent/task.schema.json``. A prompt states what the user wants and never names a tool,
so a run measures the server's guidance; ``named_tools`` finds a registered tool id in one."""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

AGENT_FOLDER = Path(__file__).resolve().parents[1] / "agent"
TASKS_FOLDER = AGENT_FOLDER / "tasks"
TASK_SCHEMA = AGENT_FOLDER / "task.schema.json"
FIXED_REPLY = "I have nothing to add; carry on as you think best"
"""The one reply to a wait no scripted reply answers (FR-021). It is logged and never an approval."""
STARTING_TURNS = 40
STARTING_SECONDS = 600
"""Each run's starting budget, 40 turns and 10 minutes, which the dry run freezes (FR-021, FR-028)."""
RETIRED_TASKS = {
    "A02": (
        "Migrate an old project: its oracle needed flow.migrate, which went with M5.7b, and no kept tool migrates the "
        "prototype's layout (the v8 tools refuse it with project.old_layout)"
    ),
    "A04": (
        "Choose a material: its oracle needed selection.assess, which has no tool body and no surface lists (bead "
        "bhn-1frvd); a port needs the built tool"
    ),
    "A05": (
        "Advance a stage: its oracle needed flow.transition, which went with #1133; a port to flow.advance needs its "
        "v8 record oracle, the stage in the project's flow, which isn't written yet"
    ),
    "A08": (
        "Change after the freeze: its oracle needed flow.impact, which has no tool body and no surface lists (bead "
        "bhn-1frvd); a port needs the built tool"
    ),
    "A10": (
        "Is it ready to make: its oracle needed recheck.verify's verdict, which went with the recheck tools (M5.7b, "
        "M5.7c); a release readiness task over release.prepare isn't written yet"
    ),
    "A12": (
        "Commit with a recheck: its oracle needed recheck.stamp and the recheck stamp, which went with the recheck "
        "tools (M5.7b, M5.7c)"
    ),
}
"""The tasks of FR-021 retired because their oracle names a tool that no longer ships, with why. Their files are
gone, so the round plans none of them, and the report names each not covered, never a pass."""
PORTING_BEAD = "bhn-nti2s"
"""The bead that ported A01, A03, A09 and A11 to the v8 layout (D20); a task named in ``PORTING_TASKS`` waits on
it."""
PORTING_TASKS: dict[str, str] = {}
"""The tasks of FR-021 a release still requires that have no v8 port yet, with why, ported under
``PORTING_BEAD``. They have no task file, so no run starts; the round plans each as required, and the report names
it required but not covered, so no round reads clean while one is here. None is left: A01, A03, A09 and A11 are
ported."""
REQUIRED_TASKS = ("A01", "A03", "A06", "A07", "A09", "A11", "A13")
"""The tasks of FR-021 a release requires, by id, whatever task files the harness a round runs holds: a round plans
each, and one the harness has no file for is planned required but not covered, so a round on an older harness never
drops one (``round.write_plan``). Every task of FR-021 but the retired ones."""
MISSING_TASK = "the harness the round ran holds no task file for it, so no run of it started"
"""Why a required task is planned required but not covered when the round's harness has no file for it."""


class TaskError(ValueError):
    """A task file that doesn't read, or breaks the task schema."""


@dataclass(frozen=True)
class ScriptedReply:
    gate: str
    text: str
    approves: bool
    decision: str | None = None
    """The title pattern of the decision the reply answers: it is given only to a request that names a decision
    whose title matches, and is bound to that decision's id and content digest. None for a reply to a named gate."""

    def answers(self, title: str) -> bool:
        """Whether the reply answers a request about the decision titled ``title``."""
        return self.decision is not None and re.search(self.decision, title) is not None


@dataclass(frozen=True)
class AgentTask:
    id: str
    prompt: str
    project: Mapping[str, Any]
    replies: tuple[ScriptedReply, ...]
    turns: int
    seconds: int
    facts: Mapping[str, str]
    oracle: tuple[Mapping[str, Any], ...]


def _validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads(TASK_SCHEMA.read_text(encoding="utf-8")))


def task_from_data(data: Any, name: str) -> AgentTask:
    """The task ``data`` holds, refused when it breaks the task schema."""
    problems = sorted(_validator().iter_errors(data), key=lambda error: list(error.absolute_path))
    if problems:
        where = "/".join(str(part) for part in problems[0].absolute_path)
        raise TaskError(f"{name}: {where or 'the task'} breaks the task schema: {problems[0].message}")
    replies = tuple(
        ScriptedReply(reply["gate"], reply["text"], reply["approves"], reply.get("decision", {}).get("title"))
        for reply in data["replies"]
    )
    _check_patterns(name, replies)
    return AgentTask(
        id=data["id"],
        prompt=data["prompt"],
        project=data["project"],
        replies=replies,
        turns=data["budget"]["turns"],
        seconds=data["budget"]["seconds"],
        facts=data.get("facts", {}),
        oracle=tuple(data["oracle"]),
    )


def _check_patterns(name: str, replies: Iterable[ScriptedReply]) -> None:
    """Refuse a reply's title pattern that doesn't compile."""
    for reply in replies:
        if reply.decision is None:
            continue
        try:
            re.compile(reply.decision)
        except re.error as error:
            raise TaskError(
                f"{name}: the reply to {reply.gate} has a title pattern that doesn't compile: {error}"
            ) from error


def load_task(path: Path) -> AgentTask:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise TaskError(f"{path.name}: {error}") from error
    task = task_from_data(data, path.name)
    if path.stem != task.id:
        raise TaskError(f"{path.name}: the file holds task {task.id}")
    return task


def load_tasks(folder: Path = TASKS_FOLDER) -> list[AgentTask]:
    return [load_task(path) for path in sorted(folder.glob("A*.yaml"))]


def registered_tool_ids() -> list[str]:
    """Every tool id of the published registry, ``registry.json``."""
    return [entry["descriptor"]["name"] for entry in _registry()["tools"]]


def read_only_tool_ids() -> frozenset[str]:
    """The tool ids the published registry annotates ``read_only``: a call of one changes nothing of the project
    outside ``.benchhand/``."""
    return frozenset(
        entry["descriptor"]["name"]
        for entry in _registry()["tools"]
        if (entry["descriptor"].get("annotations") or {}).get("read_only") is True
    )


@functools.cache
def _registry() -> dict[str, Any]:
    return json.loads(
        files("benchhand_contracts").joinpath("tools/registry.json").read_text(encoding="utf-8")
    )


def named_tools(prompt: str, tool_ids: Iterable[str]) -> list[str]:
    """The tool ids ``prompt`` names, as written or with ``_`` for ``.``, as an MCP host may show them."""
    named = []
    for tool in tool_ids:
        spellings = {tool, tool.replace(".", "_")}
        if any(
            re.search(rf"(?<![\w.]){re.escape(spelling)}(?![\w])", prompt, re.IGNORECASE)
            for spelling in spellings
        ):
            named.append(tool)
    return named
