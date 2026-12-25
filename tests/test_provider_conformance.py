# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The reference provider and `task provider-conformance` (spec 010 B5; FR-034, FR-060, FR-061; SC-001, SC-011).

The kit runs real provider processes with shortened timers, as the kit's own tests do."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import benchhand_core.providers.builtin as builtin_package
import pytest
import taskfile_support
from benchhand_contracts import violations
from benchhand_contracts.provider_manifest import PROVIDER_MANIFEST_SCHEMA_ID
from benchhand_provider.conformance import Timers, load_inputs, load_manifest, run_conformance
from benchhand_provider.conformance.cases import CASES
from provider_conformance.cli import (
    BUILTIN_PACKAGE,
    REFERENCE,
    builtin_manifests,
    builtin_root,
    main,
    provider_command,
    run_all,
    run_provider,
)
from provider_conformance.lock import LOCK, echo_lock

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
    """`task provider-conformance` with no built-in providers: the production path to the built-in folder."""
    lines: list[str] = []
    status = run_all(builtin_root(), timers=FAST, out=lines.append)
    return status, "\n".join(lines)


# The reference provider passes every case --------------------------------------------------------


def test_the_recipe_exits_0_and_lists_every_kit_case_of_the_echo_provider_as_pass(
    echo_run: tuple[int, str],
) -> None:
    status, out = echo_run
    assert status == 0, out
    assert "== echo (reference provider, " in out
    statuses = _statuses(out)
    assert list(statuses) == CASE_NAMES
    assert set(statuses.values()) == {"PASS"}
    assert "echo: exit 0" in out


# The echo provider, served one call at a time, wrapped around the real module: each --barrier call waits
# alone. argv[1] is the echo folder.
SERIAL_ECHO = """
import importlib.util
import sys
import threading

spec = importlib.util.spec_from_file_location("echo_provider", sys.argv[1] + "/provider.py")
echo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(echo)
one_at_a_time = threading.Lock()
wait_alone = echo._wait_for_the_others


def serial(ctx):
    with one_at_a_time:
        wait_alone(ctx)


echo._wait_for_the_others = serial
echo.provider.run()
"""


def test_the_echo_provider_serving_one_call_at_a_time_fails_the_concurrent_case_inside_the_deadline(
    tmp_path: Path,
) -> None:
    script = tmp_path / "serial_echo.py"
    script.write_text(SERIAL_ECHO, encoding="utf-8")
    report = run_conformance(
        [sys.executable, str(script), str(REFERENCE)],
        manifest=_echo_manifest(),
        inputs=load_inputs(REFERENCE / "conformance-inputs.json"),
        timers=FAST,
        only=["concurrent"],
    )
    (result,) = [r for r in report.results if r.name == "concurrent"]
    assert result.status == "fail", report.to_text()
    assert "got internal-error" in result.detail, report.to_text()
    assert report.exit_code == 1


# The echo provider, starting ``argv[2]`` seconds late: it reads nothing until then. argv[1] is the echo folder.
SLOW_START_ECHO = """
import importlib.util
import sys
import time

time.sleep(float(sys.argv[2]))
spec = importlib.util.spec_from_file_location("echo_provider", sys.argv[1] + "/provider.py")
echo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(echo)
echo.provider.run()
"""


def test_an_echo_provider_starting_later_than_the_1_mib_write_deadline_passes_message_limits(
    tmp_path: Path,
) -> None:
    """With FAST timers the 1 MiB write gets 2 s; this provider reads its first byte after 2.5 s."""
    script = tmp_path / "slow_start_echo.py"
    script.write_text(SLOW_START_ECHO, encoding="utf-8")
    report = run_conformance(
        [sys.executable, str(script), str(REFERENCE), "2.5"],
        manifest=_echo_manifest(),
        inputs=load_inputs(REFERENCE / "conformance-inputs.json"),
        timers=FAST,
        only=["message-limits"],
    )
    (result,) = [r for r in report.results if r.name == "message-limits"]
    assert result.status == "pass", report.to_text()
    assert result.detail == "pre-initialize 1048576, negotiated 65536", report.to_text()


