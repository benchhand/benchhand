# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The M1.2 behaviour inventory check: which test modules are in scope, what each one imports, and whether the table agrees.

The inventory table (`docs/migration/behaviour-inventory/`) gives every test module of the v8 migration one of
three dispositions, the record constitution VIII keeps of which reference behaviours were ported, are covered
elsewhere or were excluded with a reason. The check runs at the release scope freeze, not on every pull request:
`task inventory-check` (`python -m release_gate inventory`), and the release gate's `inventory-check` item for a tag
that covers rc.10 (bead bhn-ouate; the freeze is bhn-9yoet). It reports each way the table and the tree disagree as
a failing row, by code and module.
Nothing here imports a test module or the code it tests; it reads source text with `ast` and walks the files.
`docs/migration/v8-beads.toml` lists the beads a `port` row may name, apart from the table, so a row can't name a bead
that exists only because the table declares it.

What an import is. A test module imports a module when an `import` or `from ... import` statement of it, or of a
helper module it imports from the test tree (`job_support.py`), names that module, or names a symbol that the
package's `__init__.py` re-exports from it, or when a string constant in it is a dotted module path (a patch
target, `importlib.import_module("...")`). Only explicit edges count, as in import-linter's contracts: a package
initialiser that imports a deleted submodule does not make every user of the package a user of that submodule.

What a deletion is. A `[[deleted]]` entry names the modules a slice of M5.7 removes. A name outside the project's
packages (`yaml`) is an external package the slice drops; the entry's `import_roots` limit it to the test modules under
those folders, because the dev tooling that parses CI workflows keeps PyYAML. An `assets` entry names a file the slice
changes (`flags.json`): a test module whose text, or a helper's, names it depends on the slice. A row may also carry
`slice` for a dependency no scan sees, such as a subprocess or a docs page. An entry's `tests` names the test modules
that stay in scope until the slice settles them, for the same reason: the slice's work on them is no import or asset
a scan finds, so only the entry keeps their rows checked.

Where a row lives. The table is a folder of files so that pull requests that add rows for different test
subpackages change different files and don't conflict (bead bhn-z529o). A row's file is a function of its `path`,
`row_file`: `<owner>-<subpackage>.toml`, where the owner is the package (`benchhand-core`), the provider
(`providers-freecad`) or `tests` for the repo-level tests, and the subpackage is the first folder under `tests/`, or
`root` for a module directly in it. `packages/benchhand-core/tests/release/test_x.py` belongs in
`benchhand-core-release.toml`, and `tests/test_y.py` in `tests-root.toml`. `[[deleted]]` entries live in
`deleted.toml`. The check refuses a row in another file (`row.wrong_file`) and names the file to move it to.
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

REPO_ROOT = Path(__file__).resolve().parents[3]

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

# A provider's `host_tests/` run only in the qualification and heavy jobs, on a host that has the provider's engine.
# They are not behaviour-inventory modules, and no table file could hold a row for one (`row_file` needs `tests/`).
EXCLUDED_TEST_DIRS = frozenset({"host_tests"})


def _is_test_module(path: Path) -> bool:
    return path.suffix == ".py" and path.name.startswith("test_")


def _walk(root: Path) -> Iterator[Path]:
    """Every file under `root`, without hidden folders, virtual environments, caches and `host_tests/`."""
    if not root.is_dir():
        return
    for child in sorted(root.iterdir()):
        if child.name in SKIPPED_DIRS or child.name in EXCLUDED_TEST_DIRS or child.name.startswith("."):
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
    """What one file says about its imports: the source modules it uses and the test-tree helpers it pulls in.

    `externals` are the dotted names it imports from outside the project (`yaml`), and `text` is its source, which
    the asset check searches.
    """

    modules: frozenset[str]
    helpers: tuple[Path, ...]
    externals: frozenset[str] = frozenset()
    text: str = field(default="", compare=False, repr=False)


