# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A ``uv`` provider's entry-point launch, as the host runs it and as a caller credits it (bead bhn-3wzdq).

A launch that is ``python -m <module>`` with nothing more runs the module from the environment's site folder, but
bare ``python -m`` puts the working directory first on the import path, and the host runs every provider in the
project root. So the host sets ``PYTHONSAFEPATH=1`` for such a launch: a file in the project named like the module
can't shadow the installed one. CPython honours it from 3.11; an older interpreter ignores it, so its launch isn't
one a caller credits (:func:`honours_safe_path`).

Which distribution supplies the module is read from its installed files, its ``RECORD``, else its
``top_level.txt`` (:func:`module_owned`): the distribution named for the module (``benchhand_kernel`` is
``benchhand-kernel``'s) must list it. Out of scope (ADR-0026, supply chain and environment tampering): a ``.pth``
hook in the environment and another distribution that deliberately installs the same module."""

from __future__ import annotations

import csv
import io
import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from packaging.utils import canonicalize_name

SAFE_PATH_VARIABLE = "PYTHONSAFEPATH"
SAFE_PATH_PYTHON = (3, 11)
"""The first CPython that honours ``PYTHONSAFEPATH``."""
MODULE_INTERPRETERS = ("python", "python3")
"""The bare interpreter names a ``uv`` environment's ``bin`` folder holds, which the host resolves in it."""
IMPORT_PATH_VARIABLES = frozenset({"PYTHONPATH", "PYTHONHOME", "PYTHONUSERBASE", "PYTHONPLATLIBDIR"})
"""The variables that change where the interpreter imports from: passed through to a launch with a value, they can
put other code in front of the pinned wheel's (bead bhn-krsec)."""
RECORD_MAX_BYTES = 16 * 1024 * 1024
"""The most of a ``RECORD`` or ``top_level.txt`` read: a larger one establishes nothing."""


def launched_module(command: Sequence[str]) -> str | None:
    """The module ``command`` runs when it is ``python -m <module>`` (or ``python3``) with no interpreter option and
    no argument, else None."""
    if len(command) == 3 and command[0] in MODULE_INTERPRETERS and command[1] == "-m" and command[2]:  # noqa: PLR2004
        return command[2]
    return None


def overrides_import_path(passthrough: Iterable[str], environ: Mapping[str, str] | None = None) -> bool:
    """Whether ``[providers] env_passthrough`` hands a launch an import-path variable (``IMPORT_PATH_VARIABLES``)
    that ``environ``, this process's environment by default, sets: its code may then not be the pinned wheel's."""
    source = os.environ if environ is None else environ
    return any(name in IMPORT_PATH_VARIABLES and name in source for name in passthrough)


def honours_safe_path(command: Sequence[str], target: tuple[str, str] | None) -> bool:
    """Whether the host runs ``command`` with the working directory kept off the import path: a module launch
    (:func:`launched_module`) on an interpreter, ``target``'s exact version, that honours ``PYTHONSAFEPATH``. An
    unknown interpreter or one the host can't read doesn't."""
    if launched_module(command) is None or target is None:
        return False
    try:
        version = tuple(int(each) for each in target[0].split(".")[:2])
    except ValueError:
        return False
    return version >= SAFE_PATH_PYTHON


def module_distribution(module: str) -> str:
    """The normalised name of the distribution named for ``module``: ``benchhand_kernel`` is ``benchhand-kernel``'s."""
    return canonicalize_name(module)


def module_owned(environment: Path, module: str) -> bool:
    """Whether the distribution named for ``module`` (:func:`module_distribution`) is installed in the uv
    ``environment`` and its own files list ``module``: its ``RECORD``, else its ``top_level.txt``. False when no
    such distribution is installed, or its files can't be read within ``RECORD_MAX_BYTES``."""
    wanted = module_distribution(module)
    for info in _dist_infos(environment):
        if canonicalize_name(info.name.split("-", 1)[0]) != wanted:
            continue
        record = _bounded_text(info / "RECORD")
        if record is not None and module in _record_modules(record):
            return True
        top_level = _bounded_text(info / "top_level.txt")
        if top_level is not None and module in top_level.split():
            return True
    return False


def _dist_infos(environment: Path) -> list[Path]:
    patterns = ("lib/python*/site-packages/*.dist-info", "Lib/site-packages/*.dist-info")
    return sorted(found for pattern in patterns for found in environment.glob(pattern) if found.is_dir())


def _bounded_text(path: Path) -> str | None:
    try:
        with path.open("rb") as file:
            data = file.read(RECORD_MAX_BYTES + 1)
    except OSError:
        return None
    if len(data) > RECORD_MAX_BYTES:
        return None
    return data.decode("utf-8", errors="replace")


def _record_modules(record: str) -> set[str]:
    """The top-level modules a ``RECORD`` lists: each package folder, and each module file at the site root."""
    found: set[str] = set()
    for row in csv.reader(io.StringIO(record)):
        if not row:
            continue
        top, _, rest = row[0].partition("/")
        if rest:
            found.add(top)
        elif top.endswith((".py", ".so", ".pyd")):
            found.add(top.split(".", 1)[0])
    return found
