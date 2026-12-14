# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The reference provider and `just provider-conformance` (spec 010 B5; FR-034, FR-060, FR-061; SC-001, SC-011).

The kit runs real provider processes with shortened timers, as the kit's own tests do."""

from __future__ import annotations

import hashlib
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import benchhand_core.providers.builtin as builtin_package
import pytest
from benchhand_contracts import violations
from benchhand_contracts.provider_manifest import PROVIDER_MANIFEST_SCHEMA_ID
from benchhand_provider.conformance import Timers, load_inputs, load_manifest, run_conformance
from benchhand_provider.conformance.cases import CASES
from provider_conformance.cli import (
    BUILTIN_PACKAGE,
    REFERENCE,
    builtin_manifests,
    builtin_root,
    provider_command,
    run_all,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "packages" / "benchhand-provider" / "tests" / "fixtures"
FAST = Timers(cancel_grace=1.0, shutdown=2.0, exit=2.0)
CASE_NAMES = [c.name for c in CASES]
LINE = re.compile(r"^(PASS|FAIL|INCOMPLETE|NOT-APPLICABLE|UNKNOWN) +([a-z-]+): ", re.MULTILINE)


def _statuses(report_text: str) -> dict[str, str]:
    """Case name to status, from the lines of a kit report."""
    return {name: status for status, name in LINE.findall(report_text) if name != "write-scope"}


def _built_in(root: Path, folder: str, *, name: str, script: str, inputs: bool = True) -> Path:
    """A built-in provider fixture: the raw provider's manifest under another name, beside its script."""
    target = root / folder
    target.mkdir(parents=True)
    manifest = (FIXTURES / "raw-provider.toml").read_text(encoding="utf-8")
    manifest = manifest.replace('name = "raw"', f'name = "{name}"').replace("raw_provider.py", script)
    (target / "benchhand-provider.toml").write_text(manifest, encoding="utf-8")
    shutil.copy(FIXTURES / script, target / script)
    if inputs:
        shutil.copy(FIXTURES / "raw-inputs.json", target / "conformance-inputs.json")
    return target


@pytest.fixture(scope="module")
def echo_run() -> tuple[int, str]:
    """`just provider-conformance` with no built-in providers: the production path to the built-in folder."""
    lines: list[str] = []
    status = run_all(builtin_root(), timers=FAST, out=lines.append)
    return status, "\n".join(lines)


# The reference provider passes every case --------------------------------------------------------


def test_the_recipe_exits_0_and_lists_every_kit_case_of_the_echo_provider_as_pass_or_not_applicable(
    echo_run: tuple[int, str],
) -> None:
    status, out = echo_run
    assert status == 0, out
    assert "== echo (reference provider, " in out
    statuses = _statuses(out)
    assert list(statuses) == CASE_NAMES
    assert set(statuses.values()) <= {"PASS", "NOT-APPLICABLE"}
    assert "echo: exit 0" in out


def test_the_raw_provider_passes_the_same_cases_as_the_echo_provider(echo_run: tuple[int, str]) -> None:
    raw = run_conformance(
        [sys.executable, str(FIXTURES / "raw_provider.py")],
        manifest=load_manifest(FIXTURES / "raw-provider.toml"),
        inputs=load_inputs(FIXTURES / "raw-inputs.json"),
        timers=FAST,
    )
    echo = _statuses(echo_run[1])
    assert {r.name: r.status.upper() for r in raw.results} == echo
    assert raw.exit_code == 0


# The recipe enumerates the built-in manifests -------------------------------------------------------


def test_the_recipe_runs_both_of_two_built_in_manifests_and_the_reference_provider(tmp_path: Path) -> None:
    _built_in(tmp_path, "raw-a", name="raw-a", script="raw_provider.py")
    _built_in(tmp_path, "raw-b", name="raw-b", script="raw_provider.py")
    lines: list[str] = []
    status = run_all(tmp_path, timers=FAST, only=["initialize", "call"], out=lines.append)
    out = "\n".join(lines)
    assert status == 0, out
    headers = re.findall(r"^== (\S+) \((built-in|reference) provider", out, re.MULTILINE)
    assert headers == [("raw-a", "built-in"), ("raw-b", "built-in"), ("echo", "reference")]
    assert out.count("2 passed, 0 failed") == 3


def test_a_built_in_that_fails_the_kit_fails_the_recipe(tmp_path: Path) -> None:
    _built_in(tmp_path, "good", name="good", script="raw_provider.py")
    bad = _built_in(tmp_path, "bad", name="bad", script="faulty_provider.py")
    (bad / "benchhand-provider.toml").write_text(
        (FIXTURES / "faulty-provider.toml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    lines: list[str] = []
    status = run_all(tmp_path, timers=FAST, only=["initialize", "call"], out=lines.append)
    assert status == 1, "\n".join(lines)


def test_a_built_in_without_kit_inputs_is_incomplete_and_never_a_pass(tmp_path: Path) -> None:
    _built_in(tmp_path, "bare", name="bare", script="raw_provider.py", inputs=False)
    lines: list[str] = []
    status = run_all(tmp_path, timers=FAST, only=["coverage"], out=lines.append)
    assert status == 2, "\n".join(lines)
    assert "INCOMPLETE" in "\n".join(lines)


def test_the_built_in_folder_is_the_package_data_of_benchhand_core_providers_builtin() -> None:
    assert BUILTIN_PACKAGE == "benchhand_core.providers.builtin"
    assert builtin_root() == Path(builtin_package.__file__).resolve().parent
    assert builtin_manifests(builtin_root()) == []


def test_a_manifest_at_any_depth_under_the_built_in_folder_is_listed(tmp_path: Path) -> None:
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "c").mkdir()
    for folder in ("a/b", "c"):
        (tmp_path / folder / "benchhand-provider.toml").write_text("", encoding="utf-8")
    (tmp_path / "c" / "other.toml").write_text("", encoding="utf-8")
    found = [p.relative_to(tmp_path).as_posix() for p in builtin_manifests(tmp_path)]
    assert found == ["a/b/benchhand-provider.toml", "c/benchhand-provider.toml"]


def test_the_provider_command_runs_the_current_interpreter_on_the_script_beside_the_manifest(
    tmp_path: Path,
) -> None:
    (tmp_path / "provider.py").write_text("", encoding="utf-8")
    assert provider_command(["python", "provider.py", "--flag"], tmp_path) == [
        sys.executable,
        str(tmp_path / "provider.py"),
        "--flag",
    ]
    assert provider_command(["python", "-m", "pkg"], tmp_path) == [sys.executable, "-m", "pkg"]


# The recipe and CI -----------------------------------------------------------------------------


def test_the_justfile_recipe_runs_the_tool_and_just_check_includes_it() -> None:
    justfile = (ROOT / "justfile").read_text(encoding="utf-8")
    assert re.search(
        r"^provider-conformance:\n    PYTHONPATH=tools/provider_conformance uv run python -m provider_conformance$",
        justfile,
        re.MULTILINE,
    )
    checks = re.search(r'^checks := "([^"]*)"', justfile, re.MULTILINE)
    assert checks is not None
    assert "provider-conformance" in checks.group(1).split()


def test_the_ci_workflow_runs_the_recipe_and_the_check_job_needs_it() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert re.search(r"^        run: just provider-conformance$", workflow, re.MULTILINE)
    needs = re.search(r"^    needs: \[([^\]]*)\]$", workflow, re.MULTILINE)
    assert needs is not None
    assert "provider-conformance" in [n.strip() for n in needs.group(1).split(",")]


# The reference provider's files ----------------------------------------------------------------


def _echo_manifest() -> dict[str, Any]:
    return load_manifest(REFERENCE / "benchhand-provider.toml")


def test_the_echo_manifest_validates_against_the_published_manifest_schema() -> None:
    manifest = _echo_manifest()  # load_manifest validates; this also checks the file the schema judged
    assert violations(PROVIDER_MANIFEST_SCHEMA_ID, manifest) == []
    assert manifest["name"] == "echo"
    assert manifest["environment"]["kind"] == "uv"


def test_the_echo_manifest_ships_a_lock_whose_digest_matches_its_bytes() -> None:
    lock = _echo_manifest()["environment"]["lock"]
    assert lock["path"] == "locks/requirements.txt"
    data = (REFERENCE / lock["path"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == lock["sha256"]
    pins = re.findall(r"^([A-Za-z0-9_.-]+)==\S+ \\$", data.decode(), re.MULTILINE)
    assert {"pydantic", "jsonschema"} <= set(pins)
    assert data.decode().count("--hash=sha256:") >= len(pins)


def test_the_writing_a_provider_guide_points_at_the_example() -> None:
    guide = (ROOT / "site/src/content/docs/guides/writing-a-provider.md").read_text(encoding="utf-8")
    assert "`packages/benchhand-provider/examples/echo/`" in guide
    assert (REFERENCE / "provider.py").is_file()
    assert REFERENCE == ROOT / "packages" / "benchhand-provider" / "examples" / "echo"
