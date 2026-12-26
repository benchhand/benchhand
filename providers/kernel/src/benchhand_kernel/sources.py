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
path is checked to stay below the source folder and the copy folder, and no link is followed into either.

A pooled worker builds one part after another in one interpreter, so :func:`isolated` keeps a part's project imports
its own: once the part is built, ``sys.path`` is what it was before, and each module the part loaded or replaced from
below the project, the staged source folder or the part's scratch folder, its verified copies among them, leaves
``sys.modules``. Two parts that each put their own folder first on the path and import a same-named sibling, such
as ``dimensions.py``, then each get their own copy, never the one the first part loaded. A model that imports the
live project through an explicit absolute path reads unverified bytes; that is a deliberate escape, and out of scope
(ADR-0026)."""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import Any

from benchhand_kernel import inputs

SOURCE_CHANGED = "kernel.source_changed"
STEP_FORMAT = "step"
"""The request's ``model_format`` of an imported part, whose ``model`` is its STEP file."""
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
    ``kernel.source_changed`` for a model that isn't among the sources, by its own path below their root, or a file
    that is missing or other bytes. A part imported as STEP (``model_format`` ``step``) must name its ``sources``, so
    its STEP file is read only as a bounded regular file beneath the project root with the saved sha256, and never
    from its path straight into the STEP reader (PR #1412 review r1, P1)."""
    sources = request.get("sources")
    pn = request["pn"]
    if not sources:
        if request.get("model_format") == STEP_FORMAT:
            raise inputs.InputError(
                SOURCE_CHANGED,
                f"{pn} is imported as STEP and its request names no sources to read its file from",
            )
        return Path(request["model"])
    root = Path(sources["root"])
    files: Mapping[str, str] = sources["files"]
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


@contextmanager
def isolated(request: Mapping[str, Any], scratch: Path) -> Iterator[None]:
    """Build one part with its project imports its own: on the way out, ``sys.path`` is restored and each module the
    part loaded or replaced from below the project root, the staged source folder or ``scratch`` is taken out of
    ``sys.modules``, the one it replaced put back, so the next part in this worker imports its own files."""
    path = list(sys.path)
    modules = dict(sys.modules)
    try:
        yield
    finally:
        sys.path[:] = path
        roots = _roots(request, scratch)
        for name, module in list(sys.modules.items()):
            if modules.get(name) is not module and _loaded_below(module, roots):
                if name in modules:
                    sys.modules[name] = modules[name]
                else:
                    del sys.modules[name]
        for entry in [each for each in sys.path_importer_cache if _below_any(each, roots)]:
            del sys.path_importer_cache[entry]
        importlib.invalidate_caches()


def _roots(request: Mapping[str, Any], scratch: Path) -> tuple[str, ...]:
    """The resolved folders a part's own imports come from: the project, the staged source folder, ``scratch``."""
    found = [request.get("project_root"), (request.get("sources") or {}).get("root"), str(scratch)]
    return tuple(os.path.realpath(each) for each in found if each)


def _loaded_below(module: ModuleType | None, roots: tuple[str, ...]) -> bool:
    """Whether ``module``'s file, origin or a folder of its package path lies below one of ``roots``."""
    if module is None:
        return False
    spec = getattr(module, "__spec__", None)
    places = [getattr(module, "__file__", None), getattr(spec, "origin", None)]
    package = getattr(module, "__path__", None)
    if isinstance(package, Iterable):
        places.extend(package)
    return any(isinstance(each, str) and _below_any(each, roots) for each in places)


def _below_any(place: str, roots: tuple[str, ...]) -> bool:
    resolved = os.path.realpath(place)
    return any(resolved == root or resolved.startswith(root + os.sep) for root in roots)
