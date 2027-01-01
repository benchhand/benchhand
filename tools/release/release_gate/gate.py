# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The release-readiness gate (docs/release/readiness-gate.md).

Exit 0 when every item passes, 1 when an item fails, 2 when an item could not run: a tool is missing, the
tracker output is empty or malformed, or a command reports that this runner can't observe what it checks
(UNKNOWN_EXIT). An exit of 2 is never a pass.

Command-only mode (CI) checks that every pinned command is configured as trusted, checks the tag against the
configured candidates, and runs the commands. Full mode, the default, adds the tracker items, which need `bd`,
the owner's recorded sign-offs of the earlier candidates, and the tag ruleset that keeps a release tag where
the release run found it, read with `gh`.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from . import rulesets
from .tags import RC, STABLE, Tag, parse_tag

PASS, FAIL, INCOMPLETE, RETIRED = "pass", "fail", "incomplete", "retired"

REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG = REPO_ROOT / "tools" / "release" / "release-gate.toml"
EVIDENCE = REPO_ROOT / "tools" / "release" / "release-evidence.toml"
RELEASE_TOML = REPO_ROOT / "release.toml"

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess[str]]

# Each command item runs exactly one trusted argv. A config entry runs only when its `run` equals the argv here,
# so an edit to release-gate.toml alone can't swap in a no-op, a looser selection or another program. pytest
# exits 5 when the marker selects no test, so a candidate whose acceptance tests don't exist fails.
TRUSTED_COMMANDS: dict[str, tuple[str, ...]] = {
    "acceptance-rc1": ("uv", "run", "--locked", "pytest", "-m", "rc1", "-p", "no:cacheprovider"),
    "acceptance-rc3": ("uv", "run", "--locked", "pytest", "-m", "rc3", "-p", "no:cacheprovider"),
    "acceptance-rc5": ("uv", "run", "--locked", "pytest", "-m", "rc5", "-p", "no:cacheprovider"),
    "acceptance-rc6": ("uv", "run", "--locked", "pytest", "-m", "rc6", "-p", "no:cacheprovider"),
    "acceptance-rc9": ("uv", "run", "--locked", "pytest", "-m", "rc9", "-p", "no:cacheprovider"),
    "acceptance-rc10": ("uv", "run", "--locked", "pytest", "-m", "rc10", "-p", "no:cacheprovider"),
    # rc.11's is M5.6's journey from installed wheels, its backups included; a skip fails it, so a host without the
    # FreeCAD the lamp's document needs, or without uv, never passes it, and so does a selection that isn't exactly the
    # listed cases, such as one a `-k` or `--deselect` in PYTEST_ADDOPTS narrowed.
    "acceptance-rc11": (
        "uv",
        "run",
        "--locked",
        "pytest",
        "-m",
        "rc11",
        "-p",
        "no:cacheprovider",
        "--refuse-skips",
        "--expect-cases",
        "tools/release/acceptance-rc11-cases.txt",
    ),
    "acceptance-rc12": ("uv", "run", "--locked", "pytest", "-m", "rc12", "-p", "no:cacheprovider"),
    # The acceptance of every candidate from rc.10 on (spec 017): one stable selector, the simple suite and the corpus
    # replay. The fuzz targets run serially, so no xdist and no random order, and `--refuse-skips` fails a selection
    # with a skip in it, as `task eval-smoke` does.
    "acceptance-eval-smoke": ("uv", "run", "--locked", "pytest", "-m", "eval_smoke", "-p", "no:xdist", "-p", "no:randomly", "-p", "no:cacheprovider", "--refuse-skips"),
    # The behaviour inventory (constitution VIII), checked at the scope freeze before rc.10 and not on every pull request.
    "inventory-check": ("task", "inventory-check"),
}  # fmt: skip
# The quick commands run in every gate, whichever candidate a tag is for and whatever a candidate names as its
# acceptance: a candidate's acceptance setting never moves one out of a run. Every other command is a candidate's
# acceptance and runs only for a candidate that names it, or in a run without a tag.
QUICK_COMMANDS = frozenset({"acceptance-eval-smoke", "inventory-check"})
# A command here runs only in a gate whose tag covers the candidate it names: rc.10's acceptance fails on purpose
# until bead bhn-hdcaj.36 empties its list of what the lamp's sheets can't draw, so a run without a tag (a pull
# request's) and an earlier candidate's gate leave it out. A tag that covers rc.10, its own, a later one or the
# stable tag, runs it. rc.11's and rc.12's install every wheel, as the `wheel` tests do, so only a tag that covers their
# candidate runs each.
CANDIDATE_COMMANDS: dict[str, int] = {
    "acceptance-rc10": 10,
    "inventory-check": 10,
    "acceptance-rc11": 11,
    "acceptance-rc12": 12,
}

