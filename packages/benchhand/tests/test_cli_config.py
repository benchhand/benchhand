# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``--limit <name>=<value>`` on every command (spec 009, FR-064, FR-072, FR-073; research R16; task T049).

A ``--limit`` is the top layer of ``resolve_limits``: it applies to one run, is never written, and a name no entry has
or a value out of range is a usage error. The run's limits reach the chain's argument bounds and the audit's
rotation size, so a raise and a lowering take effect where the limit is used."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
import typer
import typer.main
from benchhand import cli as cli_package
from benchhand.cli import main
from benchhand.cli.app import app as real_app
from benchhand.cli.edge import APP_NAME, CONFIG_FILE, Edge, LimitOption
from benchhand_contracts import Envelope
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.config.limits import REGISTRY
from benchhand_core.envelope import ResultParts, build
from benchhand_core.middleware import Chain, Surface
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.findings import CHAIN_RESERVE_BYTES
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.project.open import Opened, open_project
from benchhand_core.record.finding import Finding
from benchhand_core.tools import wiring
from platformdirs import user_config_path
from pydantic_core import to_json
from repo_support import CHECKOUT

MakeEdge = Callable[..., Edge]

LIMIT_OPTION = "--limit"
LIMIT_USAGE = "--limit takes NAME=VALUE, a limit's name and a whole number, given once per limit"
SETTINGS_LIMIT_UNKNOWN = "settings.limit_unknown"
SETTINGS_LIMIT_OUT_OF_RANGE = "settings.limit_out_of_range"
SETTINGS_NO_PROJECT = "settings.no_project"
"""The contract's own spelling, written out here so a change of it fails these tests."""
LAMP_ARM_HW = CHECKOUT / "reference" / "examples" / "lamp-arm" / "hw"
BYTES = "chain.max_arguments_bytes"
DEPTH = "chain.max_arguments_depth"
RESULT_BOUND = "envelope.result_bound_bytes"
READ_TOOL = "machine.list"
"""A shipped read tool, offered on every surface, whose input contract refuses a field it doesn't declare."""


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project folder, the working directory of the run. HOME and the XDG folders are private to the test
    (``conftest.private_user_state``)."""
    folder = tmp_path / "project"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "benchhand.toml").write_text(PROJECT_TEXT, encoding="utf-8")
    monkeypatch.chdir(folder)
    return folder


PROJECT_TEXT = '[project]\ntitle = "Lamp"\n'
"""The project's own ``benchhand.toml``, which marks it (design-v8.7 §1) and sets no limit."""


def _write_user(text: str) -> Path:
    folder = user_config_path(APP_NAME)
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / CONFIG_FILE
    file.write_text(text, encoding="utf-8")
    return file


