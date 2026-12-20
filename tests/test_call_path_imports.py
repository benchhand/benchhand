# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The call-path rule (spec 011, FR-022, FR-060; research R20; analyze C1): the chain is the only path to a tool.

Two checks make FR-022 more than a statement:

1. An import rule. Walk the imports of the edge packages (the command line in ``packages/benchhand`` and any
   server package) with ``ast``. It fails when an edge module reaches a tool-body module other than through
   ``benchhand_core.middleware``.
2. The registry hands a body only to the chain: no public attribute of ``ToolRegistry`` returns a body.

**Definition of a tool-body module** (FR-060 and R20 leave it open, so the lead ruled on it under bead
bhn-aeb9): a module that supplies the ``bodies`` mapping to ``ToolRegistry.load``, that is, one that contains a
call ``ToolRegistry.load(<bodies>, ...)``, or any module inside the ``benchhand_core.tools`` package, where tool bodies
live. ``benchhand_core.middleware`` is the gate and is never a tool-body module; the walk does not enter it.
The walk is transitive through the in-tree modules, so an edge module that imports a helper which imports a
body module fails too.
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
BODIES_PREFIX = "benchhand_core.tools"

EXCEPTIONS: frozenset[tuple[str, str]] = frozenset(
    {
        # `record migrate` (spec 009, FR-018) stays as it is on main, outside the chain. Spec 46's epic, bhn-m2vc,
        # gives migration a descriptor and a chain route, and removes this entry. No such code imports a tool-body
        # module yet, so the entry is unused today; it stays so the list holds only this one exception.
        ("benchhand.cli.app", "benchhand_core.record.migrate"),
    }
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


IMPORT_MODULE = "importlib.import_module"
REGISTRY_CLASSES = frozenset(
    {"benchhand_core.middleware.registry.ToolRegistry", "benchhand_core.middleware.ToolRegistry"}
)
"""The qualified names of ``ToolRegistry``: where it is defined and where the gate package re-exports it."""


def _parsed(path: Path) -> ast.AST:
    return ast.parse(path.read_text(encoding="utf-8"))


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
                bound[alias.asname or alias.name.split(".")[0]] = (
                    alias.name if alias.asname else alias.name.split(".")[0]
                )
        elif isinstance(node, ast.ImportFrom):
            module = _from_module(node, package)
            for alias in node.names:
                bound[alias.asname or alias.name] = f"{module}.{alias.name}"
    return bound


def _qualified(node: ast.expr, bound: dict[str, str]) -> str | None:
    """The qualified name a ``Name`` or dotted ``Attribute`` refers to through the imports, or ``None``. The
    builtin ``__import__`` stands for itself unless the module rebinds it."""
    if isinstance(node, ast.Name):
        return bound.get(node.id, "__import__" if node.id == "__import__" else None)
    if isinstance(node, ast.Attribute) and (owner := _qualified(node.value, bound)):
        return f"{owner}.{node.attr}"
    return None


def _literal(node: ast.expr | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _dynamic_target(node: ast.Call, bound: dict[str, str]) -> str | None:
    """The module named by a literal ``importlib.import_module("x")`` or ``__import__("x")`` call, if any. A
    relative name resolves against a literal ``package`` argument."""
    target = _qualified(node.func, bound)
    if target not in {IMPORT_MODULE, "__import__"} or not node.args:
        return None
    name = _literal(node.args[0])
    if name is None or not name.startswith("."):
        return name
    keywords = {k.arg: k.value for k in node.keywords}
    package = _literal(keywords.get("package") or (node.args[1] if len(node.args) > 1 else None))
    return importlib.util.resolve_name(name, package) if package else None


def imported_names(name: str, path: Path) -> set[str]:
    """The dotted modules ``path`` imports, relative imports resolved against ``name``, and the literal
    ``import_module`` and ``__import__`` calls. ``from a import b`` yields ``a`` and ``a.b``, since ``b`` may be a
    submodule."""
    tree = _parsed(path)
    package = _package_of(name, path)
    bound = _bindings(tree, package)
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            target = _from_module(node, package)
            found.add(target)
            found.update(f"{target}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Call) and (dynamic := _dynamic_target(node, bound)):
            found.add(dynamic)
    return found


def supplies_bodies(name: str, path: Path) -> bool:
    """Whether the module calls ``load`` on ``ToolRegistry``, resolved through its imports to
    ``REGISTRY_CLASSES``: it supplies the ``bodies`` mapping."""
    tree = _parsed(path)
    bound = _bindings(tree, _package_of(name, path))
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "load"
        and _qualified(node.func.value, bound) in REGISTRY_CLASSES
        for node in ast.walk(tree)
    )


def _in(name: str, package: str) -> bool:
    return name == package or name.startswith(package + ".")


def tool_body_modules(modules: dict[str, Path]) -> set[str]:
    return {
        name
        for name, path in modules.items()
        if not _in(name, GATE) and (_in(name, BODIES_PREFIX) or supplies_bodies(name, path))
    }


def _import_path(target: str) -> list[str]:
    """``a.b.c`` as ``a``, ``a.b``, ``a.b.c``: Python runs each package initializer on the way to the leaf. The
    gate stops the path."""
    parts = target.split(".")
    return [dotted for n in range(1, len(parts) + 1) if not _in(dotted := ".".join(parts[:n]), GATE)]


def _bodies_reached(
    current: str, modules: dict[str, Path], bodies: set[str], seen: set[str]
) -> tuple[list[str], list[str]]:
    """The tool-body modules ``current`` imports (a package root only when no module inside it is imported too) and the in-tree modules to walk."""
    hit: list[str] = []
    walk: list[str] = []
    for target in sorted(imported_names(current, modules[current])):
        if (current, target) in EXCEPTIONS:
            continue
        fresh = [step for step in _import_path(target) if step not in seen]
        seen.update(fresh)
        hit.extend(step for step in fresh if step in bodies)
        walk.extend(step for step in fresh if step in modules and step not in bodies)
    return [h for h in hit if not any(o.startswith(h + ".") for o in hit)], walk


def call_path_violations(all_modules: dict[str, Path], edge_modules: dict[str, Path]) -> list[str]:
    """``edge reaches body (via module)`` for each module an edge module reaches, the edge module itself
    included, that supplies or imports a tool-body module without going through the gate, minus
    ``EXCEPTIONS``."""
    bodies = tool_body_modules(all_modules)
    violations: set[str] = set()
    for edge in sorted(edge_modules):
        if edge in bodies:
            violations.add(f"{edge} reaches {edge} (via {edge})")
        seen = {edge}
        queue = deque([edge])
        while queue:
            current = queue.popleft()
            hit, walk = _bodies_reached(current, all_modules, bodies, seen)
            violations.update(f"{edge} reaches {body} (via {current})" for body in hit)
            queue.extend(walk)
    return sorted(violations)


@cache
def repository_walk() -> tuple[dict[str, Path], dict[str, Path], list[str]]:
    """Every module of the repository's packages, the edge packages' modules, and the call-path violations of the
    two: one walk of the repository's own, unchanging tree, shared by the tests that read it."""
    all_modules = modules_under(PACKAGES)
    edge_modules = modules_under(PACKAGES, EDGE_PACKAGES)
    return all_modules, edge_modules, call_path_violations(all_modules, edge_modules)


def test_no_edge_module_reaches_a_tool_body_outside_the_chain() -> None:
    _all_modules, edge_modules, violations = repository_walk()

    # the walk covers every module in the cli package
    assert {"benchhand.cli", "benchhand.cli.app"} <= set(edge_modules)
    assert violations == []


def test_the_edge_reaches_the_tool_ports_only_through_the_gate() -> None:
    """Spec 014, B1 (research R3): ``benchhand_core.tools.ports`` sits in the body package, so an edge that imported
    it would fail the rule; the CLI edge takes the ports from the gate, and ``build_chain`` stays its one route to a
    body."""
    all_modules, edge_modules, violations = repository_walk()

    assert "benchhand_core.tools.ports" in tool_body_modules(all_modules)
    assert "benchhand_core.tools.ports" not in imported_names(
        "benchhand.cli.edge", edge_modules["benchhand.cli.edge"]
    )
    assert "benchhand_core.middleware.OneShotSession" in imported_names(
        "benchhand.cli.edge", edge_modules["benchhand.cli.edge"]
    )
    assert violations == []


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
    _all_modules, edge_modules, _violations = repository_walk()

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


def test_the_exception_list_holds_only_record_migrate() -> None:
    assert EXCEPTIONS == {("benchhand.cli.app", "benchhand_core.record.migrate")}


def _write(root: Path, relative: str, text: str = "") -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def scratch(tmp_path: Path) -> Path:
    """A scratch tree under ``tmp_path``: a core package with a gate (a body import behind it), a body package, a
    wiring module and a bridge package whose initializer imports a body, and an edge package."""
    core = "core/src/benchhand_core"
    _write(tmp_path, f"{core}/__init__.py")
    _write(tmp_path, f"{core}/middleware/__init__.py")
    _write(tmp_path, f"{core}/middleware/registry.py", "class ToolRegistry: ...\n")
    _write(tmp_path, f"{core}/middleware/behind.py", "from benchhand_core.tools import search\n")
    _write(tmp_path, f"{core}/tools/__init__.py")
    _write(tmp_path, f"{core}/tools/search.py", "def body(call): ...\n")
    _write(tmp_path, f"{core}/wiring.py", WIRING)
    _write(tmp_path, f"{core}/bridge/__init__.py", "from benchhand_core.tools import search\n")
    _write(tmp_path, f"{core}/bridge/child.py")
    _write(tmp_path, "edge/src/edge/__init__.py")
    return tmp_path


WIRING = (
    "from benchhand_core.middleware.registry import ToolRegistry\n"
    "REGISTRY = ToolRegistry.load({'a': 1}, defined_flags=(), enabled_flags=())\n"
)


def scan(root: Path) -> list[str]:
    return call_path_violations(modules_under(root), modules_under(root, ("edge",)))


def test_the_scratch_edge_that_goes_through_the_gate_is_clean(scratch: Path) -> None:
    _write(scratch, "edge/src/edge/app.py", "from benchhand_core.middleware import registry, behind\n")

    assert scan(scratch) == []


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("import benchhand_core.tools.search\n", "benchhand_core.tools.search"),
        ("from benchhand_core.tools import search\n", "benchhand_core.tools.search"),
        ("from benchhand_core import wiring\n", "benchhand_core.wiring"),
        ("import benchhand_core.tools\n", "benchhand_core.tools"),
        (
            "import importlib\nimportlib.import_module('benchhand_core.tools.search')\n",
            "benchhand_core.tools.search",
        ),
        (
            "from importlib import import_module\nimport_module('benchhand_core.wiring')\n",
            "benchhand_core.wiring",
        ),
        ("__import__('benchhand_core.tools.search')\n", "benchhand_core.tools.search"),
        ("import benchhand_core.bridge.child\n", "benchhand_core.bridge.child"),
        (
            "from importlib import import_module as load\nload('benchhand_core.wiring')\n",
            "benchhand_core.wiring",
        ),
        ("import importlib as il\nil.import_module('benchhand_core.wiring')\n", "benchhand_core.wiring"),
        (
            "import importlib\nimportlib.import_module('.wiring', package='benchhand_core')\n",
            "benchhand_core.wiring",
        ),
        (
            "from importlib import import_module\nimport_module('.wiring', 'benchhand_core')\n",
            "benchhand_core.wiring",
        ),
    ],
    ids=[
        "import",
        "from-import",
        "wiring",
        "package-root",
        "import_module",
        "bare-import_module",
        "__import__",
        "package-initializer",
        "aliased-import_module",
        "aliased-importlib",
        "relative-keyword-package",
        "relative-positional-package",
    ],
)
def test_a_scratch_edge_that_imports_a_tool_body_directly_fails(
    scratch: Path, source: str, target: str
) -> None:
    _write(scratch, "edge/src/edge/app.py", source)

    found = scan(scratch)

    if target.endswith("bridge.child"):  # the initializer Python runs first holds the body import
        assert found == ["edge.app reaches benchhand_core.tools.search (via benchhand_core.bridge)"]
    else:
        assert found == [f"edge.app reaches {target} (via edge.app)"]


