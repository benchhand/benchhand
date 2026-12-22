# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Static facts for the M1.2 behaviour inventory: which test modules are in scope, and what each one imports.

The inventory table (`docs/migration/behaviour-inventory.toml`) gives every test module of the v8 migration one of
three dispositions. `tests/test_behaviour_inventory.py` checks the table against what this module finds in the tree.
Nothing here imports a test module or the code it tests; it reads source text with `ast` and walks the files.

What an import is. A test module imports a module when an `import` or `from ... import` statement of it, or of a
helper module it imports from the test tree (`job_support.py`), names that module, or names a symbol that the
package's `__init__.py` re-exports from it, or when a string constant in it is a dotted module path (a patch
target, `importlib.import_module("...")`). Only explicit edges count, as in import-linter's contracts: a package
initialiser that imports a deleted submodule does not make every user of the package a user of that submodule.
"""

from __future__ import annotations

import ast
import re
import textwrap
import tomllib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

CORE_TESTS = "packages/benchhand-core/tests"

# The directories that hold the scope by path (design-v8.2 section 14, M1.2): every test module under these.
PATH_SCOPE_DIRS = (
    "tests",
    f"{CORE_TESTS}/storage",
    f"{CORE_TESTS}/record",
    f"{CORE_TESTS}/flow",
)

# The jobs tests sit in the core tests' top folder: there is no `KT/jobs/`.
JOBS_TEST_GLOBS = (
    f"{CORE_TESTS}/test_job_*.py",
    f"{CORE_TESTS}/test_supervisor_modes.py",
    f"{CORE_TESTS}/test_process_support.py",
)

# Where an import by import can lead to a test module outside the path scope.
IMPORT_SCOPE_ROOTS = ("packages", "providers")

SKIPPED_DIRS = frozenset({".venv", "node_modules", "__pycache__", "site-packages", "dist", "build"})


def _is_test_module(path: Path) -> bool:
    return path.suffix == ".py" and path.name.startswith("test_")


def _walk(root: Path) -> Iterator[Path]:
    """Every file under `root`, without hidden folders, virtual environments and caches."""
    if not root.is_dir():
        return
    for child in sorted(root.iterdir()):
        if child.name in SKIPPED_DIRS or child.name.startswith("."):
            continue
        if child.is_dir():
            yield from _walk(child)
        else:
            yield child


def test_modules_under(repo: Path, roots: Iterable[str]) -> list[str]:
    """Repo-relative POSIX paths of every `test_*.py` under the named folders."""
    found = [p for r in roots for p in _walk(repo / r) if _is_test_module(p)]
    return sorted({p.relative_to(repo).as_posix() for p in found})


def path_scope(repo: Path) -> list[str]:
    """The test modules the paths of M1.2 name: the four folders and the jobs tests."""
    modules = set(test_modules_under(repo, PATH_SCOPE_DIRS))
    for pattern in JOBS_TEST_GLOBS:
        modules.update(p.relative_to(repo).as_posix() for p in repo.glob(pattern))
    return sorted(modules)


# --- the tree of source modules -------------------------------------------------------------------------------------


def source_roots(repo: Path) -> list[Path]:
    """The folders that hold importable packages: `packages/*/src` and `providers/*/src`, else the provider itself."""
    roots = [p for p in sorted(repo.glob("packages/*/src")) if p.is_dir()]
    for provider in sorted(repo.glob("providers/*")):
        src = provider / "src"
        roots.append(src if src.is_dir() else provider)
    return roots


def module_file(roots: Iterable[Path], dotted: str) -> Path | None:
    """The source file of a dotted module name (`a/b.py` or `a/b/__init__.py`), or `None`."""
    return _module_file(tuple(roots), dotted)


@cache
def _module_file(roots: tuple[Path, ...], dotted: str) -> Path | None:
    rel = Path(*dotted.split("."))
    for root in roots:
        for candidate in (root / rel.with_suffix(".py"), root / rel / "__init__.py"):
            if candidate.is_file():
                return candidate
    return None


@cache
def _entries(folder: Path) -> frozenset[str]:
    """The names a folder holds: `x` for `x.py` and for a folder `x`."""
    if not folder.is_dir():
        return frozenset()
    return frozenset(c.stem if c.suffix == ".py" else c.name for c in folder.iterdir())


def _relative_base(path: Path, level: int, module: str | None) -> str | None:
    """The dotted name a relative import in a test file names, or `None` when the folder isn't a package."""
    parts: list[str] = []
    folder = path.parent
    while (folder / "__init__.py").is_file():
        parts.insert(0, folder.name)
        folder = folder.parent
    if level - 1 > len(parts):
        return None
    base = parts[: len(parts) - (level - 1)]
    return ".".join([*base, *([module] if module else [])])


