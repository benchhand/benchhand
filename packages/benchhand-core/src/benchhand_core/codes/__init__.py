# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The registry of benchhand's finding codes (ADR-0017; bead bhn-67c).

`CODES` maps each registered code to its fixed one-line summary. The docs site renders its Reference page "Finding
codes" from it (`site/scripts/codes-reference.mjs`), and that build fails when `unregistered()` or `computed()` is
not empty. The registry holds the `flow.*` codes through the flow engine's own catalogue (`flow/findings.py`), and
every other code of the package in the area modules of this package (`codes/kernel.py`, `codes/store.py` and the
rest), each with its `CODES` and the `UNEMITTED` codes it holds. `AREAS` lists them, and the merge refuses a code
that two of them hold. A new code goes in its area's module, and a new area's module in `AREAS`.

A code is found where it is emitted, not by the shape of a string. The scan reads each module of the package with
`ast` and takes the value in each code position:

- the `code` argument of a call of `error`, `warning`, `info`, or of any function, method or class of the package
  that has a `code` parameter or field of text type (a call of a method counts by its name, on any object);
- a `code=` keyword, the default of a `code` parameter, a `code =` in a class body, and the value of a `"code"` key
  of a dict.

The provider host derives its codes from a protocol name (FR-065): `finding_code(name, infra=<bool>)` makes
`infra.provider.<name>` or `provider.<name>`, and its wrappers `host_failure(name, …)` (infra) and
`provider_failure(name, …)` take the name as their first argument. A literal, or a module-level name that holds one,
in that position stands for the code derived from it, so `provider.hook_missing` is registered like any other. A
name that is a parameter of the enclosing function passes on, like `code`, and is checked where the function is called.

A literal there is a code. So is a module-level name that holds one (`PATH_REFUSED = "storage.path_refused"`, in this
module or imported), and either branch of a choice between those. What passes on a code already set, `code` itself
as a parameter, `.code`, `["code"]` and `getattr(x, "code")`, adds none, because the code is checked where it is set.
Anything else is computed: an f-string, a table lookup, a call, a loop variable. `computed()` lists each one by file
and line, and the build fails on it: write the code as a literal where it is emitted. A string that stands in no
code position is never read, so a tool name or a limit name that looks like a code needs no listing, and a name in a
code position is a code and has to be registered or renamed.

