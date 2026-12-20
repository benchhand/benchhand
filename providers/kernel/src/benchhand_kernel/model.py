# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Loading a part's ``model.py`` and calling its build function (spec 016, FR-008; research R1).

A model is a Python file with a ``PARAMS`` dict of defaults and ``build(params)``, which returns the part. This
module imports no kernel: the adapter of each kernel (``benchhand_kernel.adapters``) passes in what ``build`` is
allowed to return and turns it into the kernel's shape. A model that breaks that contract is a ``ModelError`` that
names the file. An exception the model itself raises is left to propagate, so its traceback keeps the file and
line (FR-003).

``loaded_sha256`` gives the sha256 of the bytes ``load_model`` compiled for a path, so a part's reply names the
source it executed, not a hash of the file taken apart from the run (FR-020). ``forget_loaded`` clears them before
the next part.

``local_imports`` resolves a model's own imports from its folder: the host sends the ``model.py`` of its private
snapshot of the record, so a helper beside it is imported from that same snapshot, and never from the project's
live tree or from another part's folder (FR-020)."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import Any


class ModelError(Exception):
    """A ``model.py`` that doesn't meet the model contract."""


_loaded: dict[Path, set[str]] = {}
"""The sha256 of each source ``load_model`` compiled, by the resolved path, since ``forget_loaded``."""


def loaded_sha256(path: Path) -> str | None:
    """The sha256 of the bytes ``load_model`` compiled for ``path`` since ``forget_loaded``. None when it loaded
    none, or when two loads compiled different bytes, so no one source names what was executed."""
    digests = _loaded.get(path.resolve(), set())
    return next(iter(digests)) if len(digests) == 1 else None


def forget_loaded() -> None:
    """Forget the sources loaded so far, so the next part's digest is of its own load."""
    _loaded.clear()


def load_model(path: Path) -> ModuleType:
    """The module of the model file at ``path``, executed in a fresh namespace named after the path, so two models
    never share one. Its ``__spec__``, ``__loader__`` and ``__file__`` name the resolved absolute path. The file's
    bytes are read now and compiled, never taken from a bytecode cache, and no bytecode is written: an edit that
    keeps the file's size and modification time still changes what is built (FR-020). The sha256 of those bytes is
    ``loaded_sha256(path)``'s."""
    absolute = path.resolve()
    try:
        source = absolute.read_bytes()
    except OSError as error:
        raise ModelError(f"{path}: it can't be read: {error.strerror or error}") from None
    _loaded.setdefault(absolute, set()).add(hashlib.sha256(source).hexdigest())
    name = "benchhand_model_" + hashlib.sha256(str(absolute).encode()).hexdigest()[:16]
    spec = importlib.util.spec_from_file_location(name, absolute)
    if spec is None or spec.loader is None:
        raise ModelError(f"{path}: it can't be loaded as a Python module")
    module = importlib.util.module_from_spec(spec)
    exec(compile(source, str(absolute), "exec", dont_inherit=True), module.__dict__)
    return module


def _from_folder(module: object, folder: Path) -> bool:
    where = getattr(module, "__file__", None)
    try:
        return isinstance(where, str) and Path(where).resolve().is_relative_to(folder)
    except (OSError, ValueError):
        return False


@contextmanager
def local_imports(folder: Path) -> Iterator[None]:
    """Inside the block, a model's ``import`` of a module beside it finds it in ``folder``, the model's own folder,
    first on the path; no bytecode is written there. After it, the folder leaves the path and each module imported
    from it is forgotten, so the next part of the worker imports its own helper of the same name afresh."""
    where = folder.resolve()
    before = set(sys.modules)
    writes = sys.dont_write_bytecode
    sys.path.insert(0, str(where))
    sys.dont_write_bytecode = True
    importlib.invalidate_caches()
    try:
        yield
    finally:
        sys.dont_write_bytecode = writes
        if str(where) in sys.path:
            sys.path.remove(str(where))
        for name in [each for each in sys.modules if each not in before]:
            if _from_folder(sys.modules[name], where):
                del sys.modules[name]
        importlib.invalidate_caches()


def _params(
    module: ModuleType, overrides: Mapping[str, Any] | None, runner: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """The ``PARAMS`` of ``module`` with ``overrides`` applied, and then what the runner passes, such as the
    pinned font's ``font_path`` (``benchhand_kernel.fonts``). Only a declared parameter can be overridden."""
    declared = getattr(module, "PARAMS", {})
    if not isinstance(declared, dict):
        raise ModelError(f"{module.__file__}: PARAMS isn't a dict")
    unknown = sorted(set(overrides or {}) - set(declared))
    if unknown:
        raise ModelError(f"{module.__file__}: PARAMS has no {', '.join(unknown)}")
    return {**declared, **(overrides or {}), **(runner or {})}


def call(
    module: ModuleType,
    hook: str = "build",
    overrides: Mapping[str, Any] | None = None,
    runner: Mapping[str, Any] | None = None,
) -> Any:
    """What the function ``hook`` of ``module`` returns for its ``PARAMS`` with ``overrides`` applied and the
    ``runner``'s values added. ``ModelError`` when the module has no callable of that name. Every hook of a model,
    ``build`` and a manufacturing state's ``build_manufacture`` alike, takes the same parameters, the pinned font
    among them.

    A kernel worker builds one part after another in one process, so every thread a model's ``build`` starts must
    finish before ``build`` returns: a helper that outlives its part can print into the next part's log, or add an
    OCCT message to the next part's warnings."""
    function: Callable[[dict[str, Any]], Any] | None = getattr(module, hook, None)
    if not callable(function):
        raise ModelError(f"{module.__file__}: it has no {hook}(params) function")
    return function(_params(module, overrides, runner))


def build_result(path: Path, overrides: Mapping[str, Any] | None = None) -> Any:
    """What the model's ``build`` returns for its ``PARAMS`` with ``overrides`` applied. ``overrides`` may only name
    a declared parameter."""
    return call(load_model(path), "build", overrides)
