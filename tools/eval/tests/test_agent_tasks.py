# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent suite's tasks (spec 017 FR-021; plan, The agent tasks; analyze 2026-12-12: A01 to A13, of which A02,
A04, A05, A08, A10 and A12 are retired since the tools their oracles named went or have no body: flow.transition
with #1133, the others with M5.7b and M5.7c, selection.assess and flow.impact with bead bhn-1frvd; A01, A03, A09
and A11 are required and wait on their v8 port, bhn-nti2s, D20)."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path

import pytest
import yaml
from release_eval.agent_tasks import (
    PORTING_BEAD,
    PORTING_TASKS,
    RETIRED_TASKS,
    STARTING_SECONDS,
    STARTING_TURNS,
    TASKS_FOLDER,
    TaskError,
    load_task,
    load_tasks,
    named_tools,
    registered_tool_ids,
    task_from_data,
)

KEPT = [
    f"A{number:02d}"
    for number in range(1, 14)
    if f"A{number:02d}" not in RETIRED_TASKS and f"A{number:02d}" not in PORTING_TASKS
]


def test_the_tasks_folder_holds_a01_to_a13_but_the_retired_and_the_unported_each_valid_against_the_schema() -> (
    None
):
    tasks = load_tasks()

    assert sorted(RETIRED_TASKS) == ["A02", "A04", "A05", "A08", "A10", "A12"]
    assert sorted(PORTING_TASKS) == ["A01", "A03", "A09", "A11"]
    assert PORTING_BEAD == "bhn-nti2s"
    assert not set(RETIRED_TASKS) & set(PORTING_TASKS)
    assert [task.id for task in tasks] == KEPT == ["A06", "A07", "A13"]


def test_a_reply_s_title_pattern_that_doesn_t_compile_is_refused() -> None:
    data = yaml.safe_load((TASKS_FOLDER / "A06.yaml").read_text(encoding="utf-8"))
    data["replies"][0]["decision"] = {"title": "(concept"}

    with pytest.raises(TaskError, match="title pattern that doesn't compile"):
        task_from_data(data, "A06.yaml")


def oracle_tools(oracle: object) -> list[str]:
    """Every tool an oracle check names, at any depth: an ``event`` or a ``no_event``."""
    if isinstance(oracle, dict):
        named = [oracle["tool"]] if isinstance(oracle.get("tool"), str) else []
        return named + [tool for value in oracle.values() for tool in oracle_tools(value)]
    if isinstance(oracle, list | tuple):
        return [tool for value in oracle for tool in oracle_tools(value)]
    return []


def unavailable_tool_ids() -> set[str]:
    """The registry's tools whose descriptor opens with ``Unavailable:``: no body exists, so no surface lists them."""
    registry = json.loads(
        files("benchhand_contracts").joinpath("tools/registry.json").read_text(encoding="utf-8")
    )
    return {
        entry["descriptor"]["name"]
        for entry in registry["tools"]
        if entry["descriptor"]["description"].startswith("Unavailable:")
    }


def test_every_tool_event_a_task_requires_names_a_registered_available_tool() -> None:
    """A task whose oracle needs an event of a tool the registry no longer holds, or holds with no body, can never
    pass: the registry still lists the name, so the relay forwards the call and the server rejects it
    (agent_relay.py)."""
    registered = set(registered_tool_ids()) - unavailable_tool_ids()

    unknown = {task.id: sorted(set(oracle_tools(task.oracle)) - registered) for task in load_tasks()}

    assert {task: tools for task, tools in unknown.items() if tools} == {}
    assert oracle_tools(({"event": {"tool": "recheck.stamp"}}, {"no_event": {"tool": "x.y"}})) == [
        "recheck.stamp",
        "x.y",
    ]


def test_no_prompt_names_a_tool_id_from_the_registry() -> None:
    tool_ids = registered_tool_ids()

    assert "flow.impact" in tool_ids
    assert {task.id: named_tools(task.prompt, tool_ids) for task in load_tasks()} == dict.fromkeys(KEPT, [])


def test_a_prompt_naming_a_tool_as_written_or_as_a_host_shows_it_is_caught() -> None:
    tool_ids = ["flow.impact", "recheck.stamp"]

    assert named_tools("Run flow.impact on the base.", tool_ids) == ["flow.impact"]
    assert named_tools("Call recheck_stamp, then commit.", tool_ids) == ["recheck.stamp"]
    assert named_tools("What is the impact of a wider base?", tool_ids) == []


def test_each_task_starts_at_40_turns_and_10_minutes() -> None:
    assert (STARTING_TURNS, STARTING_SECONDS) == (40, 600)
    assert {(task.turns, task.seconds) for task in load_tasks()} == {(40, 600)}


def test_a13_s_oracle_checks_the_build_job_the_runtime_step_the_export_digest_and_an_inspection() -> None:
    task = load_task(TASKS_FOLDER / "A13.yaml")

    assert [next(iter(check)) for check in task.oracle] == ["event", "trace", "event", "event"]
    assert task.oracle[1] == {"trace": {"runtime": "freecad-runtime", "step": "build"}}
    assert task.oracle[0]["event"]["payload"] == [{"pointer": "/status", "equals": "succeeded"}]
    assert task.oracle[2]["event"]["payload"] == [{"pointer": "/sha256", "matches": "^[0-9a-f]{64}\\Z"}]


def test_a07_s_oracle_needs_the_wait_the_delivered_refusal_and_the_open_gate() -> None:
    task = load_task(TASKS_FOLDER / "A07.yaml")

    assert task.oracle == (
        {"replied": {"gate": "variant"}},
        {"decision": {"gate": "variant", "approved": False}},
    )


def test_a_task_file_that_breaks_the_schema_is_refused(tmp_path: Path) -> None:
    broken = tmp_path / "A99.yaml"
    broken.write_text("id: A99\ntitle: t\nprompt: p\nproject: {source: empty}\nreplies: []\noracle: []\n")

    with pytest.raises(TaskError, match="A99.yaml: the task breaks the task schema: 'budget' is a required"):
        load_task(broken)
