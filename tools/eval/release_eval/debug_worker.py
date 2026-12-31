# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The debug-entry worker of the fuzz targets (spec 017 research R2): a long-lived child that serves one call per
stdin line through the in-process chain on surface ``debug``, so the fuzz targets judge each call from outside
its process. Record validation's ``validate`` op went with the old layout in M5.7 slice (f2).

The harness runs this file by its path with the candidate's interpreter, with ``PYTHONPATH`` cleared, so it imports
only benchhand and the standard library. Until spec 014's ``bound_registry()`` lands, the chain is the one
``benchhand.cli.edge.build_edge`` builds over ``build_chain``, with its context's surface set to ``debug`` (lead
ruling on bhn-ma9cz). The user configuration folder is the worker's ``--user-config`` folder in scratch, never the
host's.

Each request is one JSON object per line, and each reply one JSON line:

- ``{"op": "list", "project": <folder>}``: the tool names offered on ``debug``, as ``{"offered": [...]}``;
- ``{"op": "call", "project": <folder>, "tool": <name>, "arguments": <JSON text>}``: the call's envelope, as
  ``{"envelope": {...}}``; the argument text goes to the chain byte for byte;
- ``{"op": "forget", "project": <folder>}``: the worker closes and drops its setup for the folder, both the CLI's
  edge and the v8 one, as ``{"forgotten": <count>, "close_failed": [<exception type>...]}``. It closes each edge, its
  job service, threads and journal included, before it answers, and names the type of each failure to close one. The
  harness asks it when it deletes the folder and plants it again, so the next call builds the setup on the new one
  rather than keep the journal of the deleted one open;
- ``{"op": "cel_check", "scope": <scope name>, "expression": <text>}``: ``CelHost.check`` of a standalone expression
  against the scope's slot (F4), as ``{"cel": {"accepted": <bool>, "output_type": ..., "issues": [...]}}``, each issue
  with its code, line, column and message. With an ``"activation"``, an accepted expression is also run by
  ``CelHost.eval`` on it, as ``"evaluation": {"value": ..., "unknown": <code or null>, "refused": [<code>...]}``;
- ``{"op": "rule_list", "project": <folder>, "kind": <rule-list kind>, "file": <list file name>}``: the project's
  rule list judged by ``cel.bundle.load_bundle`` with no compiler (F4), as ``{"rule_list": {"accepted": <bool>,
  "findings": [...]}}``. An accepted list's output is evaluated on each of the request's ``"activations"``, as
  ``"evaluations": [...]``, each like a check's ``evaluation``.

A ``call`` may name a ``"surface"``, ``cli`` for an admin tool, which ``debug`` refuses at dispatch (F5's
``rules.compile``). Edge code sets the surface, never a client value, so the worker is that edge code. A request
with ``"v8": true`` runs on ``benchhand mcp``'s edge over a v8 project (``build_edge(..., server=True)``), so the
v8 tools reach the project, its files and its git, as F6, F7 and F8's v8 cells need; without it the edge is the
CLI's one-shot edge. An edge that can't be built, such as the CLI's on a folder that holds the prototype's layout,
which it refuses with ``project.old_layout`` before it binds, is the reply ``{"edge_failed": {"message": <text>,
"findings": [...]}}``, never a crash of the worker.

A ``call`` may carry ``"save": {"path": <path in the project>, "text": <text>, "ordering": <ordering>, "stage":
<bool>}``, F8's editor save (spec 017 research R10), which the worker writes into the file at its ordering's point:
``before`` the call; ``during`` it, after its reads, just before its first ``write_atomic`` or at the first named
fault point of a write it crosses (``benchhand_core.project.faults``: the one-path write of ``record.edit`` crosses
``plan.synced`` before it checks and installs its file), or at its return when it writes nothing; ``after`` it; or ``random``, from a timer ``"delay"`` seconds after the call starts. With
``stage`` the save is also staged in Git, so it changes what a tool that reads the index sees. The reply then holds
``"save": {"at": <where it landed>, "written": {<path>: <sha256>}}``, the bytes of each file the call wrote, and
``"call_seconds"``, how long the call itself took in the worker. A random save's timer is armed at the call's entry,
and its save counts as ``"timer"`` only when it lands strictly inside that measured call: one that lands after the
call returned is ``"timer after return"``, and one at or before its start ``"timer before call"``. Neither
interleaved with anything.