A summary is what the code means, not the finding's message: a message names the file, the id or the value, and
can't be fixed text. An area module whose docstring says so has summaries that were written from the messages at
the emission sites, and no owner has reviewed them.
"""

from __future__ import annotations

import ast
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import ModuleType
from typing import NamedTuple

from benchhand_core.codes import (
    approval,
    assembly,
    bom,
    cache,
    cel,
    chain,
    check_registry,
    checks,
    cli,
    decisions,
    delete,
    doctor,
    drawing,
    envelope,
    evidence,
    explorations,
    freecad,
    guide,
    harness,
    ignores,
    impact,
    infra,
    jobs,
    kernel,
    migrate,
    named_save,
    other,
    part,
    profile,
    project,
    provider,
    recheck,
    record,
    record_rules,
    release,
    rules,
    save_checks,
    sealed_store,
    selection,
    serve,
    settings,
    setup,
    store,
    tool,
    topopt,
    verify,
    version_names,
    write,
)
from benchhand_core.flow import findings as flow_findings
from benchhand_core.providers.diagnostics import finding_code

__all__ = ["CODES", "UNEMITTED", "computed", "emissions", "main", "unregistered", "used_codes"]

AREAS: tuple[ModuleType, ...] = (
    checks,
    release,
    check_registry,
    cli,
    decisions,
    delete,
    migrate,
    part,
    profile,
    record,
    project,
    store,
    save_checks,
    version_names,
    named_save,
    write,
    other,
    approval,
    assembly,
    bom,
    sealed_store,
    cache,
    record_rules,
    cel,
    chain,
    doctor,
    envelope,
    evidence,
    explorations,
    freecad,
    guide,
    harness,
    ignores,
    impact,
    infra,
    jobs,
    drawing,
    kernel,
    recheck,
    rules,
    selection,
    serve,
    settings,
    provider,
    setup,
    tool,
    topopt,
    verify,
)
"""The area modules, each with its `CODES` and, where it has some, its `UNEMITTED` codes."""


def _merged(tables: Sequence[Mapping[str, str]]) -> dict[str, str]:
    """The tables as one, refusing a code that two of them hold."""
    merged: dict[str, str] = {}
    for table in tables:
        twice = sorted(merged.keys() & table.keys())
        if twice:
            raise ValueError(f"finding codes registered twice: {', '.join(twice)}")
        merged.update(table)
    return merged


_OWN: Mapping[str, str] = _merged([area.CODES for area in AREAS])

CODES: Mapping[str, str] = {**flow_findings.SUMMARIES, **_OWN}

# Registered codes with no emission site that names them. A constant of the chain's findings
# (`middleware/findings.py`) that spec 011 names, and nothing raises. The `provider.<name>` of a
# protocol error that arrives in a provider's reply: `provider_error_failure` takes the name from `data["code"]`, so
# no site names it. A code the kernel provider sets (`providers/kernel`, outside this package's scan), which reaches
# the host in a part's result, an inspection's output, a warning or a coverage reason; `test_codes.py` scans the
# provider for them. When one gets a site, take it out of its area's list.
UNEMITTED: frozenset[str] = frozenset(code for area in AREAS for code in getattr(area, "UNEMITTED", ()))


class Emission(NamedTuple):
    """One code position of a source file: where it is, and the code there, or None when the code is computed."""

    path: Path
    line: int
    code: str | None


# The wrappers that derive a finding code from a protocol name, with whether the code is `infra.provider.<name>`.
_DERIVING: Mapping[str, bool] = {"host_failure": True, "provider_failure": False}

# The functions that take a finding's code as their first argument, wherever a module gets them from.
_EMITTERS: Mapping[str, int] = {"error": 0, "warning": 0, "info": 0}


def _is_text(annotation: ast.expr | None) -> bool:
    """Whether an annotation allows text: a `code` that is `int`, such as an exit code, is no finding code."""
    return annotation is None or "str" in ast.unparse(annotation)


def _parameter_index(function: ast.FunctionDef | ast.AsyncFunctionDef) -> int | None:
    """Where a call passes the `code` parameter of a function, or None when it has none or it isn't text."""
    params = [*function.args.posonlyargs, *function.args.args]
    names = [arg.arg for arg in params]
    if "code" not in names or not _is_text(params[names.index("code")].annotation):
        return None
    return names.index("code") - (1 if names[0] in {"self", "cls"} else 0)


def _field_index(cls: ast.ClassDef) -> int | None:
    """Where a call passes the `code` field of a dataclass or named tuple, or None when it has none."""
    fields = [
        node for node in cls.body if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
    ]
    names = [node.target.id for node in fields if isinstance(node.target, ast.Name)]
    if "code" not in names or not _is_text(fields[names.index("code")].annotation):
        return None
    return names.index("code")


def _init_index(cls: ast.ClassDef) -> int | None:
    """Where a call passes the `code` parameter of a class's `__init__`, or None."""
    for member in cls.body:
        if isinstance(member, ast.FunctionDef) and member.name == "__init__":
            return _parameter_index(member)
    return None


def _positions(tree: ast.Module) -> dict[str, int]:
    """The functions and classes of a module that take a `code`, with where a call passes it."""
    found: dict[str, int] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            index = _parameter_index(node)
        elif isinstance(node, ast.ClassDef):
            index = _init_index(node)
            index = _field_index(node) if index is None else index
        else:
            continue
        if index is not None and index >= 0:
            found[node.name] = index
    return found


