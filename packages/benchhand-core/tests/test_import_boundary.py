# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The import boundary (spec 010 FR-040, FR-041; research R21).

Importing every ``benchhand_core`` module, in a fresh interpreter, loads no CAD kernel, no FreeCAD, no built-in
provider's package, no part of ``benchhand_provider`` beyond the modules the host shares with it (framing, contract,
errors) and the conformance kit with its fake provider, and no module from a provider environment under the cache
root or the prebuilt folder. No ``benchhand_core`` source imports those names statically either, and
``benchhand_provider`` has no code that loads a provider into the calling process.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

import benchhand_core
import benchhand_provider
import pytest
from benchhand_core.providers import builtin
from benchhand_core.providers.environments.store import (
    CACHE_DIR_VARIABLE,
    PREBUILT_VARIABLE,
    cache_root,
    environments_folder,
    prebuilt_root,
)
from benchhand_core.providers.manifests import MANIFEST_FILE, load_manifest

KERNEL = "a CAD kernel or FreeCAD"
BUILTIN = "a built-in provider's package"
RUNTIME = "the provider runtime, not a module the host shares"
ENVIRONMENT = "loaded from a provider environment"

KERNELS_AND_FREECAD = ("OCP", "build123d", "cadquery", "FreeCAD", "FreeCADGui", "Part", "gmsh")
HOST_SHARED_PROVIDER_MODULES = frozenset(
    {
        "benchhand_provider",
        "benchhand_provider.contract",
        "benchhand_provider.framing",
        "benchhand_provider.errors",
    }
)
CONFORMANCE_KIT = "benchhand_provider.conformance"

PROBE = """
import importlib, json, pkgutil, sys
import benchhand_core
import benchhand_core.freecad
FREECAD = "freecad:"
benchhand_core.__path__.extend(a for a in sys.argv[1:] if not a.startswith(FREECAD))
benchhand_core.freecad.__path__.extend(a[len(FREECAD):] for a in sys.argv[1:] if a.startswith(FREECAD))
def reraise(name):
    raise
for info in pkgutil.walk_packages(benchhand_core.__path__, "benchhand_core.", onerror=reraise):
    importlib.import_module(info.name)
loaded = {}
for name, module in list(sys.modules.items()):
    paths = [getattr(module, "__file__", None), *(getattr(module, "__path__", None) or [])]
    loaded[name] = [str(path) for path in paths if path]
print(json.dumps(loaded))
"""
"""Imports every ``benchhand_core`` module, with any folders in ``argv`` added to the package's path (those that
start with ``freecad:``, to ``benchhand_core.freecad``'s), and prints each loaded module's name with the files and
folders it came from. An import that fails ends the probe."""


WORKSPACE_PROVIDER_MANIFESTS = Path(__file__).resolve().parents[3] / "providers" / "kernel" / "manifests"
"""The manifests of the kernel providers, kernel-cadquery and kernel-build123d (spec 016, FR-006). Their package,
benchhand-kernel, is a workspace member, so the workspace environment has it: the core must never import it."""


