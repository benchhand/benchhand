# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``LIMIT_OWNERS`` names every module that declares limits, and only those (ADR-0024; spec 009, FR-071). An
owner declares its entries as a module-level tuple of ``LimitEntry`` named ``LIMITS``, and the registry imports
the listed modules on its first read, so an owner left off the list would leave its limits unchecked. The scan
runs both ways: every module that defines a module-level tuple of ``LimitEntry`` is listed, and every listed
module exports ``LIMITS``.

Limit of the scan: it doesn't resolve package aliases (``import benchhand_core as bh;
bh.config.LimitEntry(...)``) or relative imports (``from ..config import LimitEntry``). It is a lint aid; the
authoritative check is the run-time one, that each listed owner exports a non-empty ``LIMITS`` tuple."""

from __future__ import annotations

import ast
import importlib
from collections.abc import Iterator
from pathlib import Path

import pytest
from benchhand_core.config import LimitEntry
from benchhand_core.config.limit_owners import LIMIT_OWNERS

REPO_ROOT = Path(__file__).resolve().parents[1]
ENTRY_MODULES = ("benchhand_core.config.limits", "benchhand_core.config")
"""Where ``LimitEntry`` is imported from: the defining module and the package that re-exports it."""
DEFINING_MODULE = ENTRY_MODULES[0]


def _modules() -> Iterator[tuple[str, ast.Module]]:
    for src in sorted(REPO_ROOT.glob("packages/*/src")):
        for path in sorted(src.rglob("*.py")):
            parts = path.relative_to(src).with_suffix("").parts
            name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
            yield name, ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _entry_spellings(tree: ast.Module) -> set[str]:
    """Every dotted name that means ``LimitEntry`` in the module: ``LimitEntry`` or its alias from a
    ``from`` import, ``<alias>.LimitEntry`` on an imported module, and the qualified
    ``benchhand_core.config[.limits].LimitEntry`` after a plain ``import benchhand_core...``."""
    spellings: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            spellings.update(_from_import_spellings(node.module, node.names))
        elif isinstance(node, ast.Import):
            spellings.update(_import_spellings(node.names))
    return spellings


def _from_import_spellings(module: str, names: list[ast.alias]) -> Iterator[str]:
    """The spellings that ``from <module> import <names>`` binds: the class itself, or a module holding it."""
    for alias in names:
        bound = alias.asname or alias.name
        if module in ENTRY_MODULES and alias.name == "LimitEntry":
            yield bound
        elif f"{module}.{alias.name}" in ENTRY_MODULES:
            yield f"{bound}.LimitEntry"


def _import_spellings(names: list[ast.alias]) -> Iterator[str]:
    """The spellings that ``import <names>`` binds: an aliased entry module, or every qualified path."""
    for alias in names:
        if alias.asname and alias.name in ENTRY_MODULES:
            yield f"{alias.asname}.LimitEntry"
        elif not alias.asname and alias.name.split(".")[0] == "benchhand_core":
            yield from (f"{module}.LimitEntry" for module in ENTRY_MODULES)


def _dotted(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return None if base is None else f"{base}.{node.attr}"
    return None


def _defines_entry_tuple(tree: ast.Module) -> bool:
    """Whether a module-level assignment binds a tuple holding a ``LimitEntry(...)`` call, or is annotated with
    a type that names ``LimitEntry``."""
    spellings = _entry_spellings(tree)
    for statement in tree.body:
        if isinstance(statement, ast.AnnAssign) and any(
            _dotted(node) in spellings
            for node in ast.walk(statement.annotation)
            if isinstance(node, ast.expr)
        ):
            return True
        value = statement.value if isinstance(statement, ast.Assign | ast.AnnAssign) else None
        if isinstance(value, ast.Tuple) and any(
            isinstance(item, ast.Call) and _dotted(item.func) in spellings for item in value.elts
        ):
            return True
    return False


def test_limit_owners_is_every_module_that_defines_a_tuple_of_limit_entries() -> None:
    declaring = {name for name, tree in _modules() if name != DEFINING_MODULE and _defines_entry_tuple(tree)}

    assert declaring == set(LIMIT_OWNERS)
    assert len(LIMIT_OWNERS) == len(set(LIMIT_OWNERS))


def test_every_listed_owner_exports_a_tuple_of_limit_entries() -> None:
    for owner in LIMIT_OWNERS:
        limits = getattr(importlib.import_module(owner), "LIMITS", None)
        assert isinstance(limits, tuple) and limits, owner
        assert all(isinstance(entry, LimitEntry) for entry in limits), owner


def test_the_scan_finds_each_spelling_of_the_tuple() -> None:
    entry = "(name, owner, settings, unit)"
    forms = [
        f"from benchhand_core.config import LimitEntry\nLIMITS = (LimitEntry{entry},)\n",
        f"from benchhand_core.config.limits import LimitEntry as E\nX = (E{entry}, E{entry})\n",
        f"import benchhand_core.config.limits\nLIMITS = (benchhand_core.config.limits.LimitEntry{entry},)\n",
        f"import benchhand_core\nLIMITS = (benchhand_core.config.LimitEntry{entry},)\n",
        f"import benchhand_core.config as cfg\nLIMITS = (cfg.LimitEntry{entry},)\n",
        f"from benchhand_core.config import limits as lim\nLIMITS = (lim.LimitEntry{entry},)\n",
        "from benchhand_core.config import LimitEntry\nLIMITS: tuple[LimitEntry, ...] = make()\n",
    ]
    others = [
        f"class LimitEntry: ...\nLIMITS = (LimitEntry{entry},)\n",
        f"from benchhand_core.config import LimitEntry\ndef f():\n    return (LimitEntry{entry},)\n",
        f"from benchhand_core.config import LimitEntry\nONE = LimitEntry{entry}\n",
        "from benchhand_core.config import LimitValue\nVALUES = (LimitValue(name, 1, source),)\n",
        f"from elsewhere import LimitEntry\nLIMITS = (LimitEntry{entry},)\n",
    ]

    assert [_defines_entry_tuple(ast.parse(source)) for source in forms] == [True] * len(forms)
    assert [_defines_entry_tuple(ast.parse(source)) for source in others] == [False] * len(others)


@pytest.mark.parametrize(
    ("module", "owner", "names"),
    [
        (
            "benchhand_core.freecad.limits",
            "015",
            {"freecad.version_read_timeout_s", "freecad.probe_timeout_s", "freecad.addon_fetch_timeout_s"},
        ),
        (
            "benchhand_core.kernel.limits",
            "016",
            {
                "kernel.build_workers",
                "kernel.diff_time_budget_s",
                "kernel.diff_reply_headroom_s",
                "kernel.source_max_files",
                "kernel.source_max_bytes",
            },
        ),
        (
            "benchhand_core.record.limits",
            "007",
            {
                "record.quote_max_chars",
                "record.yaml_max_bytes",
                "evidence.job_threshold_packets",
                "evidence.job_threshold_bytes",
            },
        ),
    ],
)
def test_a_spec_owns_its_limit_names_in_a_listed_module(module: str, owner: str, names: set[str]) -> None:
    assert module in LIMIT_OWNERS
    limits = importlib.import_module(module).LIMITS

    assert {entry.name for entry in limits if entry.owner == owner} == names
