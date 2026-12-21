# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The runtime report: FreeCAD's version and each addon's url and commit, built once per process (spec 015, FR-033,
FR-058; research R13; lead ruling D2).

The report is a ``Common.Runtime.RuntimeReport``. ``RuntimeReporter.report()`` reads FreeCAD's version on its first
call and gives the same report to every call after it, so a second hook call doesn't read the version again. The
addons are the ones the provider's environment holds; the report lists them sorted by url.

``environment_addons(environment)`` reads the addons from the selected ``freecad`` environment's ``addons.json``, the
record its build wrote (``benchhand_core.freecad.environment``), so the report names what that environment holds and
nothing a caller supplies. The record names the key it was written for, and it is taken only when that is the key
in the environment's own marker, ``benchhand-environment.json``: a record copied from another build is refused. The
record is an ``AddonsRecord`` (``provider/environment-record``, generated from ``contracts/``) and names each member
once. Both files are read as regular files up to a cap, never through a link, so a link, a FIFO, a folder or an
oversized file is refused unread: an oversized one is judged by its size before any byte is read, and a read never
asks for more than the cap leaves. A refusal by the contract names the pointer and keyword it broke and keeps the
violation as its cause; its text never quotes the rejected value. ``main()`` builds the report once for the process, before it serves, and ``initialize``
sends it (``provider.py``).
"""

from __future__ import annotations

import json
import os
import stat
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from benchhand_contracts import ContractViolation, violations
from benchhand_contracts.models.common.runtime_schema import RuntimeAddon, RuntimeReport
from benchhand_contracts.models.provider.environment_record_schema import AddonsRecord

NAME = "freecad"
REPORT_ID = "https://benchhand.github.io/benchhand/contracts/common/runtime.schema.json#/$defs/RuntimeReport"
"""The published schema of the report. The generated model's patterns don't carry every rule of the contract, such
as a URL's ban on control characters, so the report is checked against the schema itself."""
RECORD_ID = "https://benchhand.github.io/benchhand/contracts/provider/environment-record.schema.json"
ADDONS_FILE = "addons.json"
"""The record of an environment's key and addons at its root, an ``AddonsRecord``:
``{"key": <digest>, "addons": [RuntimeAddon, ...]}``."""
MARKER_FILE = "benchhand-environment.json"
"""The environment's marker, ``{"key": <digest>}``, that spec 010's builder writes last."""
MAX_RECORD_BYTES = 2 << 20
"""The cap of ``addons.json``: it lists the addons of one manifest, itself at most 1 MiB."""
MAX_MARKER_BYTES = 4096
"""The cap of the marker, as the builder's store reads it."""
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
"""Never through a link, and a FIFO opens at once instead of waiting for a writer."""
_CHUNK = 64 * 1024
"""The most one read asks for; the cap and what was read already may leave less."""
VERSION_PARTS = 3
"""``FreeCAD.Version()`` starts with the major, minor and patch numbers."""


def freecad_version() -> str:
    """The version FreeCAD reports, such as ``1.1.4``. It imports FreeCAD, so it runs under ``freecadcmd`` only."""
    import FreeCAD  # only FreeCAD's own Python has it

    parts = [str(part) for part in FreeCAD.Version()[:VERSION_PARTS]]
    if len(parts) < VERSION_PARTS or not all(parts):
        raise ValueError(f"FreeCAD.Version() has no major, minor and patch parts: {parts}")
    return ".".join(parts)