def command_modules(command: list[str]) -> set[str]:
    """The top-level module a command starts with ``-m``, and each one a ``-c`` program imports: a FreeCAD provider
    starts as ``freecadcmd -c "import benchhand_cad_app_freecad; ..."``."""
    modules: set[str] = set()
    if "-m" in command[:-1]:
        modules.add(command[command.index("-m") + 1].partition(".")[0])
    if "-c" in command[:-1]:
        for node in ast.walk(ast.parse(command[command.index("-c") + 1])):
            if isinstance(node, ast.Import):
                modules.update(alias.name.partition(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                modules.add(node.module.partition(".")[0])
    return modules


def manifest_modules(manifests: Iterable[Path]) -> set[str]:
    """The top-level module each manifest in ``manifests`` starts with ``python -m``, or imports with ``-c``."""
    modules: set[str] = set()
    for manifest in manifests:
        modules |= command_modules(list(load_manifest(manifest).command))
    return modules


def builtin_provider_modules(root: Path) -> set[str]:
    """The top-level module each built-in manifest under ``root`` starts with ``python -m``."""
    return manifest_modules(sorted(root.glob(f"*/{MANIFEST_FILE}")))


def workspace_provider_modules() -> set[str]:
    """The top-level module each kernel provider's manifest starts with ``python -m``."""
    return manifest_modules(sorted(WORKSPACE_PROVIDER_MANIFESTS.glob("*.toml")))


def forbidden_tops(builtin_root: Path) -> dict[str, str]:
    return {
        **dict.fromkeys(builtin_provider_modules(builtin_root), BUILTIN),
        **dict.fromkeys(workspace_provider_modules(), BUILTIN),
        **dict.fromkeys(KERNELS_AND_FREECAD, KERNEL),
    }


def name_violation(name: str, forbidden: Mapping[str, str]) -> str | None:
    top = name.partition(".")[0]
    if top in forbidden:
        return f"{name}: {forbidden[top]}"
    in_kit = name == CONFORMANCE_KIT or name.startswith(f"{CONFORMANCE_KIT}.")
    if top == "benchhand_provider" and name not in HOST_SHARED_PROVIDER_MODULES and not in_kit:
        return f"{name}: {RUNTIME}"
    return None


def environment_roots(environ: Mapping[str, str]) -> list[Path]:
    prebuilt = prebuilt_root(environ)
    roots = [environments_folder(cache_root(environ)), *([prebuilt] if prebuilt is not None else [])]
    return [root.resolve() for root in roots]


def loaded_violations(
    loaded: Mapping[str, Iterable[str]], forbidden: Mapping[str, str], roots: Iterable[Path]
) -> list[str]:
    """Each loaded module the boundary forbids, by its name or by where it came from."""
    found: list[str] = []
    for name, paths in sorted(loaded.items()):
        problem = name_violation(name, forbidden)
        if problem is None and any(
            Path(path).resolve().is_relative_to(root) for path in paths for root in roots
        ):
            problem = f"{name}: {ENVIRONMENT}"
        if problem is not None:
            found.append(problem)
    return found


def static_violations(source: str, forbidden: Mapping[str, str]) -> list[str]:
    """Each absolute import in ``source`` the boundary forbids. A name imported from the ``benchhand_provider``
    package counts as its submodule, so ``from benchhand_provider import Provider`` is refused."""
    names: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "benchhand_provider":
            names += [f"benchhand_provider.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.append(node.module)
    return [problem for name in names if (problem := name_violation(name, forbidden)) is not None]


def import_core(environ: Mapping[str, str], *extra_core_folders: Path | str) -> dict[str, list[str]]:
    done = subprocess.run(
        [sys.executable, "-c", PROBE, *map(str, extra_core_folders)],
        env=dict(environ),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def core_sources() -> list[Path]:
    return sorted(Path(benchhand_core.__file__).parent.rglob("*.py"))


def test_benchhand_kernel_is_in_the_forbidden_set_as_the_kernel_manifests_module() -> None:
    assert workspace_provider_modules() == {"benchhand_kernel"}
    forbidden = forbidden_tops(Path(builtin.__file__).parent)
    assert forbidden["benchhand_kernel"] == BUILTIN
    assert static_violations("from benchhand_kernel import __version__", forbidden) == [
        "benchhand_kernel: a built-in provider's package"
    ]


def test_benchhand_cad_app_freecad_is_in_the_forbidden_set_as_the_builtin_manifests_module() -> None:
    """FR-034: the FreeCAD provider's package is named by the shipped manifest's ``-c`` program, so no core module
    may import it."""
    root = Path(builtin.__file__).parent
    assert builtin_provider_modules(root) == {"benchhand_cad_app_freecad"}
    forbidden = forbidden_tops(root)
    assert forbidden["benchhand_cad_app_freecad"] == BUILTIN
    assert static_violations("from benchhand_cad_app_freecad import main", forbidden) == [
        "benchhand_cad_app_freecad: a built-in provider's package"
    ]
    assert static_violations("import benchhand_cad_app_freecad.provider", forbidden) == [
        "benchhand_cad_app_freecad.provider: a built-in provider's package"
    ]


def test_a_core_module_that_imports_benchhand_cad_app_freecad_fails_the_boundary(tmp_path: Path) -> None:
    site = tmp_path / "site"
    stand_in(site, "benchhand_cad_app_freecad")
    environ = {**os.environ, "PYTHONPATH": str(site)}
    extra = core_module_importing(tmp_path, "import benchhand_cad_app_freecad")
    loaded = import_core(environ, extra)
    assert "benchhand_core._boundary_probe" in loaded
    forbidden = forbidden_tops(Path(builtin.__file__).parent)
    assert loaded_violations(loaded, forbidden, environment_roots(environ)) == [
        "benchhand_cad_app_freecad: a built-in provider's package"
    ]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (["python", "-m", "pkg.sub"], {"pkg"}),
        (["freecadcmd", "-c", "import a.b; from c import d; from . import e"], {"a", "c"}),
        (["python", "provider.py"], set()),
    ],
)
def test_the_manifest_module_scan_reads_dash_m_and_the_imports_of_dash_c(
    command: list[str], expected: set[str]
) -> None:
    assert command_modules(command) == expected


def test_importing_every_core_module_loads_no_kernel_freecad_provider_or_environment_module() -> None:
    environ = dict(os.environ)
    loaded = import_core(environ)
    assert "benchhand_core.providers.connection" in loaded
    roots = environment_roots(environ)
    assert loaded_violations(loaded, forbidden_tops(Path(builtin.__file__).parent), roots) == []


def test_no_core_source_imports_a_kernel_freecad_or_provider_runtime_module() -> None:
    forbidden = forbidden_tops(Path(builtin.__file__).parent)
    found = {
        str(path): static_violations(path.read_text(encoding="utf-8"), forbidden) for path in core_sources()
    }
    assert len(found) > 200
    assert {path: problems for path, problems in found.items() if problems} == {}


def test_the_scans_cover_benchhand_core_freecad() -> None:
    """FR-034: the lookup, host and findings modules of ``benchhand_core.freecad`` are among the scanned sources."""
    scanned = {path.name for path in core_sources() if path.parent.name == "freecad"}
    assert {"host.py", "lookup.py", "findings.py", "versions.py"} <= scanned


def test_a_freecad_module_that_imports_freecad_fails_the_boundary(tmp_path: Path) -> None:
    site = tmp_path / "site"
    stand_in(site, "FreeCAD")
    folder = tmp_path / "freecad-extra"
    folder.mkdir()
    (folder / "_boundary_probe.py").write_text("import FreeCAD\n", encoding="utf-8")
    environ = {**os.environ, "PYTHONPATH": str(site)}
    loaded = import_core(environ, f"freecad:{folder}")
    assert "benchhand_core.freecad._boundary_probe" in loaded
    forbidden = forbidden_tops(Path(builtin.__file__).parent)
    assert loaded_violations(loaded, forbidden, environment_roots(environ)) == [
        "FreeCAD: a CAD kernel or FreeCAD"
    ]
    assert static_violations("import FreeCAD\n", forbidden) == ["FreeCAD: a CAD kernel or FreeCAD"]


def stand_in(folder: Path, name: str) -> None:
    """A module named ``name`` under ``folder`` that imports nothing."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.py").write_text('"""A stand-in."""\n', encoding="utf-8")


def core_module_importing(tmp_path: Path, statement: str) -> Path:
    """A folder that, added to ``benchhand_core``'s path, holds the core module ``benchhand_core._boundary_probe``,
    whose import runs ``statement``."""
    folder = tmp_path / "core-extra"
    folder.mkdir()
    (folder / "_boundary_probe.py").write_text(f"{statement}\n", encoding="utf-8")
    return folder


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        ("import OCP", ["OCP: a CAD kernel or FreeCAD"]),
        ("import build123d", ["build123d: a CAD kernel or FreeCAD"]),
        ("import cadquery", ["cadquery: a CAD kernel or FreeCAD"]),
        ("import FreeCAD", ["FreeCAD: a CAD kernel or FreeCAD"]),
        ("import gmsh", ["gmsh: a CAD kernel or FreeCAD"]),
        ("import env_stand_in", ["env_stand_in: loaded from a provider environment"]),
        ("import prebuilt_stand_in", ["prebuilt_stand_in: loaded from a provider environment"]),
        ("import benchhand_kernel_stand_in", ["benchhand_kernel_stand_in: a built-in provider's package"]),
        ("import benchhand_kernel", ["benchhand_kernel: a built-in provider's package"]),
        (
            "from benchhand_provider import Provider",
            [
                "benchhand_provider.cli: the provider runtime, not a module the host shares",
                "benchhand_provider.context: the provider runtime, not a module the host shares",
                "benchhand_provider.digest: the provider runtime, not a module the host shares",
                "benchhand_provider.provider: the provider runtime, not a module the host shares",
            ],
        ),
    ],
)
def test_a_core_module_that_imports_a_forbidden_module_fails_the_boundary(
    tmp_path: Path, statement: str, expected: list[str]
) -> None:
    site = tmp_path / "site"
    for name in ("OCP", "build123d", "cadquery", "FreeCAD", "gmsh", "benchhand_kernel_stand_in"):
        stand_in(site, name)
    cache, prebuilt = tmp_path / "cache", tmp_path / "prebuilt"
    stand_in(environments_folder(cache) / "0123abcd" / "site-packages", "env_stand_in")
    stand_in(prebuilt / "4567cdef" / "site-packages", "prebuilt_stand_in")
    builtin_root = tmp_path / "builtin"
    (builtin_root / "kernel-stand-in").mkdir(parents=True)
    (builtin_root / "kernel-stand-in" / MANIFEST_FILE).write_text(
        "\n".join(
            [
                'name = "kernel-stand-in"',
                'version = "1.0.0"',
                'kinds = ["kernel"]',
                'command = ["python", "-m", "benchhand_kernel_stand_in.main"]',
                "[protocol]\nmin = 1\nmax = 1",
                '[[hooks]]\nkind = "kernel"\nid = "build"',
                '[environment]\nkind = "system"',
                "[needs]\nfreecad = false\nchromium = false\nnetwork = false",
            ]
        ),
        encoding="utf-8",
    )
    environ = {
        **os.environ,
        CACHE_DIR_VARIABLE: str(cache),
        PREBUILT_VARIABLE: str(prebuilt),
        "PYTHONPATH": os.pathsep.join(
            [
                str(site),
                str(environments_folder(cache) / "0123abcd" / "site-packages"),
                str(prebuilt / "4567cdef" / "site-packages"),
            ]
        ),
    }
    loaded = import_core(environ, core_module_importing(tmp_path, statement))
    assert "benchhand_core._boundary_probe" in loaded
    assert loaded_violations(loaded, forbidden_tops(builtin_root), environment_roots(environ)) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import OCP.TopoDS", ["OCP.TopoDS: a CAD kernel or FreeCAD"]),
        ("from build123d import Box", ["build123d: a CAD kernel or FreeCAD"]),
        ("import FreeCADGui", ["FreeCADGui: a CAD kernel or FreeCAD"]),
        ("from Part import Shape", ["Part: a CAD kernel or FreeCAD"]),
        ("def f():\n    import cadquery", ["cadquery: a CAD kernel or FreeCAD"]),
        (
            "from benchhand_provider import Provider",
            ["benchhand_provider.Provider: the provider runtime, not a module the host shares"],
        ),
        (
            "from benchhand_provider.provider import claim_stdout",
            ["benchhand_provider.provider: the provider runtime, not a module the host shares"],
        ),
        ("from benchhand_provider import contract, framing\nimport benchhand_provider.errors", []),
        ("from benchhand_provider.conformance import fake_provider", []),
        ("from .OCP import x", []),
    ],
)
def test_the_static_scan_refuses_a_kernel_freecad_or_provider_runtime_import(
    source: str, expected: list[str]
) -> None:
    assert static_violations(source, dict.fromkeys(KERNELS_AND_FREECAD, KERNEL)) == expected


LOADING_CALLS = frozenset(
    {
        "import_module",
        "__import__",
        "exec",
        "eval",
        "run_module",
        "run_path",
        "spec_from_file_location",
        "spec_from_loader",
        "module_from_spec",
        "exec_module",
        "load_module",
    }
)
LOADING_MODULES = frozenset({"runpy", "importlib.util", "importlib.machinery", "zipimport"})


def called_name(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    return func.attr if isinstance(func, ast.Attribute) else ""


def loading_sites(source: str) -> list[str]:
    """The calls and imports in ``source`` that could load code into the running process."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            found += [name] if (name := called_name(node)) in LOADING_CALLS else []
        elif isinstance(node, ast.Import):
            found += [alias.name for alias in node.names if alias.name in LOADING_MODULES]
        elif isinstance(node, ast.ImportFrom) and node.module in LOADING_MODULES | {"importlib"}:
            found += [f"{node.module}.{alias.name}" for alias in node.names]
    return found


def test_benchhand_provider_has_no_code_that_loads_a_provider_in_process() -> None:
    package = Path(benchhand_provider.__file__).parent
    sources = sorted(package.rglob("*.py"))
    found = {
        path.relative_to(package).as_posix(): sites
        for path in sources
        if (sites := loading_sites(path.read_text(encoding="utf-8")))
    }
    assert len(sources) > 10
    # The one dynamic import is the package's lazy attribute lookup, which loads only its own submodules.
    assert found == {"__init__.py": ["import_module"]}
    for name in benchhand_provider.__all__:
        value = getattr(benchhand_provider, name)
        # A constant such as AT_EXIT_SECONDS has no __module__; its lazy-import entry names where it comes from.
        owner = getattr(value, "__module__", None) or "benchhand_provider" + benchhand_provider._FROM[name]
        assert owner.startswith(("benchhand_provider.", "benchhand_contracts.")), (name, owner)
    with pytest.raises(AttributeError):
        _ = benchhand_provider.load_provider


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import runpy", ["runpy"]),
        ("from importlib import import_module", ["importlib.import_module"]),
        ("importlib.util.spec_from_file_location('p', path)", ["spec_from_file_location"]),
        ("exec(code)", ["exec"]),
        ("import json\njson.loads(text)", []),
    ],
)
def test_the_loading_scan_finds_each_way_to_load_code(source: str, expected: list[str]) -> None:
    assert loading_sites(source) == expected


