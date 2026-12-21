# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A pointer into a file that is not Markdown cites a symbol, `path#Qualified.name`, because a line number goes
stale when the file gains a line. Shared by the catalogue and the specs checkers so that both read it alike.

The name is a code symbol (`Class.method`, a constant, a TypeSpec model), or, in a YAML or JSON file, the id or
path that keys the entry (`IR-044`, `skills/cad-record/scripts/emit.py`). How it resolves depends on the file:

- Python: the standard-library `ast` parses the file and each part of the name must nest in the one before, so
  `ReadTests.test_x` fails when `test_x` belongs to another class. A file that does not parse names nothing.
- YAML and JSON: the file is parsed, and the whole name, dots included, is one entire scalar or key of it, so
  a word inside a longer note does not count.
- Any other code file (TypeSpec, TOML): the last part appears as a whole word. The file is not parsed.

In a code file a name with an empty part (`Missing.`, `.bad`, `a..b`) names nothing."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

_DATA_SUFFIXES = {".yaml", ".yml", ".json"}
_Scope = ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef


def names_symbol(path: Path, name: str) -> bool:
    """Whether the file at ``path`` declares ``name``, resolved as the file's kind says (see the module docs)."""
    text = path.read_text(encoding="utf-8")
    if path.suffix not in _DATA_SUFFIXES and not all(name.split(".")):
        return False
    if path.suffix == ".py":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            return False
        return _nests(tree, name.split("."))
    if path.suffix in _DATA_SUFFIXES:
        return _names_scalar(path, text, name)
    return _last_part_is_word(text, name)


def _names_scalar(path: Path, text: str, name: str) -> bool:
    """Whether ``name`` is an entire scalar or mapping key of the parsed YAML or JSON file; an unparsable file names nothing."""
    try:
        document = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
    except (ValueError, yaml.YAMLError):
        return False
    return name in _scalars(document)


def _scalars(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        for key, value in node.items():
            yield str(key)
            yield from _scalars(value)
    elif isinstance(node, list):
        for item in node:
            yield from _scalars(item)
    elif node is not None:
        yield str(node)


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
