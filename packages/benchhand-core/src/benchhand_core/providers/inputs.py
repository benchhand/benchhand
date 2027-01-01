# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The files a call reads, reported by their named roots and opened once (spec 010, FR-066; critique C4; ADR-0026).

Discovery reads every ``benchhand.toml`` and manifest once. For each file read, valid or not, the host keeps the
sha256 of the bytes and names the file the way spec 011's stamp does: a project path, or one of the named roots
``user-config``, ``package`` and ``provider`` with a path relative to it. A uv provider's lock is reported too, with
the sha256 its manifest declares. Its resolved path must stay inside the provider's package, the manifest's folder
(data-model.md, FR-076): it is refused before it is opened when it doesn't, and the step opener applies the same
constraint to the path it resolves and opens (``within``), with the package as the check resolved it and never
resolved again, so a link changed since is refused too, and so is a package moved away and left behind as a
link. Two providers that pin one lock each keep their own lock file in the opened inputs; the bytes are read once.

The calling tool opens each reported file through spec 011's step interface (``ToolReport.open_input``), which
reports it as a tool input and hashes the bytes it hands out. ``open_inputs`` does that, reads each file to its end,
and keeps the bytes with the file they came from: the host and the builder use them and open no path again. A
settings or manifest file whose bytes differ from the ones the host validated is refused with
``infra.provider.manifest_changed``, and so is one that is gone and a configured settings or manifest path that leads
to another file now, such as a switched link (``target_changed``): the content and identity of each file discovery
read. The host runs these checks before it opens anything, and a host with a reload first loads a changed file again
and takes it when it validates (``ProviderHost.check_inputs``, bead bhn-krsec). A file that appears at a path
discovery found empty isn't one of its inputs and starts no reload: the host picks it up at the next reload a change
to a file it read starts (bead bhn-tiz66). A lock over ``MAX_INPUT_BYTES`` is refused unread past the cap.
The lock's bytes are judged against its sha256 by the build (FR-076), which runs before any ``uv`` command.

``check_opened`` is the lease's gate: a lease is given only for opened bytes of the settings files and the
provider's manifest that match the discovery's, and that the same call's report opened: the bytes are bound to that
report (``OpenedInputs.report``), so a snapshot of an earlier call can't start a provider for this one. None without
them gives ``infra.provider.inputs_unopened``.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from benchhand_core.middleware.containment import NamedRoot, moved, named_path
from benchhand_core.providers.diagnostics import (
    PROVIDER_ENVIRONMENT_FAILED,
    ProviderFailure,
    host_failure,
)
from benchhand_core.storage.inside import FileOverCapError, read_regular

if TYPE_CHECKING:
    from benchhand_core.config.load import ConfigRead
    from benchhand_core.middleware.step import InputHandle, ToolReport
    from benchhand_core.providers.discovery import DiscoveredProvider, ManifestRead
    from benchhand_core.providers.snapshot import HostSnapshot

