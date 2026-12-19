# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The files a call reads, reported by their named roots and opened once (spec 010, FR-066; critique C4; ADR-0026).

Discovery reads every ``benchhand.toml`` and manifest once. For each, the host keeps the sha256 of the bytes it
validated and names the file the way spec 011's stamp does: a project path, or one of the named roots
``user-config``, ``package`` and ``provider`` with a path relative to it. A uv provider's lock is reported too, with
the sha256 its manifest declares.

The calling tool opens each reported file through spec 011's step interface (``ToolReport.open_input``), which
reports it as a tool input and hashes the bytes it hands out. ``open_inputs`` does that and keeps the bytes: the
host and the builder use them and open no path again. A settings or manifest file whose bytes differ from the
discovery's is refused with ``infra.provider.manifest_changed``; the lock's bytes are judged against its sha256 by
the build (FR-076), which runs before any ``uv`` command.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from benchhand_core.middleware.containment import NamedRoot
from benchhand_core.providers.diagnostics import (
    PROVIDER_ENVIRONMENT_FAILED,
    ProviderFailure,
    host_failure,
)

if TYPE_CHECKING:
    from benchhand_core.config.load import ConfigRead
    from benchhand_core.middleware.step import ToolReport
    from benchhand_core.providers.discovery import DiscoveredProvider

MANIFEST_CHANGED = "manifest-changed"
"""The refusal of a settings or manifest file whose bytes differ from the ones discovery validated:
``infra.provider.manifest_changed``. A restart picks up the change."""
MAX_INPUT_BYTES = 4 * 1024 * 1024
"""The most of one reported file the host reads: the text-read cap of the record formats."""

InputKind = Literal["settings", "manifest", "lock"]


@dataclass(frozen=True)
class InputRoots:
    """The folders of the roots a call's context names, as the edge sets them in ``CallContext`` (spec 011,
    FR-065). A file is placed under the first that holds it, in the order the opener tries them: the project, then
    ``user-config``, ``package`` and ``provider``."""

    project: Path | None = None
    user_config: Path | None = None
    package: Path | None = None
    provider: Path | None = None

    def place(self, real: Path) -> tuple[NamedRoot | None, str]:
        """The root and the ``/``-separated path relative to it that name ``real``, a path with its links already
        resolved. A file under no root is named by its path as it is, which the opener refuses."""
        folders = (
            (None, self.project),
            (NamedRoot.user_config, self.user_config),
            (NamedRoot.package, self.package),
            (NamedRoot.provider, self.provider),
        )
        for root, folder in folders:
            if folder is not None and real.is_relative_to(top := folder.resolve()):
                return root, real.relative_to(top).as_posix()
        return None, str(real)


@dataclass(frozen=True)
class InputFile:
    """One file the host read, or reads for a call: the root it is under (None for the project), its path
    relative to that root, the sha256 of the bytes validated, and the resolved path the opener is given. The entry
    is the stamp's input shape (``entry``)."""

    root: NamedRoot | None
    path: str
    sha256: str
    real: Path
    kind: InputKind
    subject: str
    """What a failure calls the file: never its path."""

    def entry(self) -> dict[str, str]:
        """The file as spec 011's provenance input: ``root`` only for a named root."""
        entry = {"path": self.path, "sha256": self.sha256}
        return entry if self.root is None else {"root": self.root.value, **entry}


def settings_file(read: ConfigRead, roots: InputRoots) -> InputFile:
    """A ``benchhand.toml`` the loader read, under the path it resolved and read, with the digest of its bytes."""
    root, path = roots.place(read.resolved)
    return InputFile(root, path, read.sha256, read.resolved, "settings", "a benchhand.toml")


def manifest_file(provider: DiscoveredProvider, roots: InputRoots) -> InputFile:
    """A manifest discovery validated, with the digest of those bytes."""
    root, path = roots.place(provider.path)
    return InputFile(
        root, path, provider.sha256, provider.path, "manifest", f"the manifest of {provider.name}"
    )


def lock_file(provider: DiscoveredProvider, roots: InputRoots) -> InputFile | None:
    """The lock of a ``uv`` provider's manifest, relative to the manifest's folder, with the digest the manifest
    declares for it, or None for a provider that names none."""
    environment = provider.manifest.environment
    lock = getattr(environment, "lock", None)
    if environment.kind != "uv" or lock is None:
        return None
    real = (provider.path.parent / lock.path).resolve()
    root, path = roots.place(real)
    return InputFile(root, path, lock.sha256, real, "lock", f"the lock of {provider.name}")


@dataclass(frozen=True)
class OpenedInputs:
    """The bytes of the files a tool opened through the step interface, by file. The host and the builder read them
    from here and open no path of these files again."""

    data: dict[Path, bytes] = field(default_factory=dict)

    def get(self, file: InputFile) -> bytes | None:
        return self.data.get(file.real)


def _changed(file: InputFile, why: str) -> ProviderFailure:
    return host_failure(
        MANIFEST_CHANGED,
        f"{file.subject} {why} since discovery read it, so the call is refused; restart to pick up the change",
    )


def open_inputs(report: ToolReport, files: Iterable[InputFile]) -> OpenedInputs:
    """Open each of ``files`` through ``report`` and keep its bytes, each file once. Raises ``ProviderFailure``:
    ``infra.provider.manifest_changed`` for a settings or manifest file that is gone or whose bytes differ from the
    discovery's, and ``provider-environment-failed`` for a lock that can't be read. A file outside every root
    raises the opener's ``InputOutsideRoots``."""
    opened: dict[Path, bytes] = {}
    for file in files:
        if file.real in opened:
            continue
        try:
            with report.open_input(file.real) as handle:
                data = handle.read(MAX_INPUT_BYTES + 1)
        except OSError as error:
            if file.kind == "lock":
                raise host_failure(
                    PROVIDER_ENVIRONMENT_FAILED,
                    f"{file.subject} can't be read ({os.strerror(error.errno or 0) or 'error'})",
                ) from None
            raise _changed(file, "is gone or unreadable") from None
        if file.kind != "lock" and (
            len(data) > MAX_INPUT_BYTES or hashlib.sha256(data).hexdigest() != file.sha256
        ):
            raise _changed(file, "changed")
        opened[file.real] = data
    return OpenedInputs(opened)