# ------------------------------------------------------------------ the chain-only call path (spec 010, FR-070)

MIDDLEWARE = "benchhand_core.middleware"
STEP_MODULES = frozenset(
    {
        "audit",
        "bounding",
        "build",
        "cache",
        "chain",
        "dispatch",
        "finaliser",
        "parse",
        "policy",
        "telemetry",
        "validation",
    }
)
"""The ``benchhand_core.middleware`` modules that hold a step of the chain or build the chain. The modules that
hold only shapes a provider module uses, such as ``provenance.RegisteredProvider`` and ``containment.NamedRoot``,
are not here."""
STEP_NAMES = frozenset(
    {
        "AuditStep",
        "Cache",
        "CacheStep",
        "Chain",
        "ChainResultFinaliser",
        "ContractValidation",
        "PolicyStep",
        "ProvenanceStep",
        "Step",
        "Telemetry",
        "TelemetryStep",
        "ValidationStep",
        "build_chain",
        "parse_arguments",
    }
)
SRC = Path(__file__).resolve().parents[2]
PROVIDERS_FOLDER = Path(benchhand_core.__file__).parent / "providers"
PROVIDER_COMMANDS = SRC / "benchhand" / "src" / "benchhand" / "provider_commands.py"
"""The mount of the providers' subcommands, which lies in the ``benchhand`` package."""


