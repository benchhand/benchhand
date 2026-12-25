# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The installed-build guard (spec 017 FR-002, research R3). An installed-wheel run sets
``BENCHHAND_EVAL_INSTALLED=1``. ``tests/eval/conftest.py`` and ``tests/fuzz/conftest.py`` then clear
``PYTHONPATH`` and ``VIRTUAL_ENV``, as ``tests/_rc_wheels.py`` does, and fail the session when a ``benchhand*``
module would load from anywhere but the environment's ``site-packages``: a checkout on the path, or an editable
install whose files stay in the checkout. With the variable unset the guard is off, for the PR shards that test
the checkout."""

from __future__ import annotations

import importlib.util
import os
import pkgutil
import sys
import sysconfig
from collections.abc import Iterable, Mapping, MutableMapping
from pathlib import Path

INSTALLED_RUN_VARIABLE = "BENCHHAND_EVAL_INSTALLED"
CLEARED_VARIABLES = ("PYTHONPATH", "VIRTUAL_ENV")
"""What a benchhand child of an installed-wheel run never inherits (FR-002)."""
BENCHHAND_PACKAGES = (
    "benchhand",
    "benchhand_contracts",
    "benchhand_core",
    "benchhand_provider",
    "benchhand_sdk",
)
"""The workspace's import packages, probed by name: an editable install's import finder can serve one that no
path entry lists."""
HARNESS_MODULES = frozenset({"benchhand_pytest_env"})
"""The checkout's own pytest plugin (``-p benchhand_pytest_env`` in the pytest addopts): harness, not product."""


def installed_run(environ: Mapping[str, str] = os.environ) -> bool:
    return environ.get(INSTALLED_RUN_VARIABLE) == "1"


def clear_inherited_paths(environ: MutableMapping[str, str]) -> None:
    for name in CLEARED_VARIABLES:
        environ.pop(name, None)


def site_directories() -> tuple[Path, ...]:
    paths = sysconfig.get_paths()
    return tuple(sorted({Path(paths[key]).resolve() for key in ("purelib", "platlib")}))


def benchhand_module_paths() -> dict[str, Path]:
    """Where each ``benchhand*`` module loads from: every one already imported, and every top-level one the
    interpreter's path offers or ``BENCHHAND_PACKAGES`` names, found without importing it."""
    found: dict[str, Path] = {}
    for name, module in list(sys.modules.items()):
        file = getattr(module, "__file__", None)
        if name.startswith("benchhand") and file and name.partition(".")[0] not in HARNESS_MODULES:
            found[name] = Path(file).resolve()
    offered = {
        info.name
        for info in pkgutil.iter_modules()
        if info.name.startswith("benchhand") and info.name not in HARNESS_MODULES
    }
    for name in sorted(offered | set(BENCHHAND_PACKAGES)):
        if name not in found:
            spec = importlib.util.find_spec(name)
            if spec is not None and spec.origin:
                found[name] = Path(spec.origin).resolve()
    return found


def checkout_modules(modules: Mapping[str, Path], sites: Iterable[Path]) -> list[str]:
    """``name: path`` for each module whose file lies outside every one of ``sites``, sorted by name."""
    roots = tuple(sites)
    return [
        f"{name}: {path}"
        for name, path in sorted(modules.items())
        if not any(path.is_relative_to(root) for root in roots)
    ]


def guard_failure() -> str | None:
    """The session's failure message when a ``benchhand*`` module loads from outside ``site-packages``."""
    outside = checkout_modules(benchhand_module_paths(), site_directories())
    if not outside:
        return None
    lines = "\n".join(f"  {line}" for line in outside)
    return (
        f"{INSTALLED_RUN_VARIABLE}=1, but these benchhand modules load from outside the candidate environment's "
        f"site-packages (spec 017 FR-002):\n{lines}\nInstall the candidate's wheels into a fresh environment and "
        f"run the suite from its interpreter."
    )


def installed_run_failure(environ: MutableMapping[str, str] = os.environ) -> str | None:
    """In an installed-wheel run, clear the inherited paths of ``environ`` and give the guard's failure, if any;
    outside one, None."""
    if not installed_run(environ):
        return None
    clear_inherited_paths(environ)
    return guard_failure()
