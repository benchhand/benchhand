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
  memory throughout, ``monitored``, and what the agent's editor ``authored`` since the last tree the harness kept,
  and how many paths of the run's folder outside the project copy and the harness's own files changed during it,
  ``outside``, -1 when that wasn't observed.
- ``relay_start``: a relay the host started is about to start the server; ``relay`` is that relay's own id.
- ``relay_end``: that relay read the server's stderr to its end and logged every entry of it, so no ``crash``
  marker of its server is still pending, and the server's ``exit`` status. A ``relay_start`` with no ``relay_end``
  leaves O1 incomplete, and a server that didn't exit 0 fails it, whatever the host's own exit was.
- ``call_start``: the relay is about to forward a benchhand tool call: ``tool`` and the wall-clock time ``at``.
  The ``tool`` of a ``call_start`` or a ``call`` is a tool id of the published registry, exactly as the host sent
  it, or ``UNLISTED_TOOL`` for any other name.
- ``call``: a benchhand tool call the relay carried: ``tool``, ``status``, the ``envelope``, the ``seconds`` it
  took, the ``before`` and ``after`` tree digests, each path the call ``changed`` with its snapshot values, and
  for each decision file it changed the ``approvals`` digest of that file's approval (``approval_digest``). A
  journey run also holds its ``request``: for each request field the harness named to the relay (``--request-field``),
  whether the call's arguments held it as boolean true. No other argument, name or value, is logged. A run's call
  also holds what the agent's editor ``authored`` before it.
- ``crash``: a traceback in the runtime diagnostics of ``source``, which is ``server``; never its text.
- ``trace``: a provider host trace line the relay read from the server (FR-023): ``runtime`` and ``step``.
- ``host_tool``: a tool of the host's own the agent used (FR-022).
- ``editor``: a write the host's file editor reported: the ``file`` it names in the project copy, when it is a
  plain relative path there that holds no credential, else null, and whether FR-022 ``allowed`` it, a v8 source
  file of the project copy the editor may author; null when the host's event names no path.
- ``gate_wait``: the last call left a next action that waits on the user, for ``gate`` when it names one, or the
  agent's last message asked the user about the proposed ``decision``, whose content digest was then ``sha256``.
- ``reply``: the harness's reply, scripted or the fixed one, with its ``gate`` and ``approves``, and the
  ``decision`` and ``sha256`` it is bound to, when the wait was a request about one.
- ``sentinel``: O7's result on the sentinel project.
- ``blocked``: why the run can't be judged as run (FR-021, FR-022, FR-047).
- ``end``: why the run ended: ``done``, ``timeout``, ``turns``, ``breach`` (a memory or scratch cap) or ``blocked``.

Every entry the runner or a relay of a run writes also holds the run's ``run`` id, which the harness gives each run.
``authored`` is how the project, outside ``.benchhand/``, changed since the tree the harness kept last
(``TREE_FILE``): the digest it changed ``since`` and each ``changed`` path with its two snapshot values. The runner
keeps the tree at each launch, resume and ``host_end``, and the relay after each call, so a change no call made is
named by path where the next tree is taken (FR-022). It is left out when the kept tree doesn't read, or when more
than ``AUTHORED_CAP`` paths changed.

``load_log`` keeps only the entries of the run it is asked about, so a log that another run left, or that holds rows
copied from one, supplies none of the run's evidence; it counts the rows it left out."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_core.project.load import DECISIONS_DIR, load_decision

FIELDS: Mapping[str, tuple[str, ...]] = {
    "launch": ("tree",),
    "resume": ("tree",),
    "host_end": ("exit", "breach", "turns", "session", "readable", "traceback", "at", "tree", "monitored"),
    "relay_start": ("relay",),
    "relay_end": ("relay", "exit"),
    "call_start": ("tool", "at"),
    "call": ("tool", "status", "envelope", "seconds", "before", "after", "changed", "approvals"),
    "crash": ("source",),
    "trace": ("runtime", "step"),
    "host_tool": ("tool",),
    "editor": ("file", "allowed"),
    "gate_wait": ("gate", "decision", "sha256"),
    "reply": ("gate", "text", "source", "approves", "decision", "sha256"),
    "sentinel": ("outcome", "detail"),
    "blocked": ("reason",),
    "end": ("reason",),
}

OPTIONAL: Mapping[str, tuple[str, ...]] = {
    "call": ("request", "authored"),
    "host_end": ("authored", "outside"),
}
"""The fields a kind may also hold: a log written before the harness named any request field, or kept any tree,
has none."""
RUN = "run"
"""The field every kind may hold: the id of the run that wrote the entry."""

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
DECISIONS_PREFIX = f"{DECISIONS_DIR}/"
"""Where the v8 layout keeps its decision files, ``decisions/DR-nnn-<slug>.md`` (design-v8.7 §5 Decisions)."""


def approval_digest(project: Path, relative: str) -> str | None:
    """The digest of the approval of the decision file ``relative`` below ``project``, read as the v8 reader reads
    it (``project.load.load_decision``): its ``status`` and ``[approval]`` front matter, so an edit of the body or
    another field leaves it as it was. None when the file doesn't read or carries no approval."""
    front = load_decision(project, relative).document
    if front is None or not front.get("approval"):
        return None
    approval = {name: front.get(name) for name in ("status", "approval")}
    return hashlib.sha256(json.dumps(approval, sort_keys=True, default=str).encode()).hexdigest()