def step_imports(source: str, package: str | None = None) -> list[str]:
    """Each import in ``source`` of a middleware step: a step module, or a step's name from any middleware module.
    ``package`` is the package of the module ``source`` is, which a relative import is resolved against; a relative
    import in a source with none fails the scan, so it is never skipped."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names if _step_module(alias.name)]
        elif isinstance(node, ast.ImportFrom):
            module = _absolute(node, package)
            if not (module == MIDDLEWARE or module.startswith(f"{MIDDLEWARE}.")):
                continue
            found += [f"{module}.{alias.name}" for alias in node.names if _step_name(module, alias.name)]
    return found


def _absolute(node: ast.ImportFrom, package: str | None) -> str:
    """The module ``node`` imports from, a relative import resolved against ``package``."""
    if node.level == 0:
        return node.module or ""
    if package is None:
        raise ValueError("a relative import needs the package of its module")
    return importlib.util.resolve_name("." * node.level + (node.module or ""), package)


def package_of(path: Path) -> str:
    """The package that the module at ``path``, a source under ``src/``, belongs to: the package itself for its
    ``__init__.py``, its parent's for any other module."""
    parts = path.relative_to(SRC).parts
    names = [*parts[parts.index("src") + 1 :]]
    return ".".join(names[:-1])


def scan_step_imports(sources: Iterable[Path]) -> dict[str, list[str]]:
    """The step imports of each of ``sources``, by its path under the packages folder, so two files with one name,
    such as two packages' ``__init__.py``, are each kept."""
    return {
        path.relative_to(SRC).as_posix(): step_imports(path.read_text(encoding="utf-8"), package_of(path))
        for path in sources
    }


