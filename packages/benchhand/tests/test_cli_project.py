# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The edge built once in ``main()`` (spec 009, FR-011, FR-013, FR-058; critique C7): the project from
``--project`` or the working directory and the refusal outside one, the flags decided once per run, the
configuration files handed to the chain under their roots, and no flag evaluated in benchhand-core.

No product command works on a project yet, so a synthetic command and a synthetic tool stand in for one."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any

import benchhand_core
import pytest
import typer
from benchhand import cli as cli_module
from benchhand import flags
from benchhand.cli import edge as edge_module
from benchhand.cli import main
from benchhand.cli.edge import Edge, EdgeFailed, EdgeInputs, Host, ProjectOption, build_edge, read_invocation
from benchhand.cli.readonly import edge_rows, with_read_only
from benchhand.flags import FLAGS
from benchhand.state_dir import StateDirRefused, resolve_state_dir
from benchhand_contracts import schema_at
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
    ToolDescriptor,
)
from benchhand_contracts.models.tool.registry_schema import (
    ToolRegistry,
    ToolRegistryEntry,
)
from benchhand_core.middleware import (
    BindRefused,
    BodyFactory,
    CallContext,
    CallState,
    Envelope,
    JobServiceUnavailable,
    ProjectBinding,
    RunInputs,
    Surface,
    ToolBody,
    logs_zone,
)
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from benchhand_core.record.rules.run_limits import max_depth
from benchhand_core.storage.user_folders import UserFolders
from benchhand_core.tools import wiring
from openfeature.evaluation_context import EvaluationContext
from openfeature.flag_evaluation import FlagResolutionDetails
from openfeature.provider.in_memory_provider import InMemoryFlag, InMemoryProvider
from typer.testing import CliRunner

MakeEdge = Callable[..., Edge]

CONTRACTS = "https://benchhand.dev/contracts/"
NO_ARGUMENTS_ID = f"{CONTRACTS}tool/descriptor.schema.json#/$defs/NoArguments"
NO_PAYLOAD_ID = f"{CONTRACTS}tool/descriptor.schema.json#/$defs/NoPayload"
ENVELOPE_SCHEMA_ID = f"{CONTRACTS}envelope/envelope.schema.json"
CONFIG_TOOL = "synthetic.config"
USER_SETTINGS = b"# the user's settings\n"
PROJECT_SETTINGS = b"# the project's settings\n"

project_app = typer.Typer()


@project_app.command()
def where(
    ctx: typer.Context,
    project: ProjectOption = None,
    label: Annotated[str | None, typer.Option("--label")] = None,
) -> None:
    """A synthetic command that works on a project: it prints the project root the edge resolved. ``--label``
    takes a value, so a word after it is never read as ``--project``."""
    edge = ctx.find_object(Edge)
    assert edge is not None
    typer.echo(edge.require_project(project, tool="synthetic.where", as_json=False))


def _project(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")
    return folder


@pytest.mark.parametrize("argv", [[], ["--project", "elsewhere"], ["--project=elsewhere"]])
def test_a_project_command_outside_a_project_exits_1_with_a_fix_naming_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge, argv: list[str]
) -> None:
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(project_app, argv, obj=make_edge(argv, app=project_app))
    assert result.exit_code == 1
    assert result.output.startswith("error cli.project_required --project: ")
    assert "fix: run this in a project folder, or name one with --project DIR" in result.output


@pytest.mark.parametrize("argv", [["--project", "project"], ["--project=project"], []])
def test_a_project_command_runs_on_the_project_given_else_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge, argv: list[str]
) -> None:
    project = _project(tmp_path / "project")
    monkeypatch.chdir(tmp_path if argv else project)
    result = CliRunner().invoke(project_app, argv, obj=make_edge(argv, app=project_app))
    assert result.exit_code == 0, result.output
    assert result.output == f"{project.resolve()}\n"


def test_a_project_value_the_edge_did_not_read_is_a_usage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge
) -> None:
    _project(tmp_path / "project")
    monkeypatch.chdir(tmp_path)
    result = CliRunner().invoke(project_app, ["--project", "project"], obj=make_edge([], app=project_app))
    assert result.exit_code == 2
    assert "--project: give it once" in result.stderr
    assert result.stdout == ""


probe_app = typer.Typer()


