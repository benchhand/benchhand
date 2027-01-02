# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One exit code per envelope (spec 009, FR-005, FR-006; research R4), and the CLI-wide sweep behind SC-005 and
IR-085's no-traceback part: no command prints a traceback, and none exits 2 except for a usage or infrastructure error."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

import pytest
import typer.main
from benchhand import cli as cli_package
from benchhand.cli import cli_app as app
from benchhand.cli import edge as edge_module
from benchhand.cli import main
from benchhand.cli.edge import REGISTRY_UNREADABLE, Edge, Host
from benchhand.cli.exit_codes import exit_code
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus, Verdict
from benchhand_core.config.limits import (
    REGISTRY,
    SETTINGS_LIMIT_OUT_OF_RANGE,
)
from benchhand_core.config.load import SETTINGS_RETIRED_KEY
from benchhand_core.env import setup_tool as env_tools
from benchhand_core.middleware.registry import REGISTRY_FILE
from platformdirs import user_config_path
from provider_world import CLI_RUN, SYNTHETIC, manifest_text
from repo_support import CHECKOUT

LAMP_ARM_HW = CHECKOUT / "reference" / "examples" / "lamp-arm" / "hw"


def _finding(code: str) -> dict[str, str]:
    return {"code": code, "severity": "error", "subject": "x", "message": "a fixture finding"}


def _envelope(
    status: str, *, verdict: str | None = None, codes: tuple[str, ...] = (), job: bool = False
) -> Envelope:
    payload: dict[str, object] = {
        "status": status,
        "warm": True,
        "findings": [_finding(code) for code in codes],
        "next_actions": [{"tool": "x", "reason": "again", "needs_user": False}]
        if status == "refused"
        else [],
    }
    if status == "refused":
        payload["reason"] = "a fixture refusal"
    if verdict is not None:
        payload["verdict"] = verdict
    if job:
        payload["job"] = {
            "jobId": "job-1",
            "kind": "env/warm",
            "idempotencyKey": None,
            "inputsDigest": "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",  # sha256 of {}
            "status": "running",
            "progress": {"fraction": None, "message": None},
            "resultPath": None,
            "logPath": "/tmp/job-1.log",
            "exitCode": None,
            "error": None,
            "createdAt": "2026-01-01T00:00:00Z",
            "startedAt": "2026-01-01T00:00:01Z",
            "finishedAt": None,
        }
    return Envelope.model_validate(payload)


ROWS = [
    pytest.param("ok", None, (), 0, id="ok-no-verdict"),
    pytest.param("ok", "pass", (), 0, id="ok-pass"),
    pytest.param("pending", None, (), 0, id="pending"),
    pytest.param("ok", "fail", (), 1, id="ok-fail"),
    pytest.param("ok", "unknown", (), 1, id="ok-unknown"),
    pytest.param("ok", "not_assessed", (), 1, id="ok-not-assessed"),
    pytest.param("refused", None, (), 1, id="refused"),
    pytest.param("error", None, ("tool.failed",), 1, id="error"),
    pytest.param("error", None, ("infra.fixture.down",), 2, id="error-infra-first"),
    pytest.param("error", None, ("tool.failed", "infra.fixture.down"), 1, id="error-infra-not-first"),
    pytest.param("error", None, ("infra.celcheck.missing",), 2, id="celcheck-missing"),
    pytest.param("error", None, ("infra.celcheck.version",), 2, id="celcheck-version"),
]


@pytest.mark.parametrize(("status", "verdict", "codes", "expected"), ROWS)
def test_each_fr006_row_exits_with_its_code(
    status: str, verdict: str | None, codes: tuple[str, ...], expected: int
) -> None:
    envelope = _envelope(status, verdict=verdict, codes=codes, job=status == "pending")
    assert exit_code(envelope) == expected


def test_infra_fixture_exits_2() -> None:
    """The Phase 3 stand-in for spec 010's provider start failure: an ``infra.`` finding first. Spec 010's own
    failure reaches this rule at its report boundary and is checked in Phase 4 (bhn-mol-rk7c.8)."""
    envelope = _envelope("error", codes=("infra.provider.fixture_start_failed", "provider.fixture_detail"))
    assert exit_code(envelope) == 2


def test_a_normal_tool_error_exits_1() -> None:
    assert exit_code(_envelope("error", codes=("record.invalid",))) == 1


def test_every_status_and_verdict_has_a_row() -> None:
    """A new status or verdict can't slip past the table unnoticed."""
    assert {EnvelopeStatus(row.values[0]) for row in ROWS} == set(EnvelopeStatus)
    assert {Verdict(row.values[1]) for row in ROWS if row.values[1]} == set(Verdict)


def _leaf_commands() -> list[list[str]]:
    """The argument path of every registered leaf command."""
    paths: list[list[str]] = []

    def walk(command: object, path: list[str]) -> None:
        subs = getattr(command, "commands", None)
        if subs:
            for name, sub in subs.items():
                walk(sub, [*path, name])
        else:
            paths.append(path)

    walk(typer.main.get_command(app), [])
    return paths


