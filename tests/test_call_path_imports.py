# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The call-path rule (spec 011, FR-022, FR-060; research R20): the chain is the only path to a tool.

The import half of the rule, that no edge module reaches a tool body except through ``benchhand_core.middleware``,
is an import-linter contract in ``pyproject.toml``; ``tests/test_import_contracts.py`` runs it against a forced bad
import. Two checks stay here, because a graph of imports can't see them:

1. The registry hands a body only to the chain: no public attribute of ``ToolRegistry`` returns a body.
2. No edge module outside the command line names the debug surface (spec 014, FR-019).
"""

from __future__ import annotations

import ast
import dataclasses
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from benchhand_contracts.models.tool.descriptor_schema import Access
from benchhand_core.middleware import Surface, ToolRegistry
from benchhand_core.middleware.chain import BoundTool
from benchhand_core.middleware.descriptors import ToolDescriptor

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGES = REPO_ROOT / "packages"
EDGE_PACKAGES = ("benchhand", "benchhand-server")
"""The edge packages: the command line, and the MCP server once spec 24 adds it. A missing one is skipped."""


def module_name(root: Path, path: Path) -> str:
    parts = list(path.relative_to(root).with_suffix("").parts)
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def modules_under(packages: Path, only: tuple[str, ...] | None = None) -> dict[str, Path]:
    """Every module in ``<package>/src`` of the packages (or just ``only``), by dotted name."""
    found: dict[str, Path] = {}
    for src in sorted(packages.glob("*/src")):
        if only is not None and src.parent.name not in only:
            continue
        for path in sorted(src.rglob("*.py")):
            found[module_name(src, path)] = path
    return found


def _parsed(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"))


def _in(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


def _literal(node: ast.expr | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _names_debug_surface(path: Path) -> bool:
    """Whether the module names ``Surface.debug`` or the surface's value ``"debug"`` in a ``Surface(...)`` call."""
    for node in ast.walk(_parsed(path)):
        if (
            isinstance(node, ast.Attribute)
            and node.attr == "debug"
            and _literal_name(node.value) == "Surface"
        ):
            return True
        if isinstance(node, ast.Call) and _literal_name(node.func) == "Surface":
            if any(_literal(arg) == "debug" for arg in node.args):
                return True
    return False


def _literal_name(node: ast.expr) -> str | None:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else None


def test_no_edge_module_outside_the_command_line_opens_a_debug_entry() -> None:
    """Spec 014, FR-019: ``debug call`` keeps spec 009's edge as its one entry; no server module offers a second."""
    edge_modules = modules_under(PACKAGES, EDGE_PACKAGES)

    assert [
        name
        for name, path in edge_modules.items()
        if not _in(name, "benchhand.cli") and _names_debug_surface(path)
    ] == []


def test_the_debug_entry_check_finds_a_server_module_that_names_the_debug_surface(tmp_path: Path) -> None:
    module = tmp_path / "server.py"
    for source, found in [
        ("from benchhand_core.middleware import Surface\nSURFACE = Surface.debug\n", True),
        ("from benchhand_core.middleware import Surface\nSURFACE = Surface('debug')\n", True),
        ("from benchhand_core.middleware import Surface\nSURFACE = Surface.mcp\n", False),
    ]:
        module.write_text(source, encoding="utf-8")
        assert _names_debug_surface(module) is found, source


