# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Containment of reported files (spec 011, FR-065; research R18; ADR-0026).

A tool's reported input is opened only inside an allowed root: the project folder, or a named root
(``user-config``, ``package``, ``provider``) whose folders the edge set in ``CallContext``. ``open_contained`` resolves
the path, links followed, and refuses one that resolves outside every root, as ``..`` does. ``stat`` must show
a regular file before the resolved path is opened, so a FIFO can't block the open, and ``fstat`` shows it again
on the open descriptor. A link that resolves inside a root is followed.

The folders of ``package`` and ``provider`` are taken as the call was given them, the paths the edge and discovery
resolved and verified, and are the only authority: before anything is read or looked up, each must still resolve to
itself and be no link (``moved``). One moved away and left behind as a link refuses the call, and its new place is
never judged.
A file is named by its root and a path (``named_path``). Under ``package`` the path is relative to the folder that
holds the file; under ``provider``, whose folders are the provider package folders discovery verified, it is relative
to the folder above the package, so it starts with the package's name and two providers' files never share a name.
A name that more than one folder of its root holds a file for is ambiguous: ``open_contained`` refuses to open a
file by it, and ``check_contained`` refuses to look it up, so a stamp's input always names one file.

A refusal raises ``InputOutsideRoots`` with the finding ``chain.provenance.input_outside_roots``. Its message is
fixed and quotes no path; the finding names the path as the tool gave it in ``path`` only when that is a safe
project-relative path, and never names the resolved path. A file missing inside a root raises the
``FileNotFoundError`` of the open."""

from __future__ import annotations

import fcntl
import os
import stat
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from io import BufferedReader, FileIO
from pathlib import Path
from typing import TYPE_CHECKING

from benchhand_contracts import violations

from benchhand_core.middleware.findings import INPUT_PATH_SUBJECT, PROVENANCE_INPUT_OUTSIDE_ROOTS
from benchhand_core.record.finding import Finding, Severity

if TYPE_CHECKING:
    from benchhand_core.middleware.step import CallContext


_CLOEXEC = getattr(os, "O_CLOEXEC", 0)

_OUTSIDE = "lies outside the project and every named root"
_NOT_REGULAR = "is not a regular file"
_UNREADABLE_NAME = "is empty or holds a NUL character"
_OUTSIDE_FOLDER = "resolves outside the folder it must stay in"
_NOT_CONTAINED = "is not the contained relative path of its root"
_AMBIGUOUS = "is named by a path that more than one folder of its root holds"
_MOVED = "is judged against a named root folder that no longer resolves to the folder the call was given"
_OUTSIDE_ACTION = "Add the file to the record as a user-supplied source in design/ before a tool reads it."
_PROJECT_PATH = "https://benchhand.dev/contracts/common/finding.schema.json#/$defs/ProjectPath"


class NamedRoot(StrEnum):
    """A root other than the project, named in a stamp's input (FR-065; ledger 009-M2)."""

    user_config = "user-config"
    package = "package"
    provider = "provider"


@dataclass(frozen=True)
class ContainedFile:
    """A reported file opened inside a root: its read-only handle in blocking mode, the root, and its path
    relative to that root with ``/`` separators. ``root`` is None for the project."""

    handle: BufferedReader
    root: NamedRoot | None
    path: str


class InputOutsideRoots(Exception):
    """A reported file that may not be opened; ``finding`` is its ``chain.provenance.input_outside_roots``."""

    def __init__(self, finding: Finding) -> None:
        super().__init__(finding.message)
        self.finding = finding


def open_contained(
    reported: str | os.PathLike[str], context: CallContext, within: Path | None = None
) -> ContainedFile:
    """Open ``reported`` read-only inside an allowed root of ``context``, or raise ``InputOutsideRoots``. With
    ``within``, the path this resolves, the one it opens, must also lie inside that folder, such as the package
    that holds a provider's lock: the same resolution is judged and opened, never an earlier one. ``within`` is
    taken as the caller resolved it when it checked the path and is never resolved again here, so a folder moved
    away and left behind as a link since that check is refused rather than followed to its new place.

    A relative path is taken from the project folder, never the working folder; with no project it is
    refused. The path, resolved once with links followed, is tried against each root in the order project,
    user-config, package, provider, and the first that holds it names it (``named_path``). A name that another
    folder of the root holds an entry for too is ambiguous, and the file isn't opened."""
    given = os.fspath(reported)
    _refuse_unreadable(given)
    _refuse_moved(given, context)
    resolved = _resolve(given, context)
    if within is not None and (resolved is None or not resolved.is_relative_to(within)):
        raise _refusal(given, _OUTSIDE_FOLDER)
    for name, top in _roots(context):
        if resolved is None or not resolved.is_relative_to(top):
            continue
        if not stat.S_ISREG(resolved.stat().st_mode):  # before any open, which a FIFO would block
            raise _refusal(given, _NOT_REGULAR)
        relative = named_path(name, top, resolved)
        if name is not None and len(_holders(name, relative, context)) > 1:
            raise _refusal(given, _AMBIGUOUS)
        return ContainedFile(handle=_as_regular(_open_for_read(resolved), given), root=name, path=relative)
    raise _refusal(given, _OUTSIDE, action=_OUTSIDE_ACTION)


