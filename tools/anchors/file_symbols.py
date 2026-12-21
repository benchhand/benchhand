# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A pointer into a file that is not Markdown cites a symbol, `path#Qualified.name`, because a line number goes
stale when the file gains a line. Shared by the catalogue and the specs checkers so that both read it alike.

The name is a code symbol (`Class.method`, a constant, a TypeSpec model), or, in a YAML or JSON file, the id or
path that keys the entry (`IR-044`, `skills/cad-record/scripts/emit.py`). How it resolves depends on the file:

- Python: the standard-library `ast` parses the file and each part of the name must nest in the one before, so
  `ReadTests.test_x` fails when `test_x` belongs to another class.
- YAML and JSON: the whole name, dots included, appears as one value.
- Any other code file (TypeSpec, TOML): the last part appears as a whole word. The file is not parsed."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from pathlib import Path

_DATA_SUFFIXES = {".yaml", ".yml", ".json"}
_Scope = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def names_symbol(path: Path, name: str) -> bool:
    """Whether the file at ``path`` declares ``name``, resolved as the file's kind says (see the module docs)."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return _last_part_is_word(text, name)
        return _nests(tree, name.split("."))
    if path.suffix in _DATA_SUFFIXES:
        return re.search(rf"(?<![\w./-]){re.escape(name)}(?![\w/-]|\.\w)", text) is not None
    return _last_part_is_word(text, name)


def _last_part_is_word(text: str, name: str) -> bool:
    last = name.rsplit(".", 1)[-1]
    return re.search(rf"(?<!\w){re.escape(last)}(?!\w)", text) is not None


def _nests(scope: _Scope, parts: list[str]) -> bool:
    """Whether ``parts[0]`` is declared directly in ``scope`` and each further part in the one before it."""
    first, *rest = parts
    for node in _declared(scope.body):
        if first in _declared_names(node):
            if not rest:
                return True
            if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and _nests(node, rest):
                return True
    return False


def _declared(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """The statements of ``body`` that declare a name, looking into `if`, `try` and `with` blocks."""
    for node in body:
        yield node
        if isinstance(node, ast.If | ast.For | ast.While):
            yield from _declared(node.body + node.orelse)
        elif isinstance(node, ast.Try):
            yield from _declared(node.body + node.orelse + node.finalbody)
            for handler in node.handlers:
                yield from _declared(handler.body)
        elif isinstance(node, ast.With):
            yield from _declared(node.body)


def _declared_names(node: ast.stmt) -> list[str]:
    if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
        return [node.name]
    if isinstance(node, ast.Assign):
        return [target.id for target in node.targets if isinstance(target, ast.Name)]
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return [node.target.id]
    return []