def _methods(tree: ast.Module) -> dict[str, int]:
    """The methods of a module's classes that take a `code`, with where a call passes it."""
    found: dict[str, int] = {}
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef):
            for member in cls.body:
                if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef):
                    index = _parameter_index(member)
                    if index is not None and index >= 0 and member.name != "__init__":
                        found[member.name] = index
    return found


def _defined(tree: ast.Module) -> set[str]:
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    }


def _constants(tree: ast.Module) -> dict[str, str]:
    """The module-level names that hold a string literal."""
    found: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            targets, value = node.targets, node.value.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.value, ast.Constant):
            targets, value = [node.target], node.value.value
        else:
            continue
        if isinstance(value, str):
            found.update({t.id: value for t in targets if isinstance(t, ast.Name)})
    return found


class _Module:
    """What one module can name: the constants and the code-taking functions it defines and imports, and the
    modules it imports."""

    def __init__(self, path: Path, dotted: str, tree: ast.Module) -> None:
        self.path = path
        self.dotted = dotted
        self.tree = tree
        self.constants = _constants(tree)
        self.positions = {name: index for name, index in _EMITTERS.items() if name not in _defined(tree)}
        self.positions.update(_positions(tree))
        self.modules: dict[str, _Module] = {}

    def _source(self, node: ast.ImportFrom) -> str:
        if node.level == 0:
            return node.module or ""
        package = self.dotted.split(".") if self.path.name == "__init__.py" else self.dotted.split(".")[:-1]
        base = package[: len(package) - (node.level - 1)]
        return ".".join([*base, *([node.module] if node.module else [])])

    def link(self, package: Mapping[str, _Module]) -> bool:
        """Take what the module's imports bring from the modules they name; whether that changed anything."""
        before = (len(self.constants), len(self.positions), len(self.modules))
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ImportFrom):
                self._take_from(node, package)
        return (len(self.constants), len(self.positions), len(self.modules)) != before

    def _take_from(self, node: ast.ImportFrom, package: Mapping[str, _Module]) -> None:
        source = self._source(node)
        for alias in node.names:
            name = alias.asname or alias.name
            if f"{source}.{alias.name}" in package:
                self.modules[name] = package[f"{source}.{alias.name}"]
            elif source in package:
                origin = package[source]
                if alias.name in origin.constants:
                    self.constants.setdefault(name, origin.constants[alias.name])
                if alias.name in origin.positions and name not in _defined(self.tree):
                    self.positions.setdefault(name, origin.positions[alias.name])


def _package(source: Path) -> dict[str, _Module]:
    """The modules of the `.py` files under `source`, except the registry's own, by dotted name, with their imports linked."""
    package: dict[str, _Module] = {}
    for path in sorted(source.rglob("*.py")):
        if path.parent == Path(__file__).parent:
            continue
        parts = [source.name, *path.relative_to(source).with_suffix("").parts]
        dotted = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        package[dotted] = _Module(path, dotted, tree)
    # An import brings what its source has taken in turn, so link until nothing changes.
    while any([module.link(package) for module in package.values()]):
        pass
    return package


def _assigned(function: ast.AST) -> list[ast.expr]:
    """The values a function assigns to a local named `code`."""
    return [
        node.value
        for node in ast.walk(function)
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "code" for t in node.targets)
    ]


def _parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    args = function.args
    return {arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)}


def _own_code(node: ast.expr) -> bool:
    """Whether an expression reads the `code` an object already has: `.code`, `["code"]` or `getattr(x, "code")`."""
    if isinstance(node, ast.Attribute):
        return node.attr == "code"
    if isinstance(node, ast.Subscript):
        return isinstance(node.slice, ast.Constant) and node.slice.value == "code"
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr":
        return len(node.args) > 1 and isinstance(node.args[1], ast.Constant) and node.args[1].value == "code"
    return False


