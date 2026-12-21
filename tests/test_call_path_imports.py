# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The call-path rule (spec 011, FR-022, FR-060; research R20): the chain is the only path to a tool.

The import half of the rule, that no edge module reaches a tool body except through ``benchhand_core.middleware``,
is an import-linter contract in ``pyproject.toml``; ``tests/test_import_contracts.py`` runs it against a forced bad
import. The contract follows the explicit edges of its graph, so three small static checks over the production
sources cover what it can't see (spec 011 R20), each with a forced fault:

1. A package initializer, or a literal dynamic import (``importlib.import_module("x")`` or ``__import__("x")``) on
   the way, that leads an edge module to a tool body. A module in a package runs the initializers of its parents,
   and a function-local dynamic import is no edge of the graph.
2. ``ToolRegistry.load`` is called only inside ``benchhand_core.middleware``: a caller elsewhere supplies bodies.
3. No edge module outside the command line names the debug surface (spec 014, FR-019).

And the registry hands a body only to the chain: no public attribute of ``ToolRegistry`` returns a body.
"""

from __future__ import annotations

import ast
import dataclasses
import importlib.util
from collections import deque
from collections.abc import Iterator, Mapping
from functools import cache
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
GATE = "benchhand_core.middleware"
BODIES = "benchhand_core.tools"
REGISTRY_CLASSES = frozenset({f"{GATE}.registry.ToolRegistry", f"{GATE}.ToolRegistry"})
"""The qualified names of ``ToolRegistry``: where it is defined and where the gate package re-exports it."""
DYNAMIC_IMPORTS = frozenset(
    {"importlib.import_module", "importlib.__import__", "builtins.__import__", "__import__"}
)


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


def _package_of(name: str, path: Path) -> list[str]:
    return name.split(".") if path.name == "__init__.py" else name.split(".")[:-1]


def _from_module(node: ast.ImportFrom, package: list[str]) -> str:
    base = package[: len(package) - (node.level - 1)] if node.level else []
    return ".".join([*base, *(node.module.split(".") if node.module else [])])


def _bindings(tree: ast.AST, package: list[str]) -> dict[str, str]:
    """The qualified name each local import name stands for: ``import a.b as c`` binds ``c`` to ``a.b``,
    ``import a.b`` binds ``a`` to ``a``, and ``from m import x as y`` binds ``y`` to ``m.x``."""
    bound: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                bound[alias.asname or root] = alias.name if alias.asname else root
        elif isinstance(node, ast.ImportFrom):
            module = _from_module(node, package)
            bound.update({alias.asname or alias.name: f"{module}.{alias.name}" for alias in node.names})
    return bound


def _qualified(node: ast.expr, bound: dict[str, str]) -> str | None:
    """The qualified name a ``Name`` or dotted ``Attribute`` refers to through the imports, or ``None``. The
    builtin ``__import__`` stands for itself unless the module rebinds it."""
    if isinstance(node, ast.Name):
        return bound.get(node.id, "__import__" if node.id == "__import__" else None)
    if isinstance(node, ast.Attribute) and (owner := _qualified(node.value, bound)):
        return f"{owner}.{node.attr}"
    return None


def _dynamic_target(node: ast.Call, bound: dict[str, str]) -> str | None:
    """The module a literal dynamic-import call names. A relative name resolves against a literal ``package``."""
    if _qualified(node.func, bound) not in DYNAMIC_IMPORTS or not node.args:
        return None
    name = _literal(node.args[0])
    if name is None or not name.startswith("."):
        return name
    package = _literal(next((k.value for k in node.keywords if k.arg == "package"), None))
    return importlib.util.resolve_name(name, package) if package else None


def imported_names(name: str, path: Path) -> set[str]:
    """The dotted modules ``path`` imports, relative imports resolved against ``name``, and the modules its literal
    dynamic-import calls name. ``from a import b`` yields ``a`` and ``a.b``, since ``b`` may be a submodule."""
    tree = _parsed(path)
    package = _package_of(name, path)
    bound = _bindings(tree, package)
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            target = _from_module(node, package)
            found.update([target, *(f"{target}.{alias.name}" for alias in node.names)])
        elif isinstance(node, ast.Call) and (dynamic := _dynamic_target(node, bound)):
            found.add(dynamic)
    return found


def _import_path(target: str) -> list[str]:
    """``a.b.c`` as ``a``, ``a.b``, ``a.b.c``: Python runs each package initializer on the way to the leaf. The
    gate stops the path, since it may import a tool body."""
    parts = target.split(".")
    return [dotted for n in range(1, len(parts) + 1) if not _in(dotted := ".".join(parts[:n]), GATE)]


def tool_body_reaches(all_modules: dict[str, Path], edge_modules: dict[str, Path]) -> list[str]:
    """``edge reaches body (via module)`` for each tool-body module (``benchhand_core.tools`` or inside it) an edge
    module reaches through imports, package initializers and literal dynamic imports, other than through the gate."""
    found: set[str] = set()
    steps_of: dict[str, set[str]] = {}  # each module is parsed once for the whole scan, not once per edge
    for edge in sorted(edge_modules):
        seen = {edge}
        queue = deque([edge])
        while queue:
            current = queue.popleft()
            if current not in steps_of:
                steps_of[current] = {
                    s
                    for target in imported_names(current, all_modules[current])
                    for s in _import_path(target)
                }
            steps = steps_of[current]
            fresh = sorted(steps - seen)
            seen.update(fresh)
            found.update(f"{edge} reaches {step} (via {current})" for step in fresh if _in(step, BODIES))
            queue.extend(step for step in fresh if step in all_modules and not _in(step, BODIES))
    return sorted(found)


def registry_load_callers(modules: dict[str, Path]) -> set[str]:
    """The modules that call ``load`` on ``ToolRegistry``, resolved through their imports to ``REGISTRY_CLASSES``."""
    callers: set[str] = set()
    for name, path in modules.items():
        tree = _parsed(path)
        bound = _bindings(tree, _package_of(name, path))
        if any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "load"
            and _qualified(node.func.value, bound) in REGISTRY_CLASSES
            for node in ast.walk(tree)
        ):
            callers.add(name)
    return callers


def outside_the_gate(callers: set[str]) -> list[str]:
    return sorted(name for name in callers if not _in(name, GATE))


def load_callers_outside_the_gate(modules: dict[str, Path]) -> list[str]:
    return outside_the_gate(registry_load_callers(modules))


@cache
def repository_modules() -> tuple[dict[str, Path], dict[str, Path]]:
    """Every module of the repository's packages and the edge packages' modules: one walk of the repository's own,
    unchanging tree, shared by the tests that read it."""
    return modules_under(PACKAGES), modules_under(PACKAGES, EDGE_PACKAGES)


def test_no_edge_module_reaches_a_tool_body_outside_the_gate_through_an_initializer_or_a_dynamic_import() -> (
    None
):
    all_modules, edge_modules = repository_modules()

    assert {"benchhand.cli", "benchhand.cli.app"} <= set(edge_modules)  # the walk covers the command line
    assert tool_body_reaches(all_modules, edge_modules) == []


def test_tool_registry_load_is_called_only_inside_the_gate() -> None:
    all_modules, _edge_modules = repository_modules()
    callers = registry_load_callers(all_modules)

    assert f"{GATE}.build" in callers  # the check sees the one production caller
    assert outside_the_gate(callers) == []


def _write(root: Path, relative: str, text: str = "") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    """A scratch tree: a core package with a gate that imports a body, a body package, a ``bridge`` package whose
    initializer imports a body, a ``helper`` that reaches a body only through a function-local dynamic import, and
    an edge package."""
    core = "core/src/benchhand_core"
    _write(tmp_path, f"{core}/__init__.py")
    _write(tmp_path, f"{core}/middleware/__init__.py")
    _write(tmp_path, f"{core}/middleware/behind.py", "from benchhand_core.tools import search\n")
    _write(tmp_path, f"{core}/tools/__init__.py")
    _write(tmp_path, f"{core}/tools/search.py", "def body(call): ...\n")
    _write(tmp_path, f"{core}/bridge/__init__.py", "from benchhand_core.tools import search\n")
    _write(tmp_path, f"{core}/bridge/child.py")
    _write(tmp_path, f"{core}/helper.py", "def late():\n    __import__('benchhand_core.tools.search')\n")
    _write(tmp_path, f"{core}/plain.py")
    _write(tmp_path, "edge/src/edge/__init__.py")
    return tmp_path


def scan(root: Path) -> list[str]:
    return tool_body_reaches(modules_under(root), modules_under(root, ("edge",)))


def test_a_scratch_edge_that_goes_through_the_gate_is_clean(scratch: Path) -> None:
    _write(
        scratch,
        "edge/src/edge/app.py",
        "from benchhand_core.middleware import behind\nimport benchhand_core.plain\n",
    )

    assert scan(scratch) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import benchhand_core.tools.search\n", "edge.app reaches benchhand_core.tools (via edge.app)"),
        # Importing the child runs the initializer of its package, which imports a body.
        (
            "import benchhand_core.bridge.child\n",
            "edge.app reaches benchhand_core.tools (via benchhand_core.bridge)",
        ),
        (
            "from benchhand_core.bridge import child\n",
            "edge.app reaches benchhand_core.tools (via benchhand_core.bridge)",
        ),
        ("import importlib\nimportlib.import_module('benchhand_core.tools.search')\n", "(via edge.app)"),
        ("from importlib import import_module as load\nload('benchhand_core.tools')\n", "(via edge.app)"),
        ("__import__('benchhand_core.tools.search')\n", "(via edge.app)"),
        # A helper the edge imports holds the dynamic import in a function body.
        ("import benchhand_core.helper\n", "(via benchhand_core.helper)"),
        ("import importlib\nimportlib.import_module('.tools', package='benchhand_core')\n", "(via edge.app)"),
    ],
    ids=[
        "import",
        "package-initializer",
        "package-initializer-from-import",
        "import_module",
        "aliased-import_module",
        "bare-__import__",
        "dynamic-import-in-a-helper",
        "relative-import_module",
    ],
)
def test_a_scratch_edge_that_reaches_a_tool_body_fails(scratch: Path, source: str, expected: str) -> None:
    _write(scratch, "edge/src/edge/app.py", source)

    found = scan(scratch)

    assert found, source
    assert all(line.startswith("edge.app reaches benchhand_core.tools") for line in found)
    assert any(expected in line for line in found), found


@pytest.mark.parametrize(
    "source",
    [
        "class Docs:\n    def import_module(self, name): ...\nDocs().import_module('benchhand_core.tools')\n",
        "from other import import_module\nimport_module('benchhand_core.tools')\n",
        "import importlib\nimportlib.import_module('.tools')\n",
        "import importlib\nimportlib.import_module(name)\n",
    ],
    ids=["method", "foreign", "relative-without-package", "computed"],
)
def test_a_call_that_only_shares_a_spelling_is_not_flagged(scratch: Path, source: str) -> None:
    _write(scratch, "edge/src/edge/app.py", source)

    assert scan(scratch) == []


@pytest.mark.parametrize(
    ("load", "found"),
    [
        ("from benchhand_core.middleware.registry import ToolRegistry as R\nR.load({})\n", True),
        ("from benchhand_core.middleware import ToolRegistry\nToolRegistry.load({})\n", True),
        ("from benchhand_core.middleware import registry\nregistry.ToolRegistry.load({})\n", True),
        ("import benchhand_core.middleware.registry as r\nr.ToolRegistry.load({})\n", True),
        ("from other.registry import ToolRegistry\nToolRegistry.load({})\n", False),
        ("class ToolRegistry:\n    @classmethod\n    def load(cls): ...\nToolRegistry.load()\n", False),
    ],
    ids=["aliased", "re-exported", "qualified", "module-alias", "foreign", "local"],
)
def test_a_module_that_calls_tool_registry_load_is_found_by_what_the_call_resolves_to(
    scratch: Path, load: str, found: bool
) -> None:
    _write(scratch, "core/src/benchhand_core/loader.py", load)

    assert (load_callers_outside_the_gate(modules_under(scratch)) == ["benchhand_core.loader"]) is found


def test_a_load_call_inside_the_gate_is_allowed(scratch: Path) -> None:
    source = "from benchhand_core.middleware.registry import ToolRegistry\nToolRegistry.load({})\n"
    _write(scratch, "core/src/benchhand_core/middleware/build.py", source)

    assert registry_load_callers(modules_under(scratch)) == {f"{GATE}.build"}
    assert load_callers_outside_the_gate(modules_under(scratch)) == []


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
    _all_modules, edge_modules = repository_modules()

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
