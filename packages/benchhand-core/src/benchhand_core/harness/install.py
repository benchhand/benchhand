# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The merge of ``benchhand install`` into a host's JSON configuration (spec 009, FR-003; spec 41, FR-003; bead
bhn-dvcjf.9).

``install`` reads the host's file, sets the ``benchhand`` entry of its ``mcpServers`` object and writes the file
back. Every other server, every other key and the entry's own other keys stay as they were, in their order. The
file is published through a temporary file in its folder and a rename, after a second read shows that no other
writer changed it since the first (an ordinary concurrent save survives; this is no lock), and a new file is
created exclusively. A file behind a link is written where the link points.

It refuses, and writes nothing, when the file can't be read as a JSON object, when ``mcpServers`` or the
``benchhand`` entry in it isn't an object, when the file is past ``MAX_BYTES`` or when it changed during the run.
The refusal names the file. A run on a file that already holds the entry changes nothing, and ``dry_run`` makes the
whole computation and writes nothing."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.harness.install_schema import Change

from benchhand_core.harness.hosts import SERVER_KEY, SERVERS_KEY
from benchhand_core.storage.atomic import PublishedSyncError, make_dirs, write_atomic, write_new
from benchhand_core.storage.inside import FileOverCapError, NotRegularFileError, read_regular

__all__ = ["MAX_BYTES", "Merge", "Refused", "install_entry", "read_document"]

MAX_BYTES = 32 * 1024 * 1024
"""The largest configuration file read. Claude Code's ``~/.claude.json`` holds its history, so it is large, but not
this large."""
CONFIG_UNREADABLE = "harness.config_unreadable"
CONFIG_UNWRITABLE = "harness.config_unwritable"
CONFIG_CHANGED = "harness.config_changed"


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


@dataclass(frozen=True)
class Merge:
    """What an install does to a document: the document after it, the change and the entry it replaced."""

    document: dict[str, Any]
    change: Change
    previous: dict[str, Any] | None


def read_document(path: Path, label: str) -> tuple[bytes | None, dict[str, Any]]:
    """The bytes of ``path`` and the JSON object they hold, or ``(None, {})`` for a file that isn't there. A file
    that isn't regular text, is over ``MAX_BYTES``, isn't JSON or isn't an object is refused, naming ``label``."""
    fix = f"Fix {label} so it is one JSON object, or move it aside, then run benchhand install again."
    try:
        data = read_regular(path, MAX_BYTES)
    except FileNotFoundError:
        return None, {}
    except (NotRegularFileError, FileOverCapError, OSError) as error:
        raise refusal(
            CONFIG_UNREADABLE, label, f"{label} can't be read: {type(error).__name__}.", fix
        ) from error
    try:
        document = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise refusal(
            CONFIG_UNREADABLE, label, f"{label} isn't valid JSON, so nothing was written.", fix
        ) from error
    if not isinstance(document, dict):
        raise refusal(CONFIG_UNREADABLE, label, f"{label} isn't a JSON object, so nothing was written.", fix)
    return data, document


def merged(document: dict[str, Any], entry: dict[str, object], label: str) -> Merge:
    """``document`` with ``entry``'s ``command`` and ``args`` set on the ``benchhand`` server. The entry's other
    keys, the other servers and the other keys stay. A ``mcpServers`` or ``benchhand`` that isn't an object is
    refused."""
    fix = f"Make {SERVERS_KEY} and {SERVER_KEY} in {label} objects, or move the file aside, then run benchhand install again."
    servers = document.get(SERVERS_KEY, {})
    if not isinstance(servers, dict):
        raise refusal(CONFIG_UNREADABLE, label, f"{SERVERS_KEY} in {label} isn't an object.", fix)
    existing = servers.get(SERVER_KEY)
    if existing is not None and not isinstance(existing, dict):
        raise refusal(CONFIG_UNREADABLE, label, f"{SERVER_KEY} in {label} isn't an object.", fix)
    updated = {**(existing or {}), **entry}
    if existing == updated:
        return Merge(document, Change.unchanged, existing)
    change = Change.created if existing is None else Change.updated
    after = {**document, SERVERS_KEY: {**servers, SERVER_KEY: updated}}
    return Merge(after, change, existing)


def encoded(document: dict[str, Any]) -> bytes:
    """The file's bytes: two-space indent, as the hosts write their own, keys in their order."""
    return (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def publish(path: Path, label: str, snapshot: bytes | None, data: bytes) -> None:
    """Write ``data`` over the file that held ``snapshot`` (an absent file when None), if it still does when the
    temporary file is ready. A failure before publication is a refusal; a failed folder sync after the rename passes,
    since the new file is in place."""

    def unchanged() -> None:
        if _bytes_of(path) != snapshot:
            raise _changed(label)

    try:
        if snapshot is None:
            make_dirs(path.parent)
            write_new(path, data)
        else:
            write_atomic(path, data, before_replace=unchanged)
    except PublishedSyncError:
        return
    except FileExistsError as error:
        raise _changed(label) from error
    except OSError as error:
        fix = f"Check that {label} can be written, then run benchhand install again."
        raise refusal(
            CONFIG_UNWRITABLE, label, f"{label} can't be written, so nothing was written.", fix
        ) from error


def _bytes_of(path: Path) -> bytes | None:
    try:
        return read_regular(path, MAX_BYTES)
    except FileNotFoundError:
        return None
    except OSError:
        return b"\0unreadable"


def _changed(label: str) -> Refused:
    return refusal(
        CONFIG_CHANGED,
        label,
        f"{label} changed while install was editing it, so nothing was written.",
        "Run benchhand install again.",
    )


def install_entry(path: Path, label: str, entry: dict[str, object], *, dry_run: bool) -> Merge:
    """Merge ``entry`` into the file ``path`` and write the result, unless the entry is already there or ``dry_run``.
    The write goes where a link at ``path`` points."""
    target = Path(os.path.realpath(path))
    snapshot, document = read_document(target, label)
    result = merged(document, entry, label)
    if result.change is not Change.unchanged and not dry_run:
        publish(target, label, snapshot, encoded(result.document))
    return result
