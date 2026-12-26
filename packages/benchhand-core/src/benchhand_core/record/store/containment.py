# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Containment of the store's own writes (FR-080): every path resolved under the project folder, and the folders a write makes."""

from __future__ import annotations

import posixpath
from pathlib import Path

from benchhand_core.record import documents
from benchhand_core.record.errors import RecordError
from benchhand_core.record.store.effects import _path_refused, _plain_parts, _write_failure
from benchhand_core.storage.atomic import make_dirs
from benchhand_core.storage.inside import PathOutsideRootError, inside
from benchhand_core.storage.layout import ProjectLayout


def _target(root: Path, path: str) -> Path:
    """The project-relative `path` under `root`, resolved by `inside`; one that resolves outside the project
    folder, as through a link that leads out, gives `record.path_refused`."""
    try:
        return inside(root, path)
    except PathOutsideRootError:
        raise _path_refused(path, "resolves outside the project folder") from None


def _make_folder(root: Path, path: str) -> None:
    """The folder at the project-relative `path` and every folder above it, created when missing, each new one
    linked durably (`make_dirs`)."""
    try:
        make_dirs(_target(root, path))
    except OSError as failure:
        raise RecordError(path, _write_failure(failure)) from None


def _make_project_folder(root: Path) -> None:
    """Make the project folder `root`, and every missing folder above it, as the save that needs it starts, each
    new one flushed into its parent before anything is made inside (`make_dirs`). A refusal is the fixed message
    with the errno's name."""
    try:
        make_dirs(root)
    except OSError as failure:
        raise RecordError(documents.DESIGN, _write_failure(failure)) from None


def _is_record_path(path: str) -> bool:
    return _is_plain_path(path) and path.startswith(f"{documents.DESIGN}/")


def _is_plain_path(path: str) -> bool:
    try:
        _plain_parts(path)
    except ValueError:
        return False
    return True


def _destination(root: Path, path: str) -> str:
    """The project-relative path the record path `path` resolves to, by `inside` (FR-080). One that resolves
    outside the project folder, onto it, or into its state folder `.benchhand/`, the project lock included, gives
    `record.path_refused`, so a record write never replaces project state. The state folder is refused both where
    it is named and where it resolves to, as through a link to another folder of the project, which is where the
    lock is opened. A path that resolves into the prototype's sealed trees, `hw/versions/` and `hw/checks/`, is
    refused the same way, so a link from the record can't rewrite a sealed snapshot or check bundle."""
    return _contained(root, path, _target(root, path))


def _new_destination(root: Path, path: str) -> str:
    """The project-relative path of the new record file at `path`: its folder resolved and refused as
    `_destination` does, and its own name kept as named, so a link at that name is the file there."""
    parent, name = posixpath.split(path)
    return _contained(root, path, _target(root, parent) / name)


def _contained(root: Path, path: str, resolved: Path) -> str:
    """`resolved`, the record path `path` resolved under `root`, as a project-relative path, refused as
    `_destination` says."""
    top = root.resolve()
    state = ProjectLayout(top).machine
    if resolved == top or resolved.is_relative_to(state) or resolved.is_relative_to(state.resolve()):
        raise _path_refused(path, "resolves to the project folder or into its state folder .benchhand/")
    if any(resolved.is_relative_to(top / documents.LEGACY / sealed) for sealed in ("versions", "checks")):
        raise _path_refused(path, f"resolves into a sealed folder under {documents.LEGACY}/")
    return resolved.relative_to(top).as_posix()


def _at(root: Path, destination: str) -> Path:
    """The file at the resolved project-relative `destination` (`_destination`), not resolved again."""
    return root.resolve() / destination
