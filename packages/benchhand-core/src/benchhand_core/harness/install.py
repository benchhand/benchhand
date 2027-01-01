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

A registration for a folder (``folder`` of ``plan_install``) also removes the entry's ``cwd`` unless it is that
folder's absolute path (``_elsewhere``), since a host that starts the server in another project binds that one
before the agent can open the folder; ``Merge.removed`` names it.

A run on a file that already holds the entry changes nothing, and ``dry_run`` makes the whole computation and
writes nothing."""

from __future__ import annotations

import copy
import json
import math
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

import tomlkit
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.harness.install_schema import Change

from benchhand_core.harness.hosts import SERVER_KEY
from benchhand_core.harness.shapes import DEFAULT_SHAPE, Shape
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
    return f"Fix {label} so it is one JSON object (one TOML table for Codex), or move it aside, then run benchhand install again."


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


def read_document(
    path: Path, label: str, *, links: bool = False, toml: bool = False
) -> tuple[bytes | None, dict[str, Any]]:
    """The bytes of ``path`` and the JSON object they hold (the TOML table with ``toml``, a ``tomlkit`` document that
    writes itself back byte for byte), or ``(None, {})`` for a file that isn't there. A link, unless ``links``, a file
    that isn't regular text, is over ``MAX_BYTES``, isn't strict JSON this round trip keeps exactly
    (``parse_strict``) or valid TOML, or isn't an object is refused, naming ``label``."""
    data = read_file(path, label, links=links)
    if data is None:
        return None, {}
    try:
        text = data.decode("utf-8")
        document = tomlkit.parse(text) if toml else parse_strict(text)
    except _Inexact as error:
        raise _unreadable(
            label, f"{label} can't be kept exactly: {error}, so nothing was written."
        ) from error
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        kind = "TOML" if toml else "JSON"
        raise _unreadable(label, f"{label} isn't valid {kind}, so nothing was written.") from error
    if not isinstance(document, dict):
        raise _unreadable(
            label, f"{label} isn't a {'TOML table' if toml else 'JSON object'}, so nothing was written."
        )
    return data, document


@dataclass(frozen=True)
class Merge:
    """What an install does to a document: the document after it, the change, the entry it replaced, the keys of that
    entry it removed (``Shape.removed``) and the entry the document holds after it."""

    document: dict[str, Any]
    change: Change
    previous: dict[str, Any] | None
    removed: tuple[str, ...] = field(default=())
    entry: dict[str, Any] = field(default_factory=dict)


def _plain(value: Any) -> Any:
    """``value`` as plain data that later edits of the document don't reach: a ``tomlkit`` item unwrapped."""
    return value.unwrap() if hasattr(value, "unwrap") else copy.deepcopy(value)


def _servers_object(document: dict[str, Any], shape: Shape, label: str, fix: str) -> dict[str, Any] | None:
    """The object that holds the servers, found by the keys of ``shape.servers``; None when it or a level above it
    isn't there. One that is there and isn't an object, ``null`` included, is refused."""
    node = document
    for key in shape.servers:
        child = node.get(key, _ABSENT)
        if child is _ABSENT:
            return None
        if not isinstance(child, dict):
            raise refusal(CONFIG_UNREADABLE, label, f"{key} in {label} isn't an object.", fix)
        node = child
    return node


def _elsewhere(held: dict[str, Any], shape: Shape, folder: Path | None) -> tuple[str, ...]:
    """The launch directory key of the ``held`` entry, when a registration for ``folder`` must not keep it: a ``cwd``
    that isn't the absolute path of ``folder`` makes the host start the server in another project, which the server
    binds before the agent can open ``folder``. Nothing for a registration that isn't for a folder, or a host whose
    entry has no such key."""
    key = shape.cwd
    if folder is None or key is None or key not in held:
        return ()
    here = held[key]
    same = (
        isinstance(here, str)
        and os.path.isabs(here)
        and Path(os.path.realpath(here)) == Path(os.path.realpath(folder))
    )
    return () if same else (key,)


def merged(
    document: dict[str, Any],
    entry: dict[str, object],
    label: str,
    shape: Shape = DEFAULT_SHAPE,
    folder: Path | None = None,
) -> Merge:
    """``document`` with ``entry`` set on the ``benchhand`` server, and its remote keys removed (``Shape.removed``).
    For a registration for ``folder``, the entry's ``cwd`` is removed too unless it is ``folder``'s absolute path
    (``_elsewhere``). The document is edited in place, so the keys' order, a TOML file's comments, the other servers
    and the other keys stay as they were. A servers object or ``benchhand`` entry that is there and isn't an object,
    ``null`` included, is refused."""
    where = ".".join(shape.servers)
    fix = f"Make {where} and {SERVER_KEY} in {label} objects, or move the file aside, then run benchhand install again."
    servers = _servers_object(document, shape, label, fix)
    found = _ABSENT if servers is None else servers.get(SERVER_KEY, _ABSENT)
    if found is not _ABSENT and not isinstance(found, dict):
        raise refusal(CONFIG_UNREADABLE, label, f"{SERVER_KEY} in {label} isn't an object.", fix)
    held = None if found is _ABSENT else _plain(found)
    wanted = shape.settle(entry, held)
    removed = () if held is None else (*shape.removed(held, wanted), *_elsewhere(held, shape, folder))
    updated = {**{key: value for key, value in (held or {}).items() if key not in removed}, **wanted}
    if held == updated:
        return Merge(document, Change.unchanged, held, (), updated)
    if held is None:
        target = document
        for key in shape.servers:
            target = target.setdefault(key, {})
        target[SERVER_KEY] = updated
    else:
        _edit(found, held, removed, wanted, shape)
    return Merge(document, Change.created if held is None else Change.updated, held, removed, updated)


