# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The merge of ``benchhand install`` into a host's JSON configuration (spec 009, FR-003; spec 41, FR-003; bead
bhn-dvcjf.9).

``install`` reads the host's file, sets the ``benchhand`` entry of its ``mcpServers`` object and writes the file
back. Every other server, every other key and the entry's own other keys stay as they were, in their order. The
one exception is an entry that chose a remote transport: its ``type`` (unless ``stdio``), ``url``, ``headers``,
``headersHelper`` and ``oauth`` are removed, so the host starts the command (``hosts.REMOTE_KEYS``), and the result
names them (``Merge.removed``).

The whole computation, the bytes to write included, happens before anything is written (``plan_install``), and the
caller checks what it reports before it publishes (``publish``). A refusal names the file and writes nothing:

- a file that is a link, dangling or not (``harness.config_linked``); the link and what it points to stay as they
  are, since a linked ``.mcp.json`` is often another project's, or a shared dotfiles tree's;
- a file that isn't regular, is past ``MAX_BYTES``, isn't UTF-8 JSON, isn't an object, or that this round trip
  can't keep exactly: a key twice in one object (the host keeps one of them, and writing back would drop the
  other), ``NaN`` or ``Infinity`` (no JSON), or a number a float can't hold as written (such as ``1e400``,
  ``1e-400`` or ``1.0000000000000001``); the file is written as strict JSON (``allow_nan=False``), so it never holds
  a token the host can't parse;
- an ``mcpServers`` or ``benchhand`` that isn't an object, ``null`` included;
- a result that would be past ``MAX_BYTES``, so a second run can still read it.

An existing file is published by ``write_atomic``: a synced temporary file in the file's real folder, then a rename
over the name. Immediately before the rename, the file is read again and compared with the bytes the merge read;
if they differ, nothing is published (``harness.config_changed``), so an editor's or the host's own save made
during the run survives. A new file is created by ``write_new``'s no-replace rename, so one created meanwhile stays.
This narrows the race to an ordinary concurrent edit (ADR-0026); it is no lock. POSIX has no compare-and-rename,
so a save that lands in the window between the final read and the rename, a short one, is replaced by the
merge of the earlier bytes. A failure of the folder sync after the rename passes, since the new file is in place.

A run on a file that already holds the entry changes nothing, and ``dry_run`` makes the whole computation and
writes nothing."""

from __future__ import annotations

import json
import math
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.harness.install_schema import Change

from benchhand_core.harness.hosts import SERVER_KEY, SERVERS_KEY, remote_keys
from benchhand_core.storage.atomic import PublishedSyncError, make_dirs, write_atomic, write_new
from benchhand_core.storage.inside import (
    FileOverCapError,
    NotRegularFileError,
    read_regular,
    read_regular_below,
)

__all__ = [
    "MAX_BYTES",
    "Merge",
    "Plan",
    "Refused",
    "install_entry",
    "plan_install",
    "Writable",
    "publish",
    "read_file",
    "read_document",
]

MAX_BYTES = 32 * 1024 * 1024
"""The largest configuration file read or written. Claude Code's ``~/.claude.json`` holds its history, so it is
large, but not this large."""
CONFIG_UNREADABLE = "harness.config_unreadable"
CONFIG_UNWRITABLE = "harness.config_unwritable"
CONFIG_CHANGED = "harness.config_changed"
CONFIG_LINKED = "harness.config_linked"
_ABSENT: Any = object()


class Refused(Exception):
    """An install the tool refuses; ``finding`` says why. Nothing was written."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def refusal(code: str, subject: str, message: str, fix: str) -> Refused:
    """A refusal with one ``error`` finding about ``subject``, the file's label."""
    return Refused(
        Finding.model_validate(
            {"code": code, "severity": Severity.error, "subject": subject, "message": message, "action": fix}
        )
    )


