# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The deadline policy of real ``benchhand.toml`` files, for the tests of the provider deadlines."""

from __future__ import annotations

from pathlib import Path

from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.config.limits import REGISTRY, resolve_limits
from benchhand_core.providers import DeadlinePolicy


def load_policy(tmp_path: Path, user: str = "", project: str | None = None) -> DeadlinePolicy:
    """The policy that the user's file `user` and the project's file `project` (none when absent) give."""
    home = tmp_path / "home"
    user_file = home / ".config" / "benchhand" / "benchhand.toml"
    project_file = tmp_path / "project" / "benchhand.toml"
    for file, text in ((user_file, user), (project_file, project)):
        file.parent.mkdir(parents=True, exist_ok=True)
        if text is not None:
            file.write_text(text, encoding="utf-8")
    loaded = load_config(
        ConfigPaths(user_file=user_file, project_file=project_file, home=home),
        limit_paths=REGISTRY.key_paths(),
    )
    return DeadlinePolicy.from_config(loaded.layers, resolve_limits(loaded.layers), loaded.unusable)
