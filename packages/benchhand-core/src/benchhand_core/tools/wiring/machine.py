# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``machine.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType

from benchhand_core.machines.library import library_dir
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.tools.machine_tools import (
    machine_edit_body,
    machine_list_body,
    machine_new_body,
    machine_show_body,
)


def _library(inputs: RunInputs) -> Callable[[], Path | None]:
    """Where the run's machine library is: the folder under its environment's ``XDG_CONFIG_HOME`` or its home."""
    return lambda: library_dir(inputs.environ, inputs.home)


def _machine_new(inputs: RunInputs) -> ToolBody:
    """The ``machine.new`` body over the run's machine library (design-v8.7 §7)."""
    return machine_new_body(_library(inputs))


def _machine_edit(inputs: RunInputs) -> ToolBody:
    """The ``machine.edit`` body over the run's machine library."""
    return machine_edit_body(_library(inputs))


def _machine_list(inputs: RunInputs) -> ToolBody:
    """The ``machine.list`` body over the run's machine library and session."""
    return machine_list_body(_library(inputs), inputs.session)


def _machine_show(inputs: RunInputs) -> ToolBody:
    """The ``machine.show`` body over the run's machine library and session."""
    return machine_show_body(_library(inputs), inputs.session)


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "machine.edit": _machine_edit,
        "machine.list": _machine_list,
        "machine.new": _machine_new,
        "machine.show": _machine_show,
    }
)
