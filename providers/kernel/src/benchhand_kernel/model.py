# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Loading a part's ``model.py`` and calling its build function (spec 016, FR-008; research R1).

A model is a Python file with a ``PARAMS`` dict of defaults and ``build(params)``, which returns the part. This
module imports no kernel: the adapter of each kernel (``benchhand_kernel.adapters``) passes in what ``build`` is
allowed to return and turns it into the kernel's shape. A model that breaks that contract is a ``ModelError`` that
names the file. An exception the model itself raises is left to propagate, so its traceback keeps the file and
line (FR-003)."""

from __future__ import annotations

import hashlib
import importlib.util
from collections.abc import Callable, Mapping
from pathlib import Path
from types import ModuleType
from typing import Any


class ModelError(Exception):
    """A ``model.py`` that doesn't meet the model contract."""


def load_model(path: Path) -> ModuleType:
    """The module of the model file at ``path``, executed in a fresh namespace named after the path, so two models
    never share one."""
    name = "benchhand_model_" + hashlib.sha256(str(path).encode()).hexdigest()[:16]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ModelError(f"{path}: it can't be loaded as a Python module")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _params(module: ModuleType, overrides: Mapping[str, Any] | None) -> dict[str, Any]:
    declared = getattr(module, "PARAMS", {})
    if not isinstance(declared, dict):
        raise ModelError(f"{module.__file__}: PARAMS isn't a dict")
    unknown = sorted(set(overrides or {}) - set(declared))
    if unknown:
        raise ModelError(f"{module.__file__}: PARAMS has no {', '.join(unknown)}")
    return {**declared, **(overrides or {})}


def build_result(path: Path, overrides: Mapping[str, Any] | None = None) -> Any:
    """What the model's ``build`` returns for its ``PARAMS`` with ``overrides`` applied. ``overrides`` may only name
    a declared parameter."""
    module = load_model(path)
    build: Callable[[dict[str, Any]], Any] | None = getattr(module, "build", None)
    if not callable(build):
        raise ModelError(f"{path}: it has no build(params) function")
    return build(_params(module, overrides))