# A retired acceptance runs nothing: what it checked went with the old layout, and the row says so, with the reason
# pinned here, so it is never reported as a pass and an edit to release-gate.toml alone can't retire a live command.
# Its entry holds `retired`, equal to the reason here, and no `run`. A candidate may still name it.
RETIRED_COMMANDS: dict[str, str] = {
    "acceptance-rc2": (
        "design-v8.7 §13 retires test_acceptance_rc2 before M5.7d/f; the M5.6 journey replaces it; D15"
    ),
    "acceptance-rc4": (
        "design-v8.7 §1/§13: the old layout's record.validate, profile tools and seal went in M5.7 f2; "
        "the M5.6 journey replaces it; D15, D16"
    ),
}

# The sandboxed doctor check (`pytest -m doctor_sandbox`, tests/test_release_doctor_sandbox.py) is not an item: a
# hosted runner has no unprivileged user namespaces or strace, and the gate has no waiver. It runs by hand on a
# provisioned host (bead bhn-goo6z).

# Each owner scenario runs one trusted argv too, pinned the same way. A scenario runs the milestone gate on the
# owner's own record, which is private and never in this repository, so only the full gate runs it, on the lead's
# machine (`task release-gate -- TAG`), for each candidate the tag covers; `--commands-only`, as CI runs it, doesn't.
# Its test fails, never skips, when the record isn't given, so a tag can't pass the gate without the real record.
TRUSTED_SCENARIOS: dict[str, tuple[str, ...]] = {
    "gate-m1": ("uv", "run", "--locked", "pytest", "-m", "m1_gate", "-p", "no:cacheprovider"),
    "gate-m2": ("uv", "run", "--locked", "pytest", "-m", "m2_gate", "-p", "no:cacheprovider"),
    "gate-m3": ("uv", "run", "--locked", "pytest", "-m", "m3_gate", "-p", "no:cacheprovider"),
    "gate-m4": ("uv", "run", "--locked", "pytest", "-m", "m4_gate", "-p", "no:cacheprovider"),
    "gate-m5": ("uv", "run", "--locked", "pytest", "-m", "m5_gate", "-p", "no:cacheprovider"),
    "gate-m6": ("uv", "run", "--locked", "pytest", "-m", "m6_gate", "-p", "no:cacheprovider"),
}

REQUIRED_PASSES: dict[str, tuple[str, ...]] = {}
"""The tests a command's exit of 0 must show as passed (pytest's `-rA` lines), by command id, so that an inherited
selection can't pass the item with some other test. No item needs one today."""
UNSET_ENV: dict[tuple[str, ...], tuple[str, ...]] = {}
"""What a trusted command's environment drops, so that an inherited selection or plugin doesn't change its run."""

# A command that can't observe what it checks on this runner exits UNKNOWN_EXIT and names one of these reasons in
# its output as `release-gate unknown: <code>: <detail>`. The gate reports it incomplete, never a pass. An exit of
# UNKNOWN_EXIT that names no registered reason is a failure. A command that exits 0 without a test that passed, every
# test skipped or no summary to say, is incomplete with NONE_PASSED; one whose output doesn't show each of its
# REQUIRED_PASSES passed is incomplete with REQUIRED_NOT_PASSED.
UNKNOWN_EXIT = 77
UNKNOWN_MARK = "release-gate unknown: "
NONE_PASSED = "pytest.none_passed"
REQUIRED_NOT_PASSED = "pytest.required_not_passed"
UNKNOWN_REASONS: dict[str, str] = {
    NONE_PASSED: "pytest exited 0, but its summary shows no test that passed: every test skipped, or no summary",
    REQUIRED_NOT_PASSED: "pytest exited 0, but its output doesn't show each of the command's required tests passed",
    "doctor.sandbox.unavailable": "the runner can't set up the doctor sandbox (unshare with user, network and mount "
    "namespaces on Linux)",
    "doctor.sandbox.untraced": "the runner has no process tracer (strace on Linux) that follows doctor and its "
    "children in the sandbox",
}
_SUMMARY = re.compile(r"^=*\s*(?P<counts>\d+ [a-z]+(?:, \d+ [a-z]+)*) in [\d.]+s\b", re.MULTILINE)
"""pytest's last line, `6 passed, 2 skipped in 3.10s`, with or without the `=` around it."""
_UNKNOWN_LINE = re.compile(re.escape(UNKNOWN_MARK) + r"([a-z][a-z_.]*): (.*?)(?: !+)?$", re.MULTILINE)

_ISSUE_KEYS: dict[str, type] = {"id": str, "status": str, "labels": list}
_SIGN_OFF_KEYS = {"candidate", "approver", "date", "evidence"}


@dataclass(frozen=True)
class Result:
    id: str
    title: str
    status: str
    evidence: str


@dataclass(frozen=True)
class Candidate:
    n: int
    summary: str
    acceptance: str
    cut: str
    owner_scenario: str = ""
    """The id of the candidate's owner scenario, a `[[scenario]]` entry, or "" when it has none."""