USAGE = 2
REFUSED = 1
OK = 0
WATCH_ERROR = 5
"""``jobs watch``'s exit for a job it couldn't follow (``jobs_watch.EXIT_CODES``)."""
SWEEP = [
    # (command, extra arguments, exit code, text the output must hold). A usage error holds Click's message.
    (["version"], [], OK, "0."),
    (["version"], ["--no-such-option"], USAGE, "No such option"),
    (["version"], ["\x00", "not/a/path"], USAGE, "unexpected extra argument"),
    (["version"], ["--undo"], USAGE, "No such option"),
    (["version"], ["--apply", "--resume", "--undo", "x", "y"], USAGE, "No such option"),
    (["doctor"], [], REFUSED, "viewer.threejs (optional)"),
    (["debug", "call"], [], USAGE, "Missing argument"),
    (["debug", "call"], ["no.such.tool", "{}"], USAGE, "It offers:"),
    (["debug", "call"], ["env.setup", "{}"], USAGE, "It offers:"),
    (["debug", "call"], ["env.doctor", "{"], REFUSED, "error cli.debug.json_invalid"),
    (
        ["debug", "call"],
        ["env.doctor", '{"allow_unsupported": 1}'],
        REFUSED,
        "chain.validation.argument_invalid",
    ),
    (["doctor"], ["--no-such-option"], USAGE, "No such option"),
    (["doctor"], ["\x00"], USAGE, "unexpected extra argument"),
    # `mcp` given nothing serves stdin until it ends, so the sweep gives it only arguments that stop it first.
    (["mcp"], ["--no-such-option"], USAGE, "No such option"),
    (["mcp"], ["\x00"], USAGE, "unexpected extra argument"),
    # `serve` on a project serves until Ctrl-C, so the sweep gives it only arguments that stop it first.
    (["serve"], ["--no-such-option"], USAGE, "No such option"),
    (["serve"], ["--port", "0"], USAGE, "Invalid value"),
    # The working directory's benchhand.toml names no project id yet, so `serve`'s open is refused.
    (["serve"], [], REFUSED, "error project.not_found"),
    # The working directory's benchhand.toml names no project id yet, so `gc` finds no project to sweep.
    (["gc"], [], REFUSED, "error project.not_found"),
    (["gc"], ["--no-such-option"], USAGE, "No such option"),
    (["gc"], ["a"], USAGE, "unexpected extra argument"),
    (["jobs", "timing"], [], USAGE, "Missing argument"),
    (["jobs", "timing"], ["job-1", "--no-such-option"], USAGE, "No such option"),
    # bhn-ttpum: the project has no jobs journal, so the job is unknown: outcome error, exit 5 (jobs_watch.py).
    (["jobs", "watch"], ["01KDG0A1B2C3D4E5F6G7H8J9K0"], WATCH_ERROR, '"code":"jobs.unknown_job"'),
    (["jobs", "watch"], [], USAGE, "Missing argument"),
    (["jobs", "watch"], ["--no-such-option"], USAGE, "No such option"),
    (["prime"], ["paging"], OK, "# Paging"),
    (["prime"], ["no-such-topic"], REFUSED, "error guide.topic_unknown"),
    (["prime"], ["fits", "--list"], USAGE, "not both"),
    (["prime"], ["--no-such-option"], USAGE, "No such option"),
    # `providers` lists what the working directory's project selects, and starts no provider: the envelope is ok, with
    # the listing's payload; `test_cli_providers_list.py` checks the listing itself.
    (
        ["providers"],
        ["--json"],
        OK,
        '{"status": "ok", "warm": true, "warm_reason": "no provider ran", "payload": {"all": false,',
    ),
    (["providers"], ["--all", "--json"], OK, '"payload": {"all": true, "providers": [{"name": '),
    (["providers"], ["--no-such-option"], USAGE, "No such option"),
    (["providers"], ["a"], USAGE, "unexpected extra argument"),
    # `completion` prints a script for one of three shells.
    (["completion"], ["bash"], OK, "_benchhand_completion"),
    (["completion"], [], USAGE, "Missing argument"),
    (["completion"], ["powershell"], USAGE, "Invalid value"),
    (["install"], [], USAGE, "Missing option"),
    (["install"], ["--harness", "no-such-host"], USAGE, "Invalid value"),
    # Claude Code with no option registers the working directory, which its benchhand.toml marks.
    (["install"], ["--harness", "claude-code"], OK, "benchhand starts"),
    (["install"], ["--harness", "claude-code", "--user", "--project", "."], USAGE, "not both"),
    (["config", "list"], [], OK, "chain.max_arguments_bytes = 1048576 (default)"),
    (["config", "list"], ["--no-such-option"], USAGE, "No such option"),
    (["config", "get"], [], USAGE, "Missing argument"),
    (["config", "get"], ["chain.max_arguments_bytes"], OK, "chain.max_arguments_bytes = 1048576 (default)"),
    (["config", "get"], ["chain.no_such_limit"], REFUSED, "error settings.limit_unknown"),
    (["config", "get"], ["\x00"], REFUSED, "chain.validation.argument_invalid"),
    (["config", "set"], [], USAGE, "Missing argument"),
    (
        ["config", "set"],
        ["chain.max_arguments_bytes", "abc"],
        REFUSED,
        "error chain.validation.argument_invalid",
    ),
    (["config", "set"], ["chain.no_such_limit", "5"], REFUSED, "error settings.limit_unknown"),
    (["config", "set"], ["chain.max_arguments_bytes", "0"], REFUSED, "error settings.limit_out_of_range"),
    # The working directory's benchhand.toml names no project id yet, so no v8 tool opens it.
    (["recovered", "list"], [], REFUSED, "error project.not_found"),
    (["recovered", "list"], ["--no-such-option"], USAGE, "No such option"),
    (["recovered", "clear"], [], REFUSED, "error recovered.target_missing"),
    (["recovered", "clear"], ["--all"], REFUSED, "error project.not_found"),
    (["replay"], [], USAGE, "give exactly one of --resume and --abort"),
    (["replay"], ["--resume", "--abort"], USAGE, "give exactly one of --resume and --abort"),
    (["replay"], ["--no-such-option"], USAGE, "No such option"),
    (["replay"], ["--resume"], REFUSED, "error project.not_found"),
    (["rules", "compile"], [], REFUSED, "error rules.compile.root_invalid"),
    (["rules", "compile"], ["--no-such-option"], USAGE, "No such option"),
    (["rules", "compile"], ["a", "b"], USAGE, "unexpected extra argument"),
    (["rules", "compile"], ["\x00"], USAGE, "embedded null character"),
    # `setup` runs a source that can't plan (``_BrokenSource``), so neither row downloads or builds anything.
    (["setup"], [], REFUSED, "error setup.source_failed"),
    (["setup"], ["--yes"], REFUSED, "error setup.source_failed"),
    (["setup"], ["--no-such-option"], USAGE, "No such option"),
    (["setup"], ["a"], USAGE, "unexpected extra argument"),
    # The working directory's benchhand.toml names no project id yet, so `init` writes one and opens the project.
    (["init"], [], OK, "init: ok"),
    (["init"], ["--no-such-option"], USAGE, "No such option"),
    (["init"], ["a", "b"], USAGE, "unexpected extra argument"),
    (["init"], ["\x00"], USAGE, "embedded null character"),
]