@dataclass(frozen=True)
class Resolver:
    """Turns the names a test file mentions into the source modules they mean, through re-exports and helpers."""

    repo: Path
    roots: tuple[Path, ...]
    helper_dirs: tuple[Path, ...]
    _reexports: dict[str, dict[str, str]] = field(default_factory=dict, compare=False, hash=False)
    _helpers: dict[tuple[Path, str], Path | None] = field(default_factory=dict, compare=False, hash=False)
    _files: dict[Path, FileFacts] = field(default_factory=dict, compare=False, hash=False)
    _folders: dict[Path, tuple[Path, ...]] = field(default_factory=dict, compare=False, hash=False)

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

    def is_tool(self, path: Path) -> bool:
        """Whether a helper sits in a folder of the pytest `pythonpath` (`tools/`), outside the test tree."""
        return any(folder in path.parents for folder in self.helper_dirs)

    def helper_file(self, importer: Path, dotted: str) -> Path | None:
        """The test-tree helper (`job_support.py`) a name means: found beside the importer, above it or on pythonpath.

        The longest part of the dotted name that is a file wins, so `jobs_smoke.run` finds `jobs_smoke/run.py`.
        """
        key = (importer.parent, dotted)
        if key not in self._helpers:
            self._helpers[key] = self._find_helper(importer, dotted.split("."))
        found = self._helpers[key]
        return None if found == importer else found

    def _search_folders(self, folder: Path) -> tuple[Path, ...]:
        """The folders a helper is looked for in from a folder: it and the folders above it up to the repo, then `pythonpath`."""
        if folder not in self._folders:
            above: list[Path] = []
            current = folder
            while self.repo == current or self.repo in current.parents:
                above.append(current)
                current = current.parent
            self._folders[folder] = (*above, *self.helper_dirs)
        return self._folders[folder]

    def _find_helper(self, importer: Path, parts: list[str]) -> Path | None:
        if parts[0] in PROJECT_PACKAGES:
            return None
        for folder in self._search_folders(importer.parent):
            if parts[0] not in _entries(folder):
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
        text = path.read_text(encoding="utf-8")
        names = mentioned_names(text, path)
        helpers = {h for n in names if (h := resolver.helper_file(path, n)) is not None}
        externals = {n for n in names if n.split(".")[0] not in PROJECT_PACKAGES}
        modules = frozenset(resolver.source_modules(names))
        cache[path] = FileFacts(modules, tuple(sorted(helpers)), frozenset(externals), text)
    return cache[path]


def closure(resolver: Resolver, path: Path) -> Iterator[tuple[Path, FileFacts]]:
    """A test file and every helper it imports from, each once, with its facts."""
    seen: set[Path] = set()
    pending = [path]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        facts = file_facts(resolver, current)
        yield current, facts
        pending.extend(facts.helpers)


# --- what M5.7 deletes --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Deletion:
    """One `[[deleted]]` entry: a slice of M5.7, the modules and assets it removes, and where a package import counts."""

    slice: str
    modules: tuple[str, ...]
    assets: tuple[str, ...] = ()
    import_roots: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()

    def covers(self, relative: str) -> bool:
        """Whether an import in this repo-relative file counts: in any file, or only in those under the named folders."""
        return not self.import_roots or any(relative.startswith(root + "/") for root in self.import_roots)


@dataclass(frozen=True, order=True)
class Hit:
    """A test module's dependence on a slice: what it imports or names, and the prefix or asset that ties it there."""

    slice: str
    subject: str
    via: str
    kind: str

    def describe(self) -> str:
        return (
            f"{self.subject} (under {self.via})"
            if self.kind == "import"
            else f"{self.subject} (asset of {self.slice})"
        )


