# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The debug-entry worker of the fuzz targets (spec 017 research R2): a long-lived child that serves one call per
stdin line through the in-process chain on surface ``debug``, so F1 and F2 judge each call from outside its
process.

The harness runs this file by its path with the candidate's interpreter, with ``PYTHONPATH`` cleared, so it imports
only benchhand and the standard library. Until spec 014's ``bound_registry()`` lands, the chain is the one
``benchhand.cli.edge.build_edge`` builds over ``build_chain``, with its context's surface set to ``debug`` (lead
ruling on bhn-ma9cz). The user configuration folder is the worker's ``--user-config`` folder in scratch, never the
host's.

Each request is one JSON object per line, and each reply one JSON line:

- ``{"op": "list", "project": <folder>}``: the tool names offered on ``debug``, as ``{"offered": [...]}``;
- ``{"op": "call", "project": <folder>, "tool": <name>, "arguments": <JSON text>}``: the call's envelope, as
  ``{"envelope": {...}}``; the argument text goes to the chain byte for byte;
- ``{"op": "validate", "project": <folder>}``: record validation's findings, as ``{"findings": [...]}``.

A ``call`` may carry ``"save": {"path": <path in the project>, "text": <text>, "ordering": <ordering>}``, F8's
editor save (spec 017 research R10), which the worker writes into the file at its ordering's point: ``before`` the
call; ``during`` it, just before the call's first ``write_atomic``, after its reads, or at its return when it writes
nothing; ``after`` it; or ``random``, from a timer ``"delay"`` seconds after the call starts. The reply then holds
``"save": {"at": <where it landed>, "written": {<path>: <sha256>}}``, the bytes of each file the call wrote.

An uncaught exception ends the worker with its traceback on stderr, which O1 reads, and the harness starts a fresh
one."""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import sys
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import benchhand
from benchhand.cli.edge import Edge, Host, build_edge
from benchhand.flags import file_provider
from benchhand_core.middleware import Surface
from benchhand_core.record.validate import validate
from benchhand_core.storage import atomic

_WRITE_ATOMIC = atomic.write_atomic
_WRITE_ATOMIC_NAME = _WRITE_ATOMIC.__name__
"""Each importing module binds the function by this name, so the worker swaps the name in each module."""


def _host(project: Path, user_config: Path) -> Host:
    return Host(
        cwd=project,
        user_config_dir=user_config,
        home=None,
        package_dir=Path(benchhand.__file__).parent,
        flag_provider=file_provider,
    )


def _reply(request: dict, edges: dict[Path, Edge], user_config: Path) -> dict:
    project = Path(request["project"])
    if request["op"] == "validate":
        return {
            "findings": [finding.model_dump(mode="json", exclude_none=True) for finding in validate(project)]
        }
    edge = edges.get(project)
    if edge is None:
        edge = edges[project] = build_edge(project, _host(project, user_config))
    if request["op"] == "list":
        return {"offered": sorted(edge.registry.view(Surface.debug))}
    context = dataclasses.replace(edge.context(), surface=Surface.debug)

    def call() -> dict:
        envelope = edge.chain.call(request["tool"], request["arguments"].encode("utf-8"), context)
        return envelope.to_wire()

    if "save" in request:
        return _call_saving(project, request["save"], call)
    return {"envelope": call()}


@contextmanager
def _watched_writes(
    project: Path, written: dict[str, str], before_write: Callable[[], None]
) -> Iterator[None]:
    """Every benchhand module's ``write_atomic`` runs ``before_write`` first and records what it wrote."""

    def watched(path: Path, data: bytes) -> None:
        before_write()
        _WRITE_ATOMIC(path, data)
        try:
            name = Path(path).resolve().relative_to(project.resolve()).as_posix()
        except ValueError:
            name = str(path)
        written[name] = hashlib.sha256(data).hexdigest()

    modules = [
        module
        for name, module in list(sys.modules.items())
        if name.startswith("benchhand") and getattr(module, _WRITE_ATOMIC_NAME, None) is _WRITE_ATOMIC
    ]
    for module in modules:
        setattr(module, _WRITE_ATOMIC_NAME, watched)
    try:
        yield
    finally:
        for module in modules:
            setattr(module, _WRITE_ATOMIC_NAME, _WRITE_ATOMIC)


def _call_saving(project: Path, save: dict[str, Any], call: Callable[[], dict]) -> dict:
    """The call, with the editor's save written at its ordering's point."""
    landed: dict[str, Any] = {"at": None, "written": {}}
    lock = threading.Lock()
    ordering = save["ordering"]

    def editor_save(at: str) -> None:
        with lock:
            if landed["at"] is None:
                (project / save["path"]).write_text(save["text"], encoding="utf-8")
                landed["at"] = at

    timer = threading.Timer(float(save.get("delay", 0.0)), editor_save, args=("timer",))
    if ordering == "before":
        editor_save("before")
    if ordering == "random":
        timer.start()
    hook = (lambda: editor_save("write")) if ordering == "during" else (lambda: None)
    with _watched_writes(project, landed["written"], hook):
        envelope = call()
    if ordering == "during":
        editor_save("return")
    if ordering == "random":
        timer.join()
    if ordering == "after":
        editor_save("after")
    return {"envelope": envelope, "save": landed}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-config", type=Path, required=True)
    user_config = parser.parse_args().user_config
    edges: dict[Path, Edge] = {}
    for line in sys.stdin:
        sys.stdout.write(json.dumps(_reply(json.loads(line), edges, user_config)) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
