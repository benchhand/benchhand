# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A part's model and the files it reads beside it, as the saved version holds them (bead bhn-zr467).

A ``parts`` request may name a part's ``sources``: the job's staged source folder and each file below the part's
folder but its ``part.toml`` and each below ``lib/``, the model among them, with the sha256 the saved version lists. :func:`staged_model` reads each
once (``benchhand_kernel.inputs.read_verified``), refuses one that is missing or other bytes with
``kernel.source_changed``, and writes the verified bytes to the same path below the part's scratch folder. The model
is loaded from that copy, so its ``__file__``, its siblings and ``lib/`` beside it are the copies: a staged file an
editor changes or swaps while the part builds is never what the model runs or reads. A request with no ``sources``
loads the model from its path, as before.

A guard against an honest mistake or an ordinary concurrent edit, and not against a hostile user (ADR-0026): each
path is checked to stay below the source folder and the copy folder, and no link is followed into either."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

from benchhand_kernel import inputs

SOURCE_CHANGED = "kernel.source_changed"
COPY_DIR = "source"
"""The folder below the part's scratch folder that holds the verified copies."""


def copy_of(request: Mapping[str, Any], scratch: Path) -> Path:
    """Where the part's model is loaded from: its verified copy below ``scratch`` when the request names its
    ``sources``, else its own path."""
    model = Path(request["model"])
    sources = request.get("sources")
    if not sources:
        return model
    return scratch / COPY_DIR / _relative(model, Path(sources["root"]))


def staged_model(request: Mapping[str, Any], scratch: Path) -> Path:
    """The model to load: its own path when the request names no ``sources``, else its copy below ``scratch`` once
    each source file is read, checked against its sha256 and copied there. ``InputError`` with
    ``kernel.source_changed`` for a model that isn't among the sources, or a file that is missing or other bytes."""
    sources = request.get("sources")
    if not sources:
        return Path(request["model"])
    root = Path(sources["root"])
    files: Mapping[str, str] = sources["files"]
    pn = request["pn"]
    if _relative(Path(request["model"]), root) not in files:
        raise inputs.InputError(SOURCE_CHANGED, f"{pn}'s model isn't among the saved version's source files")
    inputs.refuse_outside(root, request["project_root"], f"the source folder of {pn}")
    folder = scratch / COPY_DIR
    for relative, sha256 in sorted(files.items()):
        _copy(root, folder, relative, (sha256, f"{relative} of {pn}"))
    return copy_of(request, scratch)


def _copy(root: Path, folder: Path, relative: str, expected: tuple[str, str]) -> None:
    sha256, what = expected
    path = _below(root, relative, what)
    try:
        data = inputs.read_verified(path, sha256, what)
    except inputs.InputError as refused:
        if refused.code in (inputs.INPUT_MISSING, inputs.GEOMETRY_MISMATCH):
            raise inputs.InputError(SOURCE_CHANGED, f"{refused}, so it isn't the saved version's") from None
        raise
    target = _below(folder, relative, what)
    inputs.materialize(data, target.parent, target.name)


def _below(root: Path, relative: str, what: str) -> Path:
    """``root/relative`` when ``relative`` is a plain relative path that names no link below ``root``."""
    parts = PurePosixPath(relative).parts
    if not parts or PurePosixPath(relative).is_absolute() or any(each in ("", ".", "..") for each in parts):
        raise inputs.InputError(inputs.INPUT_OUTSIDE, f"{what} isn't a path below the source folder")
    path = root.joinpath(*parts)
    for depth in range(1, len(parts) + 1):
        if os.path.islink(root.joinpath(*parts[:depth])):
            raise inputs.InputError(inputs.INPUT_UNREADABLE, f"{what} is reached through a link")
    return path


def _relative(model: Path, root: Path) -> str:
    try:
        return PurePosixPath(os.path.relpath(model, root)).as_posix()
    except ValueError:
        return model.name
