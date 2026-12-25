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

The calling tool reports each file through spec 011's step interface (``ToolReport``). A settings or manifest file is
reported with the sha256 discovery validated (``pre_read_input``), so the stamp names the bytes the server decided on
and the file is read no second time: discovery's result is the session's snapshot, and an edited, created or
removed file is picked up by a restart, never by a call (ADR-0026). A lock is opened and read to its end, since the
build needs its bytes: ``open_inputs`` keeps them with the file they came from, and the host and the builder use them
and open no path again. A lock over ``MAX_INPUT_BYTES`` is refused unread past the cap. The lock's bytes are judged
against its sha256 by the build (FR-076), which runs before any ``uv`` command.

``check_opened`` is the lease's gate: a lease is given only for a call whose own report reported the settings files
and the provider's manifest: the opened inputs are bound to that report (``OpenedInputs.report``), so a snapshot of
an earlier call can't start a provider for this one. None without them gives ``infra.provider.inputs_unopened``.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from benchhand_core.middleware.containment import (
    InputOutsideRoots,
    NamedRoot,
    check_contained,
    moved,
    named_path,
)
from benchhand_core.providers.diagnostics import (
    PROVIDER_ENVIRONMENT_FAILED,
    ProviderFailure,
    host_failure,
)

if TYPE_CHECKING:
    from benchhand_core.config.load import ConfigRead
    from benchhand_core.middleware.step import CallContext, InputHandle, ToolReport
    from benchhand_core.providers.discovery import DiscoveredProvider, ManifestRead

INPUTS_UNOPENED = "inputs-unopened"
"""The refusal of a lease whose call didn't open the provider's settings and manifest files through the step
interface: ``infra.provider.inputs_unopened``."""
MAX_INPUT_BYTES = 4 * 1024 * 1024
"""The most of one reported file the host reads: the text-read cap of the record formats."""
RESTART_FIX = "Restart benchhand so it discovers the providers again, then run the call again."
"""The fix of a settings or manifest file gone or moved since discovery: the session keeps discovery's snapshot, so
only a restart picks up the change (ADR-0026)."""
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
    """The bytes of the locks a tool opened through the step interface, by file, and every file it reported as they
    were chosen. The host and the builder read the bytes from here and open or resolve no path of these files
    again."""

    data: dict[Path, bytes] = field(default_factory=dict)
    files: tuple[InputFile, ...] = ()
    report: ToolReport | None = field(default=None, compare=False, repr=False)
    """The report of the call that opened them. A lease takes them only with that same report: bytes of an earlier
    call, whose files this call never opened or reported, give ``infra.provider.inputs_unopened``."""

    def reported(self, file: InputFile) -> bool:
        """Whether the call reported ``file``: the path it resolved, with the sha256 it was registered with. A report
        of the same path with other bytes isn't a report of this file."""
        return any(each.real == file.real and each.sha256 == file.sha256 for each in self.files)

    def lock_of(self, provider: str) -> tuple[InputFile, bytes] | None:
        """The lock of ``provider`` as it was opened, and its bytes, or None when no lock of it was opened."""
        for file in self.files:
            data = self.data.get(file.real)
            if file.kind == "lock" and file.owner == provider and data is not None:
                return file, data
        return None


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


def _cannot_read(file: InputFile, error: OSError) -> ProviderFailure:
    reason = os.strerror(error.errno or 0) or "error"
    detail = {"fix": RESTART_FIX} if isinstance(error, FileNotFoundError) else None
    return host_failure(
        PROVIDER_ENVIRONMENT_FAILED,
        f"{file.subject} can't be read ({reason}), so nothing is built",
        detail=detail,
    )


def _open_lock(report: ToolReport, file: InputFile, within: Path | None) -> bytes:
    """The whole of the lock ``file`` opened through ``report``; refused when it is over the cap."""
    try:
        with report.open_input(file.real, within=within) as handle:
            data = _read_to_end(handle)
    except OSError as error:
        raise _cannot_read(file, error) from None
    if data is None:
        raise over_cap(file)
    return data


