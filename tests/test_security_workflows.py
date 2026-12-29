# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What ci.yml's shared-workflow parameters must agree with elsewhere: the project inventory, the Taskfile, release.yml
and the scanner pin of tools/celcheck. Pins of a single value in one file are left to actionlint and zizmor."""

from __future__ import annotations

import fnmatch
import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import taskfile_support
import yaml
from release_gate.pypi import BUILD_ONLY, OWN, inventory

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def call(name: str, job: str) -> dict[str, Any]:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"][job]


# The pinned shared workflow, by full SHA (the version is a comment, which the YAML parser drops).
SHARED = re.compile(
    r"^sjors-agentic/ci-workflows/\.github/workflows/(?P<name>[a-z-]+\.yml)@(?P<sha>[0-9a-f]{40})$"
)


def test_the_package_check_lists_the_inventorys_own_projects_and_the_taskfile_the_same() -> None:
    paths = call("ci.yml", "package-contents")["with"]["package-contents-paths"].split()
    # The root is the uv workspace, whose members the check finds itself; the own projects are listed.
    own = {str(source.folder) for source in inventory(ROOT) if source.kind == OWN}
    assert own
    assert paths[0] == "."
    assert set(paths[1:]) == own
    # `task package:contents` reads the same directories, so a local run checks what CI checks.
    assert taskfile_support.taskfile()["vars"]["PACKAGE_CONTENTS_PATHS"].split() == paths


def load_wheel_smoke(monkeypatch: pytest.MonkeyPatch) -> Any:
    """tools/celcheck/wheel_smoke.py, a script outside every package, as a module."""
    spec = importlib.util.spec_from_file_location(
        "wheel_smoke", ROOT / "tools" / "celcheck" / "wheel_smoke.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)  # its dataclasses look their module up there
    spec.loader.exec_module(module)
    return module


def test_the_build_only_celcheck_archives_are_scanned_at_the_commit_and_date_release_yml_and_ci_yml_pin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No tag build builds tools/celcheck (kind build-only, not own), so neither the package-contents job nor the
    # release's check before PyPI reads its archives: `task celcheck-wheel` scans them with the scanner that
    # wheel_smoke.py pins, which must be the commit and resolution date release.yml and ci.yml's package check use.
    [celcheck] = [source for source in inventory(ROOT) if source.project == "benchhand-celcheck"]
    assert celcheck.kind == BUILD_ONLY
    assert (
        str(celcheck.folder)
        not in call("ci.yml", "package-contents")["with"]["package-contents-paths"].split()
    )
    smoke = load_wheel_smoke(monkeypatch)
    release = next(
        step for step in call("release.yml", "pypi")["steps"] if step.get("id") == "package-contents"
    )
    assert f"ci-workflows@{smoke.SCANNER_REF}" in release["run"]
    assert f'--exclude-newer "{smoke.SCANNER_RESOLUTION}"' in release["run"]
    used = SHARED.match(call("ci.yml", "package-contents")["uses"])
    assert used is not None
    assert used["sha"] == smoke.SCANNER_REF


def test_the_flake_report_globs_the_junit_artifact_name_ci_uploads() -> None:
    job = call("flake-report.yml", "flake-report")
    upload = next(
        s for s in call("ci.yml", "test-shard")["steps"] if s.get("name") == "JUnit results of this shard"
    )
    name = upload["with"]["name"].replace("${{ matrix.group }}", "3")

    assert fnmatch.fnmatchcase(name, job["with"]["artifact-glob"])


SHARD_TASKS = ("test-shard", "test-shard-no-cov", "test-shard-pr")


@pytest.mark.parametrize("task", SHARD_TASKS)
def test_a_shard_task_passes_junitxml_to_pytest_only_with_junit_xml_set(task: str, tmp_path: Path) -> None:
    # Run the task's real command with a stand-in `uv` that records its arguments.
    (tmp_path / "uv").write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGS_FILE"\n', encoding="utf-8")
    (tmp_path / "uv").chmod(0o755)
    (command,) = taskfile_support.commands(task)
    script = command.replace("{{.CLI_ARGS}}", "3 8")
    base = {"PATH": f"{tmp_path}:/usr/bin:/bin", "ARGS_FILE": str(tmp_path / "args")}

    for junit, expected in (("", []), ("junit-shard-3.xml", ["--junitxml=junit-shard-3.xml"])):
        subprocess.run(["sh", "-c", script], check=True, env={**base, "JUNIT_XML": junit})  # noqa: S603, S607
        args = (tmp_path / "args").read_text(encoding="utf-8").split()
        assert [a for a in args if a.startswith("--junitxml")] == expected
        assert args[args.index("--group") + 1 : args.index("--group") + 2] == ["3"]