@pytest.fixture
def isolated_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A host that is all under ``tmp_path``: HOME, the XDG directories and the working directory, which holds a
    synthetic project. Nothing of the real user's configuration or state is read or written."""
    for name, folder in {
        "HOME": "home",
        "XDG_CONFIG_HOME": "xdg/config",
        "XDG_STATE_HOME": "xdg/state",
        "XDG_CACHE_HOME": "xdg/cache",
        "XDG_DATA_HOME": "xdg/data",
    }.items():
        (tmp_path / folder).mkdir(parents=True)
        monkeypatch.setenv(name, str(tmp_path / folder))
    project = tmp_path / "project"
    shutil.copytree(LAMP_ARM_HW, project / "hw")
    project.mkdir(parents=True, exist_ok=True)
    (project / "benchhand.toml").write_text(
        '[project]\ntitle = "Lamp"\n', encoding="utf-8"
    )  # benchhand.toml marks the project (design-v8.7 §1)
    monkeypatch.chdir(project)
    return project


def _run_main(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    """The exit code and the combined output of ``main(args)``."""
    code, out, err = _run_main_split(args, capsys)
    return code, out + err


class _BrokenSource:
    """A setup source that can't plan: ``setup`` refuses with ``setup.source_failed`` and runs nothing."""

    name = "double.broken"

    def plan(self, context: object) -> list[object]:
        raise RuntimeError("not built")

    def run(self, step: object, context: object) -> object:
        raise AssertionError("nothing runs")


def _run_main_split(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    """The exit code, stdout and stderr of ``main(args)``, kept apart."""
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _refused_at_the_edge(
    command: list[str], code: str, isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> str:
    """The stderr of ``main(command)`` when the edge refuses it over a configuration file, after holding it to what
    every such refusal is (spec 009, FR-064): exit 2, nothing on stdout, one ``error`` report with the finding
    ``code``, no host path and no traceback. The caller holds it to what is its own: the file, the key, the
    value never quoted."""
    status, out, err = _run_main_split(command, capsys)

    assert status == 2, err
    assert out == ""
    assert err.startswith("error "), err
    assert f"  {code}: " in err, err
    assert str(isolated_host.parent) not in err
    assert "Traceback" not in err
    return err


@pytest.mark.parametrize("row", SWEEP, ids=[" ".join([*path, *extra]) for path, extra, _, _ in SWEEP])
def test_sweep_each_row_ends_with_its_outcome(
    row: tuple[list[str], list[str], int, str],
    isolated_host: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every registered command, given malformed input, ends cleanly through ``main()`` with the outcome the row
    names: parsing the invocation, building the edge and running the command raise nothing, print no traceback,
    and exit 2 only as Click's usage error. A row that ends otherwise, such as an edge that couldn't be built
    (``error `` and exit 2) or a disabled command (exit 1), fails here."""
    path, extra, expected, text = row
    assert isolated_host.is_dir()
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (_BrokenSource(),))
    code, output = _run_main([*path, *extra], capsys)
    assert "Traceback" not in output
    assert code == expected, output
    assert text in output, output
    if expected == USAGE:
        assert "Usage:" in output or "─ Error ─" in output, output
        assert not output.startswith("error "), output


@pytest.mark.parametrize(
    "registry",
    [pytest.param(None, id="missing"), pytest.param("{not json", id="malformed")],
)
def test_an_unreadable_registry_is_an_infrastructure_refusal(
    registry: str | None,
    isolated_host: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """FR-064: a registry the edge can't read stops ``main()`` before any command: ``error `` on stderr, exit 2,
    no traceback, and no host path."""
    folder = tmp_path / "registry"
    if registry is not None:
        folder.mkdir()
        (folder / REGISTRY_FILE).write_text(registry)
    real = Host.current
    monkeypatch.setattr(Host, "current", lambda: replace(real(), registry_folder=folder))
    code, out, err = _run_main_split(["version"], capsys)
    assert code == 2
    assert out == ""
    assert err.startswith(f"error {REGISTRY_UNREADABLE}"), err
    assert "Traceback" not in err
    assert str(tmp_path) not in err


def test_the_sweep_covers_every_registered_command() -> None:
    """The sweep can fail by vacuity: every registered leaf command has a row, and the two known ones exist."""
    leaves = _leaf_commands()
    assert ["version"] in leaves
    assert ["doctor"] in leaves
    assert ["config", "list"] in leaves
    assert ["rules", "compile"] in leaves
    assert ["setup"] in leaves
    assert {tuple(path) for path, *_ in SWEEP} == {tuple(leaf) for leaf in leaves}


def _write_config(isolated_host: Path, *, user: str | None = None, project: str | None = None) -> None:
    """Write the user's ``benchhand.toml`` where the edge looks for it on this host, and the project's."""
    if user is not None:
        folder = user_config_path(edge_module.APP_NAME)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / edge_module.CONFIG_FILE).write_text(user, encoding="utf-8")
    if project is not None:
        (isolated_host / edge_module.CONFIG_FILE).write_text(project, encoding="utf-8")


def test_a_retired_key_is_warned_and_ignored(isolated_host: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """ADR-0024 amendment: jobs.result_max_bytes is retired; it is a warning on stderr with its fix, never an
    unknown-key error or a limit the edge refuses, and the command runs."""
    _write_config(isolated_host, project="[jobs]\nresult_max_bytes = 5\n")

    code, out, err = _run_main_split(["version"], capsys)

    assert code == OK, err
    assert out.startswith("0."), out
    assert (
        f"warning {SETTINGS_RETIRED_KEY}: benchhand.toml line 2: jobs.result_max_bytes is retired, so its value "
        "is ignored: a job's result is capped at a fixed 8 MiB\n  fix: remove the key\n"
    ) in err
    assert "5" not in err.replace("8 MiB", "")


def test_a_valid_project_raise_of_a_limit_lets_a_command_that_reads_no_limit_run(
    isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A project's raise of flow.max_issues is valid, so it applies and refuses nothing. ``version``
    reads no limit and nothing refuses it."""
    _write_config(isolated_host, project="[flow]\nmax_issues = 200\n")

    code, out, err = _run_main_split(["version"], capsys)

    assert code == OK, err
    assert out.startswith("0."), out


BAD_LIMIT_VALUES: dict[str, tuple[str, str, str, str]] = {
    # Each kind of bad value of one registered limit that isn't a record limit, flow.max_issues (minimum 1, ceiling
    # 1600): the file's text, the finding code that refuses it, the key the finding names, and the value as the
    # file writes it, which no line of the output may quote.
    "wrong-type": ('[flow]\nmax_issues = "37"\n', "settings.invalid_value", "flow.max_issues", '"37"'),
    "float": ("[flow]\nmax_issues = 37.5\n", "settings.invalid_value", "flow.max_issues", "37.5"),
    "contract-invalid-table": ("flow = 37\n", "settings.invalid_value", "flow", "37"),
    "above-ceiling": (
        "[flow]\nmax_issues = 987654\n",
        SETTINGS_LIMIT_OUT_OF_RANGE,
        "flow.max_issues",
        "987654",
    ),
    "below-minimum": ("[flow]\nmax_issues = -5\n", SETTINGS_LIMIT_OUT_OF_RANGE, "flow.max_issues", "-5"),
}
LIMIT_READERS = [["version"], ["config", "list"]]
"""Every registered command: each one loads both files, and the edge resolves every registered limit for it."""
LAYER_LABELS = {"user": "<user-config>/benchhand.toml", "project": "benchhand.toml"}
"""How a finding names each layer's file (FR-065)."""


def test_a_pinned_manifest_in_the_users_file_is_reported_as_loading_by_its_path(
    isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Security cut S20: a pinned entry, whatever its sha256, loads as its path. An ordinary command says so in
    the notice's own words, and never says the setting takes its default."""
    manifest = isolated_host.parent / "providers" / "solver" / "benchhand-provider.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('name = "solver"\n', encoding="utf-8")
    _write_config(
        isolated_host, user=f'[providers]\nmanifests = [{{ path = "{manifest}", sha256 = "{"f" * 64}" }}]\n'
    )

    status, _, err = _run_main_split(["version"], capsys)

    assert status == 0, err
    [line] = [line for line in err.splitlines() if "settings.provider_pin_ignored" in line]
    assert line == (
        "info settings.provider_pin_ignored: the user's benchhand.toml pins a provider manifest, but the pin is no "
        "longer checked, so the entry loads as its path"
    )
    assert "takes its default" not in err
    assert str(isolated_host.parent) not in err


@pytest.mark.parametrize("command", LIMIT_READERS, ids=[" ".join(command) for command in LIMIT_READERS])
@pytest.mark.parametrize("layer", ["user", "project"])
@pytest.mark.parametrize("case", BAD_LIMIT_VALUES.values(), ids=BAD_LIMIT_VALUES.keys())
def test_a_bad_limit_value_refuses_a_command_that_reads_it(
    case: tuple[str, str, str, str],
    layer: str,
    command: list[str],
    isolated_host: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Spec 009, FR-073 (owner ruling REFUSE, 2026-12-05): the user's or the project's file sets a registered limit
    to a value of the wrong type, one the contract check prunes, or one out of its range. The command never runs on
    the layer below: the edge refuses it before dispatch with the loader's or the registry's own finding (FR-064:
    exit 2, stderr only), naming the file by its label and the key, and quoting neither the value nor a host path."""
    text, code, key, written = case
    _write_config(isolated_host, **{layer: text})

    err = _refused_at_the_edge(command, code, isolated_host, capsys)

    [line] = [line for line in err.splitlines() if line.startswith(f"  {code}: ")]
    assert f"{LAYER_LABELS[layer]} line " in line, line
    assert key in line, line
    assert written not in err
    assert "takes its default" not in err


REPORTED_BAD_VALUES = {
    **{kind: (text, code) for kind, (text, code, _, _) in BAD_LIMIT_VALUES.items()},
    "evidence-limit-quoted": ('[evidence]\njob_threshold_packets = "5"\n', "settings.invalid_value"),
    "evidence-limit-below": ("[evidence]\njob_threshold_packets = 0\n", SETTINGS_LIMIT_OUT_OF_RANGE),
}
"""Each bad limit value of the refusal matrix, and two of a record limit, which shares the gate."""


class Reported(NamedTuple):
    """What the stand-in reporter was handed: each error finding's code, and each limit in force at a value that
    isn't its default, by name, as its value and the source that set it."""

    codes: tuple[str, ...]
    changed: dict[str, tuple[int, str]]


def _stand_in_reporter(monkeypatch: pytest.MonkeyPatch) -> list[Reported]:
    """Swap the CLI app for one whose ``doctor`` is a stand-in reporter: it records the code of each error finding
    about the configuration that the edge hands it, and each limit's value in force that isn't its default, with
    the source that set it, and returns, so ``main`` exits 0. ``doctor``'s own ``config`` check is bhn-95yf; this
    pins only what the edge gives it. A second command keeps the app a group."""
    stand_in = typer.Typer()
    seen: list[Reported] = []
    defaults = {entry.name: entry.default for entry in REGISTRY.entries()}

    def report(ctx: typer.Context) -> None:
        edge = ctx.find_object(Edge)
        assert edge is not None
        found = (*edge.loaded.findings, *edge.limits.findings)
        changed = {
            name: (value.value, value.source.value)
            for name, value in edge.limits.values.items()
            if value.value != defaults[name]
        }
        seen.append(Reported(tuple(f.code for f in found if f.severity.value == "error"), changed))

    stand_in.command("doctor")(report)
    stand_in.command("version")(lambda: typer.echo("stand-in"))
    monkeypatch.setattr(cli_package, "cli_app", stand_in)
    return seen


@pytest.mark.parametrize("layer", ["user", "project"])
@pytest.mark.parametrize("case", REPORTED_BAD_VALUES.values(), ids=REPORTED_BAD_VALUES.keys())
def test_a_bad_limit_value_leaves_the_config_reporter_running_with_its_finding(
    case: tuple[str, str],
    layer: str,
    isolated_host: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Spec 009, FR-073 and FR-076: ``doctor`` reports a bad limit value and goes on, so the edge never refuses it,
    record limits included, and hands it the loader's or the registry's finding to report. The edge prints
    nothing for it, so no value is quoted."""
    text, code = case
    seen = _stand_in_reporter(monkeypatch)
    _write_config(isolated_host, **{layer: text})

    status, out, err = _run_main_split(["doctor"], capsys)

    assert status == OK, err
    assert seen == [Reported((code,), {})]
    assert out == "" and err == ""


MIXED_LAYERS = {
    # A bad value in one layer and a valid lowered value of the same limit, flow.max_issues (default 100), in the
    # other: the layer that holds the bad value, its text, the finding code, and the valid layer's text.
    "user-valid-project-bad": ("project", '[flow]\nmax_issues = "37"\n', "settings.invalid_value", "user"),
    "project-valid-user-bad": (
        "user",
        "[flow]\nmax_issues = 987654\n",
        SETTINGS_LIMIT_OUT_OF_RANGE,
        "project",
    ),
}


@pytest.mark.parametrize("case", MIXED_LAYERS.values(), ids=MIXED_LAYERS.keys())
def test_a_bad_limit_value_over_a_valid_lowered_one_leaves_the_config_reporter_running_with_both(
    case: tuple[str, str, str, str],
    isolated_host: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PR #210 review r1, P1 (spec 009, FR-073 and FR-076): one layer sets flow.max_issues to a bad value and the
    other lowers it to a valid 37, so the value in force isn't the default. ``doctor`` still reaches dispatch, and
    the edge hands it both the bad value's finding and the valid layer's value with its source. Every other command
    is still refused before dispatch."""
    bad_layer, bad_text, code, valid_layer = case
    seen = _stand_in_reporter(monkeypatch)
    _write_config(isolated_host, **{bad_layer: bad_text, valid_layer: "[flow]\nmax_issues = 37\n"})

    status, out, err = _run_main_split(["doctor"], capsys)

    assert status == OK, err
    assert seen == [Reported((code,), {"flow.max_issues": (37, valid_layer)})]
    assert out == "" and err == ""

    status, out, err = _run_main_split(["version"], capsys)

    assert status == 2, err
    assert out == "" and "stand-in" not in err
    assert f"  {code}: " in err
    assert len(seen) == 1


def test_a_refused_setting_outside_every_limit_table_leaves_the_command_running(
    isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown table holds no registered limit, so its refusal leaves every limit known: the loader's finding is
    printed and the command runs (FR-063)."""
    _write_config(isolated_host, user="[nonsense]\nkey = 1\n")

    status, out, err = _run_main_split(["version"], capsys)

    assert status == OK, err
    assert out.startswith("0."), out
    assert "settings.unknown_key" in err


def test_a_misspelt_key_in_the_providers_table_leaves_the_command_running(
    isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PR #210 review r2 (spec 009, FR-073): a key of ``[providers]`` that is no limit, such as a misspelt
    ``manifests``, with both provider limits set to valid values, refuses nothing: the loader's finding is printed
    and the command runs. Only an unusable limit value refuses."""
    _write_config(
        isolated_host, user="[providers]\nmanfiests = []\nhook_timeout_s = 300\nlong_hook_timeout_s = 3600\n"
    )

    status, out, err = _run_main_split(["version"], capsys)

    assert status == OK, err
    assert out.startswith("0."), out
    assert "error settings.unknown_key: the user's " in err, err


NON_LIMIT_FIELDS = {
    # A malformed value of a field the contract declares in a limit's table that isn't a registered limit, beside a
    # valid value of each provider limit: the layer, the file's text, and the value as written.
    "manifests-not-an-array": ("user", "[providers]\nmanifests = 5\nhook_timeout_s = 300\n", "5"),
    "manifest-entry-malformed": (
        "project",
        "[providers]\nmanifests = [7]\nlong_hook_timeout_s = 3600\n",
        "7",
    ),
    "timeouts-not-a-table": ("user", '[providers]\ntimeouts = "x"\n', '"x"'),
    "timeout-entry-below-one": ("project", '[providers.timeouts]\n"solver/solve" = -9\n', "-9"),
}


@pytest.mark.parametrize("case", NON_LIMIT_FIELDS.values(), ids=NON_LIMIT_FIELDS.keys())
def test_a_refused_field_that_is_no_limit_in_a_limit_table_leaves_the_command_running(
    case: tuple[str, str, str], isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PR #210 review r1, medium (spec 009, FR-063, FR-073): ``providers.manifests`` and the ``providers.timeouts``
    overrides are fields of the providers table that aren't registered limits, so a refused value there leaves
    providers.hook_timeout_s and providers.long_hook_timeout_s known. The loader's finding is printed and the command
    runs, quoting no value."""
    layer, text, written = case
    _write_config(isolated_host, **{layer: text})

    status, out, err = _run_main_split(["version"], capsys)

    assert status == OK, err
    assert out.startswith("0."), out
    assert f"error settings.invalid_value: the {'project' if layer == 'project' else 'user'}'s " in err, err
    assert written not in err


@pytest.mark.parametrize(
    ("layer", "text", "code"),
    [
        pytest.param(
            "project",
            '[providers]\nhook_timeout_s = "30"\n',
            "settings.invalid_value",
            id="provider limit quoted",
        ),
        pytest.param(
            "user",
            "[providers]\nlong_hook_timeout_s = 99999999\n",
            SETTINGS_LIMIT_OUT_OF_RANGE,
            id="above ceiling",
        ),
    ],
)
def test_a_bad_provider_limit_refuses_the_command(
    layer: str, text: str, code: str, isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PR #210 review r1 (spec 009, FR-073): a bad value at a provider limit's own path is that limit's. It refuses
    the command before dispatch with the loader's or the registry's finding, quoting no value. PR #184 review r3's
    misspelt ``[record]`` key went with the table's last limit (config/benchhand 0.27.0)."""
    _write_config(isolated_host, **{layer: text})

    err = _refused_at_the_edge(["version"], code, isolated_host, capsys)

    assert '"30"' not in err and "99999999" not in err


@pytest.mark.parametrize(
    ("layer", "text", "code"),
    [
        pytest.param(
            "user", '[evidence]\njob_threshold_packets = "5"\n', "settings.invalid_value", id="user quotes"
        ),
        pytest.param(
            "project",
            '[evidence]\njob_threshold_packets = "64"\n',
            "settings.invalid_value",
            id="project quotes",
        ),
        pytest.param("user", "evidence = 5\n", "settings.invalid_value", id="user evidence is not a table"),
        pytest.param(
            "user", "[evidence]\njob_threshold_packets = 0\n", "settings.limit_out_of_range", id="user below"
        ),
    ],
)
def test_a_record_limit_a_file_leaves_unknown_refuses_the_command(
    layer: str, text: str, code: str, isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Failing closed (PR #184 review r3, medium): the user's or the project's file sets a record limit the
    loader refuses, or one out of its range, so the bound in force would silently be its default. The edge refuses
    the command before any call with the loader's or the resolver's own finding (FR-064): exit 2, stderr only,
    quoting no value and no host path."""
    _write_config(isolated_host, **{layer: text})

    err = _refused_at_the_edge(["version"], code, isolated_host, capsys)

    assert '"5"' not in err and '"64"' not in err


def _config_file(isolated_host: Path, layer: str) -> Path:
    """Where the edge looks for the ``layer``'s ``benchhand.toml`` on this host."""
    folder = user_config_path(edge_module.APP_NAME) if layer == "user" else isolated_host
    return folder / edge_module.CONFIG_FILE


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
@pytest.mark.parametrize("layer", ["user", "project"])
def test_an_unreadable_config_file_refuses_the_command_and_never_takes_the_defaults(
    layer: str, isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Spec 009, FR-063 and FR-065: a file that can't be read at all is the stronger case of one that doesn't
    parse, and only a missing file gives the defaults. A file the user lowered a limit in, then made unreadable,
    would otherwise run at the default: the edge refuses the command with the loader's own finding, which names
    the file alone (FR-064: exit 2, stderr only)."""
    _write_config(isolated_host, **{layer: "[flow]\nmax_issues = 37\n"})
    file = _config_file(isolated_host, layer)
    file.chmod(0o000)
    try:
        err = _refused_at_the_edge(["version"], "settings.unreadable", isolated_host, capsys)
    finally:
        file.chmod(0o600)

    assert "(EACCES)" in err
    assert "max_issues" not in err and "37" not in err


# The user's layer alone: a project's benchhand.toml is what marks it (design-v8.7 §1), so a dangling one marks no
# project, as ``benchhand mcp`` reads it, and there is no project layer to refuse (M5.7 slice (f2)).
def test_a_dangling_config_link_inside_its_folder_refuses_the_command_and_never_takes_the_defaults(
    isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PR #184 review r4, P1, fail closed (spec 009, FR-061, FR-063): the layer's benchhand.toml is a dangling link
    to a file inside its own folder. It passes the containment check and its open finds no file, yet the entry is
    there, so it is no missing file: the edge refuses the command with settings.unreadable and the errno's name,
    naming the file alone and never the link's target (FR-064: exit 2, stderr only)."""
    file = _config_file(isolated_host, "user")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.symlink_to("gone-settings.toml")

    err = _refused_at_the_edge(["version"], "settings.unreadable", isolated_host, capsys)

    assert "(ENOENT)" in err
    assert "gone-settings" not in err


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_an_unreadable_config_file_leaves_the_config_reporter_running(isolated_host: Path) -> None:
    """``doctor`` reports each configuration finding itself, so the refusal never stops it: it is the one command
    that reads a file the others refuse (FR-063)."""
    _write_config(isolated_host, project="[flow]\nmax_issues = 37\n")
    file = _config_file(isolated_host, "project")
    file.chmod(0o000)
    try:
        edge = edge_module.build_edge(None, Host.current())
    finally:
        file.chmod(0o600)
    edge_module.require_readable_settings(edge, ["doctor"])
    with pytest.raises(edge_module.EdgeFailed):
        edge_module.require_readable_settings(edge, ["version"])


def test_a_missing_config_file_still_gives_the_defaults(
    isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Only a missing file gives the defaults, with no finding (FR-061)."""
    status, out, err = _run_main_split(["version"], capsys)

    assert status == OK, err
    assert out.startswith("0."), out
    assert "settings." not in err


LOWERED = "123"
"""The evidence limit each broken file lowers, which no line of the refusal may quote."""

# Each kind of file that exists and can't be used: its text, and the loader's own finding code.
BROKEN_SETTINGS: dict[str, tuple[str, str]] = {
    "toml-syntax": (f"[evidence\njob_threshold_packets = {LOWERED}\n", "settings.parse_error"),
    "whole-file-check": (
        f"[evidence]\njob_threshold_packets = {LOWERED}\n[providers]\nmanifests = [0x" + "f" * 5000 + "]\n",
        "settings.invalid_value",
    ),
    "evidence-wrong-type": (f'[evidence]\njob_threshold_packets = "{LOWERED}"\n', "settings.invalid_value"),
}


@pytest.mark.parametrize("layer", ["user", "project"])
@pytest.mark.parametrize("case", BROKEN_SETTINGS.values(), ids=BROKEN_SETTINGS.keys())
def test_a_config_file_that_cant_be_parsed_or_checked_refuses_the_command_and_never_takes_the_defaults(
    layer: str, case: tuple[str, str], isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """PR #184 review r5, P1, fail closed (lead ruling 2026-12-05; spec 009 FR-063, spec 005 FR-081): the layer's
    benchhand.toml exists but isn't valid TOML, fails its contract as a whole, or holds a wrong-typed [record]
    value, so the record limit it lowers can't be known. The edge refuses the command before it dispatches, with
    the loader's own finding (FR-064: exit 2, stderr only), quoting no value of the file and no host path. It never
    runs on the defaults in place of the file."""
    text, code = case
    _write_config(isolated_host, **{layer: text})

    err = _refused_at_the_edge(["version"], code, isolated_host, capsys)

    assert LOWERED not in err and "f" * 20 not in err


@pytest.mark.parametrize("kind", ["toml-syntax", "whole-file-check"])
def test_a_config_file_that_cant_be_parsed_or_checked_leaves_the_config_reporter_running(
    kind: str, isolated_host: Path
) -> None:
    """``doctor`` reports each configuration finding itself, so a file the loader dropped whole never stops it
    (FR-063); every other command is refused."""
    _write_config(isolated_host, project=BROKEN_SETTINGS[kind][0])
    edge = edge_module.build_edge(None, Host.current())

    edge_module.require_readable_settings(edge, ["doctor"])
    with pytest.raises(edge_module.EdgeFailed) as refused:
        edge_module.require_readable_settings(edge, ["version"])
    assert [finding.code for finding in refused.value.findings] == [BROKEN_SETTINGS[kind][1]]


PROVIDER_LIMITS = {
    # spec 010, research R9: each entry this bead adds, its minimum and its ceiling.
    "providers.initialize_timeout_s": (1, 960),
    "providers.shutdown_timeout_s": (1, 80),
    "providers.stderr_ring_bytes": (65_536, 1_048_576),
    "providers.stderr_tail_bytes": (1, 65_536),
    "providers.build_timeout_s": (1, 14_400),
    "providers.build_lock_wait_s": (1, 14_400),
    "providers.download_timeout_s": (1, 9_600),
    "providers.download_max_bytes": (1, 34_359_738_368),
    "providers.warm_pool_size": (1, 64),
    "providers.build_queue_keys": (1, 256),
    "providers.request_queue_length": (1, 1_024),
}
"""Each limit of spec 010 that bead bhn-mol-psm3.7 registers, with its minimum and ceiling."""


@pytest.mark.parametrize("side", ["below the minimum", "past the ceiling"])
@pytest.mark.parametrize("name", PROVIDER_LIMITS, ids=PROVIDER_LIMITS)
def test_a_provider_limit_out_of_its_range_refuses_the_command_naming_the_key(
    name: str, side: str, isolated_host: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Spec 010 FR-004, FR-019, FR-022 and FR-075 under spec 009 FR-073: a value of a provider limit below its
    minimum or past its ceiling, in the user's file or the project's, refuses the command before dispatch with
    settings.limit_out_of_range, whose message names the key and its range and never the value."""
    minimum, ceiling = PROVIDER_LIMITS[name]
    value = minimum - 1 if side == "below the minimum" else ceiling + 1
    field = name.removeprefix("providers.")
    for layer in ("user", "project"):
        _write_config(isolated_host, **{layer: f"[providers]\n{field} = {value}\n"})

        status, out, err = _run_main_split(["version"], capsys)

        assert status == 2, (layer, err)
        assert out == ""
        assert f"  {SETTINGS_LIMIT_OUT_OF_RANGE}: " in err, err
        assert f"{name} is out of range: it must be {minimum} to {ceiling} " in err, err
        assert f"= {value}" not in err
        _write_config(isolated_host, **{layer: ""})


def test_provider_start_failure_exits_2(
    isolated_host: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Spec 009 FR-006, FR-045 and the swap of bhn-mol-rk7c.8: the ``cli`` entry of the core tests' synthetic
    provider (``provider_world.manifest_text``, which declares ``cli/run``), made unable to start because its
    interpreter is missing and nothing else changed, gives an ``error`` envelope whose first finding is spec 010's
    ``infra.provider.spawn_failed``, and the command exits 2. Spec 010's own checks of the failure are
    ``provider_host/ -k failure`` (bhn-mh02)."""
    unstartable = [
        str(tmp_path / "no-such-python"),
        str(SYNTHETIC),
        json.dumps({"log": "/dev/null", "reply": CLI_RUN}),
    ]
    folder = user_config_path(edge_module.APP_NAME) / "fake-prov"
    folder.mkdir(parents=True)
    (folder / "benchhand-provider.toml").write_text(
        manifest_text("fake-prov", command=unstartable), encoding="utf-8"
    )
    _write_config(isolated_host, user='[providers]\nmanifests = ["fake-prov/benchhand-provider.toml"]\n')

    status, out, _ = _run_main_split(["fake-prov", "probe", "--json"], capsys)

    envelope = json.loads(out)
    assert envelope["status"] == "error"
    assert envelope["findings"][0]["code"] == "infra.provider.spawn_failed"
    assert status == 2