@pytest.mark.parametrize(
    "source",
    [
        "class Docs:\n    def import_module(self, name): ...\nDocs().import_module('benchhand_core.wiring')\n",
        "def import_module(name): ...\nimport_module('benchhand_core.wiring')\n",
        "from other import import_module\nimport_module('benchhand_core.wiring')\n",
        "import importlib\nimportlib.import_module('.wiring')\n",
        "from other.registry import ToolRegistry\nToolRegistry.load({})\n",
        "from other import registry\nregistry.ToolRegistry.load({})\n",
        "class ToolRegistry:\n    @classmethod\n    def load(cls, bodies): ...\nToolRegistry.load({})\n",
    ],
    ids=[
        "method-named-import_module",
        "local-import_module",
        "foreign-import_module",
        "relative-without-package",
        "foreign-ToolRegistry",
        "foreign-qualified-ToolRegistry",
        "local-ToolRegistry",
    ],
)
def test_a_call_that_only_shares_a_spelling_is_not_flagged(scratch: Path, source: str) -> None:
    _write(scratch, "edge/src/edge/app.py", source)

    assert scan(scratch) == []


@pytest.mark.parametrize(
    "load",
    [
        "from benchhand_core.middleware.registry import ToolRegistry as R\nR.load({})\n",
        "from benchhand_core.middleware import registry\nregistry.ToolRegistry.load({})\n",
        "from benchhand_core.middleware.registry import ToolRegistry\nToolRegistry.load({})\n",
    ],
    ids=["aliased", "qualified", "plain"],
)
def test_an_edge_module_that_supplies_bodies_is_itself_a_tool_body_module(scratch: Path, load: str) -> None:
    _write(scratch, "edge/src/edge/app.py", load)

    assert scan(scratch) == ["edge.app reaches edge.app (via edge.app)"]


def test_a_tool_body_module_is_also_found_when_the_package_root_defines_it(scratch: Path) -> None:
    _write(scratch, "core/src/benchhand_core/tools/__init__.py", "def body(call): ...\n")
    _write(scratch, "edge/src/edge/app.py", "from benchhand_core import tools\n")

    assert scan(scratch) == ["edge.app reaches benchhand_core.tools (via edge.app)"]


def test_a_scratch_edge_that_reaches_a_tool_body_through_a_helper_fails(scratch: Path) -> None:
    _write(scratch, "edge/src/edge/app.py", "from . import helper\n")
    _write(scratch, "edge/src/edge/helper.py", "from benchhand_core.tools import search\n")

    assert scan(scratch) == [
        "edge.app reaches benchhand_core.tools.search (via edge.helper)",
        "edge.helper reaches benchhand_core.tools.search (via edge.helper)",
    ]


def test_an_exception_entry_lets_exactly_its_pair_through(
    scratch: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(scratch, "edge/src/edge/app.py", "import benchhand_core.tools.search\n")
    monkeypatch.setattr(f"{__name__}.EXCEPTIONS", frozenset({("edge.app", "benchhand_core.tools.search")}))

    assert scan(scratch) == []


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
