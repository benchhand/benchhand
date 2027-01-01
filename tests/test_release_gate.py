# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release-readiness gate (tools/release/release_gate/gate.py, docs/release/readiness-gate.md)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from collections.abc import Sequence
from pathlib import Path

import pytest
from benchhand_pytest_env import read_cases
from release_gate import gate
from release_gate.cli import main
from release_gate.gate import FAIL, INCOMPLETE, PASS, RETIRED, Result, exit_code, run_gate
from task_support import TaskEnv

ROOT = Path(__file__).resolve().parents[1]
TRUSTED = list(gate.TRUSTED_COMMANDS["acceptance-rc1"])
SUMMARY = "docs/phases/phase-0-1.md"


def config(**changes: object) -> dict:
    """A gate configuration with one candidate, every trusted acceptance command and every owner scenario."""
    base: dict = {
        "release": {"version": "0.3.0"},
        "beads": {"allowed_open": []},
        "candidate": [{"n": 1, "summary": SUMMARY, "acceptance": "acceptance-rc1", "cut": "bhn-cut1"}],
        "command": [
            *(
                {"id": command_id, "title": f"{command_id} acceptance", "run": list(argv)}
                for command_id, argv in gate.TRUSTED_COMMANDS.items()
            ),
            *(
                {"id": command_id, "title": f"{command_id} acceptance", "retired": reason}
                for command_id, reason in gate.RETIRED_COMMANDS.items()
            ),
        ],
        "scenario": [
            {"id": scenario_id, "title": f"{scenario_id} owner scenario", "run": list(argv)}
            for scenario_id, argv in gate.TRUSTED_SCENARIOS.items()
        ],
    }
    base.update(changes)
    return base


PASSED = "3 passed in 0.12s"
"""What a trusted command prints when its tests pass: pytest's summary."""
SUMMARY_HEADER = "=========== short test summary info ===========\n"
SANDBOX_ARGV = (
    "uv", "run", "--locked", "pytest", "-m", "doctor_sandbox", "-p", "no:cacheprovider", "-n", "0", "-rA",
)  # fmt: skip
"""The sandboxed doctor check's argv. It is no gate item (a hosted runner has no user namespaces or strace), so
the tests below register it as a trusted command with `sandbox_item` to exercise the gate's required-pass and
environment handling and the sandbox module's exit 77 on a runner that can't observe the run."""
_SANDBOX_TEST = (
    "tests/test_release_doctor_sandbox.py::"
    "test_doctor_from_the_packaged_cli_writes_only_its_audit_entry_and_uses_no_network"
)
SANDBOX_REQUIRED = (f"{_SANDBOX_TEST}[fresh]", f"{_SANDBOX_TEST}[seeded]")
SHOWN_LINES = [f"PASSED {test}\n" for test in SANDBOX_REQUIRED]
SHOWN = SUMMARY_HEADER + "".join(SHOWN_LINES)
"""The `-rA` short summary of the sandbox item's required tests, which its exit of 0 must show."""


@pytest.fixture
def sandbox_item(monkeypatch: pytest.MonkeyPatch) -> tuple[str, ...]:
    """Register the sandboxed doctor check as a trusted command that must show its two cases passed and runs
    without an inherited pytest selection or plugin, as it did when it was a gate item."""
    monkeypatch.setitem(gate.TRUSTED_COMMANDS, "doctor-sandbox", SANDBOX_ARGV)
    monkeypatch.setitem(gate.REQUIRED_PASSES, "doctor-sandbox", SANDBOX_REQUIRED)
    monkeypatch.setitem(gate.UNSET_ENV, SANDBOX_ARGV, ("PYTEST_ADDOPTS", "PYTEST_PLUGINS"))
    return SANDBOX_ARGV


@pytest.fixture(autouse=True)
def run_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The gate's run folders go under the test's own directory, as they go under TMPDIR in a real run."""
    folder = tmp_path / "tmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def logged(item: Result) -> Path:
    """The log a command item's row names: the text after `log ` at the end of the evidence."""
    assert "; log " in item.evidence, item
    return Path(item.evidence.rsplit("; log ", 1)[1])


