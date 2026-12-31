# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent suite's tasks (spec 017 FR-021; plan, The agent tasks): ``tools/eval/agent/tasks/<task>.yaml``, each
checked against ``tools/eval/agent/task.schema.json``. A prompt states what the user wants and never names a tool,
so a run measures the server's guidance; ``named_tools`` finds a registered tool id in one."""

from __future__ import annotations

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
    "A01": (
        "Start a project from a brief: its oracle needs the brief's requirements in requirements.toml, and a new v8 "
        "project has none: project.open's init writes only benchhand.toml and flow.toml, record.edit creates no "
        "file, and the agent's own editor, which the v8 guide names for a new file, is a host tool FR-022 fails; a "
        "port needs a tool that records a requirement (bhn-avjc0)"
    ),
    "A02": (
        "Migrate an old project: its oracle needed flow.migrate, which went with M5.7b, and no kept tool migrates the "
        "prototype's layout (the v8 tools refuse it with project.old_layout)"
    ),
    "A03": (
        "Add a part: a new part is a new parts/<PN>/part.toml, which on the v8 layout only the agent's own editor "
        "creates (record.edit creates no file), a host tool FR-022 fails; its record.validate check had no body "
        "since M5.7 slice (f2); a port needs a tool that creates a part (bhn-avjc0)"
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


class TaskError(ValueError):
    """A task file that doesn't read, or breaks the task schema."""


@dataclass(frozen=True)
class ScriptedReply:
    gate: str
    text: str
    approves: bool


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
    return AgentTask(
        id=data["id"],
        prompt=data["prompt"],
        project=data["project"],
        replies=tuple(
            ScriptedReply(reply["gate"], reply["text"], reply["approves"]) for reply in data["replies"]
        ),
        turns=data["budget"]["turns"],
        seconds=data["budget"]["seconds"],
        facts=data.get("facts", {}),
        oracle=tuple(data["oracle"]),
    )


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
    registry = json.loads(
        files("benchhand_contracts").joinpath("tools/registry.json").read_text(encoding="utf-8")
    )
    return [entry["descriptor"]["name"] for entry in registry["tools"]]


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