MANIFEST_CHANGED = "manifest-changed"
"""The refusal of a call over a settings or manifest file that differs from the one the host validated:
``infra.provider.manifest_changed``. A host with a reload takes a valid change at the next call
(``ProviderHost.check_inputs``, bead bhn-krsec), so this refuses a file that changed as a call opened it, one that
no longer validates, or a change to how a provider starts that the admission barrier still holds back."""
RELOAD_ACTION = "Call again: the next call loads the changed file, checks it and takes it when it is valid."
"""The finding's ``action`` for a file that changed since the host validated it."""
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
    ``user-config``, each folder of ``package`` and each of ``provider``, and named as the opener names it
    (``named_path``). The ``provider`` folders are the provider package folders discovery verified: the host sets
    them from its discovery (``ProviderHost.input_roots``)."""

    project: Path | None = None
    user_config: Path | None = None
    package: tuple[Path, ...] = ()
    provider: tuple[Path, ...] = ()

    def place(self, real: Path) -> tuple[NamedRoot | None, str]:
        """The root and the ``/``-separated path relative to it that name ``real``, a path with its links already
        resolved. A file under no root is named by its path as it is, which the opener refuses. The ``package`` and
        ``provider`` folders are taken as verified, never resolved again: one that has ``moved`` places nothing, and
        the opener refuses the call before it reads."""
        folders = [
            (None, None if self.project is None else self.project.resolve()),
            (NamedRoot.user_config, None if self.user_config is None else self.user_config.resolve()),
            *((NamedRoot.package, each) for each in self.package if not moved(each)),
            *((NamedRoot.provider, each) for each in self.provider if not moved(each)),
        ]
        for root, folder in folders:
            if folder is not None and real.is_relative_to(folder):
                return root, named_path(root, folder, real)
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
    """The folder the opener must find the path inside when it resolves and opens it: the package of a lock, as
    the host check resolved it. The opener takes it as it is and doesn't resolve it again."""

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
    """The lock of a ``uv`` or ``freecad`` provider's manifest, relative to the manifest's folder, with the digest
    the manifest declares for it, or None for a provider that names none. A lock whose resolved path leaves the provider's
    package, the manifest's folder, through a link into another root or anywhere else, carries its refusal and is
    never opened (data-model.md, FR-076)."""
    environment = provider.manifest.environment
    lock = getattr(environment, "lock", None)
    if environment.kind not in ("uv", "freecad") or lock is None:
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
    report: ToolReport | None = field(default=None, compare=False, repr=False)
    """The report of the call that opened them. A lease takes them only with that same report: bytes of an earlier
    call, whose files this call never opened or reported, give ``infra.provider.inputs_unopened``."""
    snapshot: HostSnapshot | None = field(default=None, compare=False, repr=False)
    """The host's snapshot the bytes were checked against (``ProviderHost.open_inputs``): a lease and a warm-up
    take the provider from it, and only while the host still holds the same launch of it."""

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
        f"{file.subject} {why} since the host validated it, so the call is refused",
        detail={"fix": RELOAD_ACTION},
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


def open_inputs(
    report: ToolReport, files: Iterable[InputFile], kept: dict[Path, bytes] | None = None
) -> OpenedInputs:
    """Open each of ``files`` through ``report``, each once and to its end, and keep its bytes with the file.
    ``kept`` holds the bytes an earlier call of the same admitted work opened through ``report``
    (``ProviderHost.admit``): a settings or manifest file whose kept bytes hash to its sha256, and a lock kept, is
    taken from there and not opened again, and each file opened is added to it.
    Raises ``ProviderFailure``: ``infra.provider.manifest_changed`` for a settings or manifest file that is gone or
    whose bytes differ from the discovery's, and ``provider-environment-failed`` for a lock that carries a refusal,
    which is never opened, one that can't be read, or one over ``MAX_INPUT_BYTES``. A file outside every root
    raises the opener's ``InputOutsideRoots``. The files opened before a failure stay reported."""
    files = list(files)
    opened: dict[Path, bytes] = {}
    chosen: list[InputFile] = []
    for file in files:
        if any(each.real == file.real and each.owner == file.owner for each in chosen):
            continue
        if file.refusal is not None:  # of every owner, though the path is read once
            raise host_failure(PROVIDER_ENVIRONMENT_FAILED, file.refusal)
        if file.real not in opened:  # one read of a path, though each owner keeps its file
            opened[file.real] = _bytes_of(report, file, files, kept)
        chosen.append(file)
    return OpenedInputs(opened, tuple(chosen), report)


def _bytes_of(
    report: ToolReport, file: InputFile, files: list[InputFile], kept: dict[Path, bytes] | None
) -> bytes:
    """The bytes of ``file``: those ``kept`` holds for it, else opened through ``report`` and added to ``kept``."""
    held = None if kept is None else _kept(kept, file)
    data = held if held is not None else _open_one(report, file, _narrowest(files, file.real))
    if kept is not None:
        kept[file.real] = data
    return data


def _kept(kept: dict[Path, bytes], file: InputFile) -> bytes | None:
    """The bytes of ``file`` an earlier call of the same work opened, when they are the ones it was chosen by."""
    data = kept.get(file.real)
    if data is None or (file.kind != "lock" and hashlib.sha256(data).hexdigest() != file.sha256):
        return None
    return data


