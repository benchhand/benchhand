# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The agent suite's tasks (spec 017 FR-021; plan, The agent tasks; analyze 2026-12-12: A01 to A13)."""

from __future__ import annotations

from pathlib import Path

import pytest
from release_eval.agent_tasks import (
    STARTING_SECONDS,
    STARTING_TURNS,
    TASKS_FOLDER,
    TaskError,
    load_task,
    load_tasks,
    named_tools,
    registered_tool_ids,
)


def test_the_tasks_folder_holds_a01_to_a13_each_valid_against_the_task_schema() -> None:
    tasks = load_tasks()

    assert [task.id for task in tasks] == [f"A{number:02d}" for number in range(1, 14)]


def test_no_prompt_names_a_tool_id_from_the_registry() -> None:
    tool_ids = registered_tool_ids()

    assert "flow.impact" in tool_ids
    assert {task.id: named_tools(task.prompt, tool_ids) for task in load_tasks()} == {
        f"A{number:02d}": [] for number in range(1, 14)
    }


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
