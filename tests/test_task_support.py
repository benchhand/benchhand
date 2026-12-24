# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The environment a test gives the `task` it spawns (bhn-og68a): Task's remote-include cache is the test process's own,
so that tests running side by side never clone into one staging directory."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
import task_support
from task_support import TaskEnv, isolated_task_env


@pytest.fixture(autouse=True)
def _no_pinned_tool_caches(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        task_support, "tool_caches", lambda: {"UV_CACHE_DIR": "/real/uv", "GOCACHE": "/real/go"}
    )


def test_the_remote_include_cache_is_the_one_given_and_git_reads_no_user_config(tmp_path: Path) -> None:
    env = isolated_task_env(tmp_path / "cache", {"PATH": "/bin", "XDG_CACHE_HOME": "/shared"})
    assert env == {
        "PATH": "/bin",
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
        "UV_CACHE_DIR": "/real/uv",
        "GOCACHE": "/real/go",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }


def test_a_tool_cache_the_base_sets_stays_and_the_base_is_not_changed(tmp_path: Path) -> None:
    base = {"UV_CACHE_DIR": "/mine"}
    env = isolated_task_env(tmp_path, base)
    assert (env["UV_CACHE_DIR"], env["GOCACHE"]) == ("/mine", "/real/go")
    assert base == {"UV_CACHE_DIR": "/mine"}


def test_with_no_base_the_environment_of_the_process_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BENCHHAND_TASK_SUPPORT_PROBE", "kept")
    env = isolated_task_env(tmp_path)
    assert (env["BENCHHAND_TASK_SUPPORT_PROBE"], env["XDG_CACHE_HOME"]) == ("kept", str(tmp_path))


def test_the_fixture_gives_every_call_one_cache_that_is_not_the_users(task_env: TaskEnv) -> None:
    first, second = task_env(), task_env({"PATH": "/bin"})
    assert first["XDG_CACHE_HOME"] == second["XDG_CACHE_HOME"]
    assert first["XDG_CACHE_HOME"] != os.environ.get("XDG_CACHE_HOME")


def test_a_tool_that_is_not_installed_pins_no_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()  # the autouse stand-in
    monkeypatch.setenv("PATH", "")
    task_support.tool_caches.cache_clear()
    try:
        assert task_support.tool_caches() == {}
    finally:
        task_support.tool_caches.cache_clear()