def target_changed(links: Iterable[tuple[Path, Path, str]]) -> ProviderFailure | None:
    """The refusal of a call when a configured settings or manifest path, given with the file discovery resolved it
    to and read and what a failure calls it, now leads to another file, such as a link switched to another target:
    ``infra.provider.manifest_changed``, before the old target's bytes are judged. The path is resolved as discovery
    resolved it, links followed; one that can't be resolved now is refused too (fail closed). Nothing is reloaded.
    None when each path still leads to the file read."""
    for configured, target, subject in links:
        try:
            now: Path | None = Path(os.path.realpath(configured))
        except (OSError, ValueError):
            now = None
        if now != target:
            return host_failure(
                MANIFEST_CHANGED,
                f"{subject} leads to another file than the one the host validated, so the call is refused",
                detail={"fix": RELOAD_ACTION},
            )
    return None


def settings_target_changed(reads: Iterable[ConfigRead]) -> ProviderFailure | None:
    """``target_changed`` for each ``benchhand.toml`` the loader read: its configured path and the file it read."""
    return target_changed((read.file, read.resolved, "a benchhand.toml") for read in reads)


def check_unchanged(files: Iterable[InputFile]) -> ProviderFailure | None:
    """Why the settings and manifest files among ``files`` no longer show what discovery validated, or None when
    each still holds the bytes discovery read: the per-call input check of a caller that isn't a tool call, such
    as the doctor or setup, which has no step interface to open them through. Each is read as a regular file to its end, at most
    ``MAX_INPUT_BYTES`` and once, so a special file put in its place, such as a FIFO, is refused unopened; one that is
    gone, can't be read, isn't a regular file, is over the cap or hashes otherwise is
    ``infra.provider.manifest_changed`` (fail closed). A lock is left to its build, which checks its sha256."""
    for file in files:
        if file.kind == "lock":
            continue
        try:
            data = read_regular(file.real, MAX_INPUT_BYTES)
        except FileOverCapError:
            return _changed(file, "changed")
        except (OSError, ValueError):  # gone, a FIFO or other special file put in its place, or unreadable
            return _changed(file, "is gone or unreadable")
        if hashlib.sha256(data).hexdigest() != file.sha256:
            return _changed(file, "changed")
    return None


def check_lock(file: InputFile) -> ProviderFailure | None:
    """Why the lock ``file`` no longer holds the bytes its manifest's sha256 names, which every environment key the
    host resolved for its provider was resolved from, or None when it does. The file is read as a regular file, at
    most ``MAX_INPUT_BYTES`` and once, with no step interface: this is a check, never an input of the call. One that
    carries a refusal, is gone, isn't a regular file, can't be read, is over the cap or hashes otherwise is
    ``provider-environment-failed`` (fail closed), as its build would refuse it (bead bhn-qmn20)."""
    if file.refusal is not None:
        return host_failure(PROVIDER_ENVIRONMENT_FAILED, file.refusal)
    try:
        data = read_regular(file.real, MAX_INPUT_BYTES)
    except FileOverCapError:
        return over_cap(file)
    except (OSError, ValueError):
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"{file.subject} is gone or unreadable since its environment key was resolved",
        )
    if hashlib.sha256(data).hexdigest() != file.sha256:
        return host_failure(
            PROVIDER_ENVIRONMENT_FAILED,
            f"{file.subject} changed since its environment key was resolved: it no longer hashes to its manifest's "
            "sha256",
        )
    return None


def check_opened(
    name: str, inputs: OpenedInputs | None, files: Iterable[InputFile], report: ToolReport | None
) -> ProviderFailure | None:
    """Why the call whose report is ``report``, holding ``inputs``, may not lease the provider ``name``, or None when
    it may. The inputs must be the ones this call's own report opened: ``files`` are the settings files and the
    provider's manifest, each of which must be among the opened bytes and hash to the discovery's sha256. No inputs
    at all, inputs another call opened, or a file missing from them, is ``infra.provider.inputs_unopened``; bytes
    that differ are ``infra.provider.manifest_changed``."""
    if inputs is None:
        return host_failure(
            INPUTS_UNOPENED,
            f"the call opened no settings or manifest file of {name} through the step interface, "
            "so it isn't started",
        )
    if report is None or inputs.report is not report:
        return host_failure(
            INPUTS_UNOPENED,
            f"the files of {name} weren't opened through the step interface by this call, "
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