class _Inexact(ValueError):
    """JSON this round trip can't keep exactly; the text says what, never the file's content."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found: dict[str, Any] = {}
    for key, value in pairs:
        if key in found:
            raise _Inexact("an object holds the same key twice")
        found[key] = value
    return found


def _no_constant(_name: str) -> Any:
    raise _Inexact("it holds NaN or Infinity, which isn't JSON")


def _exact_float(text: str) -> float:
    """``text`` as a float, when writing the float back gives the same number: a finite one whose JSON spelling
    (``json.dumps``, which the file is written with) is the same decimal as ``text``. Overflow, underflow to zero and
    a decimal a float rounds (``1.0000000000000001``) all differ there."""
    number = float(text)
    if not math.isfinite(number) or Decimal(json.dumps(number)) != Decimal(text):
        raise _Inexact("a number in it can't be written back as the same number")
    return number


def parse_strict(text: str) -> Any:
    """The JSON value of ``text``. ``_Inexact`` when the value can't be written back as ``text`` means it: a key
    twice in one object, ``NaN`` or ``Infinity``, or a number past a float; ``ValueError`` when it isn't JSON."""
    return json.loads(
        text, object_pairs_hook=_unique_object, parse_constant=_no_constant, parse_float=_exact_float
    )


def _fix(label: str) -> str:
    return f"Fix {label} so it is one JSON object, or move it aside, then run benchhand install again."


def read_file(path: Path, label: str, *, links: bool) -> bytes | None:
    """The bytes of ``path``, or None when it isn't there. Without ``links``, a link at ``path`` is refused and the
    file is opened with no link followed, from its folder's real path."""
    if not links:
        try:
            linked = stat.S_ISLNK(os.lstat(path).st_mode)
        except FileNotFoundError:
            return None
        except OSError as error:
            raise _unreadable(label, f"{label} can't be read: {type(error).__name__}.") from error
        if linked:
            raise refusal(
                CONFIG_LINKED,
                label,
                f"{label} is a link, so install doesn't write it or what it points to.",
                f"Replace the link {label} with the file itself, or register by hand, then run benchhand install again.",
            )
    try:
        if links:
            return read_regular(path, MAX_BYTES)
        return read_regular_below(Path(os.path.realpath(path.parent)), [path.name], MAX_BYTES)
    except FileNotFoundError:
        return None
    except (NotRegularFileError, FileOverCapError, OSError) as error:
        raise _unreadable(label, f"{label} can't be read: {type(error).__name__}.") from error


def _unreadable(label: str, message: str) -> Refused:
    return refusal(CONFIG_UNREADABLE, label, message, _fix(label))


def read_document(path: Path, label: str, *, links: bool = False) -> tuple[bytes | None, dict[str, Any]]:
    """The bytes of ``path`` and the JSON object they hold, or ``(None, {})`` for a file that isn't there. A link,
    unless ``links``, a file that isn't regular text, is over ``MAX_BYTES``, isn't strict JSON this round trip
    keeps exactly (``parse_strict``) or isn't an object is refused, naming ``label``."""
    data = read_file(path, label, links=links)
    if data is None:
        return None, {}
    try:
        document = parse_strict(data.decode("utf-8"))
    except _Inexact as error:
        raise _unreadable(
            label, f"{label} can't be kept exactly: {error}, so nothing was written."
        ) from error
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise _unreadable(label, f"{label} isn't valid JSON, so nothing was written.") from error
    if not isinstance(document, dict):
        raise _unreadable(label, f"{label} isn't a JSON object, so nothing was written.")
    return data, document


@dataclass(frozen=True)
class Merge:
    """What an install does to a document: the document after it, the change, the entry it replaced and the keys
    of that entry it removed (``hosts.REMOTE_KEYS``)."""

    document: dict[str, Any]
    change: Change
    previous: dict[str, Any] | None
    removed: tuple[str, ...] = field(default=())


def merged(document: dict[str, Any], entry: dict[str, object], label: str) -> Merge:
    """``document`` with ``entry``'s ``command`` and ``args`` set on the ``benchhand`` server, and its remote keys
    removed. The entry's other keys, the other servers and the other keys stay. A ``mcpServers`` or ``benchhand``
    that is there and isn't an object, ``null`` included, is refused."""
    fix = f"Make {SERVERS_KEY} and {SERVER_KEY} in {label} objects, or move the file aside, then run benchhand install again."
    servers = document.get(SERVERS_KEY, _ABSENT)
    if servers is _ABSENT:
        servers = {}
    elif not isinstance(servers, dict):
        raise refusal(CONFIG_UNREADABLE, label, f"{SERVERS_KEY} in {label} isn't an object.", fix)
    existing = servers.get(SERVER_KEY, _ABSENT)
    if existing is _ABSENT:
        existing = None
    elif not isinstance(existing, dict):
        raise refusal(CONFIG_UNREADABLE, label, f"{SERVER_KEY} in {label} isn't an object.", fix)
    removed = tuple(remote_keys(existing or {}))
    kept = {key: value for key, value in (existing or {}).items() if key not in removed}
    updated = {**kept, **entry}
    if existing == updated:
        return Merge(document, Change.unchanged, existing)
    change = Change.created if existing is None else Change.updated
    after = {**document, SERVERS_KEY: {**servers, SERVER_KEY: updated}}
    return Merge(after, change, existing, removed)


