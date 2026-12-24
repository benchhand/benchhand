# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the host tests share: the edge ``benchhand`` builds from this checkout in a project of the user's."""

from __future__ import annotations

from pathlib import Path

import pytest
from benchhand.cli.edge import Edge, Host, build_edge


def checkout_edge(root: Path, monkeypatch: pytest.MonkeyPatch) -> Edge:
    """The edge ``benchhand`` builds from this checkout in a project of the user's: ``Host.current()``, given no
    built-in folder or manifest, with the user's folders, the environment cache and the project in ``root``, all
    fresh. It reads the user's file as it is, so nothing lists the manifest."""
    project = root / "project"
    (project / "design").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(root / "home"))
    for name in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(name, str(root / "home" / name.lower()))
    monkeypatch.setenv("BENCHHAND_CACHE_DIR", str(root / "cache"))
    for name in ("BENCHHAND_STATE_DIR", "BENCHHAND_WHEELHOUSE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(project)
    return build_edge(None, Host.current())