@probe_app.command(context_settings={"allow_extra_args": True, "ignore_unknown_options": True})
def probe(
    ctx: typer.Context,
    project: ProjectOption = None,
    label: Annotated[str | None, typer.Option("--label")] = None,
) -> None:
    """Print what Typer parsed for ``--project`` and for the words it left over."""
    typer.echo(json.dumps({"project": None if project is None else str(project), "rest": ctx.args}))


probe_group = typer.Typer()
"""The probe as a subcommand, so the early read walks a group to the command that runs."""
probe_group.command("probe", context_settings={"allow_extra_args": True, "ignore_unknown_options": True})(
    probe
)


def probe_root(label: Annotated[str | None, typer.Option("--label")] = None) -> None:
    """A root with its own option that takes a value."""


probe_group.callback()(probe_root)


PROBES = {"command": (probe_app, []), "subcommand": (probe_group, ["--label", "x", "probe"])}


FORMS = {
    "separate": ["--project", "a"],
    "equals": ["--project=a"],
    "last one wins": ["--project", "a", "--project=b", "--project", "c"],
    "equals then separate": ["--project=a", "--project", "b"],
    "after the options end": ["--", "--project", "a"],
    "value that looks like an option": ["--project", "--x"],
    "empty equals": ["--project="],
    "the value of an option that takes one": ["--project", "real", "--label", "--project=label"],
}


@pytest.mark.parametrize("probe_at", PROBES.values(), ids=PROBES.keys())
@pytest.mark.parametrize("argv", FORMS.values(), ids=FORMS.keys())
def test_the_early_read_of_project_is_the_value_typer_parses(
    argv: list[str], probe_at: tuple[typer.Typer, list[str]]
) -> None:
    app, before = probe_at
    result = CliRunner().invoke(app, [*before, *argv])
    assert result.exit_code == 0, result.output
    parsed = json.loads(result.stdout)["project"]
    read = read_invocation(app, [*before, *argv]).project
    assert (None if read is None else str(read)) == parsed


@pytest.mark.parametrize("argv", [["--project", "project"], ["--project=project"]])
def test_both_forms_of_project_give_the_same_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge, argv: list[str]
) -> None:
    project = _project(tmp_path / "project")
    monkeypatch.chdir(tmp_path)
    edge = make_edge(argv, app=project_app)
    assert edge.project_root == project.resolve()
    result = CliRunner().invoke(project_app, argv, obj=edge)
    assert (result.exit_code, result.output) == (0, f"{project.resolve()}\n")


def test_a_project_option_given_as_another_option_s_value_is_not_read_as_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge
) -> None:
    """Review round 1: ``--label`` takes ``--project=label`` as its value, so the project is ``real``, and the
    early read agrees with Typer instead of exiting 2 on valid input."""
    project = _project(tmp_path / "real")
    monkeypatch.chdir(tmp_path)
    argv = ["--project", "real", "--label", "--project=label"]
    edge = make_edge(argv, app=project_app)
    assert edge.project_root == project.resolve()
    result = CliRunner().invoke(project_app, argv, obj=edge)
    assert (result.exit_code, result.output) == (0, f"{project.resolve()}\n")


def _lines(text: str) -> list[str]:
    return [line.rstrip() for line in text.splitlines()]


HELP_ENV = {"COLUMNS": "80", "NO_COLOR": "1", "TERM": "dumb"}


def _command_section(out: str) -> list[str]:
    """The rows of the Commands panel of a printed help, inside the box; a wrapped description's next line starts
    with a space."""
    lines = out.splitlines()
    start = next(index for index, line in enumerate(lines) if "─ Commands ─" in line)
    end = next(index for index in range(start, len(lines)) if lines[index].startswith("╰"))
    return [line.strip().removeprefix("│ ").removesuffix("│").rstrip() for line in lines[start + 1 : end]]


def _root_help(capsys: pytest.CaptureFixture[str]) -> tuple[str, str]:
    """Root help's stdout and stderr, after it exits 0."""
    with pytest.raises(SystemExit) as exited:
        main(["--help"])
    assert exited.value.code == 0
    printed = capsys.readouterr()
    return printed.out, printed.err