def encoded(document: dict[str, Any], label: str) -> bytes:
    """The file's bytes: strict JSON, two-space indent, as the hosts write their own, keys in their order. A text
    that can't be UTF-8, such as a lone surrogate, or a result past ``MAX_BYTES`` is refused."""
    try:
        data = (json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    except (ValueError, RecursionError) as error:
        raise _unreadable(label, f"{label} can't be written back exactly, so nothing was written.") from error
    if len(data) > MAX_BYTES:
        raise refusal(
            CONFIG_UNWRITABLE,
            label,
            f"{label} would be larger than {MAX_BYTES} bytes after the install, so nothing was written.",
            f"Make {label} smaller, then run benchhand install again.",
        )
    return data


@dataclass(frozen=True)
class Plan:
    """An install worked out and not yet written: the file in its real folder, its label, the bytes the merge read
    (None for no file), the merge, and the bytes to write, None when nothing changes."""

    path: Path
    label: str
    snapshot: bytes | None
    merge: Merge
    data: bytes | None


def plan_install(path: Path, label: str, entry: dict[str, object]) -> Plan:
    """The install of ``entry`` into the file ``path``, worked out whole and with nothing written. A link at
    ``path`` is refused (``read_document``); a link at its folder is followed, so the file is written in the
    folder the host reads."""
    target = Path(os.path.realpath(path.parent)) / path.name
    snapshot, document = read_document(target, label)
    result = merged(document, entry, label)
    data = None if result.change is Change.unchanged else encoded(result.document, label)
    return Plan(target, label, snapshot, result, data)


def install_entry(path: Path, label: str, entry: dict[str, object], *, dry_run: bool) -> Merge:
    """``plan_install`` of ``entry`` into ``path``, then ``publish`` unless ``dry_run``; the merge."""
    plan = plan_install(path, label, entry)
    if not dry_run:
        publish(plan)
    return plan.merge


class Writable(Protocol):
    """What ``publish`` writes: the file in its real folder, its label, the bytes planning read (None for no file)
    and the bytes to write (None when nothing changes). ``Plan`` is one, and so is the bootstrap skill's plan."""

    @property
    def path(self) -> Path: ...
    @property
    def label(self) -> str: ...
    @property
    def snapshot(self) -> bytes | None: ...
    @property
    def data(self) -> bytes | None: ...


def publish(plan: Writable) -> None:
    """Write ``plan``'s bytes over the file that held its snapshot (an absent file when None), if it still holds
    them immediately before the rename. A failure before publication is a refusal; a failed folder sync after the
    rename passes, since the new file is in place. A plan with nothing to write writes nothing."""
    if plan.data is None:
        return
    try:
        if plan.snapshot is None:
            make_dirs(plan.path.parent)
            write_new(plan.path, plan.data)
        else:
            write_atomic(plan.path, plan.data, before_replace=_still(plan))
    except PublishedSyncError:
        return
    except FileExistsError as error:
        raise _changed(plan.label) from error
    except OSError as error:
        fix = f"Check that {plan.label} can be written, then run benchhand install again."
        raise refusal(
            CONFIG_UNWRITABLE, plan.label, f"{plan.label} can't be written, so nothing was written.", fix
        ) from error


def _still(plan: Writable) -> Callable[[], None]:
    """The check ``write_atomic`` runs immediately before its rename: the file, read with no link followed, still
    holds the snapshot; else ``harness.config_changed``."""

    def unchanged() -> None:
        try:
            now = read_file(plan.path, plan.label, links=False)
        except Refused as error:
            raise _changed(plan.label) from error
        if now != plan.snapshot:
            raise _changed(plan.label)

    return unchanged


def _changed(label: str) -> Refused:
    return refusal(
        CONFIG_CHANGED,
        label,
        f"{label} changed while install was editing it, so nothing was written.",
        "Run benchhand install again.",
    )
