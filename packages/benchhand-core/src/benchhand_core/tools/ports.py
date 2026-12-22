# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ports a tool body may need from its edge (spec 014, research R3 and R4; data-model.md, ``ToolPorts``). Each
port is a protocol here, and the edge supplies an implementation on its ``RunInputs``, so a body factory binds it
like the run's configuration. The edge's state stays out of ``CallContext``, whose fields spec 011 fixes.

- ``ProjectSession``: the session's project binding, which ``project.open`` reads and sets.
- ``JobServicePort``: the process's job service. Each operation runs on the job thread that owns the service and its
  journal connection, so an SQLite connection is never used outside the thread that opened it (research R4).

``OneShotSession`` and ``NoJobService`` serve a run of one command, the command line's and ``debug call``'s
(spec 014, FR-019). That run's project is the one resolved at start, nothing binds after it, and no job thread
runs.

An edge module reaches this module only through ``benchhand_core.middleware``, the gate, which re-exports it
(spec 011, FR-022; ``tests/test_call_path_imports.py``)."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from benchhand_core.jobs.service import JobService


@dataclass(frozen=True)
class ProjectBinding:
    """The session's project (data-model.md, ``ProjectBinding``): its resolved folder and what bound it."""

    root: Path
    """The resolved project folder."""
    source: str
    """What bound it, in the vocabulary of ``project.open``'s payload ``source``: ``option``, ``root``,
    ``working_directory`` or ``project_open``. ``project.open``'s body checks it against that contract."""


class BindRefused(Exception):
    """``ProjectSession.bind`` refused the folder, and the session keeps ``binding``: it is bound to another
    folder, or it takes no binding after start. The text names no path."""

    def __init__(self, binding: ProjectBinding | None) -> None:
        self.binding = binding
        super().__init__("the session keeps its project")


class ProjectSession(Protocol):
    """The session's project binding. Unbound to bound happens once; a bound session accepts only its own folder
    again, and nothing unbinds it (data-model.md, ``ProjectBinding``)."""

    def binding(self) -> ProjectBinding | None:
        """The binding in force, or None while no project is bound."""
        ...

    def bind(self, folder: Path) -> ProjectBinding:
        """Bind the session to ``folder``, an absolute path, and return the binding in force. Raises ``BindRefused``
        when the session keeps another binding or takes none. That the folder holds a record is the caller's
        check."""
        ...

    def accepts(self, folder: Path) -> bool:
        """Whether ``bind`` would take ``folder``, an absolute path, asked before anything is opened, so a folder
        the session refuses is never written. It changes nothing."""
        ...


class JobServiceUnavailable(RuntimeError):
    """The run has no job service: no job thread runs, so no job operation can be answered."""


class JobServiceShuttingDown(JobServiceUnavailable):
    """The ``shutting-down`` outcome (research R11): the job thread's queue closed at the first end signal before
    the operation started, so it never ran. The job body answers ``refused`` with its audit entry."""


class JobServicePort(Protocol):
    """The process's job service, reached only through the thread that owns it (research R4)."""

    def run[T](self, operation: Callable[[JobService], T], /) -> T:
        """Run ``operation`` on the job service on the job thread, wait for it and return its answer, or raise what
        it raised. Raises ``JobServiceUnavailable`` when the run has no job service, and its subclass
        ``JobServiceShuttingDown`` when shutdown closed the queue before the operation started."""
        ...


@dataclass(frozen=True)
class OneShotSession:
    """The session of a run of one command: bound at start or never, and ``bind`` changes nothing after start
    (FR-019). It accepts its own folder again, and refuses any other folder, and every folder while unbound."""

    start: ProjectBinding | None
    """The binding the run resolved at start, or None outside a project."""

    def binding(self) -> ProjectBinding | None:
        return self.start

    def bind(self, folder: Path) -> ProjectBinding:
        if self.accepts(folder) and self.start is not None:
            return self.start
        raise BindRefused(self.start)

    def accepts(self, folder: Path) -> bool:
        return self.start is not None and Path(os.path.realpath(folder)) == self.start.root


class NoJobService:
    """The job port of a run with no job thread: every operation is refused before it runs."""

    def run[T](self, _operation: Callable[[JobService], T], /) -> T:
        raise JobServiceUnavailable("this run starts no job service")