@pytest.mark.usefixtures("user_config_dir")
def test_root_help_lists_the_visible_commands_with_no_project_and_a_malformed_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--help`` needs neither a project nor a readable configuration: here the working directory holds no
    ``design/`` and the user's file is malformed. It lists every visible command of the root app and none of the
    hidden ones, exits 0 and prints on stdout only. The early ``--project`` read adds no option to the root app."""
    for key, value in HELP_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "user-config" / "benchhand.toml").write_text("[nope\n")
    out, err = _root_help(capsys)
    edge = build_edge(None, Host.current())
    try:
        mounted = with_read_only(cli_module.cli_app, edge_rows(edge))
    finally:
        edge.close()
    commands = typer.main.get_group(mounted).commands
    listed = [row.split()[0] for row in _command_section(out) if row and not row.startswith(" ")]
    assert sorted(listed) == sorted(name for name, command in commands.items() if not command.hidden)
    assert "--project" not in out
    assert err == ""


@pytest.mark.usefixtures("user_config_dir")
def test_root_help_lists_a_public_command_of_the_root_app_and_not_a_hidden_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The expected section is written here, not read from the app: with a root app of one public and one hidden
    command and no read-only rows, root help's Commands panel is exactly the public command, so a change to the
    selection that mounts the read-only rows can't drop a root command or show a hidden one unnoticed."""
    for key, value in HELP_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(tmp_path)
    root = typer.Typer()

    @root.command("fixture-public")
    def public() -> None:
        """Shown in help."""

    @root.command("fixture-hidden", hidden=True)
    def hidden() -> None:
        """Never shown."""

    monkeypatch.setattr(cli_module, "cli_app", root)
    monkeypatch.setattr(cli_module, "edge_rows", lambda edge: {})
    out, err = _root_help(capsys)
    assert _command_section(out) == ["fixture-public  Shown in help."]
    assert "fixture-hidden" not in out
    assert err == ""


