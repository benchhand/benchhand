# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Which kernel a part's ``model.py`` is written for, read from its imports, and the refusal of one whose imports
don't match the kernel its part builds on (bead bhn-l7ke0).

A part builds on the kernel its ``part.toml`` names, else the one ``[build] kernel`` names, else
:data:`DEFAULT_KERNEL`, build123d (owner decision 2027-01-01: build123d by default, CadQuery an explicit choice). A
model that imports ``cadquery`` and builds on build123d fails in the kernel, minutes in, with a failure that names no
kernel: the rc.11 walkthrough lost seven jobs to it. :func:`imported_kernel` reads the model's imports with
:mod:`ast`, without running it: ``cadquery`` or ``build123d`` when it imports exactly one of them, None when it
imports neither or both, imports a kernel where it may not run, or can't be parsed, so nothing is judged then;
an import for the type checker alone names none. :func:`kernel_mismatch` is the save check's
``fail`` and the build's refusal of the part, ``part.kernel_mismatch``, with the fix: name the kernel in
``part.toml``, or rewrite the model for the kernel it builds on. The save checks and the build read the model at
most :data:`MOST_MODEL_BYTES`, as the kernel header does."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Final

from benchhand_contracts import Finding

from benchhand_core.project.load import part_file
from benchhand_core.record.finding import error

__all__ = [
    "DEFAULT_KERNEL",
    "KERNEL_MISMATCH",
    "KERNELS",
    "MOST_MODEL_BYTES",
    "imported_kernel",
    "kernel_mismatch",
    "model_kernel_mismatch",
]

DEFAULT_KERNEL: Final = "build123d"
"""The kernel of a part whose ``part.toml`` and ``benchhand.toml`` name none."""
KERNELS: Final = ("build123d", "cadquery")
"""The kernels a model's imports name, by their top-level module."""
KERNEL_MISMATCH: Final = "part.kernel_mismatch"
MOST_MODEL_BYTES: Final = 1 << 20
"""The most bytes of a model read to judge its imports, as ``kernel.header`` reads it."""


def imported_kernel(text: str) -> str | None:
    """The kernel ``text``, a ``model.py``, imports: one of :data:`KERNELS` when it imports exactly one, else None.

    An import under ``if TYPE_CHECKING:`` is for the type checker and never runs, so it names no kernel; one under
    any other ``if``, ``try``, ``while`` or ``match`` may or may not run, so a kernel it names makes the answer None:
    inconclusive, never proof of a mismatch (PR #1810 review r1). An import in a function's body names its kernel."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    found: set[str] = set()
    doubtful: set[str] = set()
    _imports(tree.body, found, doubtful, conditional=False)
    if doubtful & set(KERNELS):
        return None
    named = [each for each in KERNELS if each in found]
    return named[0] if len(named) == 1 else None


_CONDITIONAL = (
    ast.If,
    ast.Try,
    ast.TryStar,
    ast.While,
    ast.For,
    ast.AsyncFor,
    ast.Match,
    ast.With,
    ast.AsyncWith,
)
"""The statements whose bodies may not run, or run in part: an import there is no proof."""


def _imports(body: list[ast.stmt], found: set[str], doubtful: set[str], *, conditional: bool) -> None:
    """Add the top-level module of each import of ``body``, and of the statements it nests, to ``found``, or to
    ``doubtful`` when a conditional statement holds it; an ``if TYPE_CHECKING:`` body adds nothing."""
    for node in body:
        named = _modules(node)
        (doubtful if conditional else found).update(named)
        if isinstance(node, ast.If) and _type_checking(node.test):
            _imports(node.orelse, found, doubtful, conditional=conditional)
            continue
        nested = conditional or isinstance(node, _CONDITIONAL)
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.stmt):
                _imports([child], found, doubtful, conditional=nested)
            elif isinstance(child, (ast.ExceptHandler, ast.match_case)):
                _imports(child.body, found, doubtful, conditional=True)


def _modules(node: ast.stmt) -> set[str]:
    if isinstance(node, ast.Import):
        return {alias.name.split(".")[0] for alias in node.names}
    if isinstance(node, ast.ImportFrom) and node.module is not None and node.level == 0:
        return {node.module.split(".")[0]}
    return set()


def _type_checking(test: ast.expr) -> bool:
    """Whether ``test`` is ``TYPE_CHECKING`` or ``typing.TYPE_CHECKING``."""
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    return (
        isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING" and isinstance(test.value, ast.Name)
    )


def kernel_mismatch(pn: str, imported: str, kernel: str, *, named: bool) -> Finding:
    """``part.kernel_mismatch`` for part ``pn``, whose model imports ``imported`` and which builds on ``kernel``;
    ``named`` when its ``part.toml`` or ``benchhand.toml`` names that kernel, not the default."""
    why = "as its part.toml or benchhand.toml names" if named else "the default, since neither names a kernel"
    message = (
        f"{pn}'s model imports {imported}, and the part builds on {kernel}, {why}, so it would fail in the kernel; "
        "nothing was sent to a kernel provider"
    )
    action = f'Set kernel = "{imported}" in {part_file(pn)} to build it on {imported}, or rewrite the model for {kernel}'
    return error(KERNEL_MISMATCH, part_file(pn), message, subject=pn, pointer="/kernel", action=action)


def model_kernel_mismatch(pn: str, model: Path, kernel: str, *, named: bool) -> Finding | None:
    """:func:`kernel_mismatch` for part ``pn`` when the model at ``model`` imports another kernel than ``kernel``;
    None when it matches, imports neither or both, can't be read, or ``kernel`` is none of :data:`KERNELS`, which
    ``build.kernel_unknown`` names."""
    if kernel not in KERNELS:
        return None
    try:
        with model.open("rb") as file:
            data = file.read(MOST_MODEL_BYTES + 1)
        text = data[:MOST_MODEL_BYTES].decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    imported = imported_kernel(text)
    if imported is None or imported == kernel:
        return None
    return kernel_mismatch(pn, imported, kernel, named=named)
