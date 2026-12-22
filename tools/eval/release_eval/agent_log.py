# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ordered log of one agent run (spec 017 FR-021, FR-047): the scripted user's replies and the tool events, in
the order they happened, one JSON line each. Every entry keeps only the named fields of its kind; raw host output
goes to the run's scratch file and never here.

The kinds:

- ``launch``, ``resume``: a host invocation starts; ``tree`` is the project's digest outside ``.benchhand/``.
- ``host_end``: it ended; its ``exit``, ``breach``, ``turns``, whether its output shows the run's ``session``
  continued, whether that output was ``readable`` as the host's event stream, whether it held a ``traceback``, the
  wall-clock time ``at`` which it ended, the ``tree`` digest, and whether the runner's process census watched its
  memory throughout, ``monitored``.
- ``relay_start``: a relay the host started is about to start the server; ``relay`` is that relay's own id.
- ``relay_end``: that relay read the server's stderr to its end and logged every entry of it, so no ``crash``
  marker of its server is still pending. A ``relay_start`` with no ``relay_end`` leaves O1 incomplete.
- ``call_start``: the relay is about to forward a benchhand tool call: ``tool`` and the wall-clock time ``at``.
  The ``tool`` of a ``call_start`` or a ``call`` is a tool id of the published registry, exactly as the host sent
  it, or ``UNLISTED_TOOL`` for any other name.
- ``call``: a benchhand tool call the relay carried: ``tool``, ``status``, the ``envelope``, the ``seconds`` it
  took, the ``before`` and ``after`` tree digests, each path the call ``changed`` with its snapshot values, and
  for each decision file it changed the ``approvals`` digest of that file's approval (``approval_digest``).
- ``crash``: a traceback in the runtime diagnostics of ``source``, which is ``server``; never its text.
- ``trace``: a provider host trace line the relay read from the server (FR-023): ``runtime`` and ``step``.
- ``host_tool``: a tool of the host's own the agent used (FR-022).
- ``gate_wait``: the last call left a next action that waits on the user, for ``gate`` when it names one.
- ``reply``: the harness's reply, scripted or the fixed one, with its ``gate`` and ``approves``.
- ``sentinel``: O7's result on the sentinel project.
- ``blocked``: why the run can't be judged as run (FR-021, FR-022, FR-047).
- ``end``: why the run ended: ``done``, ``timeout``, ``turns``, ``breach`` (a memory or scratch cap) or ``blocked``."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import yaml

FIELDS: Mapping[str, tuple[str, ...]] = {
    "launch": ("tree",),
    "resume": ("tree",),
    "host_end": ("exit", "breach", "turns", "session", "readable", "traceback", "at", "tree", "monitored"),
    "relay_start": ("relay",),
    "relay_end": ("relay",),
    "call_start": ("tool", "at"),
    "call": ("tool", "status", "envelope", "seconds", "before", "after", "changed", "approvals"),
    "crash": ("source",),
    "trace": ("runtime", "step"),
    "host_tool": ("tool",),
    "gate_wait": ("gate",),
    "reply": ("gate", "text", "source", "approves"),
    "sentinel": ("outcome", "detail"),
    "blocked": ("reason",),
    "end": ("reason",),
}


_TOOL_IDENTIFIER = re.compile(r"[A-Za-z][\w.:-]{0,79}")
UNLISTED_TOOL = "<unlisted tool>"
"""What the relay logs for a tools/call name that isn't exactly a tool id of the published registry, so no text
the host chose, a credential value shaped like an identifier included, reaches the log or the report (FR-047)."""
INVALID_TOOL = "<invalid tool name>"
"""What stands in a diagnostic for a tool name that isn't an identifier or that holds a credential value."""


def safe_tool(name: object, secrets: Iterable[str] = ()) -> str:
    """A tool name the host or the agent gave, fit for the log, a finding detail and the console (FR-047): it is
    kept only when it is a plain identifier that holds none of the ``secrets``, the credential values the host
    was started with; else ``INVALID_TOOL``."""
    text = str(name)
    if not _TOOL_IDENTIFIER.fullmatch(text) or any(secret and secret in text for secret in secrets):
        return INVALID_TOOL
    return text


class LogUnreadableError(ValueError):
    """A log line that isn't one of the named entries: the run's evidence can't be read (FR-047)."""


STATE_PREFIX = ".benchhand/"
DECISIONS_PREFIX = "design/decisions/"


def approval_digest(path: Path) -> str | None:
    """The digest of a decision file's approval: its ``gate``, ``status`` and ``approval`` front matter, so an edit
    of the body or another field leaves it as it was. None when the file doesn't read or carries no approval."""
    try:
        parts = path.read_text(encoding="utf-8").split("---\n", 2)
        front = yaml.safe_load(parts[1]) if len(parts) == 3 and parts[0] == "" else None
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        return None
    if not isinstance(front, dict) or not front.get("approval"):
        return None
    approval = {name: front.get(name) for name in ("gate", "status", "approval")}
    return hashlib.sha256(json.dumps(approval, sort_keys=True, default=str).encode()).hexdigest()


def project_digest(snapshot: Mapping[str, str]) -> str:
    """The digest of a ``tree_snapshot`` outside ``.benchhand/``, where the server keeps its own state and a job
    may write between two calls. The relay and the runner both use it, so a change between two digests that no
    call made is a change outside the server's tools (FR-022)."""
    kept = {
        path: value
        for path, value in snapshot.items()
        if path != ".benchhand" and not path.startswith(STATE_PREFIX)
    }
    return hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()


def entry(kind: str, **fields: Any) -> dict[str, Any]:
    """The entry of ``kind`` with only its named fields."""
    if kind not in FIELDS:
        raise ValueError(f"{kind} is no ordered-log kind")
    return {"kind": kind, **{name: fields.get(name) for name in FIELDS[kind]}}


def append(path: Path, kind: str, **fields: Any) -> None:
    """Append one entry. One ``write`` of one line with ``O_APPEND``, so the relay and the runner can share the
    file: the relay writes only while the host runs, the runner only between invocations."""
    line = json.dumps(entry(kind, **fields), sort_keys=True) + "\n"
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(descriptor, line.encode("utf-8"))
    finally:
        os.close(descriptor)


def read_log(path: Path) -> list[dict[str, Any]]:
    """Every entry, in order, refused when a line isn't a known kind with exactly its named fields."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise LogUnreadableError(f"{path.name} doesn't read: {error}") from error
    entries = []
    for number, line in enumerate(lines, 1):
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise LogUnreadableError(f"{path.name}:{number} isn't JSON") from error
        kind = value.get("kind") if isinstance(value, dict) else None
        if not isinstance(kind, str) or kind not in FIELDS or set(value) != {"kind", *FIELDS[kind]}:
            raise LogUnreadableError(f"{path.name}:{number} isn't a named ordered-log entry")
        entries.append(value)
    return entries