@pytest.mark.parametrize("argv", [[], ["config"]], ids=["root", "config"])
def test_a_group_given_nothing_shows_its_help_without_edge_diagnostics(
    tmp_path: Path, user_config_dir: Path, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    """A group given nothing prints its help and runs no command, as ``--help`` does, so no configuration
    finding is printed."""
    (user_config_dir / "benchhand.toml").write_text("[nope\n")
    with pytest.raises(SystemExit):
        main(argv)
    printed = capsys.readouterr()
    assert "Usage:" in printed.out
    assert printed.err == ""


def test_a_project_command_help_shows_project_as_its_option_defines_it() -> None:
    result = CliRunner().invoke(project_app, ["--help"], env=HELP_ENV)
    assert result.exit_code == 0
    text = re.sub(r"[\s│]+", " ", result.output)
    assert "--project DIR" in text
    assert "The project folder, which holds benchhand.toml; default: the working directory." in text


class CountingProvider(InMemoryProvider):
    """The in-memory provider, counting the evaluations of each flag."""

    def __init__(self, flags: dict[str, InMemoryFlag[Any]]) -> None:
        super().__init__(flags)
        self.evaluations: dict[str, int] = {}

    def resolve_boolean_details(
        self, flag_key: str, default_value: bool, evaluation_context: EvaluationContext | None = None
    ) -> FlagResolutionDetails[bool]:
        self.evaluations[flag_key] = self.evaluations.get(flag_key, 0) + 1
        return super().resolve_boolean_details(flag_key, default_value, evaluation_context)


@pytest.mark.usefixtures("user_config_dir")
def test_main_decides_each_flag_once_per_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """``main()`` decides each flag once per run, whatever the command."""
    provider = CountingProvider({flag.key: InMemoryFlag("off", {"on": True, "off": False}) for flag in FLAGS})
    monkeypatch.setattr(edge_module, "file_provider", lambda: provider)
    with contextlib.suppress(SystemExit):
        main(["version"])
    assert provider.evaluations == {flag.key: 1 for flag in FLAGS}


def _write_registry(folder: Path, name: str) -> Path:
    """A generated-registry folder holding one read tool ``name`` whose input contract is ``NoArguments``."""
    folder.mkdir()
    descriptor = ToolDescriptor(
        name=name,
        title=name,
        description=f"The synthetic tool {name}.",
        access=Access.read,
        stage_gate_class=StageGateClass.none,
        execution_mode=ExecutionMode.sync,
        phase=2,
        annotations=ToolAnnotations(read_only=True, destructive=False, idempotent=True, open_world=False),
    )
    entry = ToolRegistryEntry.model_validate(
        {
            "descriptor": descriptor.model_dump(mode="json", exclude_none=True),
            "input": {"id": NO_ARGUMENTS_ID, "version": "0.1.0"},
            "payload": {"id": NO_PAYLOAD_ID, "version": "0.1.0"},
            "input_schema": f"{name}.input.schema.json",
            "output_schema": f"{name}.output.schema.json",
        }
    )
    registry = ToolRegistry(tools=[entry])
    (folder / "registry.json").write_text(registry.model_dump_json(exclude_none=True))
    input_schema = {
        "$id": f"{CONTRACTS}tools/{name}.input.schema.json",
        "x-version": "0.1.0",
        "x-contract": {"id": NO_ARGUMENTS_ID, "version": "0.1.0"},
        "properties": {"value": {}},
    }
    (folder / entry.input_schema).write_text(json.dumps(input_schema))
    output_schema = {
        "$id": f"{CONTRACTS}tools/{name}.output.schema.json",
        "x-version": "0.1.0",
        "x-contract": {"id": ENVELOPE_SCHEMA_ID, "version": schema_at(ENVELOPE_SCHEMA_ID)["x-version"]},
        "x-payload": {"id": NO_PAYLOAD_ID, "version": "0.1.0"},
        "properties": {"payload": {}},
    }
    (folder / entry.output_schema).write_text(json.dumps(output_schema))
    return folder


Seen = list[CallContext]


def _config_body(seen: Seen) -> BodyFactory:
    """A body that uses the configuration, so it reports the files the edge read; it keeps its call's context."""

    def factory(inputs: RunInputs) -> ToolBody:
        def body(call: CallState) -> Envelope:
            inputs.report_config(call)
            seen.append(call.context)
            return Envelope(
                status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
            )

        return body

    return factory


def _stamped(root: str | None, data: bytes) -> dict[str, str]:
    stamped = {"path": "benchhand.toml", "sha256": hashlib.sha256(data).hexdigest()}
    return stamped if root is None else {"root": root, **stamped}


def _config_edge(make_edge: MakeEdge, tmp_path: Path, argv: list[str], seen: Seen) -> Edge:
    return make_edge(
        argv,
        app=project_app,
        bodies={CONFIG_TOOL: _config_body(seen)},
        registry_folder=_write_registry(tmp_path / "tools", CONFIG_TOOL),
    )


def _inputs(envelope: Envelope) -> list[dict[str, Any]]:
    assert envelope.provenance is not None
    return [item.model_dump(mode="json", exclude_none=True) for item in envelope.provenance.inputs]


def _call_config_tool(
    make_edge: MakeEdge, tmp_path: Path, argv: list[str]
) -> tuple[CallContext, list[dict[str, Any]]]:
    """Call the synthetic tool through the edge's chain; its context and the inputs of the result's stamp."""
    seen: Seen = []
    envelope = _config_edge(make_edge, tmp_path, argv, seen).call(CONFIG_TOOL, b"{}")
    assert envelope.status is EnvelopeStatus.ok, envelope.findings
    [context] = seen
    assert context.surface is Surface.cli
    assert context.user_config_root == (tmp_path / "user-config").resolve()
    # the production package root, as Host.current() gives it: benchhand_core itself first, then the built-in
    # providers and the CEL profiles beside it
    core = Path(benchhand_core.__file__).resolve().parent
    first = context.package_roots[0]
    assert (first, first.name) == (core, "benchhand_core")
    assert any((folder / "providers" / "builtin").is_dir() for folder in context.package_roots)
    [profiles] = [
        folder for folder in context.package_roots if folder.parts[-2:] == ("benchhand_contracts", "cel")
    ]
    assert (profiles / "rule_list.dispatch.profile.json").is_file()
    return context, _inputs(envelope)


def test_a_body_factory_in_the_wiring_receives_the_run_s_inputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge, user_config_dir: Path
) -> None:
    """The chain package binds the wiring's factories to the edge's inputs (lead ruling (A)); the edge takes no
    bodies of its own."""
    (user_config_dir / "benchhand.toml").write_bytes(USER_SETTINGS)
    project = _project(tmp_path / "project")
    monkeypatch.chdir(tmp_path)
    given: list[RunInputs] = []

    def factory(inputs: RunInputs) -> ToolBody:
        given.append(inputs)
        return _config_body([])(inputs)

    edge = make_edge(
        ["--project", "project"],
        app=project_app,
        bodies={CONFIG_TOOL: factory},
        registry_folder=_write_registry(tmp_path / "tools", CONFIG_TOOL),
    )
    [inputs] = given
    assert isinstance(inputs, EdgeInputs)
    assert inputs.flags is edge.flags
    assert (inputs.project_root, inputs.config_files) == (project.resolve(), edge.loaded.reads)
    assert CONFIG_TOOL in edge.registry.view(Surface.cli)