def named_path(root: NamedRoot | None, folder: Path, real: Path) -> str:
    """The ``/``-separated path that names ``real``, a resolved path inside ``folder`` of ``root``: relative to the
    folder, or for ``provider`` relative to the folder above it, so it starts with the provider package's name."""
    return real.relative_to(_base(root, folder)).as_posix()


def _base(root: NamedRoot | None, folder: Path) -> Path:
    """The folder the paths of ``root``'s files under ``folder`` are relative to."""
    return folder.parent if root is NamedRoot.provider else folder


def contained_name(
    reported: str | os.PathLike[str], context: CallContext
) -> tuple[NamedRoot | None, str] | None:
    """The root and the contained relative path ``open_contained`` would name ``reported`` by, judged from where it
    resolves, links followed, with no file opened or looked at; None when it resolves outside every root. A name no
    path can have, or a folder of ``package`` or ``provider`` that has ``moved``, raises ``InputOutsideRoots``."""
    found = contained_place(reported, context)
    return None if found is None else (found[0], found[1])


def contained_place(
    reported: str | os.PathLike[str], context: CallContext
) -> tuple[NamedRoot | None, str, Path] | None:
    """``contained_name`` with the path ``reported`` resolves to, the one the name was judged from: two files of
    different folders of one root can share a name, never a resolved path."""
    given = os.fspath(reported)
    _refuse_unreadable(given)
    _refuse_moved(given, context)
    resolved = _resolve(given, context)
    if resolved is None:
        return None
    for name, top in _roots(context):
        if resolved.is_relative_to(top):
            return name, named_path(name, top, resolved), resolved
    return None


def _resolve(given: str, context: CallContext) -> Path | None:
    """``given`` resolved, links followed, once: a relative path from the project folder, or None when there is no
    project to anchor it."""
    if os.path.isabs(given):
        return Path(given).resolve()
    if context.project_root is None:
        return None
    return (context.project_root.resolve() / given).resolve()


def _roots(context: CallContext) -> list[tuple[NamedRoot | None, Path]]:
    """The folders of every root, in the order they are tried: the project and ``user-config`` resolved now, and
    each folder of ``package`` and ``provider`` as the call was given it, resolved when it was verified
    (``_refuse_moved``)."""
    roots: list[tuple[NamedRoot | None, Path | None]] = [
        (None, _resolved(context.project_root)),
        (NamedRoot.user_config, _resolved(context.user_config_root)),
    ]
    roots += [(NamedRoot.package, folder) for folder in context.package_roots]
    roots += [(NamedRoot.provider, folder) for folder in context.provider_roots]
    return [(name, folder) for name, folder in roots if folder is not None]


def _resolved(folder: Path | None) -> Path | None:
    return None if folder is None else folder.resolve()


def moved(folder: Path) -> bool:
    """Whether ``folder``, a root folder as it was resolved when it was verified, is a link now or resolves to
    another path: a folder moved away and left behind as a link, or one a link above it redirects now. One that
    can't be resolved counts as moved (fail closed). Its new place is never judged."""
    try:
        return folder.is_symlink() or folder.resolve() != folder
    except (OSError, RuntimeError, ValueError):
        return True


def _refuse_moved(given: str, context: CallContext) -> None:
    """Refuse ``given`` before anything is read when a folder of ``package`` or ``provider`` has ``moved``: those
    folders are the paths the edge and discovery verified, the only authority, and are never resolved to a new
    place."""
    if any(moved(folder) for folder in (*context.package_roots, *context.provider_roots)):
        raise _refusal(given, _MOVED)


def _folders(root: NamedRoot, context: CallContext) -> list[Path]:
    """The folders of ``root`` in ``context``: ``user-config`` resolved now, the others as verified."""
    held = {
        NamedRoot.user_config: (_resolved(context.user_config_root),),
        NamedRoot.package: context.package_roots,
        NamedRoot.provider: context.provider_roots,
    }
    return [folder for folder in held[root] if folder is not None]


