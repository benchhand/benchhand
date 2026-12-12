# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Shared stand-ins for the agent tests: a scripted ``claude`` and a scripted ``benchhand`` on a fresh PATH. No
model runs; ``fixtures/agent/fake_claude.py`` plays the host and ``fake_benchhand.py`` the server."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent / "fixtures" / "agent"
DUMMY_ANTHROPIC = "sk-ant-dummy-0123456789abcdef"  # gitleaks:allow (a fake credential the tests seed)
DUMMY_OPENAI = "sk-dummy-openai-fedcba9876543210"  # gitleaks:allow (a fake credential the tests seed)


def _script(path: Path, *argv: str) -> Path:
    path.write_text("#!/bin/sh\nexec " + " ".join(f"'{part}'" for part in argv) + ' "$@"\n', encoding="utf-8")
    path.chmod(0o755)
    return path


def fake_tools(folder: Path, behaviour: dict[str, Any]) -> tuple[Path, Path]:
    """A ``bin`` folder holding a scripted ``claude`` with ``behaviour``, and a scripted ``benchhand``."""
    bin_folder = folder / "bin"
    bin_folder.mkdir(parents=True)
    behaviour_file = folder / "behaviour.json"
    behaviour_file.write_text(json.dumps(behaviour), encoding="utf-8")
    _script(bin_folder / "claude", sys.executable, str(FIXTURES / "fake_claude.py"), str(behaviour_file))
    benchhand = _script(bin_folder / "benchhand", sys.executable, str(FIXTURES / "fake_benchhand.py"))
    return bin_folder, benchhand


def harness_environ(bin_folder: Path) -> dict[str, str]:
    """The harness environment: the fake tools first on PATH, and both hosts' dummy credentials."""
    return {
        "PATH": f"{bin_folder}{os.pathsep}{os.environ['PATH']}",
        "ANTHROPIC_API_KEY": DUMMY_ANTHROPIC,
        "OPENAI_API_KEY": DUMMY_OPENAI,
    }
