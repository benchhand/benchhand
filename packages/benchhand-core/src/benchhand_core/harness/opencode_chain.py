# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The files OpenCode merges into one configuration, and what the merge leaves of the ``benchhand`` entry (bead
bhn-spbi9). The doctor judges the result, since a registration that OpenCode doesn't use proves nothing.

The sources are from OpenCode's documentation, https://opencode.ai/docs/config ("Locations") and
https://opencode.ai/docs/mcp-servers ("Config", "Timeouts"), for the v2 layout (``mcp.servers``): each place holds
``opencode.json`` and ``opencode.jsonc``, and the files apply from lowest to highest precedence:

1. the global folder, ``$XDG_CONFIG_HOME/opencode`` or ``~/.config/opencode``;
2. the ``opencode.json(c)`` of each folder from the filesystem root down to the project, the closest last;
3. the ``.opencode/opencode.json(c)`` of each of those folders, in the same order, so every ``.opencode`` file
   overrides every direct file;
4. the system folder (``/etc/opencode``, ``/Library/Application Support/opencode``, ``%ProgramData%\\opencode``),
   which overrides all of them.

The docs say a higher-precedence file replaces the whole server object of the same name, so the ``benchhand`` entry
that counts is the last one, whole, and not a merge of the files' entries. The settings that don't conflict merge, so
``mcp.timeout.startup`` is the last file's that sets it. The docs name no order between the ``.json`` and the
``.jsonc`` of one folder: two different entries there can't be ranked. Not read: the macOS managed preferences, the
Windows registry key and the ``OPENCODE_CONFIG*`` variables are not merged here: the doctor can't see what they
add, so it says ``unknown`` when one is there (``unseen_source``).

The sources that ``unseen_source`` names are from the ``/docs/config`` page ("Locations": the macOS managed
preferences ``/Library/Managed Preferences/<user>/ai.opencode.managed.plist`` and the machine-wide one, and the
``Config`` value of ``HKLM\\SOFTWARE\\Policies\\opencode``, both above the system folder) and, for the variables, from
OpenCode's source, ``packages/cli/src/server-process.ts`` (read through Context7, ``/anomalyco/opencode``), which maps
``OPENCODE_CONFIG`` (an extra config file), ``OPENCODE_CONFIG_DIR`` (an extra config folder),
``OPENCODE_CONFIG_CONTENT`` (inline config) and ``OPENCODE_CONFIG_PROJECT_DISABLE`` or
``OPENCODE_DISABLE_PROJECT_CONFIG`` (no project config) into the config the server loads. The documentation pages
list none of them."""

from __future__ import annotations

import functools
import importlib
import itertools
import os
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple

from benchhand_contracts.models.harness.install_schema import Harness, Scope

from benchhand_core.harness.hosts import HostPlaces, config_file
from benchhand_core.harness.shapes import OPENCODE_STARTUP_DEFAULT_MS

__all__ = [
    "AMBIGUOUS",
    "BAD",
    "MISSING",
    "NONE",
    "Layer",
    "effective_entry",
    "layer_files",
    "unseen_source",
    "shared_startup",
    "startup_of",
]

NONE: object = object()
"""The ``entry`` of a layer whose file holds no ``benchhand`` server."""
MISSING: object = object()
"""A timeout that no file sets."""
BAD: object = object()
"""A timeout setting that is there and isn't an object that can hold one."""
AMBIGUOUS: object = object()
"""A timeout whose value depends on which of one folder's ``opencode.json`` and ``opencode.jsonc`` wins."""
_NAMES = ("opencode.json", "opencode.jsonc")
_DOT = ".opencode"
CONFIG_VARIABLES = ("OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT")
"""The variables that add a config file, folder or text to the chain."""
SWITCH_VARIABLES = ("OPENCODE_CONFIG_PROJECT_DISABLE", "OPENCODE_DISABLE_PROJECT_CONFIG")
"""The variables that turn the project's files off; one is on unless it is empty, ``0`` or ``false``."""
_MACOS_MANAGED = Path("/Library/Managed Preferences")
_MACOS_PLIST = "ai.opencode.managed.plist"
_WINDOWS_KEY = "SOFTWARE\\Policies\\opencode"


class Layer(NamedTuple):
    """One file of the chain: where it lies, which row of the doctor it belongs to (the user's folder, the project's
    folders, or none, for a folder above the project and the system's), what it holds and whether it couldn't be read."""

    file: Path
    label: str
    group: Scope | None
    data: bytes | None = None
    entry: object = NONE
    document: Mapping[str, Any] = MappingProxyType({})
    unreadable: bool = False

    @property
    def place(self) -> Path:
        return self.file.parent


def _system_folder(places: HostPlaces) -> Path | None:
    if places.platform == "win32":
        base = places.environ.get("ProgramData")
        return Path(base) / "opencode" if base else None
    if places.platform == "darwin":
        return Path("/Library/Application Support/opencode")
    return Path("/etc/opencode")


def _registry_config() -> bool:
    """Whether the ``Config`` value of ``HKLM\\SOFTWARE\\Policies\\opencode`` exists. False when it can't be asked."""
    try:
        winreg: Any = importlib.import_module("winreg")
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _WINDOWS_KEY) as key:
            winreg.QueryValueEx(key, "Config")
    except (ImportError, OSError):
        return False
    return True