def _edit(
    found: dict[str, Any],
    held: dict[str, Any],
    removed: tuple[str, ...],
    wanted: dict[str, object],
    shape: Shape,
) -> None:
    """Bring the ``benchhand`` table ``found`` (``held`` as plain data) to ``wanted`` by touching only what differs: a
    key whose value is already right is not set again, so a TOML file keeps the comments on it and inside an array it
    holds; a key that differs is set in place, which keeps the comment after it. A removed key that is the alias of
    one that ``wanted`` sets keeps its trailing comment (``_remove``)."""
    for key in removed:
        _remove(found, key, wanted, shape)
    for key, value in wanted.items():
        if key not in held or held[key] != value:
            found[key] = value


def _remove(found: dict[str, Any], key: str, wanted: dict[str, object], shape: Shape) -> None:
    """Remove ``key`` from ``found`` without losing its trailing comment: an alias of a key that ``wanted`` sets and
    ``found`` doesn't hold hands the comment to that key; one beside a key that is already there leaves it as a
    comment line where the alias was, named for the alias, so the comment on that key stays inline."""
    carried = _comment(found.get(key)) if key in shape.aliases else None
    target = shape.alias_of
    if carried is None or target is None:
        del found[key]
    elif target not in found and target in wanted:
        del found[key]
        found[target] = _with_comment(wanted[target], carried)
    else:
        _leave_comment(found, key, f"{key}: {carried}")


def _leave_comment(found: dict[str, Any], key: str, text: str) -> None:
    """Replace ``key`` of the ``tomlkit`` table ``found`` by the comment line ``text``, in the same place. Removing a
    key leaves a blank item in the table's body, which the comment takes."""
    body = found.value.body  # type: ignore[attr-defined]
    position = next(index for index, (name, _) in enumerate(body) if name is not None and name.key == key)
    del found[key]
    body[position] = (None, tomlkit.comment(text))


def _comment(item: object) -> str | None:
    """The trailing comment of a ``tomlkit`` item, without its ``#``, or None for no comment or a JSON value."""
    text = getattr(getattr(item, "trivia", None), "comment", None)
    return text.removeprefix("#").strip() or None if isinstance(text, str) else None


def _with_comment(value: object, comment: str) -> object:
    item = tomlkit.item(value)
    item.comment(comment)
    return item


def encoded(document: dict[str, Any], label: str, *, toml: bool = False) -> bytes:
    """The file's bytes: strict JSON, two-space indent, as the hosts write their own, keys in their order, or the
    TOML document as it reads back. A text that can't be UTF-8, such as a lone surrogate, or a result past
    ``MAX_BYTES`` is refused."""
    try:
        if toml:
            data = tomlkit.dumps(document).encode("utf-8")
        else:
            data = (json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode(
                "utf-8"
            )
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


def plan_install(
    path: Path, label: str, entry: dict[str, object], shape: Shape = DEFAULT_SHAPE, folder: Path | None = None
) -> Plan:
    """The install of ``entry`` into the file ``path``, worked out whole and with nothing written; ``folder`` is the
    folder a project registration is for (``merged``). A link at ``path`` is refused (``read_document``); a link at
    its folder is followed, so the file is written in the folder the host reads."""
    target = Path(os.path.realpath(path.parent)) / path.name
    snapshot, document = read_document(target, label, toml=shape.toml)
    result = merged(document, entry, label, shape, folder)
    data = None if result.change is Change.unchanged else encoded(result.document, label, toml=shape.toml)
    return Plan(target, label, snapshot, result, data)


def install_entry(
    path: Path, label: str, entry: dict[str, object], *, dry_run: bool, shape: Shape = DEFAULT_SHAPE
) -> Merge:
    """``plan_install`` of ``entry`` into ``path``, then ``publish`` unless ``dry_run``; the merge."""
    plan = plan_install(path, label, entry, shape)
    if not dry_run:
        publish(plan)
    return plan.merge


class Writable(Protocol):
    """What ``publish`` writes: the file in its real folder, its label, the bytes planning read (None for no file)
    and the bytes to write (None when nothing changes). ``Plan`` is one."""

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
