# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The files a call reads, reported by their named roots and opened once (spec 010, FR-066; critique C4; ADR-0026).

Discovery reads every ``benchhand.toml`` and manifest once. For each file read, valid or not, the host keeps the
sha256 of the bytes and names the file the way spec 011's stamp does: a project path, or one of the named roots
``user-config``, ``package`` and ``provider`` with a path relative to it. A uv provider's lock is reported too, with
the sha256 its manifest declares. Its resolved path must stay inside the provider's package, the manifest's folder
(data-model.md, FR-076): it is refused before it is opened when it doesn't, and the step opener applies the same
constraint to the path it resolves and opens (``within``), so a link changed since is refused too. Two providers that
pin one lock each keep their own lock file in the opened inputs; the bytes are read once.

The calling tool opens each reported file through spec 011's step interface (``ToolReport.open_input``), which
reports it as a tool input and hashes the bytes it hands out. ``open_inputs`` does that, reads each file to its end,
and keeps the bytes with the file they came from: the host and the builder use them and open no path again. A
settings or manifest file whose bytes differ from the discovery's is refused with ``infra.provider.manifest_changed``,
and so is a settings or manifest path that had no file at discovery and has one now, or had one and has none
(``presence_changed``; analyze.md); a lock over ``MAX_INPUT_BYTES`` is refused unread past the cap. The lock's bytes are judged against its sha256 by the
build (FR-076), which runs before any ``uv`` command.

``check_opened`` is the lease's gate: a lease is given only for opened bytes of the settings files and the
provider's manifest that match the discovery's, and none without them (``infra.provider.inputs_unopened``).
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
    from benchhand_core.middleware.step import InputHandle, ToolReport
    from benchhand_core.providers.discovery import DiscoveredProvider, ManifestRead

MANIFEST_CHANGED = "manifest-changed"
"""The refusal of a settings or manifest file whose bytes differ from the ones discovery validated:
``infra.provider.manifest_changed``. A restart picks up the change."""
INPUTS_UNOPENED = "inputs-unopened"
"""The refusal of a lease whose call didn't open the provider's settings and manifest files through the step
interface: ``infra.provider.inputs_unopened``."""
MAX_INPUT_BYTES = 4 * 1024 * 1024
"""The most of one reported file the host reads: the text-read cap of the record formats."""
_CHUNK = 64 * 1024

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
    owner: str | None = None
    """The provider whose lock this is; None for a settings or manifest file."""
    refusal: str | None = None
    """Why the file isn't opened at all, such as a lock that resolves outside its provider's package; None when it
    may be opened."""
    within: Path | None = None
    """The folder the opener must find the path inside when it resolves and opens it: the package of a lock."""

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


def read_file(read: ManifestRead, roots: InputRoots) -> InputFile:
    """A manifest discovery read, valid or not, with the digest of the bytes it read."""
    root, path = roots.place(read.path)
    subject = f"the manifest of {read.name}" if read.name else f"the provider manifest {read.label}"
    return InputFile(root, path, read.sha256, read.path, "manifest", subject)


def lock_file(provider: DiscoveredProvider, roots: InputRoots) -> InputFile | None:
    """The lock of a ``uv`` provider's manifest, relative to the manifest's folder, with the digest the manifest
    declares for it, or None for a provider that names none. A lock whose resolved path leaves the provider's
    package, the manifest's folder, through a link into another root or anywhere else, carries its refusal and is
    never opened (data-model.md, FR-076)."""
    environment = provider.manifest.environment
    lock = getattr(environment, "lock", None)
    if environment.kind != "uv" or lock is None:
        return None
    subject = f"the lock of {provider.name}"
    package = provider.path.parent
    refusal = None
    try:
        real = (package / lock.path).resolve()
    except (OSError, RuntimeError, ValueError):
        real, refusal = package / lock.path, f"{subject} can't be resolved, so nothing is built"
    if refusal is None and not real.is_relative_to(package):
        refusal = f"{subject} resolves outside its provider's package, so it isn't read and nothing is built"
    root, path = roots.place(real)
    return InputFile(root, path, lock.sha256, real, "lock", subject, provider.name, refusal, package)


@dataclass(frozen=True)
class OpenedInputs:
    """The bytes of the files a tool opened through the step interface, by file, and the files as they were chosen
    when opened. The host and the builder read them from here and open or resolve no path of these files again."""

    data: dict[Path, bytes] = field(default_factory=dict)
    files: tuple[InputFile, ...] = ()

    def get(self, file: InputFile) -> bytes | None:
        return self.data.get(file.real)

    def lock_of(self, provider: str) -> tuple[InputFile, bytes] | None:
        """The lock of ``provider`` as it was opened, and its bytes, or None when no lock of it was opened."""
        for file in self.files:
            data = self.data.get(file.real)
            if file.kind == "lock" and file.owner == provider and data is not None:
                return file, data
        return None


def _changed(file: InputFile, why: str) -> ProviderFailure:
    return host_failure(
        MANIFEST_CHANGED,
        f"{file.subject} {why} since discovery read it, so the call is refused; restart to pick up the change",
    )


def over_cap(file: InputFile) -> ProviderFailure:
    """The refusal of a lock larger than ``MAX_INPUT_BYTES``: no prefix of it is judged or built from."""
    return host_failure(
        PROVIDER_ENVIRONMENT_FAILED,
        f"{file.subject} is over {MAX_INPUT_BYTES} bytes, so nothing is built",
    )


