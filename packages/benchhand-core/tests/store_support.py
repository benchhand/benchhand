# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Patching a name of the record store, where the store reads it.

`benchhand_core.record.store` is a package of modules, and each module looks a name up in its own namespace. A
patch has to replace the name in the module that reads it (the `unittest.mock` rule: patch where it is looked
up); replacing the package's re-export changes nothing the store does. A name some modules read through their own
import (`MAX_DOCUMENT_BYTES`, `read_regular`) is replaced in each of them.
"""

from __future__ import annotations

from importlib import import_module
from types import ModuleType
from typing import Any

import pytest

_PACKAGE = "benchhand_core.record.store"
_MODULES = (
    "vocabulary",
    "bounds",
    "validation",
    "effects",
    "containment",
    "view",
    "reading",
    "commit",
    "transaction",
    "writing",
)


def store_modules_holding(name: str) -> list[ModuleType]:
    """The store's modules that hold `name` in their namespace."""
    modules = (import_module(f"{_PACKAGE}.{module}") for module in _MODULES)
    return [module for module in modules if name in vars(module)]


def patch_store(patcher: pytest.MonkeyPatch, name: str, value: Any) -> None:
    """Replace `name` with `value` in every store module that holds it; fail the test if none does, so a
    patch that matches nothing is never a silent no-op."""
    holders = store_modules_holding(name)
    assert holders, f"no module of {_PACKAGE} holds {name!r}"
    for module in holders:
        patcher.setattr(module, name, value)
