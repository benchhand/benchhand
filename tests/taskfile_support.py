# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The one way a test reads Taskfile.yml: the tasks `check` runs, the commands a task runs and the tasks it calls."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
TASKFILE = ROOT / "Taskfile.yml"


@cache
def taskfile() -> dict[str, Any]:
    return yaml.safe_load(TASKFILE.read_text(encoding="utf-8"))


def checks() -> list[str]:
    """The tasks `task check` runs side by side."""
    return taskfile()["vars"]["checks"].split()


def _cmds(name: str) -> list[Any]:
    return taskfile()["tasks"][name]["cmds"]


def commands(name: str) -> list[str]:
    """The shell commands of task `name`, in order, without the tasks it calls."""
    found = []
    for cmd in _cmds(name):
        if isinstance(cmd, str):
            found.append(cmd)
        elif "cmd" in cmd:
            found.append(cmd["cmd"])
    return found


def calls(name: str) -> list[tuple[str, dict[str, Any]]]:
    """The tasks task `name` calls (`- task: <name>`), in order, each with the variables it passes."""
    return [
        (cmd["task"], cmd.get("vars", {})) for cmd in _cmds(name) if isinstance(cmd, dict) and "task" in cmd
    ]