def _inputs_of(make_edge: MakeEdge, argv: list[str], tmp_path: Path) -> RunInputs:
    """The inputs ``build_chain`` hands the wiring's one factory for an edge built from ``argv``."""
    given: list[RunInputs] = []

    def factory(inputs: RunInputs) -> ToolBody:
        given.append(inputs)
        return _config_body([])(inputs)

    make_edge(
        argv,
        app=project_app,
        bodies={CONFIG_TOOL: factory},
        registry_folder=_write_registry(tmp_path / "tools", CONFIG_TOOL),
    )
    [inputs] = given
    return inputs


@pytest.mark.parametrize(
    ("argv", "source"),
    [(["--project", "project"], "option"), ([], "working_directory")],
    ids=["option", "cwd"],
)
def test_the_edge_gives_the_bodies_a_one_shot_session_bound_at_start(
    argv: list[str], source: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge
) -> None:
    """Spec 014, B1 and FR-019: the run's session is bound at start to the project the edge resolved, from the
    ``--project`` option or the working directory, and ``bind`` changes nothing after start."""
    project = _project(tmp_path / "project").resolve()
    other = _project(tmp_path / "other")
    monkeypatch.chdir(project if not argv else tmp_path)

    session = _inputs_of(make_edge, argv, tmp_path).session

    assert session.binding() == ProjectBinding(project, source)
    assert session.bind(project) == ProjectBinding(project, source)
    with pytest.raises(BindRefused):
        session.bind(other)
    assert session.binding() == ProjectBinding(project, source)


def test_outside_a_project_the_one_shot_session_stays_unbound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge
) -> None:
    """A project.open with a folder can't bind a run of one command after start (FR-019)."""
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")
    project = _project(tmp_path / "project")

    session = _inputs_of(make_edge, [], tmp_path).session

    assert session.binding() is None
    with pytest.raises(BindRefused):
        session.bind(project)
    assert session.binding() is None


def test_the_edge_gives_the_bodies_a_job_port_that_refuses_with_no_job_thread(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge
) -> None:
    monkeypatch.chdir(_project(tmp_path / "project"))

    jobs = _inputs_of(make_edge, [], tmp_path).jobs

    with pytest.raises(JobServiceUnavailable):
        jobs.run(lambda service: service.list_jobs())


@pytest.mark.parametrize("value", [64, 8], ids=["raised", "lowered"])
def test_a_built_body_runs_with_the_assembly_depth_limit_the_run_resolved(
    value: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge
) -> None:
    """The project's ``[assembly] max_depth`` reaches the bound limits, and the wiring puts it in force around a
    built body called through the edge's chain, and only there (bhn-kbhak; bhn-isx4j moved it off the retired
    ``record.yaml_max_bytes``)."""
    project = _project(tmp_path / "project")
    (project / "benchhand.toml").write_text(f"[assembly]\nmax_depth = {value}\n")
    monkeypatch.chdir(tmp_path)
    in_force: list[int] = []

    def body(_call: CallState) -> Envelope:
        in_force.append(max_depth(0))
        return Envelope(
            status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
        )

    edge = make_edge(
        ["--project", "project"],
        app=project_app,
        bodies={CONFIG_TOOL: wiring.built_factory(lambda: body)},
        registry_folder=_write_registry(tmp_path / "tools", CONFIG_TOOL),
    )
    envelope = edge.call(CONFIG_TOOL, b"{}")

    assert envelope.status is EnvelopeStatus.ok, envelope.findings
    assert in_force == [value]
    assert max_depth(0) == 0  # none in force outside the call


def test_a_no_project_call_stamps_the_user_config_file_under_the_user_config_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge, user_config_dir: Path
) -> None:
    (user_config_dir / "benchhand.toml").write_bytes(USER_SETTINGS)
    monkeypatch.chdir(tmp_path)
    context, inputs = _call_config_tool(make_edge, tmp_path, [])
    assert context.project_root is None
    assert inputs == [_stamped("user-config", USER_SETTINGS)]


