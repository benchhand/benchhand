# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What Taskfile.yml selects (the checks, the seed, the marks, the inputs, the write targets) is written into its
commands, so no environment variable or `NAME=value` argument can change it; and how the argument tasks read an
omitted, an empty and a spaced argument, as the justfile they replace did."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import taskfile_support
from task_support import TaskEnv

ROOT = taskfile_support.ROOT
TASK = shutil.which("task")
COLOUR = re.compile(r"\x1b\[[0-9;]*m")
# What Task 3.55 prints while it loads a remote include, with its cache warm or cold (Taskfile.yml's two includes).
LOADER = (
    "checking cache for ",
    "cache found",
    "no cache found",
    "downloading remote file: ",
    "found remote file at ",
    "caching ",
    "failed to fetch remote file: ",
    "task: dynamic variable: ",
)
DATA = "packages/benchhand-core/src/benchhand_core/flow/data"

pytestmark = pytest.mark.skipif(TASK is None, reason="needs task")

# Every value that once lived in a top-level `vars:` and picked a check, a test, an input or a write target.
SELECTORS = (
    "checks",
    "shard_seed",
    "pr_marks",
    "celcheck",
    "rule_lists_dir",
    "rule_list_stems",
    "bin",
    "schemas",
    "generated",
)
# The tasks CI's shard and lint jobs, and the contract and bundle checks, run: each with the arguments it takes.
CI_TASKS = (
    ["check"],
    ["test-shard", "--", "1", "4"],
    ["test-shard-no-cov", "--", "1", "4"],
    ["test-shard-pr", "--", "1", "4"],
    ["test-shards-complete", "--", "4"],
    ["lint"],
    ["test-go"],
    ["contracts"],
    ["contracts-check"],
    ["contracts-validate"],
    ["contracts-drift"],
    ["contracts-drift-push"],
    ["cel-bundles"],
    ["cel-bundles-check"],
    ["cel-bundles-recompile"],
)