An uncaught exception ends the worker with its traceback on stderr, which O1 reads, and the harness starts a fresh
one."""

from __future__ import annotations

import argparse
import dataclasses
import gc
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import benchhand_core
from benchhand.cli.edge import Edge, EdgeFailed, Host, build_edge
from benchhand.flags import file_provider
from benchhand_contracts.models.cel.bundle_schema import RuleListKind
from benchhand_contracts.models.cel.scope_schema import ScopeSlot
from benchhand_core.cel import CelHost
from benchhand_core.cel.activation import EvalRefused
from benchhand_core.cel.bundle import BundleRefused, Origin, RuleListSource, load_bundle
from benchhand_core.cel.host import PACKAGED_PROFILES, Program
from benchhand_core.cel.profile import DECLARATION_SUFFIX
from benchhand_core.middleware import Surface
from benchhand_core.project.faults import fault_hook
from benchhand_core.storage import atomic

EDGES_KEPT = 8
"""The most project edges the worker keeps. A cell calls a few project copies at a time, and each edge's setup and
registries weigh several MiB, so the worker drops the least recently used past this count: a session-long worker
under its memory cap (bhn-8l6jh)."""
_WRITE_ATOMIC = atomic.write_atomic
_WRITE_ATOMIC_NAME = _WRITE_ATOMIC.__name__
"""Each importing module binds the function by this name, so the worker swaps the name in each module."""


def _host(project: Path, user_config: Path) -> Host:
    """The edge's host as ``Host.current`` gives it for the packaged inputs: ``package_dir`` is the installed
    ``benchhand_core`` folder, where the flow and the scope table lie, and the built-in providers' and the CEL
    profiles' folders are ``Host``'s own defaults."""
    return Host(
        cwd=project,
        user_config_dir=user_config,
        home=None,
        package_dir=Path(benchhand_core.__file__).parent,
        flag_provider=file_provider,
    )


def _edge(project: Path, edges: dict[tuple[Path, bool], Edge], user_config: Path, v8: bool = False) -> Edge:
    """The project's edge, built on first use: with ``v8``, ``benchhand mcp``'s edge over a v8 project, whose session
    is a server session, so the v8 tools reach the project rather than its inspection. ``edges`` holds the
    ``EDGES_KEPT`` most recently used and closes and drops the rest, so a long run's worker holds a few projects' setup and
    registries, not every project's."""
    key = (project, v8)
    edge = edges.pop(key, None)
    if edge is None:
        edge = build_edge(project, _host(project, user_config), server=v8)
    edges[key] = edge
    if len(edges) > EDGES_KEPT:
        edges.pop(next(iter(edges))).close()
        gc.collect()
    return edge


def _forget(project: Path, edges: dict[tuple[Path, bool], Edge]) -> dict:
    """Close and drop the edges built on ``project``, the CLI's and the v8 one. Each is closed (``Edge.close``: its
    serves, its job service and thread with the SQLite journal, its provider host) and dropped whatever happens to
    the others; the reply names the type of each failure to close, never the message, which may hold a path."""
    gone = [key for key in edges if key[0] == project]
    failed: list[str] = []
    for key in gone:
        try:
            edges.pop(key).close()
        except Exception as failure:  # noqa: BLE001 - every edge gets its close, and the harness reads each failure
            failed.append(type(failure).__name__)
    if gone:
        gc.collect()
    return {"forgotten": len(gone), "close_failed": failed}


def _cel_host() -> CelHost:
    """The host over every packaged scope, each by the slot its declaration types."""
    scopes: dict[ScopeSlot, str] = {}
    for entry in PACKAGED_PROFILES.iterdir():
        if entry.name.endswith(DECLARATION_SUFFIX):
            declaration = json.loads(entry.read_text(encoding="utf-8"))
            scopes[ScopeSlot(declaration["slot"])] = declaration["name"]
    return CelHost(scopes)


def _evaluation(host: CelHost, program: Program, activation: dict) -> dict:
    """``program`` evaluated on ``activation``: its value, or the code of the finding that took its place."""
    try:
        evaluation = host.eval(program, activation)
    except EvalRefused as refused:
        return {"value": None, "unknown": None, "refused": [finding.code for finding in refused.findings]}
    value = list(evaluation.value) if isinstance(evaluation.value, tuple) else evaluation.value
    unknown = evaluation.unknown.code if evaluation.unknown is not None else None
    return {"value": value, "unknown": unknown, "refused": []}


def _cel_check(host: CelHost, request: dict) -> dict:
    """One standalone expression, checked against the slot its scope types, and evaluated on the request's
    ``activation`` when it names one and the check accepted it."""
    declaration = json.loads(
        (PACKAGED_PROFILES / f"{request['scope']}{DECLARATION_SUFFIX}").read_text("utf-8")
    )
    result = host.check(ScopeSlot(declaration["slot"]), request["expression"])
    issues = [dataclasses.asdict(issue) for issue in result.issues]
    reply: dict[str, Any] = {
        "accepted": result.program is not None,
        "output_type": result.output_type,
        "issues": issues,
    }
    if "activation" in request and result.program is not None:
        program = host.program(declaration["name"], result.program)
        reply["evaluation"] = _evaluation(host, program, request["activation"])
    return {"cel": reply}


