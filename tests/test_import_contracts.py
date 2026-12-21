# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The import contracts in ``pyproject.toml`` (``[tool.importlinter]``; spec 010 FR-040, spec 011 FR-022).

``just import-lint`` runs them in ``just check``. Each test here runs the production config, copied unchanged, over a
scratch tree that mirrors the workspace's packages and holds one forced bad import, and expects that contract, and
only that contract, to break. The ruff ban on dynamic imports in the command line (``TID251``) is tried the same way.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGES = {
    "benchhand": "benchhand",
    "benchhand-core": "benchhand_core",
    "benchhand-provider": "benchhand_provider",
    "benchhand-contracts": "benchhand_contracts",
}
LINT_IMPORTS = [
    sys.executable,
    "-c",
    "from importlinter.cli import lint_imports_command; lint_imports_command()",
    "--no-cache",
    "--no-logo",
]

KERNEL = "The core loads no CAD kernel or FreeCAD"
PROVIDER_PACKAGE = "The core loads no provider package"
SHARED_ONLY = "The core takes only the shared modules of benchhand_provider"
LAYERS = "The packages keep their layers"
GATE = "The edge reaches a tool body only through the gate"
MIGRATE = "No surface or read path imports the record migrate code"

CLEAN = {
    "benchhand/__init__.py": "",
    "benchhand/app.py": "from benchhand_core.middleware import build\n",
    "benchhand_core/__init__.py": "",
    # The gate imports a tool body: the rule lets the edge reach it only through here.
    "benchhand_core/middleware/__init__.py": "from benchhand_core.tools import wiring\n",
    "benchhand_core/middleware/build.py": "from benchhand_core.tools import wiring\n",
    "benchhand_core/tools/__init__.py": "",
    "benchhand_core/tools/wiring.py": "",
    "benchhand_core/flow/__init__.py": "",
    "benchhand_core/record/__init__.py": "",
    "benchhand_core/record/evidence/__init__.py": "",
    "benchhand_core/record/impact/__init__.py": "",
    "benchhand_core/record/migrate/__init__.py": "",
    "benchhand_core/providers/__init__.py": "",
    "benchhand_core/providers/host.py": (
        "from benchhand_provider import contract, errors, framing\n"
        "from benchhand_provider.conformance import fake\n"
    ),
    "benchhand_provider/__init__.py": "",
    "benchhand_provider/contract.py": "from benchhand_contracts import models\n",
    "benchhand_provider/framing.py": "",
    "benchhand_provider/errors.py": "",
    "benchhand_provider/cli.py": "",
    "benchhand_provider/context.py": "",
    "benchhand_provider/digest.py": "",
    "benchhand_provider/provider.py": "",
    "benchhand_provider/conformance/__init__.py": "",
    "benchhand_provider/conformance/fake.py": "",
    "benchhand_contracts/__init__.py": "",
    "benchhand_contracts/models.py": "",
}
"""A scratch workspace that keeps every contract: module path by package, relative to ``packages/<name>/src``."""