def _tree(root: Path) -> dict[str, bytes]:
    """Every file under ``root`` with its bytes: a snapshot that shows nothing was written."""
    return {str(path): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


class _Probe:
    """What the stand-in ``probe`` command saw: each run's limits in force, by name, as value and source."""

    def __init__(self) -> None:
        self.runs: list[dict[str, tuple[int, str]]] = []
        self.chain_calls: list[str] = []


@pytest.fixture
def probe(monkeypatch: pytest.MonkeyPatch) -> _Probe:
    """Swap the CLI app for one with a ``probe`` command that records the limits in force, and spy on every chain
    call, so a test can tell that nothing ran."""
    seen = _Probe()
    stand_in = typer.Typer()

    def run(ctx: typer.Context, limit: LimitOption = None) -> None:
        edge = ctx.find_object(Edge)
        assert edge is not None
        seen.runs.append(
            {name: (value.value, value.source.value) for name, value in edge.limits.values.items()}
        )
        typer.echo("probe ran")

    stand_in.command("probe")(run)
    stand_in.command("other")(lambda: None)
    monkeypatch.setattr(cli_package, "cli_app", stand_in)
    original = Chain.call

    def spy(self: Chain, tool_name: str, raw_arguments: bytes, context: object) -> Envelope:
        seen.chain_calls.append(tool_name)
        return original(self, tool_name, raw_arguments, context)  # type: ignore[arg-type]

    monkeypatch.setattr(Chain, "call", spy)
    return seen


def _run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_a_limit_overrides_the_project_file_for_one_run_and_changes_no_file(
    project: Path, probe: _Probe, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / CONFIG_FILE).write_text("[chain]\nmax_arguments_bytes = 2000\n", encoding="utf-8")
    user = _write_user("[chain]\nmax_arguments_bytes = 1500\nmax_arguments_depth = 10\n")
    before = {**_tree(project), str(user): user.read_bytes()}

    code, out, err = _run(["probe", LIMIT_OPTION, f"{BYTES}=3000"], capsys)
    assert (code, out, err) == (0, "probe ran\n", "")
    assert probe.runs[-1][BYTES] == (3000, "cli")
    assert probe.runs[-1][DEPTH] == (10, "user")

    assert {**_tree(project), str(user): user.read_bytes()} == before

    code, out, err = _run(["probe"], capsys)  # the next run has no --limit
    assert (code, out, err) == (0, "probe ran\n", "")
    assert probe.runs[-1][BYTES] == (2000, "project")
    assert {**_tree(project), str(user): user.read_bytes()} == before


def test_a_limit_given_more_than_once_sets_each_limit(
    project: Path, probe: _Probe, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, err = _run(["probe", LIMIT_OPTION, f"{BYTES}=4096", LIMIT_OPTION, f"{DEPTH}=8"], capsys)

    assert (code, out, err) == (0, "probe ran\n", "")
    assert probe.runs[-1][BYTES] == (4096, "cli")
    assert probe.runs[-1][DEPTH] == (8, "cli")
    assert probe.runs[-1]["flow.max_issues"] == (100, "default")


def test_every_registered_command_takes_limit(project: Path) -> None:
    """FR-072: every command accepts ``--limit``, more than once, so each parameter list holds a multiple option."""
    root = typer.main.get_command(real_app)
    leaves: list[tuple[str, object]] = []

    def walk(command: object, path: str) -> None:
        subs = getattr(command, "commands", None)
        if subs is None:
            leaves.append((path, command))
            return
        for name, sub in subs.items():
            walk(sub, f"{path} {name}".strip())

    walk(root, "")
    assert [path for path, _ in leaves] == [
        "setup",
        "version",
        "doctor",
        "gc",
        "init",
        "mcp",
        "serve",
        "install",
        "replay",
        "config list",
        "config get",
        "config set",
        "rules compile",
        "debug call",
        "recovered list",
        "recovered clear",
    ]
    for path, command in leaves:
        options = [p for p in command.params if LIMIT_OPTION in p.opts]  # type: ignore[attr-defined]
        assert len(options) == 1, path
        assert options[0].multiple, path


BAD_LIMITS = {
    "unknown": (
        "chain.no_such_limit=5",
        SETTINGS_LIMIT_UNKNOWN,
        "--limit: chain.no_such_limit is not a limit",
    ),
    "unknown-shaped": ("retired_key.x=1", SETTINGS_LIMIT_UNKNOWN, "--limit: retired_key.x is not a limit"),
    "below": (
        f"{BYTES}=0",
        SETTINGS_LIMIT_OUT_OF_RANGE,
        f"--limit: {BYTES} is out of range: it must be 1 to 16777216 bytes",
    ),
    "above": (
        f"{BYTES}=16777217",
        SETTINGS_LIMIT_OUT_OF_RANGE,
        f"--limit: {BYTES} is out of range: it must be 1 to 16777216 bytes",
    ),
    "nineteen-digits": (
        f"{BYTES}=1000000000000000000",
        SETTINGS_LIMIT_OUT_OF_RANGE,
        f"--limit: {BYTES} is out of range: it must be 1 to 16777216 bytes",
    ),
    "very-long": (
        f"{BYTES}={'9' * 400}",
        SETTINGS_LIMIT_OUT_OF_RANGE,
        f"--limit: {BYTES} is out of range: it must be 1 to 16777216 bytes",
    ),
    "very-long-negative": (
        f"{BYTES}=-{'9' * 400}",
        SETTINGS_LIMIT_OUT_OF_RANGE,
        f"--limit: {BYTES} is out of range: it must be 1 to 16777216 bytes",
    ),
    "padded-zero": (
        f"{BYTES}={'0' * 30}",
        SETTINGS_LIMIT_OUT_OF_RANGE,
        f"--limit: {BYTES} is out of range: it must be 1 to 16777216 bytes",
    ),
    "negative": (
        f"{DEPTH}=-3",
        SETTINGS_LIMIT_OUT_OF_RANGE,
        f"--limit: {DEPTH} is out of range: it must be 1 to 256 levels",
    ),
}
"""Each bad ``--limit``: the argument, the finding's code and the finding's message."""


@pytest.mark.parametrize("case", BAD_LIMITS.values(), ids=BAD_LIMITS.keys())
def test_an_unknown_or_out_of_range_limit_is_a_usage_error_with_no_call(
    case: tuple[str, str, str], project: Path, probe: _Probe, capsys: pytest.CaptureFixture[str]
) -> None:
    argument, code, text = case
    before = _tree(project)

    status, out, err = _run(["probe", LIMIT_OPTION, argument], capsys)

    assert status == 2, err
    assert out == ""
    assert err.startswith("error "), err
    assert f"  {code}: {text}" in err
    assert argument.partition("=")[2] not in err
    assert probe.runs == []
    assert probe.chain_calls == []
    assert _tree(project) == before
    assert "Traceback" not in err


@pytest.mark.parametrize(
    "argument", ["noequals", f"{BYTES}=", f"{BYTES}=abc", f"{BYTES}=1.5", "=5", f"{BYTES}=1_000"]
)
def test_a_malformed_limit_is_a_usage_error_that_quotes_no_value(
    argument: str, project: Path, probe: _Probe, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out, err = _run(["probe", LIMIT_OPTION, argument], capsys)

    assert status == 2, err
    assert out == ""
    assert err == f"error {LIMIT_USAGE}\n"
    assert argument not in err
    assert argument.partition("=")[2] not in err or argument.partition("=")[2] == ""
    assert probe.runs == []
    assert probe.chain_calls == []


@pytest.mark.parametrize(
    "padded", ["0000000000000000000000000000100", "+0000000000000000000000000000100", "100"]
)
def test_a_value_padded_with_leading_zeros_is_read_by_its_number(
    padded: str, project: Path, probe: _Probe, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out, err = _run(["probe", LIMIT_OPTION, f"{BYTES}={padded}"], capsys)

    assert (status, out, err) == (0, "probe ran\n", "")
    assert probe.runs[-1][BYTES] == (100, "cli")


def test_a_limit_given_twice_by_name_is_a_usage_error(
    project: Path, probe: _Probe, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out, err = _run(["probe", LIMIT_OPTION, f"{BYTES}=10", LIMIT_OPTION, f"{BYTES}=20"], capsys)

    assert (status, out, err) == (2, "", f"error {LIMIT_USAGE}\n")
    assert probe.runs == []


def test_a_bad_limit_is_a_usage_error_on_the_real_commands_too(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out, err = _run(["version", LIMIT_OPTION, "chain.no_such_limit=5"], capsys)

    assert status == 2
    assert out == ""
    assert "  settings.limit_unknown: --limit: chain.no_such_limit is not a limit" in err
    assert "5" not in err.replace("chain.no_such_limit", "")


def test_a_file_value_out_of_range_is_printed_on_stderr_with_its_file_and_key(
    project: Path, probe: _Probe, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-073 (owner ruling REFUSE, 2026-12-05): the finding names the file and the key on stderr and never quotes
    the value. A command that reads the limit is refused with it, as every command does today (bhn-ut5o deferral)."""
    (project / CONFIG_FILE).write_text("[chain]\nmax_arguments_bytes = 987654321\n", encoding="utf-8")

    status, out, err = _run(["probe"], capsys)

    assert status == 2, err
    assert out == ""
    assert f"  {SETTINGS_LIMIT_OUT_OF_RANGE}: " in err
    assert BYTES in err
    assert "987654321" not in err
    assert probe.runs == []


def _call(edge: Edge, surface: Surface, size: int) -> Envelope:
    """A call of ``READ_TOOL`` on ``surface`` whose arguments are exactly ``size`` bytes."""
    prefix, suffix = b'{"pad":"', b'"}'
    raw = prefix + b"x" * (size - len(prefix) - len(suffix)) + suffix
    assert len(raw) == size
    return edge.chain.call(READ_TOOL, raw, replace(edge.context(), surface=surface))


def _codes(envelope: Envelope) -> list[str]:
    return [finding.code for finding in envelope.findings]


def test_a_limit_lowering_the_argument_bound_takes_effect_in_the_chain(
    make_edge: MakeEdge, project: Path
) -> None:
    refused = make_edge(["version", LIMIT_OPTION, f"{BYTES}=200"])
    default = make_edge(["version"])

    assert _codes(_call(refused, Surface.cli, 201))[0] == codes.VALIDATION_ARGUMENTS_TOO_LARGE
    assert _codes(_call(refused, Surface.cli, 200))[0] != codes.VALIDATION_ARGUMENTS_TOO_LARGE
    assert _codes(_call(default, Surface.cli, 201))[0] != codes.VALIDATION_ARGUMENTS_TOO_LARGE


def test_a_limit_raising_the_argument_bound_takes_effect_in_the_chain(
    make_edge: MakeEdge, project: Path
) -> None:
    default = make_edge(["version"])
    raised = make_edge(["version", LIMIT_OPTION, f"{BYTES}=2097152"])
    size = 1_048_577  # one byte over the default of 1 MiB

    assert _codes(_call(default, Surface.cli, size))[0] == codes.VALIDATION_ARGUMENTS_TOO_LARGE
    assert _codes(_call(raised, Surface.cli, size))[0] != codes.VALIDATION_ARGUMENTS_TOO_LARGE
    assert _codes(_call(raised, Surface.cli, 2_097_153))[0] == codes.VALIDATION_ARGUMENTS_TOO_LARGE


def test_a_limit_lowering_the_depth_bound_takes_effect_in_the_chain(
    make_edge: MakeEdge, project: Path
) -> None:
    edge = make_edge(["version", LIMIT_OPTION, f"{DEPTH}=2"])
    nested = json.dumps({"a": {"b": {}}}).encode()  # three levels

    refused = edge.chain.call(READ_TOOL, nested, edge.context())

    assert _codes(refused)[0] == codes.VALIDATION_ARGUMENTS_TOO_LARGE
    assert "nested deeper than 2 levels" in refused.findings[0].message


def test_a_limit_lowering_the_audit_rotation_size_takes_effect_in_the_chain(
    make_edge: MakeEdge, project: Path
) -> None:
    edge = make_edge(["version", LIMIT_OPTION, "audit.rotate_bytes=1"])

    envelope = edge.call(READ_TOOL, b"{}")

    assert codes.AUDIT_NOT_WRITTEN in _codes(envelope)
    audit = [finding for finding in envelope.findings if finding.code == codes.AUDIT_NOT_WRITTEN]
    assert "larger than the audit rotation size" in audit[0].message


def test_a_limit_is_the_argument_cap_of_an_mcp_run_and_a_project_files_higher_value_is_not(
    make_edge: MakeEdge, project: Path
) -> None:
    """FR-072: an edge built from ``--limit`` holds the cap for its whole life, whatever surface a call comes from,
    which is how ``benchhand mcp`` (not yet registered: it waits on spec 24's server entry) gets it."""
    (project / CONFIG_FILE).write_text("[chain]\nmax_arguments_bytes = 4096\n", encoding="utf-8")
    from_file = make_edge(["version"])
    from_limit = make_edge(["version", LIMIT_OPTION, f"{BYTES}=300"])

    assert _codes(_call(from_file, Surface.mcp, 400))[0] != codes.VALIDATION_ARGUMENTS_TOO_LARGE
    assert _codes(_call(from_limit, Surface.mcp, 400))[0] == codes.VALIDATION_ARGUMENTS_TOO_LARGE
    assert (
        _codes(_call(from_limit, Surface.mcp, 400))[0] == codes.VALIDATION_ARGUMENTS_TOO_LARGE
    )  # for its life
    assert from_limit.limits.values[BYTES].source.value == "cli"


def _between_the_bounds(state: object) -> Envelope:
    """An error result of findings over the least result bound less the chain's reserve and under the default
    bound less it: sent whole under the default, cut under the least bound."""
    found = [
        Finding.model_validate(
            {
                "code": "check.interference",
                "severity": "error",
                "subject": f"LMP-{n:04d}",
                "message": "m" * 120,
            }
        )
        for n in range(75)
    ]
    return build(ResultParts(status=EnvelopeStatus.error, findings=found))


def test_a_limit_lowering_the_result_bound_is_the_bound_the_mcp_cut_holds(
    make_edge: MakeEdge, project: Path
) -> None:
    """Spec 008 FR-037: the chain cuts a result to the run's ``envelope.result_bound_bytes``, not the default."""
    bodies = {**wiring.BODIES, READ_TOOL: lambda inputs: _between_the_bounds}
    lower = make_edge(["version", LIMIT_OPTION, f"{RESULT_BOUND}=16384"], bodies=bodies)
    default = make_edge(["version"], bodies=bodies)
    whole = len(to_json(_between_the_bounds(None).to_wire()))
    assert 16_384 - CHAIN_RESERVE_BYTES < whole < 20_000 - CHAIN_RESERVE_BYTES

    cut = lower.chain.call(READ_TOOL, b"{}", replace(lower.context(), surface=Surface.mcp))
    sent_whole = default.chain.call(READ_TOOL, b"{}", replace(default.context(), surface=Surface.mcp))

    assert cut.truncated is not None
    assert len(to_json(cut.to_wire())) <= 16_384
    assert sent_whole.truncated is None
    assert lower.limits.values[RESULT_BOUND].value == 16_384


def test_no_tool_input_schema_has_a_limit_field() -> None:
    """FR-072: an MCP caller can't pass a limit per call, so no generated tool input schema names one."""
    registry = json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_text(encoding="utf-8"))
    names = {entry.name for entry in REGISTRY.entries()} | {
        entry.name.split(".")[1] for entry in REGISTRY.entries()
    }
    assert registry["tools"]

    for tool in registry["tools"]:
        schema = json.loads((REGISTRY_FOLDER / tool["input_schema"]).read_text(encoding="utf-8"))
        fields = set(_property_names(schema))
        assert not fields & names, (tool["descriptor"]["name"], fields & names)


def _property_names(node: object) -> list[str]:
    """Every property name anywhere in a JSON schema."""
    found: list[str] = []
    if isinstance(node, dict):
        properties = node.get("properties")
        if isinstance(properties, dict):
            found.extend(properties)
        for value in node.values():
            found.extend(_property_names(value))
    elif isinstance(node, list):
        for item in node:
            found.extend(_property_names(item))
    return found


def test_a_bad_limit_never_echoes_its_raw_value_on_stderr(
    project: Path, probe: _Probe, capsys: pytest.CaptureFixture[str]
) -> None:
    """No diagnostic holds the raw value of a ``--limit``, not as one finding nor as another line."""
    for raw in ("424242424", "7" * 40, "notanumber", "-31337"):
        status, out, err = _run(["probe", LIMIT_OPTION, f"{BYTES}={raw}"], capsys)
        assert status == 2, err
        assert out == ""
        assert raw not in err
        assert f"{BYTES}={raw}" not in err
    assert probe.runs == []


# ``benchhand config list|get|set`` (spec 009, FR-054, FR-055, FR-058, FR-075; bead bhn-4fhw)

CONFIG_TOOLS = ("config.list", "config.get", "config.set")
BYTES_TEXT = (
    "chain.max_arguments_bytes = {value} (user, {file}); default 1048576, range 1 to 16777216 bytes\n"
)
COMMENTED = "# my limits\n[chain]\nmax_arguments_depth = 10  # shallow\nmax_arguments_bytes = 2000\n\n[audit]\nretention_days = 7\n"


def _user_file_shown() -> str:
    """How a report shows the user's file: below the home folder, as ``~/…`` (FR-065)."""
    return "~/" + (user_config_path(APP_NAME) / CONFIG_FILE).relative_to(Path.home()).as_posix()


def _envelope(out: str) -> Envelope:
    """The one envelope stdout holds: ``model_validate_json`` reads exactly one JSON document."""
    return Envelope.model_validate_json(out)


def _limit_of(envelope: Envelope, name: str) -> dict[str, object]:
    payload: dict[str, list[dict[str, object]]] = envelope.payload  # type: ignore[assignment]
    return next(item for item in payload["limits"] if item["name"] == name)


def test_config_list_json_prints_one_envelope_of_every_registered_limit(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out, err = _run(["config", "list", "--json"], capsys)

    assert (status, err) == (0, "config list: ok\n")  # the status line of a tool result, FR-064
    envelope = _envelope(out)
    assert envelope.status is EnvelopeStatus.ok
    payload: dict[str, list[dict[str, object]]] = envelope.payload  # type: ignore[assignment]
    names = [item["name"] for item in payload["limits"]]
    assert names == sorted(entry.name for entry in REGISTRY.entries())
    assert "providers.hook_timeout_s" in names
    assert _limit_of(envelope, BYTES) == {
        "name": BYTES,
        "owner": "011",
        "value": 1048576,
        "default": 1048576,
        "minimum": 1,
        "ceiling": 16777216,
        "unit": "bytes",
        "source": "default",
    }


@pytest.mark.parametrize("key", ["yaml_max_bytes", "quote_max_chars"])
def test_a_retired_record_key_warns_and_config_list_never_shows_it_in_force(
    project: Path, capsys: pytest.CaptureFixture[str], key: str
) -> None:
    """Bead bhn-isx4j (config/benchhand 0.27.0): nothing reads either ``record`` key once the record store is gone,
    so a v8 project that still sets one gets ``settings.retired_key``, and ``config list`` lists no limit of that
    name, rather than confirming a cap that applies to nothing. ``config get`` refuses the name."""
    (project / CONFIG_FILE).write_text(f"{PROJECT_TEXT}[record]\n{key} = 1024\n", encoding="utf-8")

    status, out, err = _run(["config", "list", "--json"], capsys)

    assert status == 0, err
    envelope = _envelope(out)
    payload: dict[str, list[dict[str, object]]] = envelope.payload  # type: ignore[assignment]
    assert f"record.{key}" not in {item["name"] for item in payload["limits"]}
    assert f"record.{key} is retired, so its value is ignored" in out + err
    assert "settings.retired_key" in out + err
    status, _, err = _run(["config", "get", f"record.{key}"], capsys)
    assert status != 0, err


def test_config_list_shows_each_layer_as_the_source_with_its_file(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_user("[chain]\nmax_arguments_bytes = 1500\nmax_arguments_depth = 10\n")
    (project / CONFIG_FILE).write_text("[chain]\nmax_arguments_depth = 12\n", encoding="utf-8")

    status, out, _ = _run(["config", "list", "--json", LIMIT_OPTION, "audit.retention_days=3"], capsys)

    assert status == 0
    envelope = _envelope(out)
    from_user, from_project, from_cli = (
        _limit_of(envelope, name) for name in (BYTES, DEPTH, "audit.retention_days")
    )
    assert (from_user["value"], from_user["source"], from_user["file"]) == (1500, "user", _user_file_shown())
    assert (from_project["value"], from_project["source"], from_project["file"]) == (
        12,
        "project",
        CONFIG_FILE,
    )
    assert (from_cli["value"], from_cli["source"], "file" in from_cli) == (3, "cli", False)


def test_config_list_in_text_shows_a_line_for_each_limit(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out, err = _run(["config", "list"], capsys)

    assert (status, err) == (0, "config list: ok\n")  # the status line of a tool result, FR-064
    lines = out.splitlines()
    assert len(lines) == len(REGISTRY.entries())
    assert BYTES_TEXT.format(value=1048576, file="x").replace("user, x", "default") in out


def test_config_list_outside_a_project_has_no_project_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-075: outside a project, a folder with neither ``design/`` nor ``benchhand.toml``, the merge has no project
    layer, so the ``benchhand.toml`` of another folder is not read."""
    folder = tmp_path / "not-a-project"
    folder.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    (other / CONFIG_FILE).write_text("[chain]\nmax_arguments_bytes = 2000\n", encoding="utf-8")
    monkeypatch.chdir(folder)

    status, out, _ = _run(["config", "get", BYTES, "--json"], capsys)

    assert status == 0
    assert _limit_of(_envelope(out), BYTES)["source"] == "default"


def test_config_list_with_project_names_the_project_whose_file_joins_the_merge(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / CONFIG_FILE).write_text("[chain]\nmax_arguments_bytes = 2000\n", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    status, out, _ = _run(["config", "get", BYTES, "--project", str(project), "--json"], capsys)

    assert status == 0
    got = _limit_of(_envelope(out), BYTES)
    assert (got["value"], got["source"], got["file"]) == (2000, "project", CONFIG_FILE)


@pytest.fixture
def v8_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project on the v8 layout: opened with ``init``, so its ``benchhand.toml`` names its id, and with no
    ``design/`` folder. The working directory of the run is another folder."""
    folder = tmp_path / "v8-project"
    folder.mkdir()
    opened = open_project(folder, init=True)
    assert isinstance(opened, Opened), opened
    assert not (folder / "design").exists()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    return folder


def test_config_set_with_project_writes_a_v8_projects_file(
    v8_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = (v8_project / CONFIG_FILE).read_bytes()

    status, out, err = _run(["config", "set", BYTES, "5000", "--project", str(v8_project), "--json"], capsys)

    assert (status, err) == (0, "config set: ok\n")  # the status line of a tool result, FR-064
    got = _limit_of(_envelope(out), BYTES)
    assert (got["value"], got["source"], got["file"]) == (5000, "project", CONFIG_FILE)
    written = (v8_project / CONFIG_FILE).read_bytes()
    assert written.startswith(before)  # the project's own keys stay
    assert written.endswith(b"[chain]\nmax_arguments_bytes = 5000\n")
    assert not (v8_project / "design").exists()


def test_config_get_with_project_reads_back_what_set_wrote_to_a_v8_project(
    v8_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(["config", "set", BYTES, "5000", "--project", str(v8_project)], capsys)[0] == 0

    status, out, _ = _run(["config", "get", BYTES, "--project", str(v8_project), "--json"], capsys)

    assert status == 0
    got = _limit_of(_envelope(out), BYTES)
    assert (got["value"], got["source"], got["file"]) == (5000, "project", CONFIG_FILE)


def test_config_set_then_get_shows_the_value_from_the_user_file(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out, err = _run(["config", "set", BYTES, "4096"], capsys)

    assert (status, err) == (0, "config set: ok\n")  # the status line of a tool result, FR-064
    assert out == BYTES_TEXT.format(value=4096, file=_user_file_shown())
    assert (user_config_path(APP_NAME) / CONFIG_FILE).read_bytes() == b"[chain]\nmax_arguments_bytes = 4096\n"
    assert (project / CONFIG_FILE).read_text(encoding="utf-8") == PROJECT_TEXT

    status, out, err = _run(["config", "get", BYTES, "--json"], capsys)

    assert (status, err) == (0, "config get: ok\n")  # the status line of a tool result, FR-064
    got = _limit_of(_envelope(out), BYTES)
    assert (got["value"], got["source"], got["file"]) == (4096, "user", _user_file_shown())


PRESERVED = (
    b"# my limits\n[chain]\nmax_arguments_depth = 10  # shallow\n"
    b"max_arguments_bytes = 2000   # raised for the big sketch\nmystery   =   'kept as it is'\n\n"
    b"[audit]\nretention_days = 7\n"
)
"""A user file with a comment on the edited key, an unknown key with its own spacing, and other tables."""


def test_config_set_keeps_every_other_byte_of_the_file(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-075: only the edited key's value changes: its inline comment, an unknown key (which the loader reports and
    keeps), the comments, the order and the spacing stay as the bytes were."""
    user = _write_user("")
    user.write_bytes(PRESERVED)

    status, _, err = _run(["config", "set", BYTES, "4096"], capsys)

    assert status == 0
    assert "settings.unknown_key" in err  # the unknown key is reported, and kept
    assert user.read_bytes() == PRESERVED.replace(b"= 2000 ", b"= 4096 ")


def test_config_set_with_project_writes_that_projects_file(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    status, out, err = _run(["config", "set", BYTES, "5000", "--project", str(project)], capsys)

    assert (status, err) == (0, "config set: ok\n")  # the status line of a tool result, FR-064
    assert (
        out
        == "chain.max_arguments_bytes = 5000 (project, benchhand.toml); default 1048576, range 1 to 16777216 bytes\n"
    )
    assert (
        project / CONFIG_FILE
    ).read_bytes() == PROJECT_TEXT.encode() + b"\n[chain]\nmax_arguments_bytes = 5000\n"
    assert not (user_config_path(APP_NAME) / CONFIG_FILE).exists()
    assert not (elsewhere / CONFIG_FILE).exists()


def test_config_set_with_project_may_raise_a_value_over_the_users(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-074 (ADR-0026): precedence is plain, so a project's file may raise a limit over the user's, with no
    ``settings.limit_project_raise``; the bead's text for that refusal is superseded."""
    _write_user("[chain]\nmax_arguments_bytes = 1500\n")

    status, out, err = _run(["config", "set", BYTES, "3000", "--project", str(project), "--json"], capsys)

    assert (status, err) == (0, "config set: ok\n")  # the status line of a tool result, FR-064
    assert _limit_of(_envelope(out), BYTES)["value"] == 3000
    assert (
        project / CONFIG_FILE
    ).read_bytes() == PROJECT_TEXT.encode() + b"\n[chain]\nmax_arguments_bytes = 3000\n"


def test_config_set_with_project_may_lower_a_value_under_the_users(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_user("[chain]\nmax_arguments_bytes = 5000\n")

    status, out, err = _run(["config", "set", BYTES, "800", "--project", str(project), "--json"], capsys)

    assert (status, err) == (0, "config set: ok\n")  # the status line of a tool result, FR-064
    got = _limit_of(_envelope(out), BYTES)
    assert (got["value"], got["source"], got["file"]) == (800, "project", CONFIG_FILE)
    assert (
        project / CONFIG_FILE
    ).read_bytes() == PROJECT_TEXT.encode() + b"\n[chain]\nmax_arguments_bytes = 800\n"


def test_config_set_of_the_user_file_reports_the_project_value_that_overrides_it(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / CONFIG_FILE).write_text("[chain]\nmax_arguments_bytes = 2000\n", encoding="utf-8")

    status, out, _ = _run(["config", "set", BYTES, "4096", "--json"], capsys)

    assert status == 0
    got = _limit_of(_envelope(out), BYTES)
    assert (got["value"], got["source"]) == (2000, "project")
    assert (user_config_path(APP_NAME) / CONFIG_FILE).read_bytes() == b"[chain]\nmax_arguments_bytes = 4096\n"


REFUSALS = {
    "unknown": (["chain.no_such_limit", "5"], SETTINGS_LIMIT_UNKNOWN, ""),
    "retired": (["jobs.max_arguments_bytes", "5"], SETTINGS_LIMIT_UNKNOWN, ""),
    "below": ([BYTES, "0"], SETTINGS_LIMIT_OUT_OF_RANGE, "it must be 1 to 16777216 bytes"),
    "above": ([BYTES, "16777217"], SETTINGS_LIMIT_OUT_OF_RANGE, "it must be 1 to 16777216 bytes"),
    "very-long": ([BYTES, "9" * 400], SETTINGS_LIMIT_OUT_OF_RANGE, "it must be 1 to 16777216 bytes"),
    "negative": ([DEPTH, "--", "-3"], SETTINGS_LIMIT_OUT_OF_RANGE, "it must be 1 to 256 levels"),
}
"""Each refused ``config set``: its arguments, the finding's code and the range its message ends on."""


@pytest.mark.parametrize("target", ["user", "project"])
@pytest.mark.parametrize("case", REFUSALS.values(), ids=REFUSALS.keys())
def test_a_refused_config_set_exits_1_with_its_code_and_leaves_the_file_byte_for_byte(
    case: tuple[list[str], str, str], target: str, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments, code, range_text = case
    user = _write_user(COMMENTED)
    (project / CONFIG_FILE).write_text(COMMENTED.replace("2000", "3000"), encoding="utf-8")
    before = (user.read_bytes(), (project / CONFIG_FILE).read_bytes())
    where = ["--project", str(project)] if target == "project" else []
    name, *rest = arguments

    status, out, err = _run(["config", "set", *where, "--json", name, *rest], capsys)

    assert (status, err) == (1, "")
    envelope = _envelope(out)
    assert envelope.status is EnvelopeStatus.refused
    assert [finding.code for finding in envelope.findings] == [code]
    if code == SETTINGS_LIMIT_OUT_OF_RANGE:
        assert range_text in envelope.findings[0].message
    else:
        assert envelope.findings[0].message == f"{name} is not a limit"
    assert "9999999" not in out  # the refused value is never echoed
    assert (user.read_bytes(), (project / CONFIG_FILE).read_bytes()) == before


def test_a_refused_config_set_creates_no_file(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status, _, _ = _run(["config", "set", "chain.no_such_limit", "5", "--project", str(project)], capsys)

    assert status == 1
    assert (project / CONFIG_FILE).read_text(encoding="utf-8") == PROJECT_TEXT
    assert not (user_config_path(APP_NAME) / CONFIG_FILE).exists()


def test_a_refused_config_set_in_text_prints_the_finding_and_its_fix(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out, err = _run(["config", "set", "chain.no_such_limit", "5"], capsys)

    assert (status, err) == (1, "")
    assert out == (
        "error settings.limit_unknown chain.no_such_limit: chain.no_such_limit is not a limit\n"
        "  fix: run `benchhand config list` to see each limit's name and range\n"
        "refused: No limit has that name, so nothing was read or written\n"
    )


def test_config_get_of_an_unknown_name_is_refused(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status, out, err = _run(["config", "get", "chain.no_such_limit", "--json"], capsys)

    assert (status, err) == (1, "")
    envelope = _envelope(out)
    assert envelope.status is EnvelopeStatus.refused
    assert _codes(envelope) == [SETTINGS_LIMIT_UNKNOWN]


INVALID_PROJECT = {
    "list": ["config", "list"],
    "get": ["config", "get", BYTES],
    "set": ["config", "set", BYTES, "5000"],
}


@pytest.mark.parametrize("as_json", [True, False], ids=["json", "text"])
@pytest.mark.parametrize("command", INVALID_PROJECT.values(), ids=INVALID_PROJECT.keys())
def test_an_explicit_project_that_is_not_a_project_is_one_refusal_by_each_config_command(
    command: list[str], as_json: bool, tmp_path: Path, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The layer the user named is never quietly dropped: list, get and set refuse with ``settings.no_project``, as
    an envelope in text and in ``--json``, and read and write nothing."""
    folder = tmp_path / "not-a-project"
    folder.mkdir()
    _write_user("[chain]\nmax_arguments_bytes = 1500\n")
    before = _tree(tmp_path)

    status, out, err = _run([*command, "--project", str(folder), *(["--json"] if as_json else [])], capsys)

    assert (status, err) == (1, "")
    if as_json:
        envelope = _envelope(out)
        assert envelope.status is EnvelopeStatus.refused
        assert [(f.code, f.subject) for f in envelope.findings] == [(SETTINGS_NO_PROJECT, CONFIG_FILE)]
    else:
        assert out.startswith(f"error {SETTINGS_NO_PROJECT} {CONFIG_FILE}: the folder given is not a project")
        assert "  fix: run this in a project folder, or name one with --project DIR\n" in out
        assert out.rstrip().splitlines()[-1].startswith("refused: ")
    assert _tree(tmp_path) == before


def test_a_project_that_is_not_a_project_is_only_refused_when_it_was_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no ``--project``, outside a project, the merge is the user's file over the defaults."""
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    monkeypatch.chdir(folder)
    _write_user("[chain]\nmax_arguments_bytes = 1500\n")

    status, out, err = _run(["config", "get", BYTES, "--json"], capsys)

    assert (status, err) == (0, "config get: ok\n")  # the status line of a tool result, FR-064
    assert _limit_of(_envelope(out), BYTES)["value"] == 1500


@pytest.mark.parametrize("value", ["abc", "1.5", "", "1_000"])
def test_config_set_of_a_value_that_is_no_whole_number_is_a_coded_finding_of_the_chain(
    value: str, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    user = _write_user(COMMENTED)

    status, out, err = _run(["config", "set", BYTES, value, "--json"], capsys)

    assert (status, err) == (1, "")
    envelope = _envelope(out)
    assert envelope.status is EnvelopeStatus.error
    assert _codes(envelope) == [codes.VALIDATION_ARGUMENT_INVALID]
    assert user.read_text(encoding="utf-8") == COMMENTED
    assert (project / CONFIG_FILE).read_text(encoding="utf-8") == PROJECT_TEXT


def test_config_set_of_a_value_that_is_no_whole_number_in_text_prints_the_finding(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out, err = _run(["config", "set", BYTES, "1.5"], capsys)

    assert (status, err) == (1, "")
    assert out.startswith("error chain.validation.argument_invalid")
    assert "1.5" not in out
    assert not (user_config_path(APP_NAME) / CONFIG_FILE).exists()


def test_an_out_of_range_value_names_the_user_file_and_the_line_of_the_key(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_user(COMMENTED)
    shown = _user_file_shown()

    status, out, _ = _run(["config", "set", BYTES, "0", "--json"], capsys)

    assert status == 1
    [finding] = _envelope(out).findings
    assert finding.code == SETTINGS_LIMIT_OUT_OF_RANGE
    assert finding.message == (
        f"{BYTES} is out of range: it must be 1 to 16777216 bytes "
        f"(not written to the user file {shown}; the key is on line 4 of it)"
    )
    assert (finding.host_path, finding.line) == (shown, 4)


def test_an_out_of_range_value_names_the_project_file_and_the_line_of_the_key(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / CONFIG_FILE).write_text("# mine\n\n[chain]\nmax_arguments_bytes = 2000\n", encoding="utf-8")

    status, out, _ = _run(["config", "set", BYTES, "99999999", "--project", str(project), "--json"], capsys)

    assert status == 1
    [finding] = _envelope(out).findings
    assert finding.message == (
        f"{BYTES} is out of range: it must be 1 to 16777216 bytes "
        f"(not written to the project file {CONFIG_FILE}; the key is on line 4 of it)"
    )
    assert (finding.path, finding.line) == (CONFIG_FILE, 4)


def test_an_out_of_range_value_for_a_key_the_file_lacks_names_the_file_and_no_line(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_user("[audit]\nretention_days = 7\n")

    status, out, _ = _run(["config", "set", BYTES, "0", "--json"], capsys)

    assert status == 1
    [finding] = _envelope(out).findings
    assert finding.message.endswith(
        f"(not written to the user file {_user_file_shown()}; the file has no such key yet)"
    )
    assert finding.line is None


MALFORMED = "[chain]\nmax_arguments_bytes = \n"


@pytest.mark.parametrize("where", ["user", "project"])
def test_config_set_json_with_a_malformed_file_prints_the_loaders_finding_in_one_error_envelope(
    where: str, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-064: an edge failure before dispatch, with ``--json``, is one ``error`` envelope whose first finding is
    ``infra.``, then the loader's own finding with its file and line; exit 2; the file is left as it was."""
    file = _write_user(MALFORMED) if where == "user" else project / CONFIG_FILE
    if where == "project":
        file.write_text(MALFORMED, encoding="utf-8")
    elsewhere = ["--project", str(project)] if where == "project" else []

    status, out, err = _run(["config", "set", BYTES, "4096", *elsewhere, "--json"], capsys)

    assert status == 2
    envelope = _envelope(out)
    assert envelope.status is EnvelopeStatus.error
    assert _codes(envelope) == ["infra.edge_failed", "settings.parse_error"]
    loader = envelope.findings[1]
    assert loader.line == 2
    assert (loader.path if where == "project" else loader.host_path) == (
        CONFIG_FILE if where == "project" else _user_file_shown()
    )
    assert "settings.parse_error" in err  # stderr keeps the finding, FR-064
    assert file.read_text(encoding="utf-8") == MALFORMED


def test_config_set_with_a_malformed_file_in_text_prints_nothing_on_stdout(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_user(MALFORMED)

    status, out, err = _run(["config", "set", BYTES, "4096"], capsys)

    assert (status, out) == (2, "")
    assert "settings.parse_error" in err


def test_a_bad_limit_prints_nothing_on_stdout_even_with_json(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A usage error is not an edge failure's envelope (FR-064)."""
    status, out, err = _run(["config", "list", "--limit", "chain.no_such=5", "--json"], capsys)

    assert (status, out) == (2, "")
    assert "settings.limit_unknown" in err


def test_config_get_reports_the_file_it_read_to_provenance(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-058: the stamp names each configuration file with the digest of the bytes the run parsed: the project's,
    which marks it, and the user's."""
    user = _write_user("[chain]\nmax_arguments_bytes = 1500\n")

    status, out, _ = _run(["config", "get", BYTES, "--json"], capsys)

    assert status == 0
    provenance = _envelope(out).provenance
    assert provenance is not None
    inputs = [(item.root.value if item.root else None, item.path, item.sha256) for item in provenance.inputs]
    assert sorted(inputs, key=str) == sorted(
        [
            (None, CONFIG_FILE, hashlib.sha256((project / CONFIG_FILE).read_bytes()).hexdigest()),
            ("user-config", CONFIG_FILE, hashlib.sha256(user.read_bytes()).hexdigest()),
        ],
        key=str,
    )


def test_none_of_the_config_tools_is_an_mcp_tool(make_edge: MakeEdge, project: Path) -> None:
    """FR-055: each is an admin tool that only its command runs, through the chain."""
    edge = make_edge(["config", "list"])

    assert not set(CONFIG_TOOLS) & set(edge.registry.view(Surface.mcp))
    assert not set(CONFIG_TOOLS) & set(edge.registry.view(Surface.debug))
    assert set(CONFIG_TOOLS) <= set(edge.registry.view(Surface.cli))
    for name in CONFIG_TOOLS:
        assert edge.registry.view(Surface.cli)[name].access.value == "admin"


def test_config_set_through_the_debug_surface_is_refused_as_admin(make_edge: MakeEdge, project: Path) -> None:
    edge = make_edge(["config", "list"])
    raw = json.dumps({"name": BYTES, "value": 4096, "target": "user"}).encode()

    result = edge.chain.call("config.set", raw, replace(edge.context(), surface=Surface.debug))

    assert _codes(result) == [codes.DISPATCH_ADMIN_REFUSED]
    assert not (user_config_path(APP_NAME) / CONFIG_FILE).exists()