class Runner:
    """Answers each argv from a table and records what ran. An argv not in the table exits 0, with pytest's summary
    of passed tests for a trusted command and no output otherwise."""

    def __init__(self, answers: dict[tuple[str, ...], tuple[int, str]] | None = None) -> None:
        self.answers = answers or {}
        self.ran: list[tuple[str, ...]] = []

    def __call__(self, argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.ran.append(tuple(argv))
        trusted = tuple(argv) in (*gate.TRUSTED_COMMANDS.values(), *gate.TRUSTED_SCENARIOS.values())
        code, out = self.answers.get(tuple(argv), (0, SHOWN + PASSED if trusted else ""))
        return subprocess.CompletedProcess(list(argv), code, out, "bd: boom" if code else "")


def bd(issues: object, code: int = 0) -> dict[tuple[str, ...], tuple[int, str]]:
    argv = ("bd", "list", "--all", "--label", "release:0.3.0", "--json", "--limit", "0")
    return {argv: (code, issues if isinstance(issues, str) else json.dumps(issues))}


def bead(bead_id: str, *labels: str, status: str = "open") -> dict:
    return {"id": bead_id, "status": status, "labels": ["release:0.3.0", *labels]}


def by_id(results: list[Result]) -> dict[str, Result]:
    return {result.id: result for result in results}


# --- trusted commands ---


def test_the_committed_config_configures_every_trusted_command() -> None:
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    assert gate.check_commands_configured(committed).status == PASS
    assert "doctor-sandbox" not in gate.TRUSTED_COMMANDS
    assert "doctor-sandbox" not in {entry["id"] for entry in committed["command"]}
    assert gate.check_candidate(committed, None).status == PASS


@pytest.mark.parametrize(
    ("command", "problem"),
    [
        ({"id": "acceptance-rc1", "run": [*TRUSTED[:-2]]}, "run must be exactly"),
        ({"id": "acceptance-rc1", "run": ["true"]}, "run must be exactly"),
        ({"id": "acceptance-rc1", "run": "uv run pytest -m rc1"}, "list of strings"),
        ({"id": 7, "run": list(TRUSTED)}, "command id must be a string"),
    ],
)
def test_a_command_that_is_not_its_trusted_argv_fails_and_never_runs(command: dict, problem: str) -> None:
    runner = Runner()
    results = run_gate(config(command=[command]), runner, commands_only=True)
    assert by_id(results)["commands-configured"].status == FAIL
    assert problem in by_id(results)["commands-configured"].evidence
    assert runner.ran == []
    assert exit_code(results) == 1


def test_an_extra_or_duplicate_command_fails() -> None:
    extra = {"id": "lint", "run": ["task", "lint"]}
    entry = config()["command"][0]
    for commands, problem in (([entry, extra], "not a trusted command: lint"), ([entry, entry], "duplicate")):
        result = gate.check_commands_configured(config(command=commands))
        assert result.status == FAIL and problem in result.evidence


def test_a_missing_trusted_command_fails() -> None:
    result = gate.check_commands_configured(config(command=[]))
    assert result.status == FAIL and "missing: acceptance-rc1" in result.evidence


# --- the log of each command ---

TRACEBACK = "\n".join(
    ["Traceback (most recent call last):", *[f"  frame {n}" for n in range(40)], "AssertionError: rc.6 flow"]
)


def test_a_failed_command_keeps_its_whole_output_in_a_log_its_row_names() -> None:
    """bhn-78435's rc6 failure left a row of three tail lines; the traceback above them is in the log."""
    runner = Runner({tuple(TRUSTED): (1, TRACEBACK)})
    results = run_gate(config(), runner, commands_only=True)
    item = by_id(results)["acceptance-rc1"]
    assert item.status == FAIL
    log = logged(item)
    assert log.name == "acceptance-rc1.log"
    text = log.read_text(encoding="utf-8")
    assert text == f"$ {' '.join(TRUSTED)}\nexit 1\n--- stdout ---\n{TRACEBACK}\n--- stderr ---\nbd: boom\n"
    assert "frame 0" not in item.evidence


def test_a_passing_command_names_its_log_too() -> None:
    results = run_gate(config(), Runner(), commands_only=True)
    item = by_id(results)["acceptance-rc1"]
    assert item.status == PASS
    assert f"{SHOWN}{PASSED}" in logged(item).read_text(encoding="utf-8")


def test_an_incomplete_command_names_its_log() -> None:
    results = run_gate(config(), Runner({tuple(TRUSTED): (0, "6 skipped in 0.40s")}), commands_only=True)
    item = by_id(results)["acceptance-rc1"]
    assert item.status == INCOMPLETE
    assert "6 skipped in 0.40s" in logged(item).read_text(encoding="utf-8")


def test_every_command_of_a_run_logs_to_one_new_run_folder(run_folders: Path) -> None:
    results = run_gate(config(), Runner(), commands_only=True)
    untagged = [
        command_id for command_id in gate.TRUSTED_COMMANDS if command_id not in gate.CANDIDATE_COMMANDS
    ]
    logs = [logged(by_id(results)[command_id]) for command_id in untagged]
    assert sorted(log.name for log in logs) == sorted(f"{command_id}.log" for command_id in untagged)
    assert {log.parent for log in logs} == set(run_folders.iterdir())
    second = run_gate(config(), Runner(), commands_only=True)
    assert logged(by_id(second)["acceptance-rc1"]).parent != logs[0].parent


def test_an_owner_scenario_logs_like_a_command() -> None:
    cfg = config(candidate=[{**config()["candidate"][0], "owner_scenario": "gate-m1"}])
    runner = Runner({tuple(gate.TRUSTED_SCENARIOS["gate-m1"]): (1, "BENCHHAND_GATE_TEST is not set")})
    results = run_gate(cfg, runner, tag="rc/v0.3.0-rc.1", evidence=ROOT / "missing.toml")
    item = by_id(results)["gate-m1"]
    assert item.status == FAIL
    assert "BENCHHAND_GATE_TEST is not set" in logged(item).read_text(encoding="utf-8")


def test_a_log_that_cannot_be_written_is_named_and_the_status_stands(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(gate, "new_run_folder", lambda: ROOT / "no" / "such" / "folder")
    results = run_gate(config(), Runner({tuple(TRUSTED): (1, "boom")}), commands_only=True)
    item = by_id(results)["acceptance-rc1"]
    assert (item.status, "; log not written: " in item.evidence) == (FAIL, True)
    assert exit_code(results) == 1


# --- exit codes ---


def test_a_passing_command_exits_0_a_failing_one_1() -> None:
    assert exit_code(run_gate(config(), Runner(), commands_only=True)) == 0
    failing = Runner({tuple(TRUSTED): (5, "7194 deselected")})
    results = run_gate(config(), failing, commands_only=True)
    assert by_id(results)["acceptance-rc1"].status == FAIL
    assert "exit 5" in by_id(results)["acceptance-rc1"].evidence
    assert exit_code(results) == 1


def test_a_missing_program_is_incomplete_and_exits_2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gate.shutil, "which", lambda _: None)
    runner = Runner()
    results = run_gate(config(), runner, commands_only=True)
    assert by_id(results)["acceptance-rc1"].status == INCOMPLETE
    assert runner.ran == []
    assert exit_code(results) == 2


def test_a_failure_outranks_an_incomplete_item() -> None:
    results = [Result("a", "a", INCOMPLETE, ""), Result("b", "b", FAIL, ""), Result("c", "c", PASS, "")]
    assert exit_code(results) == 1


def test_an_unknown_exit_is_incomplete_only_with_a_registered_reason() -> None:
    """A command that can't observe what it checks exits UNKNOWN_EXIT and names its reason: incomplete, exit 2.
    The same exit without a registered reason is a failure."""
    named = f"! _pytest.outcomes.Exit: {gate.UNKNOWN_MARK}doctor.sandbox.untraced: strace is not on PATH !"
    results = run_gate(config(), Runner({tuple(TRUSTED): (gate.UNKNOWN_EXIT, named)}), commands_only=True)
    item = by_id(results)["acceptance-rc1"]
    assert (item.status, exit_code(results)) == (INCOMPLETE, 2)
    assert "exit 77: unknown, doctor.sandbox.untraced: strace is not on PATH; log " in item.evidence, item
    for output in (f"{gate.UNKNOWN_MARK}doctor.sandbox.made_up: x", "no reason"):
        results = run_gate(
            config(), Runner({tuple(TRUSTED): (gate.UNKNOWN_EXIT, output)}), commands_only=True
        )
        assert (by_id(results)["acceptance-rc1"].status, exit_code(results)) == (FAIL, 1), output


@pytest.mark.parametrize(
    ("output", "status", "evidence"),
    [
        (PASSED, PASS, "exit 0"),
        ("2 passed, 13 skipped, 2 warnings in 3.10s", PASS, "exit 0"),
        ("========== 2 passed in 3.10s ==========", PASS, "exit 0"),
        (
            "1 passed, 13 skipped in 3.10s",
            INCOMPLETE,
            "the summary reports 1 passed, fewer than the 2 required",
        ),
        ("========== 1 passed in 3.10s ==========", INCOMPLETE, "fewer than the 2 required"),
        ("ssssss\n6 skipped in 0.40s", INCOMPLETE, "exit 0: unknown, pytest.none_passed: 6 skipped"),
        (
            "14 skipped, 7194 deselected in 2.00s",
            INCOMPLETE,
            "pytest.none_passed: 14 skipped, 7194 deselected",
        ),
        ("0 passed, 2 skipped in 1.00s", INCOMPLETE, "pytest.none_passed: 0 passed, 2 skipped"),
        ("", INCOMPLETE, "exit 0: unknown, pytest.none_passed: no pytest summary in the output"),
    ],
    ids=[
        "passed",
        "passed-and-skipped",
        "verbose",
        "one-pass-for-two-required",
        "verbose-one-pass-for-two-required",
        "all-skipped",
        "skipped-and-deselected",
        "zero",
        "no-summary",
    ],
)
def test_an_exit_of_0_passes_only_when_a_test_passed(
    sandbox_item: tuple[str, ...], output: str, status: str, evidence: str
) -> None:
    """An all-skipped run, such as pytest-xdist workers that skip where the observer can't run, exits 0 and is
    never a pass: the gate reports it incomplete with the registered pytest.none_passed."""
    argv = sandbox_item
    results = run_gate(config(), Runner({argv: (0, SHOWN + output)}), commands_only=True)
    item = by_id(results)["doctor-sandbox"]
    assert (item.status, exit_code(results)) == (status, {PASS: 0, INCOMPLETE: 2}[status]), item
    assert evidence in item.evidence, item
    assert gate.NONE_PASSED in gate.UNKNOWN_REASONS


@pytest.mark.parametrize(
    ("shown", "missing"),
    [
        ("", "[fresh], "),
        (SUMMARY_HEADER + SHOWN_LINES[0], "[seeded]"),
        (SHOWN.replace("PASSED", "SKIPPED [1]"), "[fresh], "),
        (SHOWN.replace("[seeded]", "[seeded-other]"), "[seeded]"),
        ("".join(SHOWN_LINES) + SUMMARY_HEADER, "[fresh], "),
    ],
    ids=["none-shown", "seeded-not-shown", "skipped", "another-case", "listed-outside-the-short-summary"],
)
def test_an_exit_of_0_passes_only_when_the_required_tests_are_shown_passed(
    sandbox_item: tuple[str, ...], shown: str, missing: str
) -> None:
    """The doctor-sandbox item passes only when its `-rA` output lists the packaged-doctor cases, fresh and seeded,
    as passed: a run that passed some other test, such as an inherited selection of the observer's own case, is
    incomplete with pytest.required_not_passed."""
    argv = sandbox_item
    results = run_gate(config(), Runner({argv: (0, f"{shown}\n1 passed in 0.10s")}), commands_only=True)
    item = by_id(results)["doctor-sandbox"]
    assert (item.status, exit_code(results)) == (INCOMPLETE, 2), item
    assert f"unknown, {gate.REQUIRED_NOT_PASSED}: not shown passed: " in item.evidence, item
    assert missing in item.evidence, item
    assert gate.REQUIRED_NOT_PASSED in gate.UNKNOWN_REASONS


def test_the_doctor_sandbox_item_runs_without_an_inherited_pytest_selection_or_plugin(
    monkeypatch: pytest.MonkeyPatch, sandbox_item: tuple[str, ...]
) -> None:
    """The gate's own runner drops PYTEST_ADDOPTS and PYTEST_PLUGINS for the doctor-sandbox item, and only for it."""
    seen: list[dict[str, str]] = []

    def run(argv: Sequence[str], **options: object) -> subprocess.CompletedProcess[str]:
        env = options.get("env")
        seen.append(dict(env) if isinstance(env, dict) else dict(os.environ))
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    monkeypatch.setenv("PYTEST_ADDOPTS", "-k test_a_runner_without")
    monkeypatch.setenv("PYTEST_PLUGINS", "some_plugin")
    monkeypatch.setattr(gate.subprocess, "run", run)
    gate.run_process(sandbox_item)
    gate.run_process(["bd", "list"])
    assert not {"PYTEST_ADDOPTS", "PYTEST_PLUGINS"} & set(seen[0]), seen[0]
    assert seen[0]["PATH"] == os.environ["PATH"]
    assert seen[1]["PYTEST_ADDOPTS"] == "-k test_a_runner_without"


def _sandbox_module(env: dict[str, str], ran: list[tuple[str, ...]]) -> gate.Runner:
    """The gate's runner for the doctor-sandbox item: the pinned argv, its pytest run with this interpreter."""

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        ran.append(tuple(argv))
        inner = [sys.executable, "-m", "pytest", *argv[4:], "tests/test_release_doctor_sandbox.py"]
        return subprocess.run(
            inner, cwd=ROOT, env=env, capture_output=True, text=True, check=False, timeout=120
        )

    return run


def _denied_bin(tmp_path: Path) -> Path:
    """A PATH folder whose ``unshare`` can't create a user namespace, beside the real ``uv``."""
    denied = tmp_path / "bin"
    denied.mkdir()
    (denied / "unshare").write_text(
        "#!/bin/sh\necho 'unshare: write failed /proc/self/uid_map: Operation not permitted' >&2\nexit 1\n",
        encoding="utf-8",
    )
    (denied / "unshare").chmod(0o755)
    (denied / "uv").symlink_to(shutil.which("uv") or "uv")
    return denied


@pytest.mark.skipif(shutil.which("uv") is None, reason="the doctor-sandbox item runs under uv")
@pytest.mark.parametrize("inherited", ["", "-n 6"], ids=["serial", "xdist-inherited"])
def test_the_doctor_sandbox_item_is_incomplete_where_user_namespaces_are_denied(
    sandbox_item: tuple[str, ...], tmp_path: Path, inherited: str
) -> None:
    """The real doctor-sandbox module, on a runner whose ``unshare`` can't create a user namespace (an Ubuntu 24.04
    runner without the sysctl), ends unknown before it builds a wheel, and the gate reports it incomplete with
    ``doctor.sandbox.unavailable``: not a pass, and not the failure of a sandbox preflight. An inherited
    ``PYTEST_ADDOPTS=-n 6`` changes nothing: the pinned ``-n 0`` keeps the run serial, so it still exits 77."""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PYTEST_", "COV_"))}
    env["PATH"] = os.pathsep.join([str(_denied_bin(tmp_path)), "/usr/bin", "/bin"])
    if inherited:
        env["PYTEST_ADDOPTS"] = inherited
    ran: list[tuple[str, ...]] = []
    item = gate.check_command(
        _sandbox_module(env, ran),
        {"id": "doctor-sandbox", "run": list(sandbox_item)},
        tmp_path,
    )
    assert ran == [sandbox_item]
    code = "doctor.sandbox.untraced" if sys.platform == "darwin" else "doctor.sandbox.unavailable"
    assert (item.status, f"exit 77: unknown, {code}: " in item.evidence) == (INCOMPLETE, True), item


@pytest.mark.skipif(shutil.which("uv") is None, reason="the doctor-sandbox item runs under uv")
def test_an_inherited_selection_of_another_case_leaves_the_doctor_sandbox_item_incomplete(
    sandbox_item: tuple[str, ...], tmp_path: Path
) -> None:
    """The real doctor-sandbox module, its pinned argv with an inherited ``PYTEST_ADDOPTS='-k
    test_a_runner_without'``: pytest runs only the observer's own case, which passes without a wheel or doctor. The
    gate reports the item incomplete, never a pass: with pytest.required_not_passed where the runner can observe
    the run, or unknown before any test where it can't."""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("PYTEST_", "COV_"))}
    env["PYTEST_ADDOPTS"] = "-k test_a_runner_without"
    ran: list[tuple[str, ...]] = []
    item = gate.check_command(
        _sandbox_module(env, ran),
        {"id": "doctor-sandbox", "run": list(sandbox_item)},
        tmp_path,
    )
    assert item.status == INCOMPLETE, item
    observed = f"exit 0: unknown, {gate.REQUIRED_NOT_PASSED}: not shown passed: " in item.evidence
    assert observed or "exit 77: unknown, doctor.sandbox." in item.evidence, item