def read_capped(path: Path, cap: int) -> bytes:
    """The bytes of the regular file ``path``, at most ``cap`` of them. A link, a FIFO, a folder, a missing file or
    one larger than ``cap`` raises ``ValueError``; nothing waits for a writer."""
    try:
        fd = os.open(path, _READ_FLAGS)
    except OSError as error:
        raise ValueError(f"{path.name} can't be opened: {error.strerror}") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"{path.name} isn't a regular file")
        if info.st_size > cap:
            raise ValueError(f"{path.name} is over {cap} bytes")
        chunks, size = [], 0
        while size <= cap and (chunk := os.read(fd, min(_CHUNK, cap + 1 - size))):
            size += len(chunk)
            chunks.append(chunk)
        if size > cap:  # it grew while it was read
            raise ValueError(f"{path.name} is over {cap} bytes")
        return b"".join(chunks)
    except OSError as error:
        raise ValueError(f"{path.name} can't be read: {error.strerror}") from None
    finally:
        os.close(fd)


def _unique_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    names = [name for name, _ in pairs]
    if len(set(names)) != len(names):
        raise ValueError("a member appears twice")
    return dict(pairs)


def _load_unique(raw: bytes) -> Any:
    """The JSON of ``raw``, refused when an object in it names a member twice, whichever value would come last."""
    return json.loads(raw, object_pairs_hook=_unique_members)


def _recorded_key(document: object) -> str:
    if not isinstance(document, dict) or not isinstance(document.get("key"), str):
        raise ValueError("it names no key")
    return document["key"]


def _refusal(subject: str, violation: ContractViolation) -> ValueError:
    """The error that says ``subject`` breaks its contract at ``violation``'s pointer and keyword. The violation's
    own message quotes the rejected value, which can be a whole list or object of a file that isn't ours, so it
    stays the error's cause (``raise ... from violation``) and out of the text that is printed."""
    keyword = violation.schema_path.rsplit("/", 1)[-1]
    return ValueError(f"{subject}: {violation.pointer or '/'} breaks {keyword or 'a rule of its contract'}")


def _record_addons(raw: bytes, marker_key: str) -> tuple[RuntimeAddon, ...]:
    document = _load_unique(raw)
    found = violations(RECORD_ID, document)
    if found:
        raise _refusal("it isn't an addons record", found[0]) from found[0]
    record = AddonsRecord.model_validate(document)
    if record.key != marker_key:
        raise ValueError("it was written for another environment than its marker names")
    return tuple(record.addons)


def environment_addons(environment: Path) -> tuple[RuntimeAddon, ...]:
    """The addons the selected ``freecad`` environment ``environment`` holds, from its ``addons.json``. A missing,
    unreadable or invalid record, or one whose key isn't the key in the environment's marker, raises ``ValueError``:
    an environment that names no addons isn't taken to hold none, and another build's addons aren't taken for its
    own."""
    path = environment / ADDONS_FILE
    try:
        marker_key = _recorded_key(_load_unique(read_capped(environment / MARKER_FILE, MAX_MARKER_BYTES)))
        return _record_addons(read_capped(path, MAX_RECORD_BYTES), marker_key)
    except (
        ValueError,
        RecursionError,
    ) as error:  # a pydantic ValidationError or a JSON error is a ValueError
        raise ValueError(f"the environment's addon record {path} can't be read: {error}") from error


class RuntimeReporter:
    """Builds the runtime report on the first ``report()`` call and keeps it for the life of the process."""

    def __init__(
        self, addons: Sequence[RuntimeAddon] = (), read_version: Callable[[], str] = freecad_version
    ) -> None:
        self._addons = tuple(addons)
        self._read_version = read_version
        self._report: RuntimeReport | None = None
        self._lock = threading.Lock()  # hooks run on threads of their own

    def report(self) -> RuntimeReport:
        """The report. A failed version read, or a report that breaks ``common/runtime``, raises ``ValueError`` and
        keeps nothing, so the next call reads again."""
        with self._lock:
            if self._report is None:
                addons = sorted(self._addons, key=lambda addon: addon.url)
                built = RuntimeReport(name=NAME, version=self._read_version(), addons=addons)
                found = violations(REPORT_ID, built.model_dump(mode="json", by_alias=True, exclude_none=True))
                if found:
                    raise _refusal("the runtime report breaks common/runtime", found[0]) from found[0]
                self._report = built
            return self._report