def _managed_file(places: HostPlaces) -> str | None:
    """The managed-preferences plist (macOS) or the registry value (Windows) that OpenCode reads above the system
    folder, which the doctor doesn't parse, when one is there."""
    if places.platform == "darwin":
        user = places.environ.get("USER") or (places.home.name if places.home else "")
        names = [_MACOS_MANAGED / user / _MACOS_PLIST] if user else []
        found = next((path for path in [*names, _MACOS_MANAGED / _MACOS_PLIST] if path.exists()), None)
        return None if found is None else str(found)
    if places.platform == "win32" and _registry_config():
        return f"HKLM\\{_WINDOWS_KEY}"
    return None


def _switched(value: str | None) -> bool:
    return value is not None and value.strip().lower() not in {"", "0", "false"}


def unseen_source(places: HostPlaces) -> tuple[str, str] | None:
    """What may change OpenCode's configuration and that the doctor can't see: the name of the variable that is set
    or the managed source that exists (``OPENCODE_CONFIG``, ``OPENCODE_CONFIG_DIR``, ``OPENCODE_CONFIG_CONTENT``, a
    project switch, the macOS managed plist or the Windows registry value), with the fix for it; None for none."""
    for name in CONFIG_VARIABLES:
        if places.environ.get(name):
            return (
                name,
                f"Unset {name}, or check by hand that it doesn't change the benchhand server, then run benchhand doctor again.",
            )
    for name in SWITCH_VARIABLES:
        if _switched(places.environ.get(name)):
            return (
                name,
                f"Unset {name}, which turns the project's opencode files off, then run benchhand doctor again.",
            )
    managed = _managed_file(places)
    if managed is not None:
        return (
            managed,
            f"Check by hand that {managed}, which OpenCode reads above every file and benchhand doctor doesn't, doesn't change the benchhand server.",
        )
    return None


def layer_files(places: HostPlaces) -> list[tuple[Path, Scope | None]]:
    """The files OpenCode may read for the doctor's project, from the lowest precedence to the highest, each with the
    row it belongs to. A path that two sources name is listed at its lowest place."""
    found: list[tuple[Path, Scope | None]] = []
    user = config_file(Harness.opencode, Scope.user, places)
    if user is not None:
        found += [(user.parent / name, Scope.user) for name in _NAMES]
    if places.project_root is not None:
        root = Path(os.path.abspath(places.project_root))
        folders = list(reversed([root, *root.parents]))
        found += [
            (folder / name, Scope.project if folder == root else None)
            for folder in folders
            for name in _NAMES
        ]
        found += [
            (folder / _DOT / name, Scope.project if folder == root else None)
            for folder in folders
            for name in _NAMES
        ]
    system = _system_folder(places)
    if system is not None:
        found += [(system / name, None) for name in _NAMES]
    seen: set[Path] = set()
    return [(path, group) for path, group in found if not (path in seen or seen.add(path))]


def effective_entry(layers: list[Layer]) -> tuple[Layer | None, bool]:
    """The layer whose ``benchhand`` entry OpenCode uses, the highest one that has an entry, and whether it can't
    be told: the winning folder holds two entries that differ, in its ``.json`` and its ``.jsonc``."""
    winner: Layer | None = None
    ambiguous = False
    for layer in layers:
        if layer.entry is NONE:
            continue
        ambiguous = winner is not None and winner.place == layer.place and winner.entry != layer.entry
        winner = layer
    return winner, ambiguous


def _applied(state: object, layer: Layer) -> object:
    """``state`` of ``mcp.timeout.startup`` once ``layer`` is merged over it."""
    mcp = layer.document.get("mcp")
    if not isinstance(mcp, dict) or "timeout" not in mcp:
        return state
    timeout = mcp["timeout"]
    if not isinstance(timeout, dict):
        return BAD
    if "startup" in timeout:
        return timeout["startup"]
    return MISSING if state is BAD else state


def _same(first: object, second: object) -> bool:
    return first is second or (type(first) is type(second) and first == second)


def shared_startup(layers: list[Layer]) -> object:
    """``mcp.timeout.startup`` after the merge: the last file's that sets it, ``MISSING`` when none does, ``BAD``
    when the last file that sets ``mcp.timeout`` makes it something that isn't an object, and ``AMBIGUOUS`` when a
    folder's ``opencode.json`` and ``opencode.jsonc`` leave a different result in one order than in the other (the
    documentation names no order between them) and no later file settles it."""
    state: object = MISSING
    for _, group in itertools.groupby(layers, key=lambda layer: layer.place):
        files = list(group)
        forward = functools.reduce(_applied, files, state)
        backward = functools.reduce(_applied, reversed(files), state)
        state = forward if _same(forward, backward) else AMBIGUOUS
    return state


def startup_of(entry: Mapping[str, object], shared: object) -> object:
    """The startup timeout OpenCode applies to ``entry``: its own ``timeout.startup``, else ``shared``, else the
    30 s default, in milliseconds; ``BAD`` for a ``timeout`` of the entry that isn't an object, ``AMBIGUOUS`` when
    the shared one it falls back to can't be told."""
    own = entry.get("timeout", MISSING)
    if own is not MISSING:
        if not isinstance(own, dict):
            return BAD
        if "startup" in own:
            return own["startup"]
    return OPENCODE_STARTUP_DEFAULT_MS if shared is MISSING else shared