def _candidates(root: NamedRoot, path: str, context: CallContext) -> list[str]:
    """Where ``path`` under ``root`` would be in each folder of ``root`` that it names a place in, in order."""
    joined = []
    for folder in _folders(root, context):
        place = os.path.normpath(os.path.join(_base(root, folder), path))
        if Path(place).is_relative_to(folder) and place != str(folder):
            joined.append(place)
    return joined


def _holders(root: NamedRoot, path: str, context: CallContext) -> list[str]:
    """The places of ``_candidates`` that hold an entry: more than one makes ``path`` ambiguous."""
    return [place for place in _candidates(root, path, context) if os.path.lexists(place)]


def _open_for_read(path: Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_NONBLOCK | _CLOEXEC)


def _as_regular(fd: int, given: str) -> BufferedReader:
    """Step 3: the handle of ``fd`` in blocking mode once ``fstat`` shows a regular file. ``fd`` is closed when
    anything fails."""
    try:
        _require_regular(fd, given)
        fcntl.fcntl(fd, fcntl.F_SETFL, fcntl.fcntl(fd, fcntl.F_GETFL) & ~os.O_NONBLOCK)
    except BaseException:
        _close_quietly(fd)
        raise
    return _adopt(fd)


def check_contained(
    root: NamedRoot | None, path: str, context: CallContext, *, expected: Path | None = None
) -> None:
    """Apply every check of ``open_contained`` to ``path`` under ``root`` (None for the project) without reading a
    byte of it, or raise ``InputOutsideRoots``. The file is opened and closed unread. ``path`` must be exactly the
    contained relative path the open names under ``root``: an absolute or non-normal path, or one that resolves
    into another root, is refused. A file missing inside the root raises the ``FileNotFoundError`` of the
    open.

    With ``expected``, the resolved path of the file the caller read before, the open is of that path and must
    resolve to it, never to another folder of ``root`` that holds the same relative path: a file gone from
    ``expected`` raises ``FileNotFoundError`` and one that resolves elsewhere now, such as through a link, is
    refused."""
    named = root is not None
    _refuse_moved("" if named else path, context)
    if expected is not None:
        contained = open_contained(expected, context, within=expected)
    else:
        given = _under_named(root, path, context) if named else path
        contained = open_contained(given, context)
    contained.handle.close()
    if (contained.root, contained.path) != (root, path):
        raise _refusal("" if named else path, _NOT_CONTAINED)


def _under_named(root: NamedRoot, path: str, context: CallContext) -> str:
    """The one place ``path`` names under ``root``: the folder that holds an entry for it, or the first it names a
    place in when none does, which the open then refuses as missing. A path that more than one folder holds is
    ambiguous and refused, and so is one no folder of the root names a place for."""
    holders = _holders(root, path, context)
    if len(holders) > 1:
        raise _refusal("", _AMBIGUOUS)
    places = holders or _candidates(root, path, context)
    if not places:
        raise _refusal("", _OUTSIDE, action=_OUTSIDE_ACTION)
    return places[0]


def _adopt(fd: int) -> BufferedReader:
    """A buffered reader that owns ``fd``. Until the raw file object exists, the descriptor is still ours and
    is closed on failure; from then on closing the raw object closes it, so it is never closed twice."""
    try:
        raw = FileIO(fd, "rb", closefd=True)
    except BaseException:
        _close_quietly(fd)
        raise
    try:
        return BufferedReader(raw)
    except BaseException:
        raw.close()
        raise


def _close_quietly(fd: int) -> None:
    """Close a descriptor while another failure is on its way out; that failure is the one to report."""
    with suppress(OSError):
        os.close(fd)


def _refuse_unreadable(given: str) -> None:
    if not given or "\0" in given:
        raise _refusal(given, _UNREADABLE_NAME)


def _require_regular(fd: int, given: str) -> None:
    """Step 3: the opened file must be a regular file."""
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        raise _refusal(given, _NOT_REGULAR)


def _refusal(given: str, reason: str, action: str | None = None) -> InputOutsideRoots:
    """The refusal of ``given``, with a fixed message that never quotes the path (CWE-209). Its finding names
    ``given`` as its ``path`` only when it fits the finding's project-relative path rule, and otherwise names no
    file; the subject is always ``INPUT_PATH_SUBJECT``."""
    message = f"A reported input {reason}."
    path = given if not violations(_PROJECT_PATH, given) else None
    fields = {"code": PROVENANCE_INPUT_OUTSIDE_ROOTS, "severity": Severity.error.value}
    fields |= {"subject": INPUT_PATH_SUBJECT, "message": message}
    if path is not None:
        fields["path"] = path
    if action is not None:
        fields["action"] = action
    return InputOutsideRoots(Finding.model_validate(fields))