def run_process(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run a gate command from the repository root, whatever the caller's directory, without the variables
    UNSET_ENV drops for it."""
    unset = UNSET_ENV.get(tuple(argv), ())
    env = {key: value for key, value in os.environ.items() if key not in unset}
    return subprocess.run(argv, capture_output=True, text=True, check=False, cwd=REPO_ROOT, env=env)


# --- configuration -----------------------------------------------------------------------------------------


def _commands(config: dict, key: str = "command") -> tuple[dict[str, dict], list[str]]:
    """The command entries by id, or with `key` the `scenario` entries, and what is wrong with the list."""
    entries: dict[str, dict] = {}
    problems: list[str] = []
    for entry in config.get(key, []):
        if not isinstance(entry, dict):
            problems.append("a command entry is not a table")
        elif not isinstance(entry.get("id"), str):
            problems.append(f"command id must be a string, got {entry.get('id')!r}")
        elif entry["id"] in entries:
            problems.append(f"duplicate command: {entry['id']}")
        else:
            entries[entry["id"]] = entry
    return entries, problems


def _pin_problem(
    command_id: str, argv: object, pins: dict[str, tuple[str, ...]] = TRUSTED_COMMANDS
) -> str | None:
    """Why `argv` is not the trusted argv of `command_id` in `pins`, or None."""
    trusted = pins[command_id]
    if not isinstance(argv, list) or not all(isinstance(word, str) for word in argv):
        return "run must be a list of strings"
    if tuple(argv) != trusted:
        return f"run must be exactly `{' '.join(trusted)}`"
    return None


def _configured_problems(config: dict, key: str, pins: dict[str, tuple[str, ...]]) -> list[str]:
    """What is wrong with the `key` entries against `pins`: a missing, extra, duplicate or unpinned entry."""
    entries, problems = _commands(config, key)
    missing = [command for command in pins if command not in entries]
    if missing:
        problems.append(f"missing: {', '.join(missing)}")
    retired = RETIRED_COMMANDS if key == "command" else {}
    extra = [command for command in entries if command not in pins and command not in retired]
    if extra:
        problems.append(f"not a trusted {key}: {', '.join(extra)}")
    for command in pins:
        if command in entries:
            bad = _pin_problem(command, entries[command].get("run"), pins)
            if bad:
                problems.append(f"{command}: {bad}")
    problems += [
        problem for command in retired for problem in _retired_problems(command, entries.get(command))
    ]
    return problems


def _retired_problems(command_id: str, entry: dict | None) -> list[str]:
    """What is wrong with the entry of a retired command: it is missing, it holds a `run`, or its `retired` reason
    isn't the pinned one."""
    if entry is None:
        return [f"missing: {command_id}"]
    problems = []
    if "run" in entry:
        problems.append(f"{command_id}: a retired command has no run")
    if entry.get("retired") != RETIRED_COMMANDS[command_id]:
        problems.append(f"{command_id}: retired must be exactly `{RETIRED_COMMANDS[command_id]}`")
    return problems


def check_commands_configured(config: dict) -> Result:
    """Fail unless every trusted command and owner scenario is configured with its trusted argv, and nothing else
    is."""
    title = "Every pinned command is configured as trusted"
    problems = _configured_problems(config, "command", TRUSTED_COMMANDS)
    problems += _configured_problems(config, "scenario", TRUSTED_SCENARIOS)
    if problems:
        return Result("commands-configured", title, FAIL, "; ".join(problems))
    trusted = ", ".join([*TRUSTED_COMMANDS, *TRUSTED_SCENARIOS])
    return Result("commands-configured", title, PASS, f"{trusted}; retired: {', '.join(RETIRED_COMMANDS)}")


def _candidate(entry: object) -> Candidate:
    if not isinstance(entry, dict):
        raise TypeError("a candidate entry is not a table")
    n, summary, acceptance, cut = (entry.get(key) for key in ("n", "summary", "acceptance", "cut"))
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        raise ValueError(f"candidate n must be a positive integer, got {n!r}")
    if not isinstance(summary, str) or not isinstance(acceptance, str):
        raise ValueError(
            f'candidate {n} needs a `summary` path and an `acceptance` command id, or "" until set'
        )
    if cut is not None and not isinstance(cut, str):
        raise ValueError(f"candidate {n}: `cut` must be a bead id")
    scenario = entry.get("owner_scenario", "")
    if not isinstance(scenario, str):
        raise ValueError(f"candidate {n}: `owner_scenario` must be a scenario id")
    return Candidate(n, summary, acceptance, cut or "", scenario)


def candidates(config: dict) -> list[Candidate]:
    """The configured candidates, numbered 1, 2, ... in order. Raises ValueError or TypeError otherwise."""
    raw = config.get("candidate", [])
    if not isinstance(raw, list):
        raise TypeError("`candidate` must be an array of tables")
    parsed = [_candidate(entry) for entry in raw]
    numbers = [candidate.n for candidate in parsed]
    if numbers != list(range(1, len(parsed) + 1)):
        raise ValueError(f"candidates must be numbered 1, 2, ... in order, got {numbers}")
    return parsed


def release_version(config: dict) -> str:
    version = config.get("release", {}).get("version")
    if not isinstance(version, str) or not version:
        raise ValueError("release-gate.toml needs [release] version")
    return version


def release_label(config: dict) -> str:
    return f"release:{release_version(config)}"


# --- the tag against the configured candidates -------------------------------------------------------------


def _candidate_problems(
    candidate: Candidate, commands: dict[str, dict], scenarios: dict[str, dict]
) -> tuple[list[str], list[str]]:
    """What is wrong with a candidate's entry, and what it still lacks before its tag: a phase summary in the
    tree, and an acceptance command once the lead sets one. An empty `summary` or `acceptance` is not set yet. An
    owner scenario, when the candidate names one, must be configured."""
    name = f"rc.{candidate.n}"
    problems, pending = [], []
    if candidate.owner_scenario and candidate.owner_scenario not in scenarios:
        problems.append(f"{name}: its owner scenario {candidate.owner_scenario} is not configured")
    if not candidate.acceptance:
        pending.append(f"{name}: no acceptance command is set yet")
    elif candidate.acceptance not in commands:
        problems.append(f"{name}: its acceptance command {candidate.acceptance} is not configured")
    if not candidate.summary:
        pending.append(f"{name}: no phase summary is set yet")
    elif not (REPO_ROOT / candidate.summary).is_file():
        pending.append(f"{name}: its phase summary {candidate.summary} is not in the tree")
    return problems, pending


def _scope(tag: Tag | None, listed: list[Candidate]) -> tuple[list[Candidate], str]:
    """The candidates a run for `tag` covers, and how the run reads its tag."""
    if tag is None:
        return listed, "no --tag, so every configured candidate is checked"
    if tag.kind == RC:
        return [c for c in listed if c.n <= (tag.candidate or 0)], f"candidate tag {tag.name}"
    return listed, f"stable tag {tag.name}"


def _covered(config: dict, tag: Tag | None) -> tuple[list[Candidate], str, str | None]:
    """The candidates a run for `tag` covers, how it reads the tag, and why the tag fails, if it does.
    Raises ValueError or TypeError on a malformed configuration."""
    version, listed = release_version(config), candidates(config)
    if tag is not None and tag.base != version:
        return [], "", f"{tag.name} is not a tag of the configured release {version}"
    covered, reading = _scope(tag, listed)
    if tag is not None and tag.kind == RC and len(covered) < (tag.candidate or 0):
        return [], reading, f"{reading}: no [[candidate]] n = {tag.candidate} is configured"
    if not covered:
        return [], reading, f"{reading}: no candidate is configured"
    return covered, reading, None


def check_candidate(config: dict, tag_name: str | None) -> Result:
    """The tag names the configured release, its candidate is configured, and each candidate up to it has its
    acceptance command configured and its phase summary in the tree. Without a tag (a pull request run) what a
    candidate still lacks (a summary, an acceptance command not set yet) is listed, not failed: it is needed
    before that candidate's tag, and a tag that covers the candidate fails until then."""
    title = "The tag's candidate is configured, with its phase summary and acceptance"
    try:
        tag = None if tag_name is None else parse_tag(tag_name)
        covered, reading, refusal = _covered(config, tag)
    except (TypeError, ValueError) as err:
        return Result("candidate", title, INCOMPLETE, str(err))
    if refusal is not None:
        return Result("candidate", title, FAIL, refusal)
    commands, _ = _commands(config)
    scenarios, _ = _commands(config, "scenario")
    problems: list[str] = []
    missing: list[str] = []
    for candidate in covered:
        found, pending = _candidate_problems(candidate, commands, scenarios)
        problems += found
        missing += pending
    if problems or (missing and tag is not None):
        return Result("candidate", title, FAIL, f"{reading}: " + "; ".join(problems + missing))
    summaries = ", ".join(f"rc.{c.n} {c.summary}" for c in covered if c.summary)
    later = f"; needed before the tag: {'; '.join(missing)}" if missing else ""
    return Result("candidate", title, PASS, f"{reading}; {summaries}{later}")


# --- commands ----------------------------------------------------------------------------------------------


def _unknown_reason(output: str) -> str | None:
    """The registered reason an UNKNOWN_EXIT run names, as `<code>: <detail>`, or None."""
    for code, detail in _UNKNOWN_LINE.findall(output):
        if code in UNKNOWN_REASONS:
            return f"{code}: {detail.strip()}"
    return None


def _none_passed(output: str) -> str | None:
    """Why a pytest run that exited 0 isn't a pass, as `<code>: <detail>`, or None when a test passed."""
    summaries = _SUMMARY.findall(output)
    if not summaries:
        return f"{NONE_PASSED}: no pytest summary in the output"
    counts = summaries[-1]
    return None if re.search(r"\b[1-9]\d* passed\b", counts) else f"{NONE_PASSED}: {counts}"


def _short_summary(output: str) -> str:
    """The text after pytest's last `short test summary info` header, where `-rA` lists each test it ran, or ''.
    A test's own captured output, which `-rA` prints earlier, is not in it."""
    _, header, section = output.rpartition("short test summary info")
    return section if header else ""


def _passed_count(output: str) -> int:
    """The number pytest's last summary line reports as passed, or 0."""
    summaries = _SUMMARY.findall(output)
    found = re.search(r"\b(\d+) passed\b", summaries[-1]) if summaries else None
    return int(found[1]) if found else 0


def _required_not_passed(command_id: str, output: str) -> str | None:
    """Which of the command's REQUIRED_PASSES the short summary of its `-rA` output doesn't list as
    `PASSED <test>`, or None. A summary line that reports fewer passes than there are required tests contradicts
    the list, so it is the same incomplete."""
    required = REQUIRED_PASSES.get(command_id, ())
    passed = set(re.findall(r"^PASSED (\S+)", _short_summary(output), re.MULTILINE))
    missing = [test.rsplit("::", 1)[-1] for test in required if test not in passed]
    if missing:
        return f"{REQUIRED_NOT_PASSED}: not shown passed: {', '.join(missing)}"
    count = _passed_count(output)
    if count < len(required):
        return f"{REQUIRED_NOT_PASSED}: the summary reports {count} passed, fewer than the {len(required)} required"
    return None


def _vacuous(command_id: str, argv: Sequence[str], output: str) -> str | None:
    """Why a pytest command's exit of 0 isn't a pass, or None."""
    if "pytest" not in argv:
        return None
    return _none_passed(output) or _required_not_passed(command_id, output)


def new_run_folder() -> Path:
    """A fresh folder for the logs of one gate run, under the temporary directory (TMPDIR)."""
    return Path(tempfile.mkdtemp(prefix="release-gate-"))


def _write_log(
    logs: Path, command_id: str, argv: Sequence[str], done: subprocess.CompletedProcess[str]
) -> str:
    """Write the command's whole stdout and stderr to `<logs>/<command_id>.log`, and return the row's pointer to
    it. A log that can't be written is named in the row, so a missing log is never read as an empty one."""
    path = logs / f"{command_id}.log"
    text = (
        f"$ {' '.join(argv)}\nexit {done.returncode}\n"
        f"--- stdout ---\n{done.stdout}\n--- stderr ---\n{done.stderr}\n"
    )
    try:
        path.write_text(text, encoding="utf-8")
    except OSError as err:
        return f"log not written: {err}"
    return f"log {path}"


def check_command(runner: Runner, entry: dict, logs: Path) -> Result:
    """Run one trusted command and keep its full output in `logs`; a missing program, an unknown exit with a
    registered reason, or an exit of 0 where no test passed or a required test isn't shown passed, is
    incomplete. Every row of a command that ran names its log."""
    argv: list[str] = entry["run"]
    title = str(entry.get("title") or entry["id"])
    if shutil.which(argv[0]) is None:
        return Result(entry["id"], title, INCOMPLETE, f"{argv[0]} is not installed")
    done = runner(argv)
    command = f"`{' '.join(argv)}` exit {done.returncode}"
    kept = _write_log(logs, entry["id"], argv, done)
    if done.returncode == 0:
        vacuous = _vacuous(entry["id"], argv, done.stdout)
        if vacuous is not None:
            return Result(entry["id"], title, INCOMPLETE, f"{command}: unknown, {vacuous}; {kept}")
        return Result(entry["id"], title, PASS, f"{command}; {kept}")
    reason = _unknown_reason(f"{done.stdout}\n{done.stderr}") if done.returncode == UNKNOWN_EXIT else None
    if reason is not None:
        return Result(entry["id"], title, INCOMPLETE, f"{command}: unknown, {reason}; {kept}")
    tail = (done.stdout + done.stderr).strip().splitlines()[-3:]
    return Result(entry["id"], title, FAIL, f"{command}: {' / '.join(tail)}; {kept}")


@dataclass(frozen=True)
class GatePlan:
    """What a gate run executes, as ids: the `[[command]]` items (retired ones included, which run nothing) and the
    `[[scenario]]` items, in configuration order."""

    commands: tuple[str, ...]
    scenarios: tuple[str, ...]


def _covered_candidates(config: dict, tag_name: str | None) -> list[Candidate]:
    """The candidates a gate for `tag_name` covers: none without a tag, or for a tag that fails check_candidate's
    reading, which reports why."""
    if tag_name is None:
        return []
    try:
        covered, _, refusal = _covered(config, parse_tag(tag_name))
    except (TypeError, ValueError):
        return []
    return [] if refusal is not None else covered


def plan_gate(config: dict, tag_name: str | None, *, full: bool = False) -> GatePlan:
    """The command and scenario items a run for `tag_name` executes (docs/release/readiness-gate.md).

    A candidate tag runs the candidate's own acceptance and owner scenario, and the quick commands: those no
    the fixed QUICK_COMMANDS, whatever a candidate names as its acceptance. A retired command is always listed;
    it runs nothing. PR CI tests every commit and a released milestone isn't re-gated, so an
    earlier candidate's acceptance and owner scenario don't run. A stable tag, `full`, or a run without a tag
    (CI's, which runs no scenario) keeps every candidate the tag covers. A CANDIDATE_COMMANDS command runs only
    when the tag covers its candidate."""
    entries, _ = _commands(config)
    scenarios, _ = _commands(config, "scenario")
    covered = _covered_candidates(config, tag_name)
    own = covered
    if covered and not full and parse_tag(tag_name or "").kind == RC:
        own = [c for c in covered if c.n == max(x.n for x in covered)]
    wanted = {c.acceptance for c in own}
    numbers = {c.n for c in covered}
    runs = [
        command_id
        for command_id in entries
        if (command_id in TRUSTED_COMMANDS or command_id in RETIRED_COMMANDS)
        and (
            command_id in RETIRED_COMMANDS
            or tag_name is None
            or command_id in QUICK_COMMANDS
            or command_id in wanted
        )
        and CANDIDATE_COMMANDS.get(command_id, 0) in numbers | {0}
    ]
    chosen = [c.owner_scenario for c in own if c.owner_scenario in scenarios]
    return GatePlan(tuple(runs), tuple(dict.fromkeys(chosen)))


def _command_results(
    config: dict, runner: Runner, logs: Path, tag_name: str | None = None, *, full: bool = False
) -> list[Result]:
    """Run the commands of the plan that are configured as trusted, and report the retired ones;
    check_commands_configured reports the rest."""
    entries, _ = _commands(config)
    planned = plan_gate(config, tag_name, full=full).commands
    ran = [
        check_command(runner, entries[command_id], logs)
        for command_id in planned
        if command_id in TRUSTED_COMMANDS and _pin_problem(command_id, entries[command_id].get("run")) is None
    ]
    return ran + [
        Result(command_id, str(entry.get("title") or command_id), RETIRED, f"retired, nothing run: {reason}")
        for command_id, reason in RETIRED_COMMANDS.items()
        if command_id in planned
        and (entry := entries.get(command_id)) is not None
        and not _retired_problems(command_id, entry)
    ]


def _scenario_results(
    config: dict, runner: Runner, tag: Tag, logs: Path, *, full: bool = False
) -> list[Result]:
    """Run the owner scenarios of the plan, when they are configured as trusted. Full mode only: a scenario needs
    the owner's private record, which the lead's machine holds and CI doesn't."""
    entries, _ = _commands(config, "scenario")
    return [
        check_command(runner, entries[scenario], logs)
        for scenario in plan_gate(config, tag.name, full=full).scenarios
        if _pin_problem(scenario, entries[scenario].get("run"), TRUSTED_SCENARIOS) is None
    ]


# --- tracker -----------------------------------------------------------------------------------------------


def _check_record(issue: object, index: int, what: str) -> None:
    """Raise unless a tracker record carries every key the checks read, each of its kind."""
    if not isinstance(issue, dict):
        raise TypeError(f"{what}: record {index} is not an object")
    for key, kind in _ISSUE_KEYS.items():
        value = issue.get(key)
        if not isinstance(value, kind) or (kind is str and not value):
            raise ValueError(f"{what}: record {index} lacks a valid `{key}`")
    # A label that is not a string never equals the release label, so the bead would drop out of every check.
    if not all(isinstance(label, str) and label for label in issue["labels"]):
        raise TypeError(f"{what}: record {index} has a label that is not a non-empty string")


def tracker_issues(runner: Runner, label: str) -> list[dict]:
    """The tracker's beads with `label` that are not closed.

    Raises RuntimeError, ValueError or TypeError unless `bd` prints a JSON array of objects that carry the keys
    the checks read, so empty or malformed output is never "nothing open". `--all` lists every status: without
    it, `bd list` hides closed beads and its default filter could hide an open one too.
    """
    done = runner(["bd", "list", "--all", "--label", label, "--json", "--limit", "0"])
    what = f"bd list --label {label}"
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or f"{what} failed")
    try:
        issues = json.loads(done.stdout)
    except json.JSONDecodeError as err:
        raise ValueError(f"{what}: output is not JSON ({err.msg})") from err
    if not isinstance(issues, list):
        raise TypeError(f"{what}: expected a JSON array")
    for index, issue in enumerate(issues):
        _check_record(issue, index, what)
    return [issue for issue in issues if issue["status"] != "closed" and label in issue["labels"]]