class DeletionIndex:
    """The deletions of a table, looked up by a module name through its parents instead of a scan of every prefix."""

    def __init__(self, deletions: Iterable[Deletion]) -> None:
        self.deletions = tuple(deletions)
        self._by_prefix = {module: d for d in self.deletions for module in d.modules}
        self._assets = tuple((asset, d) for d in self.deletions for asset in d.assets)
        self._owners: dict[str, tuple[str, Deletion] | None] = {}

    def owner(self, module: str) -> tuple[str, Deletion] | None:
        """The deleted prefix that is the module or one of its parents, with its entry, or `None`."""
        if module not in self._owners:
            self._owners[module] = self._find(module)
        return self._owners[module]

    def _find(self, module: str) -> tuple[str, Deletion] | None:
        parts = module.split(".")
        for end in range(len(parts), 0, -1):
            prefix = ".".join(parts[:end])
            if prefix in self._by_prefix:
                return prefix, self._by_prefix[prefix]
        return None

    def hits(self, resolver: Resolver, relative: str) -> Iterator[Hit]:
        """Each dependence of a test module, through its helpers, on a deleted module or a changed asset.

        An import counts where the file that holds it is under the entry's `import_roots`: a generator under `tools/`
        that keeps PyYAML is not a use of it by the tests that run the generator. An asset counts only in the test
        module and in helpers of the test tree, not in the tools on `pythonpath`: a tool that reads the file changes
        with the slice, and the tests that run it don't.
        """
        for helper, facts in closure(resolver, resolver.repo / relative):
            where = helper.relative_to(resolver.repo).as_posix()
            for name in sorted(facts.modules | facts.externals):
                found = self.owner(name)
                if found is not None and found[1].covers(where):
                    yield Hit(found[1].slice, name, found[0], "import")
            if resolver.is_tool(helper):
                continue
            for asset, deletion in self._assets:
                if asset in facts.text:
                    yield Hit(deletion.slice, asset, asset, "asset")

    def touches(self, resolver: Resolver, relative: str) -> bool:
        """Whether the module depends on any deletion; stops at the first."""
        return next(self.hits(resolver, relative), None) is not None

    def hit_set(self, resolver: Resolver, relative: str) -> list[Hit]:
        return sorted(set(self.hits(resolver, relative)))


# --- the table and its check ----------------------------------------------------------------------------------------

TABLE_PATH = REPO_ROOT / "docs" / "migration" / "behaviour-inventory"
"""The table: a folder of `*.toml` files, `load_shards` reads them. `row_file` says which file holds a row."""
DELETED_FILE = "deleted.toml"
ROOT_SUBPACKAGE = "root"
BEADS_PATH = REPO_ROOT / "docs" / "migration" / "v8-beads.toml"
DISPOSITIONS = ("port", "retire", "keep")
ROW_KEYS = frozenset({"path", "disposition", "bead", "reason", "slice"})

# A bead a row may name is a milestone of design-v8.2 section 14 (`M2.7`, `M5.7e`) or a bead of the task ledger
# (`bhn-yxm1r.8`); a placeholder such as "number to follow" is neither.
BEAD_ID = re.compile(r"M\d+\.\d+[a-z]?|bhn-[a-z0-9]+(?:\.[a-z0-9]+)*")
LEDGER_ID = re.compile(r"bhn-[a-z0-9]+(?:\.[a-z0-9]+)*")


@dataclass(frozen=True, order=True)
class Problem:
    """One way the table and the tree disagree: a stable code, the module or entry it is about, and a detail."""

    code: str
    path: str
    detail: str = ""


def load_shards(folder: Path = TABLE_PATH) -> dict[str, dict[str, Any]]:
    """`file name -> parsed content` of each `*.toml` file of the table folder, in file-name order.

    The table is a folder, so a single file at this path is refused rather than read as a table that has no layout to
    check. Each file is parsed once; the coverage check and the placement check both read this result, so they can't
    see two different versions of the table. Any top-level key but `deleted` and `module` is refused, so a misplaced
    table is not dropped.
    """
    if not folder.is_dir():
        raise ValueError(f"{folder}: the behaviour inventory is a folder of *.toml files, not a file")
    shards: dict[str, dict[str, Any]] = {}
    for file in sorted(folder.glob("*.toml")):
        with file.open("rb") as handle:
            part = tomllib.load(handle)
        for key in part:
            if key not in ("deleted", "module"):
                raise ValueError(f"{file.name}: `{key}` is not a [[deleted]] or [[module]] table")
        shards[file.name] = part
    return shards