def test_an_echo_provider_starting_later_than_the_shutdown_timer_passes_before_initialize(
    tmp_path: Path,
) -> None:
    """The case's first request is a shutdown before initialize. With FAST timers shutdown gets 2 s; this provider
    reads its first byte after 2.5 s, and its first answer is bounded by the startup timer."""
    script = tmp_path / "slow_start_echo.py"
    script.write_text(SLOW_START_ECHO, encoding="utf-8")
    report = run_conformance(
        [sys.executable, str(script), str(REFERENCE), "2.5"],
        manifest=_echo_manifest(),
        inputs=load_inputs(REFERENCE / "conformance-inputs.json"),
        timers=FAST,
        only=["before-initialize"],
    )
    (result,) = [r for r in report.results if r.name == "before-initialize"]
    assert result.status == "pass", report.to_text()
    assert report.exit_code == 0, report.to_text()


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


@pytest.mark.parametrize("script", ["raw_provider.py", "faulty_provider.py"])
def test_a_built_in_without_kit_inputs_is_refused_before_it_starts_and_exits_2(
    tmp_path: Path, script: str
) -> None:
    """The whole kit, no case filter: without inputs the provider isn't run at all, so a case it would fail
    can't outrank the missing inputs with exit 1."""
    bare = _built_in(tmp_path, "bare", name="bare", script=script, inputs=False)
    if script == "faulty_provider.py":
        shutil.copy(FIXTURES / "faulty-provider.toml", bare / "benchhand-provider.toml")
    manifest = bare / "benchhand-provider.toml"
    name, status, text = run_provider(manifest, FAST, None)
    assert (name, status) == ("bare", 2), text
    assert (
        text
        == f"conformance incomplete: no conformance-inputs.json beside {manifest}, so the provider isn't started"
    )


def test_the_built_in_folder_is_the_package_data_of_benchhand_core_providers_builtin() -> None:
    assert BUILTIN_PACKAGE == "benchhand_core.providers.builtin"
    assert builtin_root() == Path(builtin_package.__file__).resolve().parent
    assert [path.parent.name for path in builtin_manifests(builtin_root())] == [
        "dynamics-mujoco",
        "freecad",
        "sheet-flatmat",
        "solver-calculix",
        "topopt-scikit",
    ]


def test_a_built_in_of_environment_kind_freecad_is_listed_as_skipped_and_neither_passes_nor_fails_the_recipe(
    echo_run: tuple[int, str],
) -> None:
    """It can't start without FreeCAD's Python, and it has no kit inputs yet (spec 015, T013): the run says so."""
    status, out = echo_run
    assert status == 0, out
    assert "5 built-in providers, and the reference provider" in out
    assert re.search(
        r"^== freecad \(built-in provider, .*benchhand-provider\.toml\)\nskipped: ", out, re.MULTILINE
    )
    assert "\nfreecad: skipped\n" in out
    assert "freecad: exit" not in out


def test_the_sheet_flatmat_built_in_is_skipped_with_the_task_that_runs_the_kit_in_its_own_project(
    echo_run: tuple[int, str],
) -> None:
    """flatmat and OCP are in the provider's own uv project only, so this run can't start it; the skip names the
    task that runs every case of the kit there (providers/sheet-flatmat/tests/test_kit_cases.py)."""
    status, out = echo_run
    assert status == 0, out
    assert re.search(
        r"^== sheet-flatmat \(built-in provider, .*benchhand-provider\.toml\)\n"
        r"skipped: it runs in its own uv project: `task provider-sheet-flatmat`$",
        out,
        re.MULTILINE,
    )
    assert "\nsheet-flatmat: skipped\n" in out
    assert "sheet-flatmat: exit" not in out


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
    for sibling in ("provider.py", "inputs.json", "--flag", "pkg", "dev"):
        (tmp_path / sibling).write_text("", encoding="utf-8")
    script = str(tmp_path / "provider.py")
    cases = {
        ("python", "provider.py", "inputs.json", "--flag"): [script, "inputs.json", "--flag"],
        ("python", "-u", "-X", "dev", "provider.py", "pkg"): ["-u", "-X", "dev", script, "pkg"],
        ("python", "-Werror", "provider.py"): ["-Werror", script],
        ("python", "-m", "pkg", "provider.py"): ["-m", "pkg", "provider.py"],
        ("python", "-Im", "pkg"): ["-Im", "pkg"],
        ("python", "-c", "pass", "provider.py"): ["-c", "pass", "provider.py"],
        ("python", "missing.py", "provider.py"): ["missing.py", "provider.py"],
    }
    for command, arguments in cases.items():
        assert provider_command(list(command), tmp_path) == [sys.executable, *arguments], command
    assert provider_command(["node", "provider.py"], tmp_path) == ["node", "provider.py"]