def _open_ids(
    issues: Sequence[dict], *, label: str | None = None, skip: frozenset[str] | set[str] = frozenset()
) -> list[str]:
    return sorted(i["id"] for i in issues if (label is None or label in i["labels"]) and i["id"] not in skip)


def check_scope_beads(issues: Sequence[dict], config: dict, tag: Tag) -> Result:
    """On rc.N every bead labelled `rc.N` is closed but the cut bead; on a stable tag every bead of the release
    is closed. `[beads] allowed_open` lists the ids that may stay open."""
    allowed = set(config.get("beads", {}).get("allowed_open", []))
    if tag.kind == STABLE:
        title = f"All {release_label(config)} beads closed"
        open_ids = _open_ids(issues, skip=allowed)
    else:
        title = f"All rc.{tag.candidate} beads closed but its cut bead"
        cut = next((c.cut for c in candidates(config) if c.n == tag.candidate), "")
        open_ids = _open_ids(issues, label=f"rc.{tag.candidate}", skip=allowed | {cut})
    if open_ids:
        return Result("scope-beads", title, FAIL, f"{len(open_ids)} open: {', '.join(open_ids)}")
    return Result("scope-beads", title, PASS, "none open")


def check_stubs(issues: Sequence[dict], tag: Tag) -> Result:
    """No open `stub` bead of the release on a stable tag; a candidate only lists them."""
    title = "No open stub bead in the release"
    open_ids = _open_ids(issues, label="stub")
    listing = f"{len(open_ids)} open: {', '.join(open_ids)}" if open_ids else "none open"
    if tag.kind == STABLE:
        return Result("stubs", title, FAIL if open_ids else PASS, listing)
    return Result("stubs", title, PASS, f"reported only before stable; {listing}")