def _step_module(name: str) -> bool:
    parts = name.split(".")
    return name.startswith(f"{MIDDLEWARE}.") and parts[2] in STEP_MODULES


def _step_name(module: str, name: str) -> bool:
    return name in STEP_NAMES or _step_module(f"{module}.{name}") or module == f"{MIDDLEWARE}.{name}"


def provider_sources() -> list[Path]:
    return sorted(PROVIDERS_FOLDER.rglob("*.py"))


def test_acceptance_no_provider_module_and_not_the_mount_imports_a_middleware_step() -> None:
    sources = [*provider_sources(), PROVIDER_COMMANDS]
    assert len(sources) > 20
    assert PROVIDER_COMMANDS.is_file()
    found = scan_step_imports(sources)
    assert len(found) == len(sources)  # each file, a package's __init__.py among others, is kept on its own
    assert {name: imports for name, imports in found.items() if imports} == {}


def test_acceptance_the_scan_keeps_a_step_import_in_a_package_initializer_another_initializer_shares_a_name_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.modules[__name__], "SRC", tmp_path)
    providers = tmp_path / "benchhand-core" / "src" / "benchhand_core" / "providers"
    (providers / "environments").mkdir(parents=True)
    (providers / "__init__.py").write_text("from ..middleware import chain\n")
    (providers / "environments" / "__init__.py").write_text("")
    sources = [providers / "__init__.py", providers / "environments" / "__init__.py"]

    found = scan_step_imports(sources)

    assert found == {
        "benchhand-core/src/benchhand_core/providers/__init__.py": ["benchhand_core.middleware.chain"],
        "benchhand-core/src/benchhand_core/providers/environments/__init__.py": [],
    }


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "from benchhand_core.middleware.audit import AuditStep",
            ["benchhand_core.middleware.audit.AuditStep"],
        ),
        ("import benchhand_core.middleware.provenance_step_stand_in", []),
        ("import benchhand_core.middleware.policy", ["benchhand_core.middleware.policy"]),
        (
            "from benchhand_core.middleware import ProvenanceStep",
            ["benchhand_core.middleware.ProvenanceStep"],
        ),
        ("from benchhand_core.middleware import chain", ["benchhand_core.middleware.chain"]),
        (
            "from benchhand_core.middleware.chain import ToolBody",
            ["benchhand_core.middleware.chain.ToolBody"],
        ),
        ("from benchhand_core.middleware.step import Step", ["benchhand_core.middleware.step.Step"]),
        ("from benchhand_core.middleware.provenance import RegisteredProvider", []),
        ("from benchhand_core.middleware.containment import NamedRoot", []),
        ("from benchhand_core.middleware import Surface", []),
    ],
)
def test_acceptance_the_step_scan_refuses_each_way_to_import_a_middleware_step(
    source: str, expected: list[str]
) -> None:
    assert step_imports(source) == expected


