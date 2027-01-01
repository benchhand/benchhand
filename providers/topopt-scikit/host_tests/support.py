# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the host tests share: the edge ``benchhand`` builds from this checkout in a project of the user's. The saved
version and build job directory of a part they run on come from ``staged_build_support.hand_built``, which a core
test reads through the evidence reader on every pull request."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand_core.project.open import Opened, open_project


def checkout_edge(root: Path, monkeypatch: pytest.MonkeyPatch, *, server: bool = False) -> Edge:
    """The edge ``benchhand`` builds from this checkout in a project of the user's: ``Host.current()``, given no
    built-in folder or manifest, with the user's folders, the environment cache and the project in ``root``, all
    fresh. It reads the user's file as it is, so nothing lists the manifest. The project is a new v8 one, opened.
    Without ``server`` the edge is a one-shot command's, run in the project folder. With it, the edge is the server's,
    started on the project as ``benchhand mcp --project`` does: a server binds its project from that option or a
    client's roots, never from the working folder, so a build job directory in it is the core's to read."""
    project = root / "project"
    project.mkdir(parents=True)
    opened = open_project(project, init=True)
    assert isinstance(opened, Opened), opened
    monkeypatch.setenv("HOME", str(root / "home"))
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(root / "home" / name.lower()))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(root / "cache"))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_WHEELHOUSE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(project)
    return build_edge(project if server else None, Host.current(), server=server)
