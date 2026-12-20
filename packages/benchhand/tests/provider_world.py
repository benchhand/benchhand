# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Shared by the CLI tests that run real providers: a manifest of the core tests' synthetic provider, and a world of
a project, a user folder that lists the manifests through a real ``benchhand.toml``, and the host over them."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.middleware import CallContext, Surface
from benchhand_core.providers import InputRoots, ProviderHost

SYNTHETIC = (
    Path(__file__).resolve().parents[2] / "benchhand-core" / "tests" / "fixtures" / "synthetic_provider.py"
)

CLI_RUN = {"hooks": [{"kind": "cli", "id": "run"}]}
"""The ``initialize`` reply keys that make the synthetic provider declare ``cli/run``."""


def manifest_text(  # noqa: PLR0913  (each keyword is one line of the manifest)
    name: str,
    *,
    access: str = "read",
    config: dict[str, Any] | None = None,
    command: list[str] | None = None,
    environment: str = 'kind = "system"',
    resident: bool = False,
) -> str:
    """A manifest of one ``cli`` entry, ``probe``, whose provider is the synthetic one run with ``config``."""
    given = {"log": "/dev/null", "reply": CLI_RUN, **(config or {})}
    program = command or [sys.executable, str(SYNTHETIC), json.dumps(given)]
    return "\n".join(
        [
            f'name = "{name}"',
            'version = "1.2.3"',
            'kinds = ["cli"]',
            f"command = {json.dumps(program)}",
            f"resident = {str(resident).lower()}",
            "",
            "[protocol]",
            "min = 1",
            "max = 1",
            "",
            "[[hooks]]",
            'kind = "cli"',
            'id = "run"',
            "",
            "[[cli]]",
            'name = "probe"',
            'summary = "Checks the provider"',
            f'access = "{access}"',
            "",
            "[environment]",
            environment,
            "",
            "[needs]",
            "freecad = false",
            "chromium = false",
            "network = false",
            "",
        ]
    )


@dataclass
class World:
    """A project, a user folder with a ``benchhand.toml`` that lists each provider, and the host over them."""

    root: Path
    providers: dict[str, Path]

    @property
    def project(self) -> Path:
        return self.root / "project"

    @property
    def user(self) -> Path:
        return self.root / "user"

    def roots(self) -> InputRoots:
        return InputRoots(
            project=self.project,
            user_config=self.user,
            package=(self.root / "builtin",),
            provider=(self.root / "site",),
        )

    def host(self, extra: str = "", **options: Any) -> ProviderHost:
        loaded = load_config(
            ConfigPaths(
                user_file=self.user / "benchhand.toml",
                project_file=self.project / "benchhand.toml",
                home=self.root / "home",
            )
        )
        return ProviderHost(
            loaded,
            project_root=self.project,
            builtin_root=self.root / "builtin",
            roots=[self.root / "site"],
            input_roots=self.roots(),
            **options,
        )

    def context(self, call_id: str = "call-1", surface: Surface = Surface.cli) -> CallContext:
        roots = self.roots()
        return CallContext(
            project_root=roots.project,
            session_id="session",
            call_id=call_id,
            benchhand_version="0.0.0",
            surface=surface,
            user_config_root=roots.user_config,
            package_roots=roots.package,
            provider_roots=roots.provider,
        )


def world(root: Path, manifests: dict[str, str], settings: str = "") -> World:
    """The providers ``manifests`` (by name) listed by the user's ``benchhand.toml``, whose ``[providers]`` table
    also holds the lines of ``settings``."""
    for folder in ("project", "builtin", "site", "user"):
        (root / folder).mkdir(exist_ok=True)
    paths: dict[str, Path] = {}
    for name, text in manifests.items():
        (root / "user" / name).mkdir(parents=True, exist_ok=True)
        paths[name] = root / "user" / name / "benchhand-provider.toml"
        paths[name].write_text(text)
    listing = json.dumps([f"{name}/benchhand-provider.toml" for name in manifests])
    (root / "user" / "benchhand.toml").write_text(f"[providers]\n{settings}\nmanifests = {listing}\n")
    return World(root, paths)