def test_a_project_call_stamps_each_config_file_under_its_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge, user_config_dir: Path
) -> None:
    (user_config_dir / "benchhand.toml").write_bytes(USER_SETTINGS)
    project = _project(tmp_path / "project")
    (project / "benchhand.toml").write_bytes(PROJECT_SETTINGS)
    monkeypatch.chdir(tmp_path)
    context, inputs = _call_config_tool(make_edge, tmp_path, ["--project", "project"])
    assert context.project_root == project.resolve()
    assert inputs == [_stamped(None, PROJECT_SETTINGS), _stamped("user-config", USER_SETTINGS)]


def test_an_unchanged_config_file_is_stamped_with_the_digest_of_the_bytes_the_loader_parsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge, user_config_dir: Path
) -> None:
    (user_config_dir / "benchhand.toml").write_bytes(USER_SETTINGS)
    monkeypatch.chdir(tmp_path)
    seen: Seen = []
    edge = _config_edge(make_edge, tmp_path, [], seen)
    envelope = edge.call(CONFIG_TOOL, b"{}")
    assert envelope.status is EnvelopeStatus.ok, envelope.findings
    [read] = edge.loaded.reads
    assert [item["sha256"] for item in _inputs(envelope)] == [read.sha256]


REPLACED = b"# replaced-while-running\n"


def _replace(file: Path) -> None:
    """Put new bytes at ``file`` the way an editor saves: a new file renamed over the old one."""
    staged = file.with_name("staged.toml")
    staged.write_bytes(REPLACED)
    staged.replace(file)


def test_a_config_file_replaced_after_the_parse_is_stamped_with_the_bytes_the_loader_parsed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge, user_config_dir: Path
) -> None:
    """Configuration is read once: the stamp names the bytes the run used, and the file isn't read again."""
    (user_config_dir / "benchhand.toml").write_bytes(USER_SETTINGS)
    monkeypatch.chdir(tmp_path)
    seen: Seen = []
    edge = _config_edge(make_edge, tmp_path, [], seen)
    _replace(user_config_dir / "benchhand.toml")
    envelope = edge.call(CONFIG_TOOL, b"{}")
    assert envelope.status is EnvelopeStatus.ok, envelope.findings
    assert len(seen) == 1, "the body went on"
    assert _inputs(envelope) == [_stamped("user-config", USER_SETTINGS)]


def test_a_config_link_out_of_the_roots_is_an_edge_finding_with_its_fix_and_is_never_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge, user_config_dir: Path
) -> None:
    """The edge holds the finding, with its fix and no host path, and the file gives no read for a body to rely
    on. Doctor reporting is deferred to bhn-wh1k, so this test claims none."""
    (tmp_path / "dotfiles").mkdir()
    (tmp_path / "dotfiles" / "benchhand.toml").write_bytes(USER_SETTINGS)
    (user_config_dir / "benchhand.toml").symlink_to(tmp_path / "dotfiles" / "benchhand.toml")
    monkeypatch.chdir(tmp_path)
    edge = _config_edge(make_edge, tmp_path, [], [])
    [finding] = edge.loaded.findings
    assert (finding.code, finding.host_path) == ("settings.outside_roots", "~/user-config/benchhand.toml")
    assert finding.action == "replace the link with the file, or move it inside ~/user-config"
    assert "dotfiles" not in finding.model_dump_json()
    assert edge.loaded.reads == ()


def test_a_config_file_that_could_not_be_parsed_is_stamped_as_read_under_its_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge, user_config_dir: Path
) -> None:
    """The edge stamps a file it couldn't parse as read under its root (FR-058; review round 1). Every command but
    the config reporter is refused on such a file before it dispatches (PR #184 review r5), so this calls the
    edge's chain directly, as a config reporter would run, rather than through ``main()``."""
    user, project_bytes = b"[nope\n", b"hook = 1\n\xff\n"
    (user_config_dir / "benchhand.toml").write_bytes(user)
    project = _project(tmp_path / "project")
    (project / "benchhand.toml").write_bytes(project_bytes)
    monkeypatch.chdir(tmp_path)
    context, inputs = _call_config_tool(make_edge, tmp_path, ["--project", "project"])
    assert context.project_root == project.resolve()
    assert inputs == [_stamped(None, project_bytes), _stamped("user-config", user)]


def test_an_unreadable_registry_fails_the_edge_before_any_command(
    tmp_path: Path, make_edge: MakeEdge
) -> None:
    with pytest.raises(EdgeFailed) as failed:
        make_edge([], registry_folder=tmp_path / "no-registry")
    # A fixed message and the errno name only: no host path and no text from the system (review round 2).
    assert str(failed.value) == "the tool registry can't be read: ENOENT"