# --- the owner's sign-offs ---------------------------------------------------------------------------------


def _sign_off_problem(record: dict) -> str | None:
    """Why a recorded sign-off does not count, or None."""
    unknown = sorted(set(record) - _SIGN_OFF_KEYS)
    if unknown:
        return f"unknown keys {', '.join(unknown)}"
    links = record.get("evidence")
    if not isinstance(links, list) or not links:
        return "no evidence links"
    for link in links:
        parsed = urlparse(link) if isinstance(link, str) else None
        if parsed is None or parsed.scheme != "https" or not parsed.netloc:
            return f"evidence link is not https: {link!r}"
    approver = record.get("approver")
    if not isinstance(approver, str) or not approver.strip():
        return "no approver"
    if not isinstance(record.get("date"), date):
        return "date is not a TOML date (YYYY-MM-DD)"
    return None


def _sign_offs(path: Path) -> dict[str, dict]:
    """The sign-off records by candidate tag. Raises ValueError on an unreadable file or a duplicate."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise ValueError(f"evidence file {path.name} unusable: {err}") from err
    records = data.get("sign-off", [])
    if set(data) - {"sign-off"} or not isinstance(records, list):
        raise ValueError(f"{path.name}: holds only [[sign-off]] tables")
    by_tag: dict[str, dict] = {}
    for record in records:
        tag = record.get("candidate") if isinstance(record, dict) else None
        if not isinstance(tag, str):
            raise ValueError(f"{path.name}: a sign-off without a `candidate` tag")
        if tag in by_tag:
            raise ValueError(f"{path.name}: two sign-offs of {tag}")
        by_tag[tag] = record
    return by_tag


def check_sign_offs(config: dict, tag: Tag, evidence: Path) -> list[Result]:
    """The owner signed off every earlier candidate: rc.1 to rc.N-1 before rc.N, every candidate before stable.
    The sign-off of a candidate comes after the owner tried it, so a candidate's own sign-off gates the next."""
    listed = candidates(config)
    due = [c for c in listed if tag.kind == STABLE or c.n < (tag.candidate or 0)]
    if not due:
        return [
            Result("sign-offs", "The owner signed off the earlier candidates", PASS, "no earlier candidate")
        ]
    try:
        records = _sign_offs(evidence)
    except ValueError as err:
        records, unusable = {}, str(err)
    else:
        unusable = ""
    results = []
    for candidate in due:
        name = f"rc/v{tag.base}-rc.{candidate.n}"
        title = f"The owner signed off {name} ({candidate.summary or 'no phase summary set'})"
        record = records.get(name)
        problem = unusable or ("no record" if record is None else _sign_off_problem(record))
        if problem or record is None:
            results.append(Result(f"sign-off:rc.{candidate.n}", title, FAIL, problem or "no record"))
        else:
            detail = f"{record['approver']} {record['date']}: {', '.join(record['evidence'])}"
            results.append(Result(f"sign-off:rc.{candidate.n}", title, PASS, detail))
    return results


