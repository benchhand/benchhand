# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The import contracts in ``pyproject.toml`` (``[tool.importlinter]``; spec 010 FR-040, spec 011 FR-022).

``task import-lint`` runs them in ``task check``. Each test here runs the production config, copied unchanged, over a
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
JOBS_STORAGE = "The jobs service imports neither storage.layout nor storage.state"
MIGRATE_GONE = "Nothing imports the deleted record migrate code"
MOVED_OFF_STORAGE = "The moved consumers import no old storage module directly"

CLEAN = {
    "benchhand/__init__.py": "",
    "benchhand/app.py": "from benchhand_core.middleware import build\n",
    "benchhand_core/__init__.py": "",
    # The gate imports a tool body: the rule lets the edge reach it only through here.
    "benchhand_core/middleware/__init__.py": "from benchhand_core.tools import wiring\n",
    "benchhand_core/middleware/build.py": "from benchhand_core.tools import wiring\n",
    "benchhand_core/tools/__init__.py": "",
    "benchhand_core/tools/wiring/__init__.py": "",
    "benchhand_core/flow/__init__.py": "",
    "benchhand_core/jobs/__init__.py": "",
    # The motion contract (M6.9a) names these collision modules, so the scratch workspace has them.
    "benchhand_core/checks/__init__.py": "",
    "benchhand_core/checks/interference.py": "",
    "benchhand_core/checks/sweep.py": "",
    "benchhand_core/checks/motion.py": "",
    "benchhand_core/kernel/__init__.py": "",
    "benchhand_core/kernel/inspecting.py": "",
    "benchhand_core/kernel/sweep_stage.py": "",
    # The moved consumers' contract (M5.7 slice (f1)) names these modules, so the scratch workspace has them.
    "benchhand_core/kernel/link.py": "",
    "benchhand_core/kernel/diffing.py": "",
    "benchhand_core/kernel/exporting.py": "",
    "benchhand_core/envelope/__init__.py": "",
    "benchhand_core/freecad/__init__.py": "",
    "benchhand_core/release/__init__.py": "",
    "benchhand_core/preview/__init__.py": "",
    "benchhand_core/project/__init__.py": "",
    "benchhand_core/storage/__init__.py": "",
    "benchhand_core/storage/layout.py": "",
    "benchhand_core/storage/state.py": "",
    "benchhand_core/storage/bundles.py": "",
    "benchhand_core/record/__init__.py": "",
    "benchhand_core/record/documents.py": "",
    # The record store's layers contract (bhn-7fnsg) names its modules, so the scratch workspace has them.
    "benchhand_core/record/store/__init__.py": "",
    "benchhand_core/record/store/writing.py": "",
    "benchhand_core/record/store/transaction.py": "",
    "benchhand_core/record/store/commit.py": "",
    "benchhand_core/record/store/reading.py": "",
    "benchhand_core/record/store/view.py": "",
    "benchhand_core/record/store/containment.py": "",
    "benchhand_core/record/store/effects.py": "",
    "benchhand_core/record/store/validation.py": "",
    "benchhand_core/record/store/bounds.py": "",
    "benchhand_core/record/store/vocabulary.py": "",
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
    assert ", 1 broken." in output, output


def test_the_workspace_keeps_every_import_contract() -> None:
    code, output = run(LINT_IMPORTS, REPO_ROOT, dict(os.environ))

    assert code == 0, output
    assert ", 0 broken." in output


def test_a_scratch_workspace_with_no_forced_import_keeps_every_contract(tmp_path: Path) -> None:
    code, output = lint_scratch(tmp_path, {})

    assert code == 0, output
    assert ", 0 broken." in output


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


@pytest.mark.parametrize(
    "statement",
    [
        "import benchhand_core.storage.state",
        "from benchhand_core.storage import layout",
        "from benchhand_core.storage.state import anything",
    ],
)
def test_a_jobs_module_that_imports_spec_003_s_layout_or_state_breaks_the_jobs_storage_contract(
    tmp_path: Path, statement: str
) -> None:
    result = lint_scratch(tmp_path, {"benchhand_core/jobs/bad.py": f"{statement}\n"})

    assert_only_broken(result, JOBS_STORAGE)


@pytest.mark.parametrize(
    ("module", "statement"),
    [
        ("benchhand_core/envelope/bad.py", "from benchhand_core.storage.state import StateDatabase"),
        ("benchhand_core/release/bad.py", "from benchhand_core.storage import layout"),
        ("benchhand_core/freecad/bad.py", "from benchhand_core.storage.bundles import rename_noreplace"),
        ("benchhand_core/kernel/link.py", "import benchhand_core.storage.layout"),
        ("benchhand_core/record/documents.py", "from benchhand_core.record.store import reading"),
    ],
    ids=["handle-rows", "release", "freecad", "kernel-link", "record-documents"],
)
def test_a_moved_consumer_that_imports_old_storage_again_breaks_its_contract(
    tmp_path: Path, module: str, statement: str
) -> None:
    assert_only_broken(lint_scratch(tmp_path, {module: f"{statement}\n"}), MOVED_OFF_STORAGE)


THROUGH_OTHER = {"benchhand_core/other.py": "import benchhand_core.record.migrate.service\n"}


@pytest.mark.parametrize(
    ("bad", "extra"),
    [
        ("import benchhand_core.record.migrate\n", {}),
        ("from benchhand_core.record.migrate.service import migrate\n", {}),
        ("def late():\n    from benchhand_core.record import migrate\n", {}),
        ("import benchhand_core.other\n", THROUGH_OTHER),
    ],
    ids=["package", "module", "inside-a-function", "through-a-core-module"],
)
@pytest.mark.parametrize("module", ["benchhand_core/record/profile.py", "benchhand/bad.py"])
def test_a_module_that_imports_the_deleted_record_migrate_code_breaks_its_contract(
    tmp_path: Path, module: str, bad: str, extra: dict[str, str]
) -> None:
    """M5.7 slice (d): record/migrate/ is gone, and nothing may import a migrate package that came back."""
    returned = {
        "benchhand_core/record/migrate/__init__.py": "",
        "benchhand_core/record/migrate/service.py": "def migrate():\n    pass\n",
    }

    assert_only_broken(lint_scratch(tmp_path, {**returned, **extra, module: bad}), MIGRATE_GONE)


def test_a_returned_migrate_package_that_nothing_imports_keeps_the_contract(tmp_path: Path) -> None:
    returned = {
        "benchhand_core/record/migrate/__init__.py": "",
        "benchhand_core/record/migrate/service.py": "",
    }

    code, output = lint_scratch(tmp_path, returned)

    assert code == 0, output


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
