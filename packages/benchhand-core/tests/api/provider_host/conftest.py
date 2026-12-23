# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Fixtures the host's connection tests share: a synthetic provider session and the released-hook gate."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from benchhand_contracts.provider_manifest import ProviderManifest
from job_support import Pids

from .support import Clock, Release, Session, WireLog, manifest


@pytest.fixture
def session(tmp_path: Path, pids: Pids) -> Iterator[Callable[..., Session]]:
    made: list[Session] = []

    def make(
        config: dict[str, Any] | None = None, declared: ProviderManifest | None = None, **options: Any
    ) -> Session:
        made.append(Session(tmp_path, config or {}, declared or manifest(), **options))
        return made[-1]

    yield make
    for each in made:
        with suppress(Exception):
            each.connection.close()
        if each.child.exists():
            pids.known.append(int(each.child.read_text()))


@pytest.fixture
def release(tmp_path: Path) -> Release:
    return Release(tmp_path / "release")


@pytest.fixture
def wire_log(monkeypatch: pytest.MonkeyPatch) -> WireLog:
    return WireLog(monkeypatch)


@pytest.fixture
def clock() -> Iterator[Clock]:
    """A controlled clock, whose scheduler is closed at the end."""
    controlled = Clock()
    yield controlled
    controlled.deadlines.close()