def merge_shards(shards: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The table the shards make together: their `[[deleted]]` entries and `[[module]]` rows, in file-name order."""
    merged: dict[str, list[Any]] = {"deleted": [], "module": []}
    for part in shards.values():
        for key, entries in part.items():
            merged[key].extend(entries)
    return merged


def row_file(path: str) -> str | None:
    """The name of the table file that holds the row for a test module, or `None` when the path has no `tests/` folder.

    The owner is the folder that holds `tests/`: `packages/benchhand-core` is `benchhand-core`, `providers/freecad` is
    `providers-freecad`, and a top-level `tests/` is `tests`. The subpackage is the first folder under `tests/`, or
    `root` for a module directly in it.
    """
    parts = path.split("/")
    if "tests" not in parts[:-1]:
        return None
    at = parts.index("tests")
    owner = [part for part in parts[:at] if part != "packages"] or ["tests"]
    below = parts[at + 1 :]
    subpackage = below[0] if len(below) > 1 else ROOT_SUBPACKAGE
    return f"{'-'.join(owner)}-{subpackage}.toml"


def layout_problems(shards: dict[str, dict[str, Any]]) -> list[Problem]:
    """Each row that sits in a file other than `row_file`, and each `[[deleted]]` entry outside `deleted.toml`.

    `shards` is `load_shards`: the merged table doesn't know which file a row came from.
    """
    problems: list[Problem] = []
    for name, part in shards.items():
        if name != DELETED_FILE and part.get("deleted"):
            problems.append(
                Problem("deleted.wrong_file", name, f"move its [[deleted]] entries to {DELETED_FILE}")
            )
        for row in part.get("module", []):
            path = str(row.get("path", "?"))
            want = row_file(path)
            if want is None:
                problems.append(
                    Problem("row.no_file", path, "a row's path needs a `tests/` folder to pick its file")
                )
            elif want != name:
                problems.append(Problem("row.wrong_file", path, f"in {name}; move it to {want}"))
    return sorted(problems)


def load_beads(path: Path = BEADS_PATH) -> dict[str, Any]:
    """The bead map: one TOML file."""
    with path.open("rb") as handle:
        return tomllib.load(handle)


def deletions(table: dict[str, Any]) -> list[Deletion]:
    """The `[[deleted]]` entries of the table."""
    return [
        Deletion(
            entry["slice"],
            tuple(entry["modules"]),
            tuple(entry.get("assets", ())),
            tuple(entry.get("import_roots", ())),
            tuple(entry.get("tests", ())),
        )
        for entry in table.get("deleted", [])
    ]


def derive_scope(repo: Path, resolver: Resolver, index: DeletionIndex) -> dict[str, str]:
    """`test module -> why it is in scope`: `path` for the folders M1.2 names, `imports` for a dependence on a deletion."""
    scope = {path: "path" for path in path_scope(repo)}
    for path in test_modules_under(repo, IMPORT_SCOPE_ROOTS):
        if path not in scope and index.touches(resolver, path):
            scope[path] = "imports"
    for deletion in index.deletions:
        for path in deletion.tests:
            scope.setdefault(path, f"slice {deletion.slice}")
    return scope


def explicit_slices(row: dict[str, Any]) -> list[str]:
    """The slices a row names itself, for a dependence no scan sees: a subprocess, a docs page."""
    named = row.get("slice", [])
    return [named] if isinstance(named, str) else list(named)


def _row_shape_problems(row: dict[str, Any], bead_ids: set[str], slices: set[str]) -> Iterator[Problem]:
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
    for name in explicit_slices(row):
        if name not in slices:
            yield Problem("row.bad_slice", path, name)


def _keep_problems(
    repo: Path, resolver: Resolver, index: DeletionIndex, row: dict[str, Any]
) -> Iterator[Problem]:
    """A keep row that imports a module M5.7 deletes: it tests code v8 does not leave alone.

    A keep row that only names an asset a slice changes (`flags.json`) stays a keep row: the slice edits its path.
    """
    path = row["path"]
    if row.get("disposition") != "keep" or not (repo / path).is_file():
        return
    hits = [hit for hit in index.hit_set(resolver, path) if hit.kind == "import"]
    if hits:
        yield Problem("keep.imports_deleted", path, "; ".join(hit.describe() for hit in hits))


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


def _bead_problems(beads: dict[str, Any]) -> Iterator[Problem]:
    entries = beads.get("bead", [])
    ids = [bead["id"] for bead in entries]
    for dup in sorted({i for i in ids if ids.count(i) > 1}):
        yield Problem("bead.duplicate", dup)
    for bead in entries:
        if not BEAD_ID.fullmatch(bead["id"]):
            yield Problem(
                "bead.bad_id", bead["id"], "a milestone such as M2.7 or a ledger id such as bhn-yxm1r.8"
            )
        ledger = bead.get("ledger")
        if ledger is not None and not LEDGER_ID.fullmatch(ledger):
            yield Problem("bead.bad_ledger", bead["id"], ledger)


def _deleted_problems(
    repo: Path, table: dict[str, Any], roots: list[Path], bead_ids: set[str]
) -> Iterator[Problem]:
    for entry in table.get("deleted", []):
        for module in entry["modules"]:
            external = module.split(".")[0] not in PROJECT_PACKAGES
            if not external and module_file(roots, module) is None:
                yield Problem("deleted.no_such_module", module, entry["slice"])
        for test in entry.get("tests", []):
            if not (repo / test).is_file():
                yield Problem("deleted.no_such_test", test, entry["slice"])
        if entry["slice"] not in bead_ids:
            yield Problem("bead.unknown", entry["slice"], "deleted entry")


def check_inventory(repo: Path, table: dict[str, Any], beads: dict[str, Any]) -> list[Problem]:
    """Every way the table disagrees with the tree under `repo`; an empty list means they agree.

    `beads` is the separate mapping of the beads a row may name (`v8-beads.toml`).
    """
    resolver = make_resolver(repo)
    index = DeletionIndex(deletions(table))
    rows = table.get("module", [])
    bead_ids = {bead["id"] for bead in beads.get("bead", [])}
    slices = {d.slice for d in index.deletions}
    scope = derive_scope(repo, resolver, index)
    problems = [*_bead_problems(beads), *_deleted_problems(repo, table, list(resolver.roots), bead_ids)]
    for row in rows:
        problems.extend(_row_shape_problems(row, bead_ids, slices))
        problems.extend(_keep_problems(repo, resolver, index, row))
    problems.extend(_coverage_problems(repo, rows, scope))
    return sorted(problems)


# --- the report -----------------------------------------------------------------------------------------------------


def report(repo: Path = REPO_ROOT) -> tuple[int, str]:
    """`(exit code, text)` of the check: 0 when the table agrees with the tree, 1 with one `FAIL` row per problem,
    2 when it can't tell (a table that isn't a folder, a table or bead file that doesn't load, or a table with no
    rows or a tree with no test module in scope), so that an empty input is never a pass."""
    try:
        shards = load_shards(repo / TABLE_PATH.relative_to(REPO_ROOT))
        table = merge_shards(shards)
        beads = load_beads(repo / BEADS_PATH.relative_to(REPO_ROOT))
        problems = sorted([*check_inventory(repo, table, beads), *layout_problems(shards)])
        scope = derive_scope(repo, make_resolver(repo), DeletionIndex(deletions(table)))
    except (OSError, ValueError, KeyError, SyntaxError) as err:
        return 2, f"inventory-check: incomplete: {type(err).__name__}: {err}"
    rows = table.get("module", [])
    if not rows or not scope:
        return 2, f"inventory-check: incomplete: {len(rows)} rows and {len(scope)} test modules in scope"
    lines = [f"FAIL {p.code} {p.path}" + (f" ({p.detail})" if p.detail else "") for p in problems]
    if problems:
        lines.append(f"inventory-check: {len(problems)} failing rows")
        return 1, "\n".join(lines)
    return 0, f"inventory-check: pass: {len(rows)} rows cover {len(scope)} test modules in scope"