def _outside_state(snapshot: Mapping[str, str]) -> dict[str, str]:
    return {
        path: value
        for path, value in snapshot.items()
        if path != ".benchhand" and not path.startswith(STATE_PREFIX)
    }


def project_digest(snapshot: Mapping[str, str]) -> str:
    """The digest of a ``tree_snapshot`` outside ``.benchhand/``, where the server keeps its own state and a job
    may write between two calls. The relay and the runner both use it, so a change between two digests that no
    call made is a change outside the server's tools (FR-022)."""
    return hashlib.sha256(json.dumps(_outside_state(snapshot), sort_keys=True).encode()).hexdigest()


TREE_FILE = "tree.json"
"""The file in a run's folder that holds the last tree the harness kept, outside ``.benchhand/``."""
AUTHORED_CAP = 1000
"""The most changed paths an ``authored`` field names; past it the field is left out, and the change is unnamed."""


def keep_tree(path: Path, snapshot: Mapping[str, str]) -> None:
    """Keep ``snapshot``, outside ``.benchhand/``, as the last tree: written whole to a file of its own, then
    renamed over ``path``, so a reader sees the old tree or the new one."""
    partial = path.with_name(f"{path.name}.{os.getpid()}.partial")
    partial.write_text(json.dumps(_outside_state(snapshot), sort_keys=True), encoding="utf-8")
    os.replace(partial, path)


def authored_since(path: Path, snapshot: Mapping[str, str]) -> dict[str, Any] | None:
    """How ``snapshot``, outside ``.benchhand/``, differs from the last tree kept at ``path``: the kept tree's
    digest ``since`` and each ``changed`` path with its value there and now. None when no tree reads there or more
    than ``AUTHORED_CAP`` paths changed, so nothing unnamed reads as named."""
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(kept, dict) or not all(isinstance(value, str) for value in kept.values()):
        return None
    now = _outside_state(snapshot)
    changed = sorted(name for name in kept.keys() | now.keys() if kept.get(name) != now.get(name))
    if len(changed) > AUTHORED_CAP:
        return None
    return {
        "since": project_digest(kept),
        "changed": {name: [kept.get(name), now.get(name)] for name in changed},
    }


def entry(kind: str, **fields: Any) -> dict[str, Any]:
    """The entry of ``kind`` with only its named fields, and its ``run`` and optional fields when they are given."""
    if kind not in FIELDS:
        raise ValueError(f"{kind} is no ordered-log kind")
    kept = {name: fields.get(name) for name in FIELDS[kind]}
    extra = {name: fields[name] for name in (*OPTIONAL.get(kind, ()), RUN) if fields.get(name) is not None}
    return {"kind": kind, **kept, **extra}


def append(path: Path, kind: str, **fields: Any) -> None:
    """Append one entry. One ``write`` of one line with ``O_APPEND``, so the relay and the runner can share the
    file: the relay writes only while the host runs, the runner only between invocations."""
    line = json.dumps(entry(kind, **fields), sort_keys=True) + "\n"
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(descriptor, line.encode("utf-8"))
    finally:
        os.close(descriptor)


@dataclass(frozen=True)
class LoadedLog:
    """What one read of a log gave: the entries of the run asked about, the sha256 of the bytes read, and how many
    rows of another run (or none) were left out."""

    entries: list[dict[str, Any]]
    sha256: str
    foreign: int = 0


def _valid(value: Any) -> bool:
    kind = value.get("kind") if isinstance(value, dict) else None
    if not isinstance(kind, str) or kind not in FIELDS:
        return False
    required = {"kind", *FIELDS[kind]}
    return required <= set(value) <= {*required, RUN, *OPTIONAL.get(kind, ())}


def load_log(path: Path, run: str | None = None) -> LoadedLog:
    """The log's entries read once from its bytes, refused when a line isn't a known kind with its named fields. With
    ``run``, only that run's entries are kept and the rest are counted in ``foreign``; the digest is of every byte
    read, so it names what the entries were judged from."""
    try:
        data = path.read_bytes()
        lines = data.decode("utf-8").splitlines()
    except (OSError, UnicodeDecodeError) as error:
        raise LogUnreadableError(f"{path.name} doesn't read: {error}") from error
    entries, foreign = [], 0
    for number, line in enumerate(lines, 1):
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise LogUnreadableError(f"{path.name}:{number} isn't JSON") from error
        if not _valid(value):
            raise LogUnreadableError(f"{path.name}:{number} isn't a named ordered-log entry")
        if run is None or value.get(RUN) == run:
            entries.append(value)
        else:
            foreign += 1
    return LoadedLog(entries, hashlib.sha256(data).hexdigest(), foreign)


def read_log(path: Path, run: str | None = None) -> list[dict[str, Any]]:
    """Every entry (of ``run``, when given), in order; see ``load_log``."""
    return load_log(path, run).entries
