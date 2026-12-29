# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``benchhand serve`` hosts this process runs, one per project (design-v8.8-m6 §M6.1, serve from MCP; bead
bhn-bn3w.9.4).

``serve.start`` and ``benchhand mcp --serve`` start the preview host (:mod:`~benchhand_core.preview.host`) in a
thread of this process, on ``127.0.0.1`` and a free port, so it ends with the process: no host outlives the server
that started it, whatever ends it. A project, by its resolved folder, has at most one: a second start gives the URL
of the one running and starts nothing. :func:`stop` stops one and waits for its socket to close, so its URL no longer
answers; :func:`stop_all` stops each, as a server's close does.

A host is made outside the registry's lock: making one reads the project's Git and its jobs journal, so a slow read
holds only the starts and stops of that one project, never :func:`running` or another project's start (bead
bhn-bwoeb)."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from benchhand_contracts import Finding

from benchhand_core.config.limits import ResolvedLimits
from benchhand_core.preview.api_diff import Kernel
from benchhand_core.preview.host import PreviewHost, start
from benchhand_core.project.open import Refused

__all__ = ["Started", "running", "start_for", "stop", "stop_all"]

STOP_WAIT_S: Final = 10.0
"""The longest :func:`stop` waits for a host's thread once its serving loop was asked to end."""


@dataclass(frozen=True)
class Started:
    """The URL of the project's host, and whether this call started it."""

    url: str
    started: bool


@dataclass(frozen=True)
class _Running:
    host: PreviewHost
    thread: threading.Thread


_LOCK = threading.Lock()
_RUNNING: dict[Path, _Running] = {}
_STARTING: dict[Path, threading.Lock] = {}
"""One lock for each project ever started: its start and its stop each hold it, so a project has one host at most and
a stop never misses a host made while it ran. :data:`_LOCK` is held only to read and change the two maps."""


def _gate(key: Path) -> threading.Lock:
    with _LOCK:
        return _STARTING.setdefault(key, threading.Lock())


def _alive(key: Path) -> _Running | None:
    with _LOCK:
        found = _RUNNING.get(key)
    return found if found is not None and found.thread.is_alive() else None


def start_for(
    folder: Path, *, kernel: Kernel | None = None, limits: ResolvedLimits | None = None
) -> Started | Refused | Finding:
    """The host of the project at ``folder``: the one running, or a new one on a free port; else why none starts,
    the open's refusal or ``cli.port_unavailable``."""
    key = folder.resolve()
    found = _alive(key)
    if found is not None:
        return Started(found.host.url, started=False)
    with _gate(key):
        found = _alive(key)
        if found is not None:
            return Started(found.host.url, started=False)
        host = start(key, kernel=kernel, limits=limits)
        if not isinstance(host, PreviewHost):
            return host
        thread = threading.Thread(target=host.serve, name=f"benchhand-serve-{host.port}", daemon=True)
        thread.start()
        with _LOCK:
            _RUNNING[key] = _Running(host, thread)
        return Started(host.url, started=True)


def running(folder: Path) -> str | None:
    """The URL of the host of the project at ``folder``, None when none runs."""
    with _LOCK:
        found = _RUNNING.get(folder.resolve())
        return found.host.url if found is not None and found.thread.is_alive() else None


def stop(folder: Path) -> bool:
    """Stop the host of the project at ``folder`` and wait until its socket is closed; False when none ran."""
    key = folder.resolve()
    with _gate(key), _LOCK:
        found = _RUNNING.pop(key, None)
    if found is None or not found.thread.is_alive():
        return False
    _ended(found)
    return True


def stop_all() -> None:
    """Stop every host this process runs."""
    with _LOCK:
        found = list(_RUNNING.values())
        _RUNNING.clear()
    for each in found:
        if each.thread.is_alive():
            _ended(each)


def _ended(found: _Running) -> None:
    found.host.stop()
    found.thread.join(STOP_WAIT_S)