# --- the tag against the candidates ---


@pytest.mark.parametrize(
    ("tag", "status", "evidence"),
    [
        ("rc/v0.3.0-rc.1", PASS, "candidate tag rc/v0.3.0-rc.1"),
        ("v0.3.0", PASS, "stable tag v0.3.0"),
        ("rc/v0.4.0-rc.1", FAIL, "not a tag of the configured release 0.3.0"),
        ("rc/v0.3.0-rc.2", FAIL, "no [[candidate]] n = 2"),
        ("v0.3.0-rc.1", INCOMPLETE, "neither"),
        ("refs/tags/v0.3.0", INCOMPLETE, "neither"),
    ],
)
def test_the_tag_must_name_a_configured_candidate(tag: str, status: str, evidence: str) -> None:
    result = gate.check_candidate(config(), tag)
    assert result.status == status and evidence in result.evidence


def test_a_missing_phase_summary_fails_a_tagged_run_and_is_listed_otherwise() -> None:
    absent = config(candidate=[{"n": 1, "summary": "docs/phases/none.md", "acceptance": "acceptance-rc1"}])
    tagged = gate.check_candidate(absent, "rc/v0.3.0-rc.1")
    assert tagged.status == FAIL and "docs/phases/none.md is not in the tree" in tagged.evidence
    untagged = gate.check_candidate(absent, None)
    assert untagged.status == PASS and "needed before the tag" in untagged.evidence


def test_a_candidate_whose_acceptance_is_not_configured_fails() -> None:
    result = gate.check_candidate(config(command=[]), "rc/v0.3.0-rc.1")
    assert result.status == FAIL and "acceptance command acceptance-rc1 is not configured" in result.evidence


PENDING = {"n": 2, "summary": "", "acceptance": "", "cut": "bhn-cut2"}


@pytest.mark.parametrize("tag", ["rc/v0.3.0-rc.2", "rc/v0.3.0-rc.3", "v0.3.0"])
def test_a_candidate_with_nothing_set_yet_fails_every_tag_that_covers_it(tag: str) -> None:
    third = PENDING | {"n": 3, "summary": SUMMARY, "acceptance": "acceptance-rc1"}
    pending = config(candidate=[*config()["candidate"], PENDING, third])
    result = gate.check_candidate(pending, tag)
    assert result.status == FAIL
    assert "rc.2: no acceptance command is set yet" in result.evidence
    assert "rc.2: no phase summary is set yet" in result.evidence


def test_a_candidate_with_nothing_set_yet_leaves_earlier_tags_and_untagged_runs_passing() -> None:
    pending = config(candidate=[*config()["candidate"], PENDING])
    assert gate.check_candidate(pending, "rc/v0.3.0-rc.1").status == PASS
    untagged = gate.check_candidate(pending, None)
    assert untagged.status == PASS and "needed before the tag: rc.2: no acceptance" in untagged.evidence


EVAL_SMOKE = (
    "uv",
    "run",
    "--locked",
    "pytest",
    "-m",
    "eval_smoke",
    "-p",
    "no:xdist",
    "-p",
    "no:randomly",
    "-p",
    "no:cacheprovider",
    "--refuse-skips",
)


def test_the_eval_smoke_command_is_trusted_with_its_exact_argv() -> None:
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    entry = next(command for command in committed["command"] if command["id"] == "acceptance-eval-smoke")
    assert tuple(entry["run"]) == EVAL_SMOKE
    assert gate.TRUSTED_COMMANDS["acceptance-eval-smoke"] == EVAL_SMOKE
    assert gate.check_commands_configured(committed).status == PASS


@pytest.mark.parametrize(
    "changed",
    [
        [
            "uv",
            "run",
            "--locked",
            "pytest",
            "-m",
            "eval",
            "-p",
            "no:xdist",
            "-p",
            "no:randomly",
            "-p",
            "no:cacheprovider",
        ],
        [*EVAL_SMOKE, "--co"],
        list(EVAL_SMOKE[:6]),
        list(EVAL_SMOKE[:-1]),
    ],
    ids=["another marker", "an extra option", "fewer options", "skips allowed"],
)
def test_a_changed_eval_smoke_argv_fails_and_never_runs(changed: list[str]) -> None:
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    for entry in committed["command"]:
        if entry["id"] == "acceptance-eval-smoke":
            entry["run"] = changed
    result = gate.check_commands_configured(committed)
    assert result.status == FAIL
    assert "acceptance-eval-smoke: run must be exactly" in result.evidence


def test_the_committed_candidates_pass_their_own_tag_once_set_and_fail_closed_otherwise() -> None:
    """Each candidate with a summary and an acceptance passes its own tag, and rc.11, M5, is one of them; a candidate
    not set yet (rc.11 with its acceptance taken out), the tag past the last candidate and the stable tag fail. The
    stable tag fails until the owner declares the release ready by changing this test. The candidates, and which of
    them are set, are read from the committed file, since candidates are added and set as the release grows."""
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    listed = gate.candidates(committed)
    cuts = [c.cut for c in listed]
    assert all(cut.startswith("bhn-") for cut in cuts)
    assert len(set(cuts)) == len(cuts), "two candidates share a cut bead"
    configured = {c.n for c in listed if c.summary and c.acceptance}
    assert 11 in configured
    for c in listed:
        status = PASS if c.n in configured else FAIL
        assert gate.check_candidate(committed, f"rc/v0.3.0-rc.{c.n}").status == status, c.n
    unset = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    next(entry for entry in unset["candidate"] if entry["n"] == 11)["acceptance"] = ""
    assert gate.check_candidate(unset, "rc/v0.3.0-rc.11").status == FAIL
    for tag in (f"rc/v0.3.0-rc.{len(listed) + 1}", "v0.3.0"):
        assert gate.check_candidate(committed, tag).status == FAIL, tag


# --- retired commands ---