@pytest.mark.parametrize("schema", ["input", "output"])
def test_a_bundled_schema_that_is_not_a_json_object_fails_the_edge(
    tmp_path: Path, make_edge: MakeEdge, schema: str
) -> None:
    folder = _write_registry(tmp_path / "tools", CONFIG_TOOL)
    (folder / f"{CONFIG_TOOL}.{schema}.schema.json").write_text("[]")
    with pytest.raises(EdgeFailed, match="the tool registry can't be read"):
        make_edge([], bodies={CONFIG_TOOL: _config_body([])}, registry_folder=folder)


def test_a_config_finding_is_printed_on_stderr_without_a_host_path_and_the_command_runs(
    tmp_path: Path, user_config_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (user_config_dir / "benchhand.toml").write_text("[nope]\nkey = 1\n")
    with pytest.raises(SystemExit) as exited:
        main(["version"])
    assert exited.value.code == 0
    printed = capsys.readouterr()
    assert printed.out.strip() != ""
    assert "settings.unknown_key: the user's benchhand.toml has a setting" in printed.err
    assert "fix: run `benchhand doctor`" in printed.err
    assert str(tmp_path) not in printed.err and "nope" not in printed.err


def test_a_config_link_out_of_the_roots_refuses_the_command_with_its_own_fix_and_points_at_no_other_command(
    tmp_path: Path, user_config_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Review round 4 (lead ruling, spec 009 FR-063): a file the loader refuses before it reads is the stronger
    case of one that doesn't parse, so it never gives the defaults. The command is refused (exit 2) with the
    loader's finding and its fix, the folder by its display label. No ``doctor`` command exists on this branch
    (bhn-wh1k), so the fix points at no other command."""
    (tmp_path / "dotfiles").mkdir()
    (tmp_path / "dotfiles" / "benchhand.toml").write_bytes(USER_SETTINGS)
    (user_config_dir / "benchhand.toml").symlink_to(tmp_path / "dotfiles" / "benchhand.toml")
    with pytest.raises(SystemExit) as exited:
        main(["version"])
    assert exited.value.code == 2
    printed = capsys.readouterr()
    assert printed.out == ""
    assert _lines(printed.err) == [
        "error a benchhand.toml that exists can't be read, parsed or checked, so the settings in it can't be known",
        "  settings.outside_roots: <user-config>/benchhand.toml: leads outside <user-config>, so it isn't read",
        "  fix: replace the link with the file, or move it inside <user-config>",
    ]
    assert "doctor" not in printed.err and str(tmp_path) not in printed.err


FLAG_EVALUATION = re.compile(
    r"\bopenfeature\b|\bbenchhand\.flags\b|\bbenchhand\.flag_provider\b"
    r"|\bget_(?:boolean|string|integer|float|object)_(?:value|details)\b"
)


def test_no_benchhand_core_module_evaluates_a_flag() -> None:
    """FR-013: only the edge evaluates a flag; benchhand-core takes the decisions as values."""
    sources = sorted(Path(benchhand_core.__file__).parent.rglob("*.py"))
    assert len(sources) > 10
    assert FLAG_EVALUATION.search(Path(flags.__file__).read_text(encoding="utf-8"))
    offenders = [path.name for path in sources if FLAG_EVALUATION.search(path.read_text(encoding="utf-8"))]
    assert offenders == []


# The user state directory from BENCHHAND_STATE_DIR (spec 011, FR-045; bhn-mol-fvtx.4).


class CountingEnviron(Mapping[str, str]):
    """An environment that counts each read of each variable, so a test sees how often the edge reads one."""

    def __init__(self) -> None:
        self.held: dict[str, str] = {}
        self.reads: Counter[str] = Counter()

    def __getitem__(self, key: str) -> str:
        self.reads[key] += 1
        return self.held[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self.held)

    def __len__(self) -> int:
        return len(self.held)


@pytest.fixture
def edge_environ() -> CountingEnviron:
    """The environment ``make_edge`` gives its host in this module: empty until a test fills ``held``."""
    return CountingEnviron()


def _audited_tools(folder: Path) -> list[str]:
    """The tool of each audit entry in ``folder``, in the order written."""
    return [
        json.loads(line)["tool"]
        for path in sorted(folder.iterdir())
        for line in path.read_text("utf-8").splitlines()
    ]


def _files_under(*folders: Path) -> list[Path]:
    return sorted(path for folder in folders for path in folder.rglob("*"))


@pytest.mark.parametrize(
    ("held", "expected"),
    [
        ({}, None),
        ({"BENCHHAND_STATE_DIR": ""}, None),
        ({"BENCHHAND_STATE_DIR": "/srv/state"}, Path("/srv/state")),
    ],
)
def test_the_state_directory_is_the_absolute_value_else_none_for_the_platform_folder(
    held: dict[str, str], expected: Path | None
) -> None:
    assert resolve_state_dir(held) == expected


@pytest.mark.parametrize("value", ["state", "./state", "../state", "~/state"])
def test_a_relative_state_directory_is_refused_with_a_finding_that_quotes_no_value(value: str) -> None:
    with pytest.raises(StateDirRefused) as refused:
        resolve_state_dir({"BENCHHAND_STATE_DIR": value})
    finding = refused.value.finding
    assert (finding.code, finding.severity.value, finding.subject) == (
        "state.dir_not_absolute",
        "error",
        "BENCHHAND_STATE_DIR",
    )
    assert value not in finding.message


def test_a_no_project_call_writes_its_audit_under_the_state_directory_the_variable_names(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    make_edge: MakeEdge,
    edge_environ: CountingEnviron,
    private_user_state: Path,
) -> None:
    state = tmp_path / "state"
    edge_environ.held["BENCHHAND_STATE_DIR"] = str(state)
    monkeypatch.chdir(tmp_path)
    edge = _config_edge(make_edge, tmp_path, [], [])
    for _ in range(2):
        assert edge.call(CONFIG_TOOL, b"{}").status is EnvelopeStatus.ok
    assert edge.context().state_dir == state
    assert _audited_tools(state / "logs" / "audit") == [CONFIG_TOOL, CONFIG_TOOL]
    assert _files_under(private_user_state) == []
    # Read once, when the edge was built, however many calls the run makes.
    assert edge_environ.reads == {"BENCHHAND_STATE_DIR": 1}


def test_an_empty_state_directory_leaves_the_platform_user_state_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, make_edge: MakeEdge, edge_environ: CountingEnviron
) -> None:
    platform = tmp_path / "platform-state"
    given: list[Path | None] = []

    def folders(state_dir: Path | None = None, cache_dir: Path | None = None) -> UserFolders:
        given.append(state_dir)
        return UserFolders(state=platform if state_dir is None else state_dir, cache=tmp_path / "cache")

    monkeypatch.setattr(logs_zone, "user_folders", folders)
    edge_environ.held["BENCHHAND_STATE_DIR"] = ""
    monkeypatch.chdir(tmp_path)
    edge = _config_edge(make_edge, tmp_path, [], [])
    assert edge.call(CONFIG_TOOL, b"{}").status is EnvelopeStatus.ok
    assert given == [None]
    assert _audited_tools(platform / "logs" / "audit") == [CONFIG_TOOL]
    assert edge_environ.reads == {"BENCHHAND_STATE_DIR": 1}


def test_main_reads_the_state_directory_from_the_process_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, user_config_dir: Path
) -> None:
    built: list[Edge] = []

    def build(
        given: Path | None,
        host: Host,
        limits: Mapping[str, int],
        *,
        server: bool = False,
        command: Sequence[str] = (),
    ) -> Edge:
        built.append(edge_module.build_edge(given, host, limits, server=server, command=command))
        return built[-1]

    monkeypatch.setattr(cli_module, "build_edge", build)
    monkeypatch.setenv("BENCHHAND_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exited:
        main(["version"])
    assert exited.value.code == 0
    [edge] = built
    assert edge.context().state_dir == tmp_path / "state"


def test_a_relative_state_directory_stops_the_run_before_any_command_and_writes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    user_config_dir: Path,
    private_user_state: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("BENCHHAND_STATE_DIR", "relative/state")
    monkeypatch.chdir(tmp_path)
    before = _files_under(tmp_path, private_user_state)
    with pytest.raises(SystemExit) as exited:
        main(["version"])
    assert exited.value.code == 2
    printed = capsys.readouterr()
    assert printed.out == ""
    assert _lines(printed.err) == [
        "error the user state directory is refused",
        "  state.dir_not_absolute: BENCHHAND_STATE_DIR must be an absolute path; unset it to use the default",
    ]
    assert "relative" not in printed.err and str(tmp_path) not in printed.err
    assert _files_under(tmp_path, private_user_state) == before