class _Walker(ast.NodeVisitor):
    """Finds the code positions of one module."""

    def __init__(self, module: _Module, methods: Mapping[str, set[int]]) -> None:
        self.module = module
        self.methods = methods
        self.found: list[Emission] = []
        self.stack: list[ast.AST] = []

    def _codes(self, node: ast.expr) -> list[str | None]:
        """The codes an expression in a code position stands for, with None for each part that is computed. A
        literal, a module-level name or `module.NAME` that holds one, and a choice between those are explicit. A
        `code` parameter, and the `code` an object already has, pass on a code that is checked where it is set. A
        local `code` stands for what the function assigns it. No code (None) is none."""
        match node:
            case ast.Constant(value=str() as text):
                return [text]
            case ast.Constant(value=None):
                return []
            case ast.Call(
                func=ast.Name(id="finding_code"), args=[name], keywords=[ast.keyword("infra", infra)]
            ):
                return self._derived(name, infra)
            case ast.Name(id="code"):
                return self._local_codes()
            case _ if _own_code(node):
                return []
            case ast.Name(id=name) if name in self.module.constants:
                return [self.module.constants[name]]
            case ast.Attribute(value=ast.Name(id=base), attr=name) if name in self._constants_of(base):
                return [self._constants_of(base)[name]]
            case ast.IfExp():
                return self._codes(node.body) + self._codes(node.orelse)
            case ast.BoolOp():
                return [code for value in node.values for code in self._codes(value)]
            case _:
                return [None]

    def _derived(self, name: ast.expr, infra: ast.expr) -> list[str | None]:
        """The codes `finding_code(name, infra=infra)` stands for: none for a parameter of the enclosing function, which
        passes on a name checked where the function is called, and a computed one unless `infra` is a literal."""
        function = next(
            (n for n in reversed(self.stack) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)), None
        )
        if isinstance(name, ast.Name) and function is not None and name.id in _parameters(function):
            return []
        if not (isinstance(infra, ast.Constant) and isinstance(infra.value, bool)):
            return [None]
        return [None if code is None else finding_code(code, infra=infra.value) for code in self._codes(name)]

    def _constants_of(self, alias: str) -> Mapping[str, str]:
        module = self.module.modules.get(alias)
        return module.constants if module else {}

    def _local_codes(self) -> list[str | None]:
        function = next(
            (n for n in reversed(self.stack) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)), None
        )
        if function is None:
            return [None]
        if "code" in _parameters(function):
            return []
        assigned = _assigned(function)
        return [code for value in assigned for code in self._codes(value)] if assigned else [None]

    def _take(self, node: ast.expr) -> None:
        for code in self._codes(node):
            self.found.append(Emission(self.module.path, node.lineno, code))

    def _indexes(self, func: ast.expr) -> set[int]:
        """Where a call of `func` passes a code, when it calls a function, class or method that takes one."""
        if isinstance(func, ast.Name):
            index = self.module.positions.get(func.id)
            return set() if index is None else {index}
        if isinstance(func, ast.IfExp):
            return self._indexes(func.body) | self._indexes(func.orelse)
        if isinstance(func, ast.Attribute):
            module = self.module.modules.get(func.value.id) if isinstance(func.value, ast.Name) else None
            if module is not None:
                index = module.positions.get(func.attr)
                return set() if index is None else {index}
            # A method of any object: what a class of the package takes under that name.
            return set(self.methods.get(func.attr, ()))
        return set()

    def _in_class(self) -> bool:
        return bool(self.stack) and isinstance(self.stack[-1], ast.ClassDef)

    def visit(self, node: ast.AST) -> None:
        scoped = isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda)
        if isinstance(node, ast.Assign | ast.AnnAssign) and self._in_class():
            self._take_class_code(node)
        if scoped:
            self.stack.append(node)
        super().visit(node)
        if scoped:
            self.stack.pop()

    def _take_doctor_fact(self, node: ast.Call) -> None:
        """A `DoctorFact` named by the literal `"code"` holds a code as its value."""
        func = node.func
        if (func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)) != "DoctorFact":
            return
        named = {keyword.arg: keyword.value for keyword in node.keywords}
        for index, field in enumerate(("name", "value")):
            if field not in named and index < len(node.args):
                named[field] = node.args[index]
        name = named.get("name")
        if isinstance(name, ast.Constant) and name.value == "code" and "value" in named:
            self._take(named["value"])

    def _take_derived(self, node: ast.Call) -> None:
        """The first argument of `host_failure` or `provider_failure` is a name that a code derives from."""
        func = node.func
        if isinstance(func, ast.Name) and func.id in _DERIVING and node.args:
            infra = ast.Constant(value=_DERIVING[func.id])
            for code in self._derived(node.args[0], infra):
                self.found.append(Emission(self.module.path, node.lineno, code))

    def visit_Call(self, node: ast.Call) -> None:
        self._take_doctor_fact(node)
        self._take_derived(node)
        for keyword in node.keywords:
            if keyword.arg == "code":
                self._take(keyword.value)
        for index in sorted(self._indexes(node.func)):
            if index < len(node.args):
                self._take(node.args[index])
        self.generic_visit(node)

    def _take_defaults(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        """A default of a parameter named `code`."""
        args = node.args
        positional = [*args.posonlyargs, *args.args]
        pairs = [*zip(reversed(positional), reversed(args.defaults), strict=False)]
        pairs += [
            (arg, default) for arg, default in zip(args.kwonlyargs, args.kw_defaults, strict=True) if default
        ]
        for arg, default in pairs:
            if arg.arg == "code" and _is_text(arg.annotation):
                self._take(default)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._take_defaults(node)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._take_defaults(node)
        self.generic_visit(node)

    def _take_class_code(self, node: ast.Assign | ast.AnnAssign) -> None:
        """The value a class body gives its `code`."""
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if node.value is not None and any(isinstance(t, ast.Name) and t.id == "code" for t in targets):
            self._take(node.value)

    def visit_Dict(self, node: ast.Dict) -> None:
        for key, value in zip(node.keys, node.values, strict=True):
            if isinstance(key, ast.Constant) and key.value == "code":
                self._take(value)
        self.generic_visit(node)


def emissions(source: Path = Path(__file__).parent.parent) -> list[Emission]:
    """Every code position of the `.py` files under `source`, except this module's: the `code` argument of a call
    to `error`, `warning`, `info` or a function or class that takes a `code`, a `code=` keyword, a value assigned
    to `code` in a class body and a `"code"` key of a dict."""
    found: list[Emission] = []
    package = _package(source)
    methods: dict[str, set[int]] = {}
    for module in package.values():
        for name, index in _methods(module.tree).items():
            methods.setdefault(name, set()).add(index)
    for module in package.values():
        walker = _Walker(module, methods)
        walker.visit(module.tree)
        found.extend(walker.found)
    return found


def used_codes(source: Path = Path(__file__).parent.parent) -> set[str]:
    """Every code a `.py` file under `source` uses, except this module."""
    return {found.code for found in emissions(source) if found.code is not None}


def computed(source: Path = Path(__file__).parent.parent) -> list[str]:
    """Where a code position holds a computed value, as `file:line` below `source`, in file and line order."""
    places = sorted(
        (found.path.relative_to(source).as_posix(), found.line)
        for found in emissions(source)
        if found.code is None
    )
    return [f"{path}:{line}" for path, line in places]


def unregistered(source: Path = Path(__file__).parent.parent) -> list[str]:
    """The codes that `.py` files under `source` use and `CODES` doesn't hold, sorted: by default, this package."""
    return sorted(used_codes(source) - CODES.keys())


def main(argv: Sequence[str] = ()) -> None:
    """Print the registry, the unregistered codes and the computed code positions as JSON, for the docs site's
    generator. `--source DIR` scans DIR in place of this package, which the generator's own test uses."""
    args = list(argv)
    source = Path(args[args.index("--source") + 1]) if "--source" in args else Path(__file__).parent.parent
    report = {"codes": CODES, "unregistered": unregistered(source), "computed": computed(source)}
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main(sys.argv[1:])