def test_one_manifest_runs_alone_with_only_the_cases_named(capsys: pytest.CaptureFixture[str]) -> None:
    """``--manifest`` with ``--case``: what ``task kernel-conformance`` runs inside a kernel environment."""
    manifest = REFERENCE / "benchhand-provider.toml"
    assert main(["--manifest", str(manifest), "--case", "initialize", "--case", "coverage"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"== echo ({manifest})\n")
    assert _statuses(out) == {"initialize": "PASS", "coverage": "PASS"}
    assert out.endswith("\necho: exit 0\n")


def test_one_manifest_without_inputs_beside_it_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bare = _built_in(tmp_path, "bare", name="bare", script="raw_provider.py", inputs=False)
    assert main(["--manifest", str(bare / "benchhand-provider.toml"), "--case", "initialize"]) == 2
    assert "conformance incomplete: no conformance-inputs.json beside" in capsys.readouterr().out


def test_one_manifest_takes_the_inputs_file_it_is_given_in_place_of_the_one_beside_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bare = _built_in(tmp_path, "bare", name="bare", script="raw_provider.py", inputs=False)
    manifest = str(bare / "benchhand-provider.toml")
    given = str(FIXTURES / "raw-inputs.json")

    assert main(["--manifest", manifest, "--inputs", given, "--case", "call"]) == 0
    assert _statuses(capsys.readouterr().out) == {"call": "PASS"}

    missing = str(tmp_path / "none.json")
    assert main(["--manifest", manifest, "--inputs", missing, "--case", "call"]) == 2
    assert f"conformance incomplete: no conformance-inputs.json {missing}, so the provider isn't started" in (
        capsys.readouterr().out
    )


@pytest.mark.parametrize("option", [["--case", "initialize"], ["--inputs", "inputs.json"]])
def test_a_case_or_inputs_without_a_manifest_runs_nothing_and_exits_2(
    option: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(option) == 2
    assert capsys.readouterr().err == "conformance incomplete: --case and --inputs need --manifest\n"


# The recipe and CI -----------------------------------------------------------------------------


def test_the_task_runs_the_tool_and_task_check_includes_it() -> None:
    assert taskfile_support.commands("provider-conformance") == [
        "PYTHONPATH=tools/provider_conformance uv run python -m provider_conformance {{.CLI_ARGS}}"
    ]
    assert "provider-conformance" in taskfile_support.checks()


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


def test_the_echo_lock_is_what_uv_export_writes_from_uv_lock_now() -> None:
    assert LOCK.read_text(encoding="utf-8") == echo_lock(), "run: python -m provider_conformance.lock"


@pytest.mark.wheel
def test_the_echo_provider_passes_the_kit_from_a_fresh_environment_built_from_its_lock_alone(
    tmp_path: Path,
) -> None:
    """A venv outside the checkout gets exactly the lock, from the provider's folder as its header says. The
    kit then runs echo with that venv's interpreter, so every import the provider makes comes from the lock."""
    uv = shutil.which("uv")
    assert uv is not None
    venv = tmp_path / "venv"
    python = venv / "bin" / "python"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("VIRTUAL_ENV", "UV_", "PYTHON"))}

    def run(*argv: str | Path, cwd: Path) -> str:
        done = subprocess.run(  # noqa: S603 - a fixed argv
            [str(a) for a in argv], cwd=cwd, env=env, capture_output=True, text=True, timeout=300, check=False
        )
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout

    run(uv, "venv", "--no-config", "--quiet", "--python", sys.executable, venv, cwd=tmp_path)
    run(uv, "pip", "sync", "--no-config", "--python", python, "locks/requirements.txt", cwd=REFERENCE)
    run(uv, "pip", "check", "--python", python, cwd=tmp_path)
    where = run(
        python, "-c", "import benchhand_contracts, benchhand_provider as p; print(p.__file__)", cwd=tmp_path
    )
    assert Path(where.strip()).is_relative_to(venv), where
    report = run_conformance(
        [str(python), str(REFERENCE / "provider.py")],
        manifest=_echo_manifest(),
        inputs=load_inputs(REFERENCE / "conformance-inputs.json"),
        timers=FAST,
    )
    assert report.exit_code == 0, report.to_text()


def test_the_writing_a_provider_guide_points_at_the_example() -> None:
    guide = (ROOT / "site/src/content/docs/guides/writing-a-provider.md").read_text(encoding="utf-8")
    assert "`packages/benchhand-provider/examples/echo/`" in guide
    assert (REFERENCE / "provider.py").is_file()
    assert REFERENCE == ROOT / "packages" / "benchhand-provider" / "examples" / "echo"