def test_a_retired_acceptance_is_reported_retired_with_its_reason_and_never_runs() -> None:
    """M5.7 slice (f2), D15: rc.2's and rc.4's acceptances ran on the old layout, which benchhand no longer opens. The
    gate reports each as retired, never as a pass, and runs nothing for it, in a pull request's run and a tag's."""
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    assert set(gate.RETIRED_COMMANDS) == {entry["id"] for entry in committed["command"] if "retired" in entry}
    for tag in (None, "rc/v0.3.0-rc.4", "rc/v0.3.0-rc.9"):
        runner = Runner()
        results = by_id(run_gate(committed, runner, commands_only=True, tag=tag))
        for command_id, reason in gate.RETIRED_COMMANDS.items():
            assert (results[command_id].status, reason in results[command_id].evidence) == (RETIRED, True), (
                tag
            )
        assert not any(argv[-3:-2] in (("rc2",), ("rc4",)) for argv in runner.ran), runner.ran
        assert exit_code(list(results.values())) == 0, tag


@pytest.mark.parametrize(
    "change",
    [
        {"retired": "the old layout went"},
        {"run": ["uv", "run", "--locked", "pytest", "-m", "rc2", "-p", "no:cacheprovider"]},
        {"retired": None},
    ],
    ids=["another reason", "a run beside it", "no reason"],
)
def test_a_retired_acceptance_whose_entry_isnt_the_pinned_one_fails_and_isnt_reported(change: dict) -> None:
    """The reason is pinned in gate.py, as a command's argv is, so an edit to release-gate.toml alone can neither
    retire a live acceptance nor run a retired one."""
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    entry = next(command for command in committed["command"] if command["id"] == "acceptance-rc2")
    entry.update({key: value for key, value in change.items() if value is not None})
    if change.get("retired", "") is None:
        del entry["retired"]
    configured = gate.check_commands_configured(committed)
    assert (configured.status, "acceptance-rc2:" in configured.evidence) == (FAIL, True)
    runner = Runner()
    results = by_id(run_gate(committed, runner, commands_only=True))
    assert "acceptance-rc2" not in results
    assert exit_code(list(results.values())) == 1


def test_a_live_acceptance_retired_only_in_the_config_fails() -> None:
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    entry = next(command for command in committed["command"] if command["id"] == "acceptance-rc3")
    del entry["run"]
    entry["retired"] = "no longer needed"
    configured = gate.check_commands_configured(committed)
    assert configured.status == FAIL
    assert "acceptance-rc3: run must be a list of strings" in configured.evidence


# --- owner scenarios ---

SCENARIO = tuple(gate.TRUSTED_SCENARIOS["gate-m1"])
WITH_SCENARIO = config(
    candidate=[
        {
            "n": 1,
            "summary": SUMMARY,
            "acceptance": "acceptance-rc1",
            "cut": "bhn-cut1",
            "owner_scenario": "gate-m1",
        }
    ]
)


def test_every_committed_owner_scenario_is_named_by_a_candidate_and_every_one_named_is_configured() -> None:
    """A scenario no candidate names never runs, and the gate fails a candidate whose scenario isn't configured
    (`check_candidate`); the scenarios' argv is pinned by `check_commands_configured`."""
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    named = {c.owner_scenario for c in gate.candidates(committed)} - {""}
    configured = {entry["id"] for entry in committed["scenario"]}
    assert named == configured == set(gate.TRUSTED_SCENARIOS)


def test_the_committed_m1_candidate_names_its_owner_scenario_on_gate_test() -> None:
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    rc5 = next(c for c in gate.candidates(committed) if c.n == 5)
    assert (rc5.acceptance, rc5.owner_scenario) == ("acceptance-rc5", "gate-m1")
    scenario = next(entry for entry in committed["scenario"] if entry["id"] == "gate-m1")
    assert tuple(scenario["run"]) == SCENARIO


def test_the_committed_m2_candidate_names_its_owner_scenario_on_gate_test() -> None:
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    rc6 = next(c for c in gate.candidates(committed) if c.n == 6)
    assert (rc6.summary, rc6.acceptance, rc6.owner_scenario) == (
        "docs/phases/phase-2.md",
        "acceptance-rc6",
        "gate-m2",
    )
    scenario = next(entry for entry in committed["scenario"] if entry["id"] == "gate-m2")
    assert tuple(scenario["run"]) == gate.TRUSTED_SCENARIOS["gate-m2"]


def test_the_committed_m3_candidate_names_its_owner_scenario_on_gate_test() -> None:
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    rc9 = next(c for c in gate.candidates(committed) if c.n == 9)
    assert (rc9.summary, rc9.acceptance, rc9.owner_scenario) == (
        "docs/phases/phase-3.md",
        "acceptance-rc9",
        "gate-m3",
    )
    scenario = next(entry for entry in committed["scenario"] if entry["id"] == "gate-m3")
    assert tuple(scenario["run"]) == gate.TRUSTED_SCENARIOS["gate-m3"]


def test_the_committed_m4_candidate_names_its_summary_acceptance_and_owner_scenario_on_gate_test() -> None:
    """rc.10 names M4.R's phase summary, the lamp sheets' acceptance (bead bhn-hdcaj.36, batch K) and the M4 gate,
    each pinned like every other, and its candidate item passes with the summary in the tree."""
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    rc10 = next(c for c in gate.candidates(committed) if c.n == 10)
    assert (rc10.summary, rc10.acceptance, rc10.owner_scenario) == (
        "docs/phases/phase-4.md",
        "acceptance-rc10",
        "gate-m4",
    )
    command = next(entry for entry in committed["command"] if entry["id"] == "acceptance-rc10")
    assert tuple(command["run"]) == gate.TRUSTED_COMMANDS["acceptance-rc10"]
    scenario = next(entry for entry in committed["scenario"] if entry["id"] == "gate-m4")
    assert tuple(scenario["run"]) == gate.TRUSTED_SCENARIOS["gate-m4"]
    result = gate.check_candidate(committed, "rc/v0.3.0-rc.10")
    assert result.status == PASS, result.evidence


def _committed() -> dict:
    return tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))


def _rc12_ready() -> dict:
    """The committed configuration with every candidate before rc.12 that isn't set yet set to rc.1's summary and
    acceptance, so rc.12's own entries decide what its tag runs. Since M5.R each one is set, and this changes none."""
    committed = _committed()
    for candidate in committed["candidate"]:
        if candidate["n"] < 12 and not (candidate["summary"] and candidate["acceptance"]):
            candidate |= {"summary": SUMMARY, "acceptance": "acceptance-rc1"}
    return committed


def test_the_committed_m6_candidate_names_its_summary_acceptance_and_owner_scenario_on_gate_test() -> None:
    """rc.12 names M6.R's phase summary, serve from MCP from installed wheels and the M6 gate, each pinned like every
    other, and its candidate item passes once every earlier candidate is set."""
    committed = _rc12_ready()
    rc12 = next(c for c in gate.candidates(committed) if c.n == 12)
    assert (rc12.summary, rc12.acceptance, rc12.owner_scenario) == (
        "docs/phases/phase-6.md",
        "acceptance-rc12",
        "gate-m6",
    )
    command = next(entry for entry in committed["command"] if entry["id"] == "acceptance-rc12")
    assert tuple(command["run"]) == gate.TRUSTED_COMMANDS["acceptance-rc12"]
    scenario = next(entry for entry in committed["scenario"] if entry["id"] == "gate-m6")
    assert tuple(scenario["run"]) == gate.TRUSTED_SCENARIOS["gate-m6"]
    assert gate.CANDIDATE_COMMANDS["acceptance-rc12"] == 12
    result = gate.check_candidate(committed, "rc/v0.3.0-rc.12")
    assert result.status == PASS, result.evidence


def test_rc12_s_tag_fails_while_an_earlier_candidate_isnt_set() -> None:
    committed = _rc12_ready()
    rc11 = next(c for c in committed["candidate"] if c["n"] == 11)
    rc11 |= {"summary": "", "acceptance": ""}

    result = gate.check_candidate(committed, "rc/v0.3.0-rc.12")

    assert result.status == FAIL and "rc.11: no acceptance command is set yet" in result.evidence, (
        result.evidence
    )


def test_rc12_s_acceptance_runs_only_in_a_gate_that_covers_rc12() -> None:
    """rc.12's acceptance installs every wheel, so a pull request's run without a tag and rc.10's gate leave it out,
    and rc.12's gate and the stable one run it, once."""
    committed = _rc12_ready()
    rc12 = gate.TRUSTED_COMMANDS["acceptance-rc12"]
    for tag in (None, "rc/v0.3.0-rc.10"):
        runner = Runner()
        results = by_id(run_gate(committed, runner, commands_only=True, tag=tag))
        assert rc12 not in runner.ran and "acceptance-rc12" not in results, tag
    for tag in ("rc/v0.3.0-rc.12", "v0.3.0"):
        runner = Runner({rc12: (1, "1 failed in 1.00s")})
        results = by_id(run_gate(committed, runner, commands_only=True, tag=tag))
        assert runner.ran.count(rc12) == 1, tag
        assert results["acceptance-rc12"].status == FAIL, tag