@pytest.mark.parametrize(
    ("source", "package", "expected"),
    [
        (
            "from ..middleware.audit import AuditStep",
            "benchhand_core.providers",
            ["benchhand_core.middleware.audit.AuditStep"],
        ),
        ("from ..middleware import chain", "benchhand_core.providers", ["benchhand_core.middleware.chain"]),
        (
            "from ...middleware import ProvenanceStep",
            "benchhand_core.providers.environments",
            ["benchhand_core.middleware.ProvenanceStep"],
        ),
        (
            "from .chain import ToolBody",
            "benchhand_core.middleware",
            ["benchhand_core.middleware.chain.ToolBody"],
        ),
        ("from ..middleware.containment import NamedRoot", "benchhand_core.providers", []),
        ("from . import discovery", "benchhand_core.providers", []),
    ],
)
def test_acceptance_the_step_scan_resolves_a_relative_import_against_its_package(
    source: str, package: str, expected: list[str]
) -> None:
    assert step_imports(source, package) == expected


def test_acceptance_the_step_scan_fails_on_a_relative_import_it_cant_resolve() -> None:
    with pytest.raises(ValueError, match="relative import"):
        step_imports("from ..middleware import chain")


def test_acceptance_the_mount_reaches_the_host_only_through_the_chain_call_of_a_tool() -> None:
    """The mount imports nothing of ``benchhand_core.providers`` and asks the host for one thing, ``inspect()``,
    which starts nothing. Every call goes through ``Edge.call``, so through the chain, to the tool body."""
    tree = ast.parse(PROVIDER_COMMANDS.read_text(encoding="utf-8"))
    imported = [
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.level == 0
    ] + [alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names]
    assert [
        name for name in imported if name.startswith(("benchhand_core.providers", "benchhand_core.tools"))
    ] == []
    host_uses = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "providers"
    }
    assert host_uses == {"inspect"}
    calls = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "edge"
    }
    assert "call" in calls
    assert calls <= {"call", "check_project_given"}


def test_acceptance_the_scan_of_the_mount_finds_a_host_call_that_skips_the_chain() -> None:
    source = "def run(edge):\n    edge.providers.lease('echo')\n    edge.providers.inspect()\n"
    tree = ast.parse(source)
    uses = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "providers"
    }
    assert uses == {"lease", "inspect"}