def _dry(args: list[str], env: dict[str, str]) -> str:
    """What `task` would run for `args`, verbose so that a silent task prints its commands too."""
    assert TASK is not None
    done = subprocess.run(
        [TASK, "--taskfile", str(ROOT / "Taskfile.yml"), "--dir", str(ROOT), "--dry", "--verbose", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    # Task loads its remote includes (hygiene, package) concurrently, so what it says about them comes in any order,
    # on stdout and on stderr: the cache lookups, the downloads of a cold cache and the dynamic variables each include
    # sets. None of it says what a task runs. Task colours these lines, so the colour codes go first.
    plain = (COLOUR.sub("", line) for line in (done.stdout + done.stderr).splitlines())
    return "\n".join(line for line in plain if not line.startswith(LOADER))


def _hostile_env() -> dict[str, str]:
    """The inherited environment with every selector set to a value that would be wrong, in both cases."""
    env = dict(os.environ)
    for name in SELECTORS:
        env[name] = env[name.upper()] = "nothing /tmp/x"
    return env


def test_no_environment_variable_and_no_name_value_argument_changes_what_ci_runs(task_env: TaskEnv) -> None:
    """On Task 3.55.0 an inherited variable didn't override a declared one, but `NAME=value` after the task name did.
    With the values written into the commands neither reaches them."""
    hostile = [f"{name}=nothing /tmp/x" for name in SELECTORS]
    for args in CI_TASKS:
        clean = _dry(args, task_env())
        name, rest = args[:1], args[1:]
        assert _dry(args, task_env(_hostile_env())) == clean, args
        assert _dry([*name, *hostile, *rest], task_env()) == clean, args
        assert "nothing" not in clean.replace("nothing is left", ""), args


def test_the_checks_the_shards_and_the_pull_request_marks_are_the_ones_written_in_the_commands() -> None:
    checks = taskfile_support.checks()
    assert len(checks) == len(set(checks))
    assert {"test", "lint", "cel-crosscheck", "cel-bundles-check", "contracts-check"} <= set(checks)
    seeds = {
        re.search(r"--randomly-seed=(\d+)", cmd)[1]  # type: ignore[index]
        for name in ("test-shard", "test-shard-no-cov", "test-shard-pr", "test-shards-complete")
        for cmd in taskfile_support.commands(name)
    }
    assert seeds == {"0"}
    assert "not heavy" in taskfile_support.commands("test-shard-pr")[0]


def _script_value(task: str, name: str) -> str:
    found = re.search(
        rf'^\s*{name}=(?:"([^"]*)"|(\S+))$', "\n".join(taskfile_support.commands(task)), re.MULTILINE
    )
    assert found is not None, (task, name)
    return found[1] or found[2]


def test_the_rule_lists_each_task_names_are_the_ones_shipped() -> None:
    stems = {
        task: _script_value(task, "stems").split()
        for task in ("cel-bundles", "cel-bundles-check", "cel-bundles-recompile")
    }
    shipped = sorted(path.name.removesuffix(".cel.toml") for path in (ROOT / DATA).glob("*.cel.toml"))
    assert {task: sorted(found) for task, found in stems.items()} == dict.fromkeys(stems, shipped)
    assert _script_value("cel-bundles", "lists") == DATA
    assert (ROOT / DATA).is_dir()


def test_the_two_drift_checks_name_the_same_generated_directories() -> None:
    generated = {
        _script_value(task, "generated").split().__repr__()
        for task in ("contracts-drift", "contracts-drift-push")
    }
    assert len(generated) == 1
    for directory in _script_value("contracts-drift", "generated").split():
        assert (ROOT / directory).is_dir(), directory


# --- the arguments ---------------------------------------------------------------------------------------------


def _task_with_stubs(
    tmp_path: Path, task_env: TaskEnv, *args: str
) -> tuple[subprocess.CompletedProcess[str], dict[str, list[str]]]:
    """Run a task with stand-ins for `uv` and `go` that record the arguments each call got, one per line."""
    assert TASK is not None
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for tool in ("uv", "go"):
        stub = stubs / tool
        log = tmp_path / f"{tool}.argv"
        stub.write_text(
            f'#!/bin/sh\n{{ for a in "$@"; do printf "%s\\n" "$a"; done; echo --; }} >> "{log}"\n',
            encoding="utf-8",
        )
        stub.chmod(0o755)
    done = subprocess.run(
        [TASK, "--taskfile", str(ROOT / "Taskfile.yml"), "--dir", str(ROOT), *args],
        capture_output=True,
        text=True,
        check=False,
        env=task_env({"PATH": f"{stubs}:/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path)}),
        timeout=60,
    )
    calls: dict[str, list[str]] = {}
    for tool in ("uv", "go"):
        log = tmp_path / f"{tool}.argv"
        calls[tool] = log.read_text(encoding="utf-8").split("--\n")[:-1] if log.exists() else []
    return done, {tool: [call.rstrip("\n") for call in found] for tool, found in calls.items()}


def _paths_after_tool(call: str) -> list[str]:
    argv = call.split("\n")
    return argv[argv.index("--tool") + 2 :]


def test_cel_crosscheck_without_arguments_checks_the_three_default_files(
    tmp_path: Path, task_env: TaskEnv
) -> None:
    done, calls = _task_with_stubs(tmp_path, task_env, "cel-crosscheck")
    assert done.returncode == 0, done.stderr
    assert _paths_after_tool(calls["uv"][-1]) == [
        "tests/fixtures/cel/legacy-flow.yaml",
        f"{DATA}/flow.toml",
        "tests/fixtures/cel/slot-expressions.yaml",
    ]


def test_cel_crosscheck_passes_each_path_as_one_argument_even_with_a_space_or_a_quote(
    tmp_path: Path, task_env: TaskEnv
) -> None:
    done, calls = _task_with_stubs(
        tmp_path, task_env, "cel-crosscheck", "--", "path with spaces.yaml", 'it\'s "x".yaml', "$HOME"
    )
    assert done.returncode == 0, done.stderr
    assert _paths_after_tool(calls["uv"][-1]) == ["path with spaces.yaml", 'it\'s "x".yaml', "$HOME"]


def test_cel_crosscheck_with_only_an_empty_argument_gives_the_checker_no_path_not_the_defaults(
    tmp_path: Path, task_env: TaskEnv
) -> None:
    done, calls = _task_with_stubs(tmp_path, task_env, "cel-crosscheck", "--", "")
    assert done.returncode == 0, done.stderr
    assert _paths_after_tool(calls["uv"][-1]) == []


def test_cel_crosscheck_drops_an_empty_argument_among_paths(tmp_path: Path, task_env: TaskEnv) -> None:
    done, calls = _task_with_stubs(tmp_path, task_env, "cel-crosscheck", "--", "a.yaml", "", "b c.yaml")
    assert done.returncode == 0, done.stderr
    assert _paths_after_tool(calls["uv"][-1]) == ["a.yaml", "b c.yaml"]


def _output_of(call: str) -> str:
    argv = call.split("\n")
    return argv[argv.index("-o") + 1]


def test_cel_tool_builds_into_the_default_path_only_when_none_is_given(
    tmp_path: Path, task_env: TaskEnv
) -> None:
    done, calls = _task_with_stubs(tmp_path, task_env, "cel-tool")
    assert done.returncode == 0, done.stderr
    assert _output_of(calls["go"][-1]) == f"{ROOT}/build/celcheck/benchhand-celcheck"


def test_cel_tool_passes_an_explicit_empty_path_as_an_empty_output_as_just_did(
    tmp_path: Path, task_env: TaskEnv
) -> None:
    done, calls = _task_with_stubs(tmp_path, task_env, "cel-tool", "--", "")
    assert done.returncode == 0, done.stderr
    assert _output_of(calls["go"][-1]) == ""


@pytest.mark.parametrize("name", ["cel-bundles-check", "cel-bundles-recompile"])
def test_the_bundle_tasks_refuse_an_empty_folder_rather_than_use_the_shipped_one(
    tmp_path: Path, name: str, task_env: TaskEnv
) -> None:
    done, calls = _task_with_stubs(tmp_path, task_env, name, "--", "")
    assert done.returncode != 0
    assert f"{name}: the folder is empty" in done.stderr
    assert calls["go"] == []  # nothing was built or run against another folder


@pytest.mark.parametrize("name", ["cel-bundles-check", "cel-bundles-recompile"])
def test_the_bundle_tasks_with_no_argument_go_on_to_build_for_the_shipped_folder(
    tmp_path: Path, name: str, task_env: TaskEnv
) -> None:
    """The stand-in `go` builds no tool, so the task stops at the missing one; what matters is that it got that far."""
    _, calls = _task_with_stubs(tmp_path, task_env, name)
    assert len(calls["go"]) == 1