def _children(value: object) -> list[Any]:
    if isinstance(value, Mapping):  # dicts and mapping proxies
        return [*value.keys(), *value.values()]
    if isinstance(value, (list, tuple, set, frozenset)):
        return list(value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return [getattr(value, f.name) for f in dataclasses.fields(value)]
    if hasattr(value, "__dict__") and not isinstance(value, type):
        return list(vars(value).values())
    return []


def _bodies_in(value: object, body: object, seen: set[int] | None = None) -> Iterator[object]:
    """Every reachable object that is ``body``, through mappings, containers, dataclasses and attributes."""
    seen = set() if seen is None else seen
    if id(value) in seen:
        return
    seen.add(id(value))
    if value is body:
        yield value
    for child in _children(value):
        yield from _bodies_in(child, body, seen)


def demo_registry() -> tuple[ToolRegistry, object]:
    def body(call: object) -> None: ...

    descriptor = ToolDescriptor.model_construct(name="demo.tool", access=Access.read)
    return ToolRegistry({"demo.tool": BoundTool(descriptor, body)}, {}), body  # type: ignore[arg-type]


def test_the_scan_finds_a_body_a_getter_would_return() -> None:
    registry, body = demo_registry()

    assert list(_bodies_in(registry._tools_for_chain(), body))  # noqa: SLF001
    assert list(_bodies_in(MappingProxyType({"demo.tool": [body]}), body))


HANDOFF = frozenset({"chain", "load"})
"""`chain` is the one handoff: the chain holds the bodies (FR-060). `load` builds a registry."""


def _calls(attribute: Any) -> list[object]:
    """What a public method returns for each argument shape it accepts."""
    results: list[object] = []
    for arguments in ((), (Surface.mcp,), (Surface.cli,), ("demo.tool",)):
        try:
            results.append(attribute(*arguments))
        except (KeyError, TypeError):
            continue
    return results


def _protocol_results(registry: object) -> list[object]:
    """What iterating over the registry and indexing it return, when its type supports either."""
    results: list[object] = []
    if hasattr(type(registry), "__iter__"):
        results.append(list(iter(registry)))  # type: ignore[call-overload]
    if hasattr(type(registry), "__getitem__"):
        for key in ("demo.tool", 0, "", None):
            try:
                results.append(registry[key])  # type: ignore[index]
            except (KeyError, IndexError, TypeError):
                continue  # a key this registry does not support; the others are still probed
    return results


def registry_leaks(registry: object, body: object) -> list[str]:
    """The public attributes, methods' results and protocols of ``registry`` that hand out ``body``. The
    attribute's identity is checked before it is called."""
    leaks: list[str] = []
    for name in sorted(n for n in dir(registry) if not n.startswith("_") and n not in HANDOFF):
        attribute = getattr(registry, name)
        if list(_bodies_in(attribute, body)):  # before any call: the attribute may be the body itself
            leaks.append(name)
        elif callable(attribute) and any(list(_bodies_in(r, body)) for r in _calls(attribute)):
            leaks.append(name)
    if any(list(_bodies_in(result, body)) for result in _protocol_results(registry)):
        leaks.append("__iter__/__getitem__")
    return leaks


def test_no_public_registry_attribute_returns_a_body() -> None:
    registry, body = demo_registry()

    assert {"view", "schemas", "chain", "load"} <= {n for n in dir(registry) if not n.startswith("_")}
    assert registry_leaks(registry, body) == []


class _Iterable:
    def __init__(self, body: object) -> None:
        self._body = body

    def __iter__(self) -> Iterator[object]:
        return iter([self._body])


class _Indexable:
    def __init__(self, body: object) -> None:
        self._body = body

    def __getitem__(self, key: object) -> object:
        return self._body


class _KeyedIndexable:
    """Hands the body out for a string key and raises ``KeyError`` for any other key."""

    def __init__(self, body: object) -> None:
        self._body = body

    def __getitem__(self, key: object) -> object:
        if key != "demo.tool":
            raise KeyError(key)
        return self._body


class _Attribute:
    def __init__(self, body: object) -> None:
        self.runner = body  # a callable body: calling it must not be what finds it


class _Proxy:
    def __init__(self, body: object) -> None:
        self.bodies = MappingProxyType({"demo.tool": body})


class _Getter:
    def __init__(self, body: object) -> None:
        self._body = body

    def tools(self) -> dict[str, object]:
        return {"demo.tool": self._body}


@pytest.mark.parametrize(
    ("fake", "leak"),
    [
        (_Attribute, "runner"),
        (_Proxy, "bodies"),
        (_Getter, "tools"),
        (_Iterable, "__iter__/__getitem__"),
        (_Indexable, "__iter__/__getitem__"),
        (_KeyedIndexable, "__iter__/__getitem__"),
    ],
)
def test_the_check_finds_each_way_a_registry_could_hand_out_a_body(fake: type, leak: str) -> None:
    def body(call: object) -> None:
        raise AssertionError("the check must not call a body")

    assert registry_leaks(fake(body), body) == [leak]
