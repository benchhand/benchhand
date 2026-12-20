# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CEL rules smoke (tools/cel_smoke, spec 002 Phase 2 review gate, bead bhn-b52q) on a synthetic record under
tmp_path, never the real one: the real loader and compile tool pass it, and a second load that compiles or a write
into design/ is reported as a problem."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

import cel_smoke.run as run_module
import pytest
from benchhand_core.cel.compile import ENVIRONMENT_VARIABLE
from cel_smoke.cli import main
from cel_smoke.lists import CountingCompiler
from cel_smoke.run import run

REPO_ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_HW = REPO_ROOT / "reference" / "skills" / "cad-record" / "assets" / "project-template" / "hw"
LAMP_ARM_HW = REPO_ROOT / "reference" / "examples" / "lamp-arm" / "hw"

pytestmark = pytest.mark.skipif(shutil.which("go") is None, reason="needs go (mise install)")


@pytest.fixture(scope="module")
def celcheck(tmp_path_factory: pytest.TempPathFactory) -> Path:
    binary = tmp_path_factory.mktemp("celcheck-bin") / "benchhand-celcheck"
    built = subprocess.run(
        ["go", "build", "-o", str(binary), "."],
        cwd=REPO_ROOT / "tools" / "celcheck",
        env={**os.environ, "GOTOOLCHAIN": "local", "CGO_ENABLED": "0"},
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    assert built.returncode == 0, built.stderr
    return binary


@pytest.fixture
def record(tmp_path: Path) -> Path:
    """A synthetic prototype record: the project template's hw/, with a sealed folder the copy leaves out."""
    hw = tmp_path / "source" / "hw"
    shutil.copytree(TEMPLATE_HW, hw)
    (hw / "versions" / "v1").mkdir(parents=True)
    (hw / "versions" / "v1" / "sealed.txt").write_text("sealed\n", encoding="utf-8")
    return hw


@pytest.fixture
def folder(tmp_path: Path, celcheck: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(ENVIRONMENT_VARIABLE, str(celcheck))
    return tmp_path / "smoke"


def test_the_smoke_passes_on_a_synthetic_record(
    folder: Path, record: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(folder), "--record", str(record), "--example", str(LAMP_ARM_HW)]) == 0

    out = capsys.readouterr().out
    assert "PROBLEM" not in out
    assert "project load 1: compiles 1 (['missing'])" in out
    assert "project load 2: compiles 0, bundle bytes unchanged True" in out
    assert "compile record SHA-256 matches True, mac False" in out
    assert out.count("compiles 0, written 0") == 4
    assert not (folder / "project" / "design" / "versions").exists()
    assert (folder / "project" / ".benchhand" / "rules" / "fidelity.celbundle.json").is_file()


def test_the_lists_are_evaluated_on_the_example_record(folder: Path, record: Path) -> None:
    report = run(folder, record, LAMP_ARM_HW)

    start = next(index for index, line in enumerate(report.lines) if line.startswith("example:"))
    example = report.lines[start:]
    assert "read ok" in example[0]
    # the shipped fidelity list and the project's
    assert sum("fidelity.celpolicy on 1" in line for line in example) == 2
    assert any("dispatch.celpolicy on" in line and "a handler" in line for line in example)
    assert report.problems == []


def test_a_second_load_that_compiles_is_not_a_cache_hit(
    folder: Path, record: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    loader = run_module.load_project_rule_lists
    calls = []

    def stale_on_second(host: object, project: Path, *args: object, **kwargs: object) -> object:
        calls.append(project)
        if len(calls) == 2:
            (project / ".benchhand" / "rules" / "fidelity.celbundle.json").unlink()
        return loader(host, project, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(run_module, "load_project_rule_lists", stale_on_second)

    report = run(folder, record, LAMP_ARM_HW)

    assert "the second project load wasn't a cache hit" in report.problems


def test_a_write_into_design_is_a_problem(folder: Path, record: Path) -> None:
    class Writing(CountingCompiler):
        def __call__(self, source, text, reason, profile):  # type: ignore[no-untyped-def]
            (source.root / "design" / "written-by-compile.txt").write_text("x", encoding="utf-8")
            return super().__call__(source, text, reason, profile)

    factory: Callable[[], CountingCompiler] = Writing

    report = run(folder, record, LAMP_ARM_HW, compiler_factory=factory)

    assert "design/ changed during the run" in report.problems


def test_a_folder_already_used_is_refused(folder: Path, record: Path) -> None:
    (folder / "project").mkdir(parents=True)

    report = run(folder, record, LAMP_ARM_HW)

    assert report.problems == [f"{folder / 'project'} exists: give a fresh folder"]