def _report_discovered(report: ToolReport, file: InputFile) -> None:
    """Report a settings or manifest file with the digest discovery validated; its bytes aren't read again. The
    unread open is of the file discovery resolved and read (``file.real``), so a file of the same relative path in
    another folder of its root is never reported with this file's digest."""
    try:
        report.pre_read_input(file.root, file.path, sha256=file.sha256, expected=file.real)
    except OSError as error:
        raise _cannot_read(file, error) from None


def _outside_every_root(file: InputFile) -> bool:
    """Whether ``file`` lay under no root when discovery placed it (``InputRoots.place``): the opener refuses it on
    every call, and the report keeps that refusal, so it is no sign of a change since discovery."""
    return file.root is None and os.path.isabs(file.path)


def check_discovered_present(files: Iterable[InputFile], context: CallContext) -> ProviderFailure | None:
    """Why the settings and manifest files among ``files`` are no longer where discovery read them, or None: the
    unread open a call's report makes of each (``_report_discovered``), for a caller that judges the session's
    providers without reporting these files, such as the doctor. A file that is gone, can't be opened or resolves
    elsewhere now, such as to the same relative path in another folder of its root, is
    ``infra.provider.environment_failed`` with a restart as its fix. No byte is read and nothing is compared with
    discovery's read, so an edit in place still takes effect only after a restart (ADR-0026). A lock is left to
    its build."""
    for file in files:
        if file.kind == "lock" or _outside_every_root(file):
            continue
        try:
            check_contained(file.root, file.path, context, expected=file.real)
        except InputOutsideRoots:
            return host_failure(
                PROVIDER_ENVIRONMENT_FAILED,
                f"{file.subject} no longer lies where discovery read it, so nothing is built",
                detail={"fix": RESTART_FIX},
            )
        except OSError as error:
            return _cannot_read(file, error)
    return None


def open_inputs(report: ToolReport, files: Iterable[InputFile]) -> OpenedInputs:
    """Report each of ``files`` through ``report``, each once. A settings or manifest file is reported with the
    sha256 discovery read and isn't read again; a lock is opened and read to its end, and its bytes are kept with
    the file. Raises ``ProviderFailure``: ``provider-environment-failed`` for a lock that carries a refusal, which
    is never opened, a file that can't be read, or a lock over ``MAX_INPUT_BYTES``. A file outside every root raises
    the opener's ``InputOutsideRoots``. The files reported before a failure stay reported."""
    files = list(files)
    opened: dict[Path, bytes] = {}
    kept: list[InputFile] = []
    for file in files:
        if any(each.real == file.real and each.owner == file.owner for each in kept):
            continue
        if file.refusal is not None:  # of every owner, though the path is read once
            raise host_failure(PROVIDER_ENVIRONMENT_FAILED, file.refusal)
        if file.kind != "lock":
            _report_discovered(report, file)
        elif file.real not in opened:  # one read of a path, though each owner keeps its file
            opened[file.real] = _open_lock(report, file, _narrowest(files, file.real))
        kept.append(file)
    return OpenedInputs(opened, tuple(kept), report)


def check_opened(
    name: str, inputs: OpenedInputs | None, files: Iterable[InputFile], report: ToolReport | None
) -> ProviderFailure | None:
    """Why the call whose report is ``report``, holding ``inputs``, may not lease the provider ``name``, or None when
    it may. The inputs must be the ones this call's own report reported, and ``files``, the settings files and the
    provider's manifest, must be among them. No inputs at all, inputs another call opened, or a file missing from
    them, is ``infra.provider.inputs_unopened``."""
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
        if not inputs.reported(file):
            return host_failure(
                INPUTS_UNOPENED,
                f"{file.subject} wasn't opened through the step interface for this call, so {name} isn't started",
            )
    return None