def _read_to_end(handle: InputHandle) -> bytes | None:
    """All the bytes of ``handle`` up to its end, or None once they pass ``MAX_INPUT_BYTES``: the read stops there,
    so a file is never taken for a prefix of itself."""
    chunks: list[bytes] = []
    size = 0
    while chunk := handle.read(_CHUNK):
        size += len(chunk)
        if size > MAX_INPUT_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _narrowest(files: Iterable[InputFile], real: Path) -> Path | None:
    """The folder the opener must find ``real`` inside: of the owners of one lock, the deepest package. Each package
    holds ``real``, so each is an ancestor of it and the deepest is inside all. An owner that carries a refusal
    doesn't count: its package doesn't hold ``real``, and its own refusal is raised when its turn comes."""
    folders = [
        each.within
        for each in files
        if each.real == real and each.within is not None and each.refusal is None
    ]
    return max(folders, key=lambda folder: len(folder.parts), default=None)


def _open_one(report: ToolReport, file: InputFile, within: Path | None) -> bytes:
    """The whole of ``file`` opened through ``report``, judged as its kind is: see ``open_inputs``."""
    try:
        with report.open_input(file.real, within=within) as handle:
            data = _read_to_end(handle)
    except OSError as error:
        if file.kind == "lock":
            raise host_failure(
                PROVIDER_ENVIRONMENT_FAILED,
                f"{file.subject} can't be read ({os.strerror(error.errno or 0) or 'error'})",
            ) from None
        raise _changed(file, "is gone or unreadable") from None
    if file.kind == "lock":
        if data is None:
            raise over_cap(file)
        return data
    if data is None or hashlib.sha256(data).hexdigest() != file.sha256:
        raise _changed(file, "changed")
    return data


def open_inputs(report: ToolReport, files: Iterable[InputFile]) -> OpenedInputs:
    """Open each of ``files`` through ``report``, each once and to its end, and keep its bytes with the file.
    Raises ``ProviderFailure``: ``infra.provider.manifest_changed`` for a settings or manifest file that is gone or
    whose bytes differ from the discovery's, and ``provider-environment-failed`` for a lock that carries a refusal,
    which is never opened, one that can't be read, or one over ``MAX_INPUT_BYTES``. A file outside every root
    raises the opener's ``InputOutsideRoots``. The files opened before a failure stay reported."""
    files = list(files)
    opened: dict[Path, bytes] = {}
    kept: list[InputFile] = []
    for file in files:
        if any(each.real == file.real and each.owner == file.owner for each in kept):
            continue
        if file.refusal is not None:  # of every owner, though the path is read once
            raise host_failure(PROVIDER_ENVIRONMENT_FAILED, file.refusal)
        if file.real not in opened:  # one read of a path, though each owner keeps its file
            opened[file.real] = _open_one(report, file, _narrowest(files, file.real))
        kept.append(file)
    return OpenedInputs(opened, tuple(kept))


def entry_present(path: Path) -> bool | None:
    """Whether ``path`` has a directory entry, by ``lstat``: a dangling link is present. None when the system
    won't say, such as a folder it refuses to search."""
    try:
        os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return False
    except (OSError, ValueError):
        return None
    return True


def presence_changed(looked: Iterable[tuple[Path, bool, str]]) -> ProviderFailure | None:
    """The refusal of a call when a settings or manifest path discovery looked at, given with whether an entry was
    there and what a failure calls it, now has a file where it had none, or has none where it had one:
    ``infra.provider.manifest_changed``. Only the presence is compared; ``retargeted`` compares a link's target. A path whose presence
    the system won't tell now is refused too, since the call can't show it is unchanged (fail closed). None when
    nothing appeared or went."""
    for path, present, subject in looked:
        now = entry_present(path)
        if now != present:
            why = "can't be checked" if now is None else "is gone" if present else "appeared"
            return host_failure(
                MANIFEST_CHANGED,
                f"{subject} {why} since discovery looked for it, so the call is refused; restart to pick up the change",
            )
    return None


def check_opened(
    name: str, inputs: OpenedInputs | None, files: Iterable[InputFile]
) -> ProviderFailure | None:
    """Why a call that holds ``inputs`` may not lease the provider ``name``, or None when it may. ``files`` are the
    settings files and the provider's manifest: each must be among the opened bytes, which must hash to the
    discovery's sha256. No inputs at all, or a file missing from them, is ``infra.provider.inputs_unopened``; bytes
    that differ are ``infra.provider.manifest_changed``."""
    if inputs is None:
        return host_failure(
            INPUTS_UNOPENED,
            f"the call opened no settings or manifest file of {name} through the step interface, "
            "so it isn't started",
        )
    for file in files:
        data = inputs.get(file)
        if data is None:
            return host_failure(
                INPUTS_UNOPENED,
                f"{file.subject} wasn't opened through the step interface for this call, so {name} isn't started",
            )
        if len(data) > MAX_INPUT_BYTES or hashlib.sha256(data).hexdigest() != file.sha256:
            return _changed(file, "changed")
    return None


def retargeted(reads: Iterable[tuple[Path, Path, str]]) -> ProviderFailure | None:
    """The refusal of a call when a settings file discovery read, given with the path it resolved then and what a
    failure calls it, now resolves to another path: a link retargeted since: ``infra.provider.manifest_changed``.
    The bytes read at the old path would still match, so only the target shows it. None when each resolves as it did."""
    for file, resolved, subject in reads:
        if Path(os.path.realpath(file)) != resolved:
            return host_failure(
                MANIFEST_CHANGED,
                f"{subject} resolves elsewhere since discovery read it, so the call is refused; "
                "restart to pick up the change",
            )
    return None