def build_scratch(root: Path, extra: dict[str, str]) -> dict[str, str]:
    """Writes the root ``pyproject.toml`` and ``CLEAN`` plus ``extra`` under ``root``, as the workspace lays them
    out (``packages/<name>/src/<module>``), and returns the environment that makes them importable."""
    (root / "pyproject.toml").write_text((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"), "utf-8")
    src_of = {module: f"packages/{name}/src" for name, module in PACKAGES.items()}
    for relative, text in {**CLEAN, **extra}.items():
        path = root / src_of[relative.partition("/")[0]] / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    sources = [str(root / folder) for folder in src_of.values()]
    return {**os.environ, "PYTHONPATH": os.pathsep.join(sources)}


def run(command: list[str], cwd: Path, environ: dict[str, str]) -> tuple[int, str]:
    done = subprocess.run(
        command, cwd=cwd, env=environ, capture_output=True, text=True, timeout=120, check=False
    )
    return done.returncode, done.stdout + done.stderr


def lint_scratch(root: Path, extra: dict[str, str]) -> tuple[int, str]:
    return run(LINT_IMPORTS, root, build_scratch(root, extra))


def assert_only_broken(result: tuple[int, str], contract: str) -> None:
    code, output = result
    assert code == 1, output
    assert f"{contract} BROKEN" in output, output
    assert "Contracts: 5 kept, 1 broken." in output, output


def test_the_workspace_keeps_every_import_contract() -> None:
    code, output = run(LINT_IMPORTS, REPO_ROOT, dict(os.environ))

    assert code == 0, output
    assert "Contracts: 6 kept, 0 broken." in output


def test_a_scratch_workspace_with_no_forced_import_keeps_every_contract(tmp_path: Path) -> None:
    code, output = lint_scratch(tmp_path, {})

    assert code == 0, output
    assert "Contracts: 6 kept, 0 broken." in output
    assert "Analyzed 26 files" in output


@pytest.mark.parametrize(
    "statement",
    [
        "import OCP",
        "from OCP.TopoDS import TopoDS_Shape",
        "import build123d",
        "import cadquery",
        "import FreeCAD",
        "import FreeCADGui",
        "from Part import Shape",
        "import gmsh",
        "def load():\n    import OCP\n",
    ],
)
def test_a_core_module_that_imports_a_cad_kernel_or_freecad_breaks_the_kernel_contract(
    tmp_path: Path, statement: str
) -> None:
    result = lint_scratch(tmp_path, {"benchhand_core/providers/bad.py": f"{statement}\n"})

    assert_only_broken(result, KERNEL)


@pytest.mark.parametrize(
    "statement",
    [
        "import benchhand_kernel",
        "from benchhand_kernel.worker import main",
        "import benchhand_cad_app_freecad",
        "from benchhand_cad_app_freecad import main",
    ],
)
def test_a_core_module_that_imports_a_provider_package_breaks_the_provider_package_contract(
    tmp_path: Path, statement: str
) -> None:
    result = lint_scratch(tmp_path, {"benchhand_core/providers/bad.py": f"{statement}\n"})

    assert_only_broken(result, PROVIDER_PACKAGE)


@pytest.mark.parametrize(
    "statement",
    [
        "import benchhand_provider.provider",
        "from benchhand_provider import cli",
        "from benchhand_provider.digest import anything",
        "from benchhand_provider import Provider",
        "import benchhand_provider.newer_module",
    ],
)
def test_a_core_module_that_imports_the_provider_runtime_breaks_the_shared_modules_contract(
    tmp_path: Path, statement: str
) -> None:
    extra = {
        "benchhand_core/providers/bad.py": f"{statement}\n",
        "benchhand_provider/newer_module.py": "",
    }

    assert_only_broken(lint_scratch(tmp_path, extra), SHARED_ONLY)


@pytest.mark.parametrize(
    "path",
    [
        "benchhand/bad.py",
        "benchhand_core/tools/bad.py",
        "benchhand_core/flow/bad.py",
        "benchhand_core/record/evidence/bad.py",
        "benchhand_core/record/impact/bad.py",
    ],
)
def test_a_surface_or_read_path_that_imports_the_migrate_code_breaks_the_migrate_contract(
    tmp_path: Path, path: str
) -> None:
    """The migrate code is kept and unexposed (owner, 2026-12-21): no command, tool or read path imports it."""
    assert_only_broken(lint_scratch(tmp_path, {path: "from benchhand_core.record import migrate\n"}), MIGRATE)


@pytest.mark.parametrize(
    ("bad", "extra"),
    [
        ("from benchhand_core.tools import wiring\n", {}),
        ("import benchhand_core.tools.wiring\n", {}),
        ("import benchhand_core.tools\n", {}),
        ("from benchhand_core.tools.wiring import anything\n", {}),
        ("def late():\n    from benchhand_core.tools import wiring\n", {}),
        ("from benchhand import helper\n", {"benchhand/helper.py": "import benchhand_core.tools.wiring\n"}),
        (
            "import benchhand_core.other\n",
            {"benchhand_core/other.py": "from benchhand_core.tools import wiring\n"},
        ),
    ],
    ids=[
        "from-import",
        "import",
        "package-root",
        "from-module",
        "inside-a-function",
        "through-an-edge-helper",
        "through-a-core-module",
    ],
)
def test_an_edge_module_that_imports_a_tool_body_outside_the_gate_breaks_the_edge_contract(
    tmp_path: Path, bad: str, extra: dict[str, str]
) -> None:
    result = lint_scratch(tmp_path, {"benchhand/bad.py": bad, **extra})

    assert_only_broken(result, GATE)


@pytest.mark.parametrize(
    ("module", "statement"),
    [
        ("benchhand_provider/bad.py", "import benchhand_core"),
        ("benchhand_provider/bad.py", "from benchhand_core.middleware import build"),
        ("benchhand_contracts/bad.py", "import benchhand_provider.contract"),
        ("benchhand_core/bad.py", "import benchhand.app"),
    ],
)
def test_a_lower_package_that_imports_a_higher_one_breaks_the_layers_contract(
    tmp_path: Path, module: str, statement: str
) -> None:
    assert_only_broken(lint_scratch(tmp_path, {module: f"{statement}\n"}), LAYERS)


def lint_ruff(root: Path, relative: str, source: str) -> tuple[int, str]:
    environ = build_scratch(root, {})
    path = root / "packages" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return run(
        [sys.executable, "-m", "ruff", "check", "--no-cache", "--select", "TID251", "packages"], root, environ
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import importlib\nimportlib.import_module('x')\n", "`importlib.import_module` is banned"),
        ("from importlib import import_module\n", "`importlib.import_module` is banned"),
        ("import builtins\nbuiltins.__import__('x')\n", "`builtins.__import__` is banned"),
    ],
)
def test_a_dynamic_import_in_the_command_line_fails_ruff(tmp_path: Path, source: str, expected: str) -> None:
    code, output = lint_ruff(tmp_path, "benchhand/src/benchhand/dynamic.py", source)

    assert code == 1, output
    assert "TID251" in output
    assert expected in output


def test_a_dynamic_import_outside_the_command_line_is_left_to_the_other_packages(tmp_path: Path) -> None:
    source = "import importlib\nimportlib.import_module('x')\n"

    code, output = lint_ruff(tmp_path, "benchhand-provider/src/benchhand_provider/dynamic.py", source)

    assert code == 0, output