def test_the_committed_m5_candidate_names_its_summary_acceptance_and_owner_scenario() -> None:
    """rc.11 names M5.R's phase summary, M5.6's installed-wheel journey with the backup cases, and the owed M5 gate,
    each pinned like every other, and its candidate item passes with the summary in the tree."""
    committed = _committed()
    rc11 = next(c for c in gate.candidates(committed) if c.n == 11)
    assert (rc11.summary, rc11.acceptance, rc11.owner_scenario) == (
        "docs/phases/phase-5.md",
        "acceptance-rc11",
        "gate-m5",
    )
    command = next(entry for entry in committed["command"] if entry["id"] == "acceptance-rc11")
    assert tuple(command["run"]) == gate.TRUSTED_COMMANDS["acceptance-rc11"]
    result = gate.check_candidate(committed, "rc/v0.3.0-rc.11")
    assert result.status == PASS, result.evidence


# --- the gate's plan: what a candidate tag, a stable tag and --full execute (bhn-7kwqr) ---


def _commands_in(plan: gate.GatePlan) -> set[str]:
    return set(plan.commands) - set(gate.RETIRED_COMMANDS)


def _declared(config: dict, covered: list[int], *, own: bool) -> tuple[set[str], set[str]]:
    """The acceptance ids and owner scenarios the covered candidates declare; with `own`, only the last one's."""
    chosen = [c for c in gate.candidates(config) if c.n in covered]
    if own:
        chosen = chosen[-1:]
    return (
        {c.acceptance for c in chosen if c.acceptance},
        {c.owner_scenario for c in chosen if c.owner_scenario},
    )


def _cutoff_ok(command_id: str, covered: list[int]) -> bool:
    return gate.CANDIDATE_COMMANDS.get(command_id, 0) in {0, *covered}


def test_a_candidate_tag_plans_its_own_acceptance_and_owner_scenario_and_the_quick_items_only() -> None:
    """PR CI tests every commit and a released milestone isn't re-gated, so a candidate's gate leaves the earlier
    candidates' acceptance and owner scenarios out (the plan lists ids; no scenario runs here)."""
    committed = _committed()
    for n in range(1, len(committed["candidate"]) + 1):
        covered = list(range(1, n + 1))
        acceptance, scenarios = _declared(committed, covered, own=True)
        plan = gate.plan_gate(committed, f"rc/v0.3.0-rc.{n}")
        expected = {a for a in acceptance if a not in gate.RETIRED_COMMANDS}
        expected |= {q for q in gate.QUICK_COMMANDS if _cutoff_ok(q, covered)}
        assert _commands_in(plan) == {c for c in expected if _cutoff_ok(c, covered)}, n
        assert set(plan.scenarios) == scenarios, n


def test_a_candidate_that_shares_an_acceptance_and_scenario_with_an_earlier_one_plans_them_once() -> None:
    plan = gate.plan_gate(_committed(), "rc/v0.3.0-rc.8")
    assert plan.commands.count("acceptance-rc6") == 1
    assert plan.scenarios == ("gate-m2",)
    assert "inventory-check" not in plan.commands, "rc.8 doesn't cover rc.10, which the inventory waits for"


def test_a_stable_tag_and_full_plan_every_covered_acceptance_and_owner_scenario() -> None:
    committed = _committed()
    everything = list(range(1, len(committed["candidate"]) + 1))
    acceptance, scenarios = _declared(committed, everything, own=False)
    stable = gate.plan_gate(committed, "v0.3.0")
    assert {a for a in acceptance if a not in gate.RETIRED_COMMANDS} <= _commands_in(stable)
    assert set(stable.scenarios) == scenarios
    last = len(everything)
    assert gate.plan_gate(committed, f"rc/v0.3.0-rc.{last}", full=True) == stable
    covered = gate.plan_gate(committed, "rc/v0.3.0-rc.9", full=True)
    nine_acceptance, nine_scenarios = _declared(committed, list(range(1, 10)), own=False)
    assert set(covered.scenarios) == nine_scenarios
    assert "acceptance-rc10" not in covered.commands, "--full still stops at what the tag covers"
    assert {a for a in nine_acceptance if a not in gate.RETIRED_COMMANDS} <= _commands_in(covered)


def test_quick_checks_stay_in_a_candidate_run_whatever_a_later_candidate_names_as_its_acceptance() -> None:
    """Naming `acceptance-eval-smoke` as a later candidate's acceptance passes reference validation; it must not
    take eval smoke out of an earlier candidate's run."""
    committed = _committed()
    next(c for c in committed["candidate"] if c["n"] == 12)["acceptance"] = "acceptance-eval-smoke"
    assert "acceptance-eval-smoke" in gate.plan_gate(committed, "rc/v0.3.0-rc.10").commands
    next(c for c in committed["candidate"] if c["n"] == 12)["acceptance"] = "inventory-check"
    assert "inventory-check" in gate.plan_gate(committed, "rc/v0.3.0-rc.11").commands


def test_a_malformed_candidate_keeps_the_structured_incomplete_result() -> None:
    committed = _committed()
    committed["candidate"][0]["n"] = True
    results = run_gate(committed, Runner(), commands_only=True, tag="rc/v0.3.0-rc.12")
    assert by_id(results)["candidate"].status == INCOMPLETE
    assert exit_code(results) == 2


def test_a_candidate_gate_runs_only_its_plan_and_full_runs_the_rest() -> None:
    committed = _committed()
    own = Runner(bd([]) | gh(PROTECTED))
    run_gate(committed, own, Path("/nonexistent"), tag="rc/v0.3.0-rc.12")
    plan = gate.plan_gate(committed, "rc/v0.3.0-rc.12")
    assert gate.TRUSTED_COMMANDS["acceptance-rc12"] in own.ran
    assert gate.TRUSTED_SCENARIOS["gate-m6"] in own.ran
    assert gate.TRUSTED_SCENARIOS["gate-m1"] not in own.ran
    assert gate.TRUSTED_COMMANDS["acceptance-rc9"] not in own.ran
    assert plan.scenarios == ("gate-m6",)
    full = Runner(bd([]) | gh(PROTECTED))
    run_gate(committed, full, Path("/nonexistent"), tag="rc/v0.3.0-rc.12", full=True)
    assert all(argv in full.ran for argv in gate.TRUSTED_SCENARIOS.values())