def _relative_name(path: Path, node: ast.ImportFrom) -> str:
    return _relative_base(path, node.level, node.module) or ""


def _import_statements(tree: ast.AST) -> Iterator[ast.Import | ast.ImportFrom]:
    """Every `import` and `from` statement of a tree, found by descending into statement bodies only.

    An import is a statement, so the walk skips expressions, which hold most of a test file's nodes.
    """
    stack = [tree]
    while stack:
        node = stack.pop()
        for field_name in ("body", "orelse", "finalbody", "handlers", "cases"):
            children = getattr(node, field_name, None)
            if not isinstance(children, list):
                continue
            for child in children:
                if isinstance(child, ast.Import | ast.ImportFrom):
                    yield child
                else:
                    stack.append(child)


def _statement_names(node: ast.Import | ast.ImportFrom, path: Path) -> Iterator[str]:
    """Each dotted name an import statement can mean: the module, and the module with each name."""
    if isinstance(node, ast.Import):
        yield from (alias.name for alias in node.names)
        return
    module = _relative_name(path, node) if node.level else node.module or ""
    if module:
        yield module
        yield from (f"{module}.{alias.name}" for alias in node.names if alias.name != "*")


TRIPLE_QUOTED = re.compile(r"(\"\"\"|''')(.*?)\1", re.DOTALL)
IMPORT_LINE = re.compile(r"^\s*(?:from\s+\S+\s+import|import\s+\w)", re.MULTILINE)
QUOTED_PATH = re.compile(r"""["']((?:benchhand\w*)(?:\.\w+)+)(?::\w+)?["']""")


def _embedded_trees(source: str) -> Iterator[ast.AST]:
    """The trees of triple-quoted strings that are Python source with imports, such as a script a test runs."""
    for match in TRIPLE_QUOTED.finditer(source):
        text = textwrap.dedent(match.group(2))
        if IMPORT_LINE.search(text) is None:
            continue
        try:
            yield ast.parse(text)
        except SyntaxError:
            continue


def mentioned_names(source: str, path: Path) -> list[str]:
    """Every dotted name a file's import statements and quoted module paths can mean, embedded scripts included."""
    names = [
        n
        for node in _import_statements(ast.parse(source, filename=str(path)))
        for n in _statement_names(node, path)
    ]
    names.extend(QUOTED_PATH.findall(source))
    for embedded in _embedded_trees(source):
        names.extend(n for node in _import_statements(embedded) for n in _statement_names(node, path))
    return names


PROJECT_PACKAGES = frozenset(
    {
        "benchhand",
        "benchhand_core",
        "benchhand_contracts",
        "benchhand_provider",
        "benchhand_sdk",
        "benchhand_kernel",
        "benchhand_cad_app_freecad",
    }
)


@dataclass(frozen=True)
class FileFacts:
    """What one file says about its imports: the source modules it uses and the test-tree helpers it pulls in."""

    modules: frozenset[str]
    helpers: tuple[Path, ...]