# --- the tag ruleset ---------------------------------------------------------------------------------------


def release_repo(path: Path = RELEASE_TOML) -> str:
    """The repository release.toml names (ADR-0015). Raises ValueError when it names none."""
    try:
        repo = tomllib.loads(path.read_text(encoding="utf-8")).get("repo")
    except (OSError, tomllib.TOMLDecodeError) as err:
        raise ValueError(f"{path.name} unusable: {err}") from err
    if not isinstance(repo, str) or repo.count("/") != 1:
        raise ValueError(f'{path.name} needs repo = "owner/name"')
    return repo


def _gh_json(runner: Runner, url: str) -> object:
    done = runner(["gh", "api", url])
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or f"gh api {url} failed")
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError as err:
        raise ValueError(f"gh api {url}: output is not JSON ({err.msg})") from err


def check_tag_rulesets(runner: Runner, repo: str) -> Result:
    """A tag ruleset of the known-safe shape (rulesets.py) protects `rc/v*` and `v*`, so a release tag can't move
    between the release run's check and the publication. Raises when the rulesets can't be read."""
    title = "Release tags can't be moved or deleted (tag ruleset)"
    safe, problems = rulesets.safe_ruleset(rulesets.tag_rulesets(lambda url: _gh_json(runner, url), repo))
    if safe is None:
        return Result("tag-rulesets", title, FAIL, f"{repo}: " + "; ".join(problems))
    patterns = " and ".join(rulesets.REQUIRED_INCLUDES)
    evidence = (
        f"{repo}: {rulesets.label(safe)} restricts update and deletion of {patterns}, no exclusions, "
        f"{rulesets.bypass_evidence(safe)}"
    )
    return Result("tag-rulesets", title, PASS, evidence)