def _rule_list(host: CelHost, request: dict) -> dict:
    """A project's rule list and bundle, judged as the host judges them, with no compile to recover with; a list
    the host accepts is evaluated on each of the request's ``activations``."""
    source = RuleListSource(
        Origin.project, RuleListKind(request["kind"]), request["file"], Path(request["project"])
    )
    try:
        loaded = load_bundle(host, source)
    except BundleRefused as refused:
        findings = [finding.model_dump(mode="json", exclude_none=True) for finding in refused.findings]
        return {"rule_list": {"accepted": False, "findings": findings}}
    evaluations = [
        _evaluation(host, loaded.output, activation) for activation in request.get("activations", [])
    ]
    return {"rule_list": {"accepted": True, "findings": [], "evaluations": evaluations}}


def _reply(request: dict, edges: dict[tuple[Path, bool], Edge], user_config: Path, host: CelHost) -> dict:
    if request["op"] == "cel_check":
        return _cel_check(host, request)
    if request["op"] == "rule_list":
        return _rule_list(host, request)
    project = Path(request["project"])
    if request["op"] == "forget":
        return _forget(project, edges)
    try:
        edge = _edge(project, edges, user_config, bool(request.get("v8", False)))
    except EdgeFailed as failed:
        findings = [finding.model_dump(mode="json", exclude_none=True) for finding in failed.findings]
        return {"edge_failed": {"message": str(failed), "findings": findings}}
    if request["op"] == "list":
        return {"offered": sorted(edge.registry.view(Surface.debug))}
    arguments = request["arguments"].encode("utf-8")
    context = edge.context(Surface(request.get("surface", Surface.debug)), request["tool"], arguments)

    def call() -> dict:
        envelope = edge.chain.call(request["tool"], arguments, context)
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


AFTER_RETURN = "timer after return"
BEFORE_CALL = "timer before call"
GIT_SECONDS = 30.0


def _stage(project: Path, path: str) -> None:
    """``git add`` of the editor's saved file, so the index holds the save."""
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    subprocess.run(
        ["git", "add", "--", path],
        cwd=project,
        env=environment,
        check=True,
        capture_output=True,
        timeout=GIT_SECONDS,
    )


def _call_saving(project: Path, save: dict[str, Any], call: Callable[[], dict]) -> dict:
    """The call, with the editor's save written at its ordering's point. A random save's timer is armed at the call's
    entry, once the hooks are in, and the save counts as ``timer`` only when it started strictly inside the call's
    measured interval, the ``call_seconds`` the reply reports."""
    landed: dict[str, Any] = {"at": None, "written": {}}
    lock = threading.Lock()
    ordering = save["ordering"]
    timer_landed: list[float] = []

    def editor_save(at: str) -> None:
        with lock:
            if landed["at"] is None:
                (project / save["path"]).write_text(save["text"], encoding="utf-8")
                if save.get("stage"):
                    _stage(project, save["path"])
                landed["at"] = at

    def timer_save() -> None:
        timer_landed.append(time.monotonic())  # a random save is the only one its call makes
        editor_save("timer")

    timer = threading.Timer(float(save.get("delay", 0.0)), timer_save)
    if ordering == "before":
        editor_save("before")
    hook = (lambda: editor_save("write")) if ordering == "during" else (lambda: None)
    with (
        _watched_writes(project, landed["written"], hook),
        fault_hook(lambda _point: hook()),
    ):
        started = time.monotonic()
        if ordering == "random":
            timer.start()
        envelope = call()
        ended = time.monotonic()
    if ordering == "during":
        editor_save("return")
    if ordering == "random":
        timer.join()
    if ordering == "after":
        editor_save("after")
    landed["at"] = _timer_landing(landed["at"], timer_landed, started, ended)
    return {"envelope": envelope, "save": landed, "call_seconds": ended - started}


def _timer_landing(at: str | None, timer_landed: list[float], started: float, ended: float) -> str | None:
    """Where the save landed: ``at`` unless a random save's timer wrote it, which counts as ``timer`` only strictly
    inside the call's measured interval."""
    if not timer_landed:
        return at
    if timer_landed[0] <= started:
        return BEFORE_CALL
    return AFTER_RETURN if timer_landed[0] >= ended else "timer"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user-config", type=Path, required=True)
    user_config = parser.parse_args().user_config
    edges: dict[tuple[Path, bool], Edge] = {}
    host = _cel_host()
    for line in sys.stdin:
        sys.stdout.write(json.dumps(_reply(json.loads(line), edges, user_config, host)) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