@dataclass(frozen=True)
class Resolver:
    """Turns the names a test file mentions into the source modules they mean, through re-exports and helpers."""

    repo: Path
    roots: tuple[Path, ...]
    helper_dirs: tuple[Path, ...]
    _reexports: dict[str, dict[str, str]] = field(default_factory=dict, compare=False, hash=False)
    _helpers: dict[tuple[Path, str], Path | None] = field(default_factory=dict, compare=False, hash=False)
    _files: dict[Path, FileFacts] = field(default_factory=dict, compare=False, hash=False)

    def reexports(self, package: str) -> dict[str, str]:
        """`name -> dotted module` for every `from .sub import name` or `from pkg.sub import name` in an `__init__`."""
        if package in self._reexports:
            return self._reexports[package]
        table: dict[str, str] = {}
        init = module_file(self.roots, package)
        if init is not None and init.name == "__init__.py":
            tree = ast.parse(init.read_text(encoding="utf-8"))
            for node in ast.iter_child_nodes(tree):
                if isinstance(node, ast.ImportFrom):
                    source = _init_source(package, node)
                    table.update({a.asname or a.name: source for a in node.names})
        self._reexports[package] = table
        return table

    def origin(self, dotted: str) -> str:
        """The module that defines a name: a re-exported symbol resolves to its submodule, a module to itself."""
        if module_file(self.roots, dotted) is not None:
            return dotted
        package, _, name = dotted.rpartition(".")
        if not package:
            return dotted
        source = self.reexports(package).get(name)
        if source is None or source == dotted:
            return dotted
        return self.origin(f"{source}.{name}") if module_file(self.roots, f"{source}.{name}") else source

    def source_modules(self, names: Iterable[str]) -> set[str]:
        """The source modules among the names, each cut to its longest part that is a module and resolved."""
        found = set()
        for name in names:
            if name.split(".")[0] not in PROJECT_PACKAGES:
                continue
            parts = name.split(".")
            for end in range(len(parts), 0, -1):
                resolved = self.origin(".".join(parts[:end]))
                if module_file(self.roots, resolved) is not None:
                    found.add(resolved)
                    break
        return found

    def helper_file(self, importer: Path, dotted: str) -> Path | None:
        """The test-tree helper (`job_support.py`) a name means: found beside the importer, above it or on pythonpath.

        The longest part of the dotted name that is a file wins, so `jobs_smoke.run` finds `jobs_smoke/run.py`.
        """
        key = (importer.parent, dotted)
        if key not in self._helpers:
            self._helpers[key] = self._find_helper(importer, dotted.split("."))
        found = self._helpers[key]
        return None if found == importer else found

    def _find_helper(self, importer: Path, parts: list[str]) -> Path | None:
        if parts[0] in PROJECT_PACKAGES:
            return None
        for folder in (*importer.parents, *self.helper_dirs):
            if self.repo not in (folder, *folder.parents) or parts[0] not in _entries(folder):
                continue
            for end in range(len(parts), 0, -1):
                rel = Path(*parts[:end])
                for candidate in (folder / rel.with_suffix(".py"), folder / rel / "__init__.py"):
                    if candidate.is_file():
                        return candidate
        return None


def _init_source(package: str, node: ast.ImportFrom) -> str:
    """The dotted module a `from` statement of a package initialiser takes names from."""
    if node.level:
        return ".".join([package, *([node.module] if node.module else [])])
    return node.module or package


def pythonpath_dirs(repo: Path) -> tuple[Path, ...]:
    """The `pythonpath` entries of the pytest configuration: tools that tests import without installing them."""
    pyproject = repo / "pyproject.toml"
    if not pyproject.is_file():
        return ()
    config = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    entries = config.get("tool", {}).get("pytest", {}).get("ini_options", {}).get("pythonpath", [])
    return tuple(repo / entry for entry in entries)


def make_resolver(repo: Path = REPO_ROOT) -> Resolver:
    return Resolver(repo=repo, roots=tuple(source_roots(repo)), helper_dirs=pythonpath_dirs(repo))


def file_facts(resolver: Resolver, path: Path) -> FileFacts:
    """The facts of one file, read once."""
    cache = resolver._files
    if path not in cache:
        names = mentioned_names(path.read_text(encoding="utf-8"), path)
        helpers = {h for n in names if (h := resolver.helper_file(path, n)) is not None}
        cache[path] = FileFacts(frozenset(resolver.source_modules(names)), tuple(sorted(helpers)))
    return cache[path]


def imported_modules(resolver: Resolver, path: Path) -> set[str]:
    """Every source module a test file imports, through the helpers of the test tree it imports from."""
    seen: set[Path] = set()
    found: set[str] = set()
    pending = [path]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        facts = file_facts(resolver, current)
        found |= facts.modules
        pending.extend(facts.helpers)
    return found


def matches(module: str, prefixes: Iterable[str]) -> str | None:
    """The first prefix that is the module or one of its parents, or `None`."""
    for prefix in prefixes:
        if module == prefix or module.startswith(prefix + "."):
            return prefix
    return None


def deleted_imports(modules: Iterable[str], deleted: Iterable[str]) -> dict[str, str]:
    """`module -> the deleted prefix it falls under` for each module of the iterable that code M5.7 deletes."""
    prefixes = list(deleted)
    hits = {m: p for m in modules if (p := matches(m, prefixes)) is not None}
    return dict(sorted(hits.items()))


# --- the table and its check ----------------------------------------------------------------------------------------

