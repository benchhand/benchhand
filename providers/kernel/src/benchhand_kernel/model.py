# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Loading a part's ``model.py`` and calling its hooks with the part's parameters (spec 016, FR-008; research R1;
design-v8.7 §2 Parameters).

A model is a Python file with ``build(params)``, which returns the part. TOML is authoritative: a hook gets exactly
the parameters the request carries, those of the part's ``[parameters]``, and the paths of its bound inputs, as one
:class:`Parameters`. A model's own ``PARAMS`` dict is never merged under them. A hook that reads a name the
parameters lack fails the part with ``parameters.missing``, even when the hook catches the ``KeyError``: the first
missing name is kept and raised once the hooks return. A read with a fallback, ``params.get(name, default)``,
``setdefault`` or ``pop``, of a name the parameters lack is such a read too: a model never supplies its own default
for what TOML doesn't hold. ``name in params`` stays a question of presence. A parameter no hook read is reported by
:meth:`Parameters.unused`, which the part's record lists as a ``parameters.unused`` warning.

This module imports no kernel: the adapter of each kernel (``benchhand_kernel.adapters``) passes in what ``build``
is allowed to return and turns it into the kernel's shape. A model that breaks that contract is a ``ModelError``
that names the file. An exception the model itself raises is left to propagate, so its traceback keeps the file and
line (FR-003)."""

from __future__ import annotations

import hashlib
import importlib.util
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

MISSING = "parameters.missing"
UNUSED = "parameters.unused"


class ModelError(Exception):
    """A ``model.py`` that doesn't meet the model contract."""


class ParameterMissing(KeyError):
    """A hook read a parameter the part's parameters lack. ``code`` is ``parameters.missing``."""

    code = MISSING

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.name = name

    def __str__(self) -> str:
        return f"the model reads the parameter {self.name!r}, which the part's [parameters] and [inputs] don't hold"


class Parameters(dict[str, Any]):
    """The ``params`` every hook of one part gets: the request's parameters and the bound inputs' paths, and
    nothing else. It records each name a hook reads and the first name it read that isn't there."""

    def __init__(self, values: Mapping[str, Any] | None = None) -> None:
        super().__init__(values or {})
        self.read: set[str] = set()
        self.missing: str | None = None

    def __missing__(self, key: str) -> Any:
        if self.missing is None:
            self.missing = key
        raise ParameterMissing(key)

    def __getitem__(self, key: str) -> Any:
        self.read.add(key)
        return super().__getitem__(key)

    def _absent(self, key: str) -> bool:
        """Record a read of ``key``, and of a missing one, whether it is there."""
        self.read.add(key)
        absent = not super().__contains__(key)
        if absent and self.missing is None:
            self.missing = key
        return absent

    def get(self, key: str, default: Any = None) -> Any:
        if self._absent(key):
            return default
        return super().__getitem__(key)

    def setdefault(self, key: str, default: Any = None) -> Any:
        self._absent(key)
        return super().setdefault(key, default)

    def pop(self, key: str, *default: Any) -> Any:
        self._absent(key)
        return super().pop(key, *default)

    def __contains__(self, key: object) -> bool:
        if isinstance(key, str):
            self.read.add(key)
        return super().__contains__(key)

    def __iter__(self) -> Iterator[str]:
        self.read.update(super().keys())
        return super().__iter__()

    def keys(self) -> Any:
        self.read.update(super().keys())
        return super().keys()

    def values(self) -> Any:
        self.read.update(super().keys())
        return super().values()

    def items(self) -> Any:
        self.read.update(super().keys())
        return super().items()

    def check(self) -> None:
        """``ParameterMissing`` for the first name a hook read that isn't there, whether or not the hook caught it."""
        if self.missing is not None:
            raise ParameterMissing(self.missing)

    def unused(self, names: Mapping[str, Any]) -> list[str]:
        """The names of ``names`` that no hook read, in order."""
        return sorted(name for name in names if name not in self.read)


def load_model(path: Path) -> ModuleType:
    """The module of the model file at ``path``, executed in a fresh namespace named after the path, so two models
    never share one. Its ``__spec__``, ``__loader__`` and ``__file__`` name the resolved absolute path. The file's
    bytes are read now and compiled, never taken from a bytecode cache, and no bytecode is written: an edit that
    keeps the file's size and modification time still changes what is built (FR-020)."""
    absolute = path.resolve()
    try:
        source = absolute.read_bytes()
    except OSError as error:
        raise ModelError(f"{path}: it can't be read: {error.strerror or error}") from None
    name = "benchhand_model_" + hashlib.sha256(str(absolute).encode()).hexdigest()[:16]
    spec = importlib.util.spec_from_file_location(name, absolute)
    if spec is None or spec.loader is None:
        raise ModelError(f"{path}: it can't be loaded as a Python module")
    module = importlib.util.module_from_spec(spec)
    exec(compile(source, str(absolute), "exec", dont_inherit=True), module.__dict__)
    return module


def call(module: ModuleType, hook: str, params: Parameters, args: tuple[Any, ...] = ()) -> Any:
    """What the function ``hook`` of ``module`` returns for ``params``, followed by ``args``, such as the shape
    ``drawing_features(params, shape)`` takes. ``ModelError`` when the module has no callable of that name. Every
    hook of a model, ``build``, a manufacturing state's ``build_manufacture`` and ``drawing_features`` alike, takes
    the same ``params``, the pinned font among them.

    A kernel worker builds one part after another in one process, so every thread a model's ``build`` starts must
    finish before ``build`` returns: a helper that outlives its part can print into the next part's log, or add an
    OCCT message to the next part's warnings."""
    function: Callable[..., Any] | None = getattr(module, hook, None)
    if not callable(function):
        raise ModelError(f"{module.__file__}: it has no {hook}(params) function")
    return function(params, *args)


def build_result(path: Path, parameters: Mapping[str, Any] | None = None) -> Any:
    """What the model's ``build`` returns for exactly ``parameters``. ``ParameterMissing`` when it read one that
    isn't there."""
    params = Parameters(parameters)
    result = call(load_model(path), "build", params)
    params.check()
    return result