@pytest.mark.parametrize("tag", ["rc/v0.3.0-rc.12", "v0.3.0"])
def test_full_and_commands_only_conflict_and_run_nothing(
    tag: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ran = Runner()
    monkeypatch.setattr(gate, "run_process", ran)
    code = main(["gate", "--tag", tag, "--commands-only", "--full"])
    assert code == 2 and "conflict" in capsys.readouterr().err
    assert ran.ran == []
    results = run_gate(_committed(), ran, commands_only=True, tag=tag, full=True)
    assert exit_code(results) == 2 and ran.ran == []
    assert "conflict" in results[0].evidence


def test_a_run_without_a_tag_plans_every_eligible_acceptance_and_no_scenario() -> None:
    committed = _committed()
    plan = gate.plan_gate(committed, None)
    assert plan.scenarios == ()
    eligible = {
        command_id
        for command_id in gate.TRUSTED_COMMANDS
        if gate.CANDIDATE_COMMANDS.get(command_id, 0) == 0
        and command_id in {entry["id"] for entry in committed["command"]}
    }
    assert _commands_in(plan) == eligible


def test_rc11_s_acceptance_runs_only_in_a_gate_that_covers_rc11_and_its_failure_fails_it() -> None:
    """rc.11's acceptance installs every wheel and builds the lamp, so a pull request's run without a tag and rc.10's
    gate leave it out, and rc.11's and the stable gate run it once; rc.12's gate, being its own candidate's, doesn't. A run that exits nonzero fails the item;
    what makes the real run exit nonzero is checked at its entry point, below."""
    committed = _committed()
    rc11 = gate.TRUSTED_COMMANDS["acceptance-rc11"]
    for tag in (None, "rc/v0.3.0-rc.10"):
        runner = Runner()
        results = by_id(run_gate(committed, runner, commands_only=True, tag=tag))
        assert rc11 not in runner.ran and "acceptance-rc11" not in results, tag
    for tag in ("rc/v0.3.0-rc.11", "v0.3.0"):
        runner = Runner({rc11: (1, "")})
        results = by_id(run_gate(committed, runner, commands_only=True, tag=tag))
        assert runner.ran.count(rc11) == 1, tag
        assert results["acceptance-rc11"].status == FAIL, tag


RC11_CASES = ROOT / "tools/release/acceptance-rc11-cases.txt"
JOURNEY = "tests/test_acceptance_journey.py::"
FCSTD_CASE = JOURNEY + "test_the_lamp_fdm_full_release_holds_the_freecad_document_its_build_made"
KEPT_BY_K = (
    JOURNEY + "test_a_backup_that_left_out_the_large_files_of_the_lamp_fails_the_installed_benchhand_verify"
)
"""The one listed case that ``-k a_backup_that_left_out_the_large_files`` keeps."""
ENTRY_TIMEOUT_S = 600


def _rc11_entry(addopts: str) -> subprocess.CompletedProcess[str]:
    """rc.11's pinned acceptance argv, run from the repository root by this venv's pytest (what `uv run --locked`
    starts), with ``PYTEST_ADDOPTS`` set as a user's shell might leave it."""
    argv = gate.TRUSTED_COMMANDS["acceptance-rc11"]
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    env["PYTEST_ADDOPTS"] = addopts
    return subprocess.run(  # noqa: S603 - this interpreter's pytest with the gate's pinned arguments
        [sys.executable, "-m", *argv[argv.index("pytest") :]],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=ENTRY_TIMEOUT_S,
    )


@pytest.mark.timeout(ENTRY_TIMEOUT_S + 60)
@pytest.mark.parametrize(
    ("addopts", "kept"),
    [
        pytest.param("-k a_backup_that_left_out_the_large_files", {KEPT_BY_K}, id="a -k filter"),
        pytest.param(
            f"--deselect {FCSTD_CASE}", read_cases(RC11_CASES) - {FCSTD_CASE}, id="the FCStd case deselected"
        ),
    ],
)
def test_rc11_s_acceptance_refuses_a_selection_that_leaves_out_an_expected_case_and_names_it(
    addopts: str, kept: frozenset[str]
) -> None:
    """A `-k` or `--deselect` left in ``PYTEST_ADDOPTS`` narrows the real acceptance run; it exits nonzero before any
    case runs, naming each listed case it left out and no other, and never passes on the cases that remain."""
    done = _rc11_entry(addopts)

    out = done.stdout + done.stderr
    assert done.returncode == pytest.ExitCode.USAGE_ERROR, out[-2000:]
    refused = next(line for line in out.splitlines() if "the selection leaves out" in line)
    named = {case for case in read_cases(RC11_CASES) if f"{case}," in f"{refused},"}
    assert named == read_cases(RC11_CASES) - kept, refused
    assert re.search(r"\b\d+ passed\b", out) is None, out[-2000:]


def test_rc11_names_the_owed_m5_gate_and_its_full_gate_fails_until_the_owner_s_run_passes() -> None:
    """rc.11 names `gate-m5`, the owner's own run of M5.6's journey, pinned like every other scenario. Only a full
    gate that covers rc.11 runs it: its test fails as not run without the owner's run, so the gate fails, and passes
    once it passes."""
    committed = _rc12_ready()
    rc11 = next(c for c in gate.candidates(committed) if c.n == 11)
    assert rc11.owner_scenario == "gate-m5"
    scenario = next(entry for entry in committed["scenario"] if entry["id"] == "gate-m5")
    m5 = gate.TRUSTED_SCENARIOS["gate-m5"]
    assert tuple(scenario["run"]) == m5
    earlier = Runner(bd([]) | gh(PROTECTED))
    run_gate(committed, earlier, Path("/nonexistent"), tag="rc/v0.3.0-rc.10")
    assert m5 not in earlier.ran

    owed = Runner(bd([]) | gh(PROTECTED) | {m5: (1, "not run: the owner's M5.6 journey is owed\n1 failed")})
    failed = run_gate(committed, owed, Path("/nonexistent"), tag="rc/v0.3.0-rc.11")
    passing = Runner(bd([]) | gh(PROTECTED))
    passed = run_gate(committed, passing, Path("/nonexistent"), tag="rc/v0.3.0-rc.11")

    assert owed.ran.count(m5) == 1 and passing.ran.count(m5) == 1
    assert by_id(failed)["gate-m5"].status == FAIL and exit_code(failed) == 1
    assert by_id(passed)["gate-m5"].status == PASS, by_id(passed)["gate-m5"]


def test_only_rc12_s_full_gate_runs_gate_m6_and_its_failure_fails_the_gate() -> None:
    committed = _rc12_ready()
    m6 = gate.TRUSTED_SCENARIOS["gate-m6"]
    tag = "rc/v0.3.0-rc.12"
    ci = Runner()
    results = by_id(run_gate(committed, ci, commands_only=True, tag=tag))
    assert m6 not in ci.ran and "gate-m6" not in results
    earlier = Runner(bd([]) | gh(PROTECTED))
    run_gate(committed, earlier, Path("/nonexistent"), tag="rc/v0.3.0-rc.10")
    assert m6 not in earlier.ran

    failing = Runner(
        bd([]) | gh(PROTECTED) | {m6: (1, "step 2: the record declares no held joint\n1 failed")}
    )
    failed = run_gate(committed, failing, Path("/nonexistent"), tag=tag)
    passing = Runner(bd([]) | gh(PROTECTED))
    passed = run_gate(committed, passing, Path("/nonexistent"), tag=tag)

    assert failing.ran.count(m6) == 1 and passing.ran.count(m6) == 1
    assert by_id(failed)["gate-m6"].status == FAIL and exit_code(failed) == 1
    assert by_id(passed)["gate-m6"].status == PASS, by_id(passed)["gate-m6"]


def test_rc10_s_acceptance_runs_only_in_a_gate_that_covers_rc10_and_fails_it_there() -> None:
    """rc.10's acceptance fails on purpose while bead bhn-hdcaj.36's list holds an entry, so a pull request's run
    without a tag and rc.9's gate never invoke it, and rc.10's gate does, and fails (review r1 of #1605)."""
    committed = tomllib.loads((ROOT / "tools/release/release-gate.toml").read_text(encoding="utf-8"))
    rc10 = gate.TRUSTED_COMMANDS["acceptance-rc10"]
    answers = {rc10: (1, "1 failed in 1.00s")}

    for tag in (None, "rc/v0.3.0-rc.9"):
        runner = Runner(answers)
        results = by_id(run_gate(committed, runner, commands_only=True, tag=tag))
        assert rc10 not in runner.ran and "acceptance-rc10" not in results, tag
        assert gate.TRUSTED_COMMANDS["acceptance-rc9"] in runner.ran, tag
    for tag in ("rc/v0.3.0-rc.10", "v0.3.0"):
        runner = Runner(answers)
        results = by_id(run_gate(committed, runner, commands_only=True, tag=tag))
        assert runner.ran.count(rc10) == 1, tag
        assert results["acceptance-rc10"].status == FAIL, tag


def test_only_the_full_gate_runs_the_owner_scenario_and_its_failure_fails_the_tag() -> None:
    issues = bd([bead("bhn-cut1", "rc.1")])
    not_run = Runner(
        issues | gh(PROTECTED) | {SCENARIO: (1, "not run: BENCHHAND_GATE_TEST names no gate-test record")}
    )
    full = run_gate(WITH_SCENARIO, not_run, Path("/nonexistent"), tag="rc/v0.3.0-rc.1")
    assert by_id(full)["gate-m1"].status == FAIL and "not run" in by_id(full)["gate-m1"].evidence
    assert exit_code(full) == 1
    passing = run_gate(
        WITH_SCENARIO, Runner(issues | gh(PROTECTED)), Path("/nonexistent"), tag="rc/v0.3.0-rc.1"
    )
    assert (by_id(passing)["gate-m1"].status, exit_code(passing)) == (PASS, 0)
    ci = Runner()
    results = run_gate(WITH_SCENARIO, ci, commands_only=True, tag="rc/v0.3.0-rc.1")
    assert SCENARIO not in ci.ran and "gate-m1" not in by_id(results)


def test_a_candidate_whose_owner_scenario_is_not_configured_fails() -> None:
    result = gate.check_candidate(config(candidate=WITH_SCENARIO["candidate"], scenario=[]), "rc/v0.3.0-rc.1")
    assert result.status == FAIL and "owner scenario gate-m1 is not configured" in result.evidence


def test_an_owner_scenario_that_is_not_its_trusted_argv_fails_and_never_runs() -> None:
    loose = config(scenario=[{"id": "gate-m1", "run": ["true"]}])
    assert gate.check_commands_configured(loose).status == FAIL
    runner = Runner(bd([bead("bhn-cut1", "rc.1")]) | gh(PROTECTED))
    run_gate(
        loose | {"candidate": WITH_SCENARIO["candidate"]}, runner, Path("/nonexistent"), tag="rc/v0.3.0-rc.1"
    )
    assert ("true",) not in runner.ran


def test_candidates_must_be_numbered_from_1() -> None:
    skipped = config(candidate=[{"n": 2, "summary": SUMMARY, "acceptance": "acceptance-rc1"}])
    result = gate.check_candidate(skipped, None)
    assert result.status == INCOMPLETE and "numbered 1, 2" in result.evidence


# --- tracker items ---


def test_a_candidate_needs_its_rc_beads_closed_but_its_cut_bead() -> None:
    issues = [
        bead("bhn-cut1", "rc.1"),
        bead("bhn-done", "rc.1", status="closed"),
        bead("bhn-open", "rc.1"),
        bead("bhn-later", "rc.2"),
    ]
    results = by_id(run_gate(config(), Runner(bd(issues)), Path("/nonexistent"), tag="rc/v0.3.0-rc.1"))
    assert results["scope-beads"].status == FAIL
    assert results["scope-beads"].evidence == "1 open: bhn-open"


def test_stable_needs_every_release_bead_closed_but_the_allowed_ones() -> None:
    issues = [bead("bhn-epic"), bead("bhn-open", "rc.2")]
    allowed = config(beads={"allowed_open": ["bhn-epic"]})
    result = gate.check_scope_beads(
        gate.tracker_issues(Runner(bd(issues)), "release:0.3.0"), allowed, _tag("v0.3.0")
    )
    assert result.status == FAIL and result.evidence == "1 open: bhn-open"


def test_an_open_stub_fails_stable_and_is_listed_on_a_candidate() -> None:
    issues = gate.tracker_issues(Runner(bd([bead("bhn-stub", "stub", "rc.2")])), "release:0.3.0")
    assert gate.check_stubs(issues, _tag("v0.3.0")).status == FAIL
    on_rc = gate.check_stubs(issues, _tag("rc/v0.3.0-rc.1"))
    assert on_rc.status == PASS and "bhn-stub" in on_rc.evidence


def test_a_bead_without_the_release_label_does_not_count() -> None:
    issues = [{"id": "bhn-x", "status": "open", "labels": ["rc.1"]}]
    assert gate.tracker_issues(Runner(bd(issues)), "release:0.3.0") == []


@pytest.mark.parametrize(
    ("output", "code", "reason"),
    [
        ("", 0, "not JSON"),
        ("{}", 0, "expected a JSON array"),
        (["bhn-x"], 0, "record 0 is not an object"),
        ([{"id": "bhn-x", "status": "open"}], 0, "lacks a valid `labels`"),
        ([{"id": "", "status": "open", "labels": []}], 0, "lacks a valid `id`"),
        # A label that is not a string never equals `release:0.3.0`, so the open bead would drop out unseen.
        (
            [{"id": "bhn-x", "status": "open", "labels": [{"name": "release:0.3.0"}]}],
            0,
            "not a non-empty string",
        ),
        ([{"id": "bhn-x", "status": "open", "labels": ["release:0.3.0", 7]}], 0, "not a non-empty string"),
        ([{"id": "bhn-x", "status": "open", "labels": ["release:0.3.0", ""]}], 0, "not a non-empty string"),
        ("[]", 1, "bd: boom"),
    ],
)
def test_unusable_tracker_output_is_incomplete_never_a_pass(output: object, code: int, reason: str) -> None:
    results = run_gate(config(), Runner(bd(output, code)), Path("/nonexistent"), tag="rc/v0.3.0-rc.1")
    tracker = by_id(results)["tracker"]
    assert tracker.status == INCOMPLETE and reason in tracker.evidence
    assert exit_code(results) == 2


def test_a_missing_bd_is_incomplete() -> None:
    def no_bd(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if argv[0] == "bd":
            raise FileNotFoundError(2, "No such file", argv[0])
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    results = run_gate(config(), no_bd, Path("/nonexistent"), tag="rc/v0.3.0-rc.1")
    tracker = by_id(results)["tracker"]
    assert tracker.status == INCOMPLETE and tracker.evidence == "bd is not installed"


# --- the owner's sign-offs ---


SIGNED = """
[[sign-off]]
candidate = "rc/v0.3.0-rc.1"
approver = "sjors"
date = 2026-12-10
evidence = ["https://github.com/benchhand/benchhand/issues/1"]
"""

TWO = config(
    candidate=[
        {"n": 1, "summary": SUMMARY, "acceptance": "acceptance-rc1"},
        {"n": 2, "summary": SUMMARY, "acceptance": "acceptance-rc1"},
    ]
)


def test_the_first_candidate_needs_no_sign_off(tmp_path: Path) -> None:
    results = gate.check_sign_offs(config(), _tag("rc/v0.3.0-rc.1"), tmp_path / "missing.toml")
    assert [(r.status, r.evidence) for r in results] == [(PASS, "no earlier candidate")]


def test_a_later_candidate_needs_the_owners_sign_off_of_the_one_before(tmp_path: Path) -> None:
    evidence = tmp_path / "release-evidence.toml"
    assert gate.check_sign_offs(TWO, _tag("rc/v0.3.0-rc.2"), evidence)[0].evidence.startswith("evidence file")
    evidence.write_text(SIGNED, encoding="utf-8")
    [result] = gate.check_sign_offs(TWO, _tag("rc/v0.3.0-rc.2"), evidence)
    assert result.status == PASS and result.evidence.startswith("sjors 2026-12-10")
    stable = gate.check_sign_offs(TWO, _tag("v0.3.0"), evidence)
    assert [(r.id, r.status, r.evidence) for r in stable][1] == ("sign-off:rc.2", FAIL, "no record")


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (('"https://github.com', '"http://github.com'), "not https"),
        (('approver = "sjors"', 'approver = " "'), "no approver"),
        (("date = 2026-12-10", 'date = "2026-12-10"'), "not a TOML date"),
        (("date = 2026-12-10", "date = 2026-12-10\nnote = 1"), "unknown keys note"),
    ],
)
def test_a_sign_off_that_does_not_count(tmp_path: Path, change: tuple[str, str], problem: str) -> None:
    evidence = tmp_path / "release-evidence.toml"
    evidence.write_text(SIGNED.replace(*change), encoding="utf-8")
    [result] = gate.check_sign_offs(TWO, _tag("rc/v0.3.0-rc.2"), evidence)
    assert result.status == FAIL and problem in result.evidence