TABLE_PATH = REPO_ROOT / "docs" / "migration" / "behaviour-inventory.toml"
DISPOSITIONS = ("port", "retire", "keep")
ROW_KEYS = frozenset({"path", "disposition", "bead", "reason"})


@dataclass(frozen=True, order=True)
class Problem:
    """One way the table and the tree disagree: a stable code, the module or entry it is about, and a detail."""

    code: str
    path: str
    detail: str = ""


def load_table(path: Path = TABLE_PATH) -> dict[str, Any]:
    with path.open("rb") as handle:
        return tomllib.load(handle)


def deleted_prefixes(table: dict[str, Any]) -> list[str]:
    """Every module prefix the table lists as deleted by an M5.7 slice."""
    return [m for entry in table.get("deleted", []) for m in entry["modules"]]


def derive_scope(repo: Path, resolver: Resolver, deleted: Iterable[str]) -> dict[str, str]:
    """`test module -> why it is in scope`: `path` for the folders M1.2 names, `imports` for an import of deleted code."""
    scope = {path: "path" for path in path_scope(repo)}
    prefixes = list(deleted)
    for path in test_modules_under(repo, IMPORT_SCOPE_ROOTS):
        if path not in scope and deleted_imports(imported_modules(resolver, repo / path), prefixes):
            scope[path] = "imports"
    return scope


def _row_shape_problems(row: dict[str, Any], bead_ids: set[str]) -> Iterator[Problem]:
    path = row.get("path", "?")
    for key in sorted(set(row) - ROW_KEYS):
        yield Problem("row.unknown_key", path, key)
    disposition, bead = row.get("disposition"), row.get("bead", "")
    if disposition not in DISPOSITIONS:
        yield Problem("row.bad_disposition", path, repr(disposition))
    reason = row.get("reason", "")
    if not reason.strip() or "\n" in reason:
        yield Problem("row.bad_reason", path, "a reason is one non-empty line")
    if disposition == "port" and not bead:
        yield Problem("port.no_bead", path)
    if disposition == "retire" and bead:
        yield Problem("retire.has_bead", path, bead)
    if bead and bead not in bead_ids:
        yield Problem("bead.unknown", path, bead)


def _keep_problems(
    repo: Path, resolver: Resolver, row: dict[str, Any], deleted: list[str]
) -> Iterator[Problem]:
    """A keep row that imports a module M5.7 deletes: the module tests code v8 does not leave alone."""
    path = row["path"]
    if row.get("disposition") != "keep" or not (repo / path).is_file():
        return
    hits = deleted_imports(imported_modules(resolver, repo / path), deleted)
    if hits:
        yield Problem(
            "keep.imports_deleted",
            path,
            "; ".join(f"{module} (under {prefix})" for module, prefix in hits.items()),
        )


def _coverage_problems(repo: Path, rows: list[dict[str, Any]], scope: dict[str, str]) -> Iterator[Problem]:
    seen: set[str] = set()
    for row in rows:
        path = row.get("path", "?")
        if path in seen:
            yield Problem("row.duplicate", path)
        seen.add(path)
    for path in sorted(set(scope) - seen):
        yield Problem("row.missing", path, scope[path])
    for path in sorted(seen - set(scope)):
        yield Problem("row.out_of_scope" if (repo / path).is_file() else "row.no_such_module", path)


def _registry_problems(table: dict[str, Any], repo: Path, roots: list[Path]) -> Iterator[Problem]:
    ids = [bead["id"] for bead in table.get("bead", [])]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        yield Problem("bead.duplicate", dup)
    for entry in table.get("deleted", []):
        for module in entry["modules"]:
            if module_file(roots, module) is None:
                yield Problem("deleted.no_such_module", module, entry["slice"])
        if entry["slice"] not in ids:
            yield Problem("bead.unknown", entry["slice"], "deleted entry")


def check_inventory(repo: Path, table: dict[str, Any]) -> list[Problem]:
    """Every way the table disagrees with the tree under `repo`; an empty list means they agree."""
    resolver = make_resolver(repo)
    deleted = deleted_prefixes(table)
    rows = table.get("module", [])
    bead_ids = {bead["id"] for bead in table.get("bead", [])}
    scope = derive_scope(repo, resolver, deleted)
    problems = list(_registry_problems(table, repo, list(resolver.roots)))
    for row in rows:
        problems.extend(_row_shape_problems(row, bead_ids))
        problems.extend(_keep_problems(repo, resolver, row, deleted))
    problems.extend(_coverage_problems(repo, rows, scope))
    return sorted(problems)
