# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The installed-build guard (spec 017 FR-002, research R3). With ``BENCHHAND_EVAL_INSTALLED=1``, the eval and
fuzz conftests fail a session that imports ``benchhand_core`` from the checkout, here through the workspace's
editable install, and name its path. Without the variable the session passes."""

from __future__ import annotations

import importlib.machinery
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from release_eval import guard
from release_eval.guard import checkout_modules, clear_inherited_paths, installed_run_failure

CHECKOUT = Path(__file__).resolve().parents[3]
CONFTESTS = ("tests/eval/conftest.py", "tests/fuzz/conftest.py")


def a_suite(tmp_path: Path, conftest: str) -> Path:
    """A scratch suite of the conftest and one test that imports benchhand_core."""
    suite = tmp_path / "suite"
    suite.mkdir()
    shutil.copy(CHECKOUT / conftest, suite / "conftest.py")
    (suite / "test_imports.py").write_text("import benchhand_core\n\n\ndef test_imports():\n    pass\n")
    return suite


def run_suite(suite: Path, **variables: str) -> subprocess.CompletedProcess[str]:
    environ = {key: value for key, value in os.environ.items() if key != guard.INSTALLED_RUN_VARIABLE}
    environ |= {"PYTHONPATH": str(CHECKOUT / "tools" / "eval"), **variables}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(suite)],
        cwd=suite,
        env=environ,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )


@pytest.mark.parametrize("conftest", CONFTESTS)
def test_the_guard_fails_a_session_that_imports_benchhand_core_from_the_checkout(
    tmp_path: Path, conftest: str
) -> None:
    done = run_suite(a_suite(tmp_path, conftest), BENCHHAND_EVAL_INSTALLED="1")

    output = done.stdout + done.stderr
    assert done.returncode != 0
    assert f"benchhand_core: {CHECKOUT / 'packages' / 'benchhand-core' / 'src' / 'benchhand_core'}" in output


@pytest.mark.parametrize("conftest", CONFTESTS)
def test_the_guard_is_off_without_the_variable(tmp_path: Path, conftest: str) -> None:
    done = run_suite(a_suite(tmp_path, conftest))

    assert done.returncode == 0, done.stdout + done.stderr


def test_a_module_inside_site_packages_passes_and_one_outside_is_named(tmp_path: Path) -> None:
    site = tmp_path / "venv" / "lib" / "python3.12" / "site-packages"
    modules = {
        "benchhand": site / "benchhand" / "__init__.py",
        "benchhand_core": tmp_path
        / "checkout"
        / "packages"
        / "benchhand-core"
        / "src"
        / "benchhand_core"
        / "x.py",
    }

    assert checkout_modules(modules, [site]) == [f"benchhand_core: {modules['benchhand_core']}"]


def test_the_guard_probes_a_package_only_an_import_finder_serves(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    origin = CHECKOUT / "packages" / "benchhand-core" / "src" / "benchhand_core" / "__init__.py"
    finder_specs = {
        "benchhand_core": importlib.machinery.ModuleSpec("benchhand_core", None, origin=str(origin))
    }
    for name in [name for name in sys.modules if name.startswith("benchhand")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(guard.pkgutil, "iter_modules", lambda: iter(()))
    monkeypatch.setattr(guard.importlib.util, "find_spec", finder_specs.get)
    monkeypatch.setattr(guard, "site_directories", lambda: (tmp_path / "site-packages",))

    failure = guard.guard_failure()

    assert failure is not None
    assert f"benchhand_core: {origin}" in failure


def test_the_guard_clears_pythonpath_and_virtual_env() -> None:
    environ = {"PYTHONPATH": "/checkout", "VIRTUAL_ENV": "/checkout/.venv", "HOME": "/home/u"}

    clear_inherited_paths(environ)

    assert environ == {"HOME": "/home/u"}


def test_an_installed_run_in_the_workspace_environment_fails_and_clears_the_paths() -> None:
    environ = {"BENCHHAND_EVAL_INSTALLED": "1", "PYTHONPATH": "/checkout", "VIRTUAL_ENV": "/checkout/.venv"}

    failure = installed_run_failure(environ)

    assert failure is not None
    assert str(CHECKOUT / "packages" / "benchhand-core" / "src" / "benchhand_core") in failure
    assert environ == {"BENCHHAND_EVAL_INSTALLED": "1"}
    assert installed_run_failure({"PYTHONPATH": "/checkout"}) is None


def test_the_checkouts_own_pytest_plugin_is_harness_not_a_product_module() -> None:
    # pytest loads it from the checkout in every run (`-p benchhand_pytest_env` in the addopts), the smoke's too.
    assert Path(sys.modules["benchhand_pytest_env"].__file__ or "").is_relative_to(CHECKOUT)

    assert "benchhand_pytest_env" not in guard.benchhand_module_paths()