def tag_ruleset_results(runner: Runner, repo: str) -> list[Result]:
    """The ruleset item as the gate reports it: an unreadable ruleset or a missing `gh` is incomplete."""
    return _guard(
        "tag-rulesets",
        "Release tags can't be moved or deleted (tag ruleset)",
        lambda: [check_tag_rulesets(runner, repo)],
    )


# --- the run -----------------------------------------------------------------------------------------------


def _guard(result_id: str, title: str, check: Callable[[], list[Result]]) -> list[Result]:
    try:
        return check()
    except FileNotFoundError as err:
        return [Result(result_id, title, INCOMPLETE, f"{err.filename} is not installed")]
    except (RuntimeError, TypeError, ValueError) as err:
        return [Result(result_id, title, INCOMPLETE, str(err))]


def _tracker_results(config: dict, runner: Runner, tag: Tag) -> list[Result]:
    issues = tracker_issues(runner, release_label(config))
    return [check_scope_beads(issues, config, tag), check_stubs(issues, tag)]


def run_gate(  # noqa: PLR0913 - the run's inputs, the modes keyword-only
    config: dict,
    runner: Runner = run_process,
    evidence: Path = EVIDENCE,
    *,
    commands_only: bool = False,
    tag: str | None = None,
    full: bool = False,
) -> list[Result]:
    """Every item of the plan (plan_gate), or with `commands_only` the configuration, candidate and command
    items. Full mode needs a tag and reads the tag rulesets of the repository release.toml names. A candidate tag
    runs its own acceptance and owner scenario; a stable tag or `full` runs those of every candidate the tag
    covers. Each command's full output goes to a log in a new run folder under TMPDIR, which its row names."""
    if commands_only and full:
        return [
            Result(
                "mode",
                "The run's mode",
                INCOMPLETE,
                "--commands-only and --full conflict: commands-only runs no scenario, so it can't be full",
            )
        ]
    results = [check_commands_configured(config), check_candidate(config, tag)]
    run_folder = new_run_folder()
    if not commands_only:
        try:
            release = parse_tag(tag or "")
        except ValueError as err:
            return [*results, Result("tag", "Full mode names a release tag", INCOMPLETE, str(err))]
        results += _guard("tracker", "Tracker items", lambda: _tracker_results(config, runner, release))
        results += _guard(
            "sign-offs", "Recorded sign-offs", lambda: check_sign_offs(config, release, evidence)
        )
        results += tag_ruleset_results(runner, release_repo())
        results += _guard(
            "scenarios",
            "Owner scenarios",
            lambda: _scenario_results(config, runner, release, run_folder, full=full),
        )
    return results + _command_results(config, runner, run_folder, tag, full=full)


def exit_code(results: Sequence[Result]) -> int:
    if any(result.status == FAIL for result in results):
        return 1
    return 2 if any(result.status == INCOMPLETE for result in results) else 0


def render_markdown(results: Sequence[Result]) -> str:
    lines = ["| Item | Status | Evidence |", "| --- | --- | --- |"]
    lines += [f"| {r.title} | {r.status.upper()} | {r.evidence.replace('|', '/')} |" for r in results]
    return "\n".join(lines)