def test_two_sign_offs_of_one_candidate_are_refused(tmp_path: Path) -> None:
    evidence = tmp_path / "release-evidence.toml"
    evidence.write_text(SIGNED + SIGNED, encoding="utf-8")
    [result] = gate.check_sign_offs(TWO, _tag("rc/v0.3.0-rc.2"), evidence)
    assert result.status == FAIL and "two sign-offs of rc/v0.3.0-rc.1" in result.evidence


# --- the tag ruleset ---


REPO = gate.release_repo()
LIST = f"repos/{REPO}/rulesets?includes_parents=true&targets=tag&per_page=100"
PROTECTED = {
    "id": 1,
    "name": "release tags",
    "target": "tag",
    "enforcement": "active",
    "conditions": {"ref_name": {"include": ["refs/tags/rc/v*", "refs/tags/v*"], "exclude": []}},
    "rules": [{"type": "update"}, {"type": "deletion"}, {"type": "creation"}],
    "bypass_actors": [],
}
ADMIN = {"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "always"}


def gh(*rulesets: dict, listed: object = None) -> dict[tuple[str, ...], tuple[int, str]]:
    """The API's answers: the ruleset list, then each ruleset in full."""
    summaries = [{"id": r["id"], "target": r["target"]} for r in rulesets] if listed is None else listed
    answers = {("gh", "api", LIST): (0, json.dumps(summaries))}
    for ruleset in rulesets:
        answers[("gh", "api", f"repos/{REPO}/rulesets/{ruleset['id']}?includes_parents=true")] = (
            0,
            json.dumps(ruleset),
        )
    return answers


def ruleset(**changes: object) -> dict:
    return PROTECTED | changes


def ref_names(include: list[str], exclude: list[str] | None = None) -> dict:
    return {"ref_name": {"include": include, "exclude": exclude or []}}


@pytest.mark.parametrize(
    "rulesets",
    [
        [PROTECTED],
        [ruleset(conditions=ref_names(["~ALL"]))],
        [ruleset(conditions=ref_names(["refs/tags/v*", "refs/tags/other", "refs/tags/rc/v*"]))],
        # One known-safe ruleset is enough; a weaker one beside it takes nothing away.
        [ruleset(id=1, enforcement="evaluate"), ruleset(id=2)],
    ],
)
def test_an_active_ruleset_of_the_known_safe_shape_passes(rulesets: list[dict]) -> None:
    result = gate.check_tag_rulesets(Runner(gh(*rulesets)), REPO)
    assert result.status == PASS, result.evidence
    assert "no bypass actors" in result.evidence


def test_a_ruleset_the_api_returns_without_bypass_actors_passes_as_not_checked() -> None:
    # The default Actions token can't read the bypass list, and the admin keeps it empty (owner decision
    # 2026-12-04). The evidence says so; it never reports the missing list as an empty one.
    result = gate.check_tag_rulesets(Runner(gh(without("bypass_actors"))), REPO)
    assert result.status == PASS, result.evidence
    assert "bypass actors not checked" in result.evidence
    assert "no bypass actors" not in result.evidence


@pytest.mark.parametrize(
    ("rulesets", "reason"),
    [
        ([], "no active tag ruleset"),
        # An exclusion, however narrow, leaves some release tags movable.
        (
            [ruleset(conditions=ref_names(["refs/tags/rc/v*", "refs/tags/v*"], ["refs/tags/v2.*"]))],
            "excludes",
        ),
        ([ruleset(conditions=ref_names(["~ALL"], ["refs/tags/rc/v9*"]))], "excludes"),
        # Anyone who can bypass the ruleset can move a tag between the check and the publication.
        ([ruleset(bypass_actors=[ADMIN])], "bypass"),
        ([ruleset(bypass_actors=[ADMIN | {"bypass_mode": "pull_request"}])], "bypass"),
        ([ruleset(rules=[{"type": "update"}])], "deletion"),
        ([ruleset(rules=[{"type": "deletion"}])], "update"),
        ([ruleset(enforcement="evaluate")], "evaluate"),
        ([ruleset(enforcement="disabled")], "disabled"),
        ([ruleset(target="branch")], "no active tag ruleset"),
        ([ruleset(conditions=ref_names(["refs/tags/v*"]))], "refs/tags/rc/v*"),
        # A glob that happens to cover the patterns is not the known-safe shape.
        ([ruleset(conditions=ref_names(["refs/tags/**"]))], "refs/tags/rc/v*"),
        # The two rules must come from one ruleset.
        ([ruleset(id=1, rules=[{"type": "update"}]), ruleset(id=2, rules=[{"type": "deletion"}])], "update"),
    ],
)
def test_a_ruleset_short_of_the_known_safe_shape_fails(rulesets: list[dict], reason: str) -> None:
    result = gate.check_tag_rulesets(Runner(gh(*rulesets)), REPO)
    assert result.status == FAIL and reason in result.evidence, result.evidence


def without(key: str) -> dict:
    return {k: v for k, v in PROTECTED.items() if k != key}


@pytest.mark.parametrize(
    ("answers", "reason"),
    [
        ({("gh", "api", LIST): (1, "")}, "bd: boom"),
        ({("gh", "api", LIST): (0, "")}, "not JSON"),
        ({("gh", "api", LIST): (0, "{}")}, "expected a JSON array"),
        (gh(listed=[{"id": n, "target": "branch"} for n in range(100)]), "refusing to guess"),
        (gh(listed=[{"id": "1", "target": "tag"}]), "without an integer id"),
        (gh(listed=[{"id": 1, "target": "tag"}]), "not JSON"),
        (gh(ruleset(conditions={"ref_name": {"include": ["refs/tags/v*", 7], "exclude": []}})), "not a list"),
        (gh(ruleset(rules="update")), "rules is not a list"),
        (gh(ruleset(rules=["update"])), "rules is not a list of objects"),
        # Returned, the bypass list must be a list: null is unreadable, not empty.
        (gh(ruleset(bypass_actors=None)), "bypass_actors"),
        (gh(ruleset(conditions={"ref_name": {"include": ["refs/tags/v*"]}})), "exclude"),
        (gh(without("conditions")), "ref_name"),
    ],
)
def test_unreadable_rulesets_are_incomplete_never_a_pass(answers: dict, reason: str) -> None:
    issues = bd([bead("bhn-cut1", "rc.1")])
    results = run_gate(config(), Runner(issues | answers), Path("/nonexistent"), tag="rc/v0.3.0-rc.1")
    rulesets = by_id(results)["tag-rulesets"]
    assert rulesets.status == INCOMPLETE and reason in rulesets.evidence
    assert exit_code(results) == 2


def test_full_mode_needs_the_tag_ruleset() -> None:
    issues = bd([bead("bhn-cut1", "rc.1")])
    protected = run_gate(config(), Runner(issues | gh(PROTECTED)), Path("/nonexistent"), tag="rc/v0.3.0-rc.1")
    assert exit_code(protected) == 0, render(protected)
    bare = run_gate(config(), Runner(issues | gh()), Path("/nonexistent"), tag="rc/v0.3.0-rc.1")
    assert by_id(bare)["tag-rulesets"].status == FAIL
    assert exit_code(bare) == 1
    # The command items never read the tracker or the API.
    runner = Runner()
    run_gate(config(), runner, commands_only=True, tag="rc/v0.3.0-rc.1")
    assert {argv[0] for argv in runner.ran} == {"uv"}


def test_a_missing_gh_is_incomplete() -> None:
    def no_gh(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        if argv[0] == "gh":
            raise FileNotFoundError(2, "No such file", argv[0])
        return Runner(bd([]))(argv)

    results = run_gate(config(), no_gh, Path("/nonexistent"), tag="rc/v0.3.0-rc.1")
    assert by_id(results)["tag-rulesets"].evidence == "gh is not installed"
    assert exit_code(results) == 2


@pytest.mark.parametrize(
    ("answers", "code"),
    [
        (gh(PROTECTED), 0),
        (gh(without("bypass_actors")), 0),
        (gh(ruleset(bypass_actors=[ADMIN])), 1),
        (gh(without("bypass_actors") | {"rules": [{"type": "update"}]}), 1),
        (gh(ruleset(bypass_actors=None)), 2),
    ],
)
def test_the_workflows_ruleset_check_exits_0_only_for_the_known_safe_shape(
    answers: dict, code: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    # release.yml's release jobs run this right before they publish a release, a candidate's or a stable one.
    monkeypatch.setattr(gate, "run_process", Runner(answers))
    assert main(["check-rulesets", "--repo", REPO]) == code


def render(results: list[Result]) -> str:
    return gate.render_markdown(results)


# --- the command line ---


def test_full_mode_without_a_tag_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["gate"]) == 2
    assert "full mode needs --tag" in capsys.readouterr().err


def test_the_tag_command_prints_the_workflow_outputs(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["tag", "rc/v0.3.0-rc.12"]) == 0
    assert capsys.readouterr().out.split() == [
        "tag=rc/v0.3.0-rc.12",
        "kind=rc",
        "base=0.3.0",
        "version=0.3.0rc12",
        "prerelease=true",
    ]
    assert main(["tag", "v0.3"]) == 1


def test_check_config_passes_a_configured_candidate_and_fails_one_that_is_not(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The two items of the gate that run no command: the release workflows' validate jobs call them on every tag.
    assert main(["check-config", "rc/v0.3.0-rc.11"]) == 0
    rows = [line.split()[:2] for line in capsys.readouterr().out.splitlines()]
    assert rows == [["commands-configured", "pass"], ["candidate", "pass"]]
    for tag in ("rc/v0.3.0-rc.13", "v0.3.0"):
        assert main(["check-config", tag]) == 1, tag
        assert ["candidate", "fail"] in [line.split()[:2] for line in capsys.readouterr().out.splitlines()]
    assert main(["check-config", "v0.3"]) == 1


def test_the_module_runs_as_a_script() -> None:
    done = subprocess.run(
        [sys.executable, "-m", "release_gate", "tag", "v0.3.0"],
        capture_output=True,
        text=True,
        check=False,
        cwd=ROOT,
        env={"PYTHONPATH": str(ROOT / "tools/release"), "PATH": ""},
    )
    assert done.returncode == 0 and "version=0.3.0" in done.stdout


# --- the tasks ---

TASK = shutil.which("task")


def task_with_stub_uv(
    tmp_path: Path, task_env: TaskEnv, *args: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run a task with a stand-in for uv that records each argument it gets on a line, and return that argv."""
    assert TASK is not None
    argv_file = tmp_path / "argv"
    stub = tmp_path / "bin" / "uv"
    stub.parent.mkdir()
    stub.write_text(
        f'#!/bin/sh\nfor a in "$@"; do printf "%s\\n" "$a"; done > "{argv_file}"\n', encoding="utf-8"
    )
    stub.chmod(0o755)
    done = subprocess.run(
        [TASK, "--taskfile", str(ROOT / "Taskfile.yml"), "--dir", str(ROOT), *args],
        capture_output=True,
        text=True,
        check=False,
        env=task_env({"PATH": f"{stub.parent}:/usr/bin:/bin", "HOME": str(tmp_path)}),
    )
    argv = argv_file.read_text(encoding="utf-8").splitlines() if argv_file.exists() else []
    return done, argv


@pytest.mark.skipif(TASK is None, reason="needs task")
@pytest.mark.parametrize("recipe", ["release-gate-ci", "release-gate"])
def test_a_task_hands_the_tag_to_the_validator_and_never_to_the_shell(
    tmp_path: Path, recipe: str, task_env: TaskEnv
) -> None:
    """A tag with a quote reaches the gate as one argument, which the validator refuses; the shell runs none of it."""
    marker = tmp_path / "ran"
    tag = f"rc/v0.3.0-rc.1'; touch {marker}; echo '"
    done, argv = task_with_stub_uv(tmp_path, task_env, recipe, "--", tag)
    assert done.returncode == 0, done.stderr
    assert not marker.exists()
    assert argv[:5] == ["run", "--locked", "python", "-m", "release_gate"]
    assert argv[-2:] == ["--tag", tag]
    with pytest.raises(ValueError, match="neither"):
        gate.parse_tag(argv[-1])


@pytest.mark.skipif(TASK is None, reason="needs task")
def test_release_gate_ci_without_a_tag_passes_no_tag(tmp_path: Path, task_env: TaskEnv) -> None:
    done, argv = task_with_stub_uv(tmp_path, task_env, "release-gate-ci")
    assert done.returncode == 0, done.stderr
    assert argv[-1] == "--commands-only"


@pytest.mark.skipif(TASK is None, reason="needs task")
def test_release_gate_ci_reads_an_empty_tag_as_none(tmp_path: Path, task_env: TaskEnv) -> None:
    """A pull request's run passes `-- "${GATE_TAG}"` with the tag empty; the gate must check every candidate."""
    done, argv = task_with_stub_uv(tmp_path, task_env, "release-gate-ci", "--", "")
    assert done.returncode == 0, done.stderr
    assert argv[-1] == "--commands-only"


def _tag(name: str) -> gate.Tag:
    return gate.parse_tag(name)
