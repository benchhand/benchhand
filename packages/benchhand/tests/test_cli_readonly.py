# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The read-only subcommands (spec 009, FR-049 to FR-051; research R3; SC-009): their options come from the tool's
bundled input schema, they run the tool through the chain, and they write nothing.

Synthetic read tools stand in for the product tools, which no spec has built yet. Each carries spec 003's published
``version.parts`` input contract (a ``version`` and a ``pn`` with a pattern), so the chain's validation step refuses
a bad value with its own finding."""

from __future__ import annotations

import io
import json
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from benchhand import cli as cli_package
from benchhand.cli import main
from benchhand.cli.edge import Edge, Host
from benchhand.cli.readonly import (
    READ_ONLY_COMMANDS,
    Kind,
    Option,
    arguments_of,
    convert,
    file_rows,
    kind_of,
    options_of,
    registry_rows,
)
from benchhand_contracts import schema_at
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.tool.descriptor_schema import (
    Access,
    ExecutionMode,
    StageGateClass,
    ToolAnnotations,
    ToolDescriptor,
)
from benchhand_contracts.models.tool.registry_schema import ToolRegistry, ToolRegistryEntry
from benchhand_core.middleware import CallState, Envelope, RunInputs, ToolBody
from benchhand_core.middleware.registry import REGISTRY_FOLDER
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from benchhand_core.tools import wiring

CONTRACTS = "https://benchhand.github.io/benchhand/contracts/"
PARTS_ID = f"{CONTRACTS}version/parts.schema.json"
NO_PAYLOAD_ID = f"{CONTRACTS}tool/descriptor.schema.json#/$defs/NoPayload"
ENVELOPE_SCHEMA_ID = f"{CONTRACTS}envelope/envelope.schema.json"
INSPECT = "model.inspect"
BAD_VALUE = "chain.validation.argument_invalid"
"""The finding spec 011's validation step gives a value that fails the tool's input contract."""


def _write_registry(folder: Path, tools: list[str], access: Access = Access.read) -> Path:
    """A registry folder with each of ``tools`` as a synthetic tool of ``access`` whose input contract is
    version.parts's."""
    folder.mkdir()
    parts_version = schema_at(PARTS_ID)["x-version"]
    entries = []
    for name in tools:
        descriptor = ToolDescriptor(
            name=name,
            title=f"Synthetic {name}",
            description="A synthetic read tool.",
            access=access,
            stage_gate_class=StageGateClass.none,
            execution_mode=ExecutionMode.sync,
            phase=3,
            annotations=ToolAnnotations(
                read_only=access == Access.read, destructive=False, idempotent=True, open_world=False
            ),
        )
        entry = ToolRegistryEntry.model_validate(
            {
                "descriptor": descriptor.model_dump(mode="json", exclude_none=True),
                "input": {"id": PARTS_ID, "version": parts_version},
                "payload": {"id": NO_PAYLOAD_ID, "version": "0.1.0"},
                "input_schema": f"{name}.input.schema.json",
                "output_schema": f"{name}.output.schema.json",
            }
        )
        entries.append(entry)
        input_schema = {
            "$id": f"{CONTRACTS}tools/{entry.input_schema}",
            "x-version": parts_version,
            "x-contract": {"id": PARTS_ID, "version": parts_version},
            "properties": {
                "version": {"type": "string", "description": "The sealed version to read."},
                "pn": {"type": "string", "description": "The one part to read."},
            },
        }
        (folder / entry.input_schema).write_text(json.dumps(input_schema))
        output_schema = {
            "$id": f"{CONTRACTS}tools/{entry.output_schema}",
            "x-version": "0.1.0",
            "x-contract": {"id": ENVELOPE_SCHEMA_ID, "version": schema_at(ENVELOPE_SCHEMA_ID)["x-version"]},
            "x-payload": {"id": NO_PAYLOAD_ID, "version": "0.1.0"},
            "properties": {"payload": {}},
        }
        (folder / entry.output_schema).write_text(json.dumps(output_schema))
    (folder / "registry.json").write_text(ToolRegistry(tools=entries).model_dump_json(exclude_none=True))
    return folder


class Calls:
    """What the synthetic bodies saw: the arguments of each call, by tool."""

    def __init__(self, preview: Path) -> None:
        self.seen: list[tuple[str, Mapping[str, Any]]] = []
        self.preview = preview


def _body(name: str, calls: Calls) -> Callable[[RunInputs], ToolBody]:
    def factory(_inputs: RunInputs) -> ToolBody:
        def body(call: CallState) -> Envelope:
            calls.seen.append((name, dict(call.arguments or {})))
            if name == "docset.preview":  # the one tool that writes, and only to its own folder
                (calls.preview / "preview.html").write_text("<p>preview</p>")
            return Envelope(
                status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
            )

        return body

    return factory


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project with a record folder holding one file, the working directory of the run."""
    folder = tmp_path / "project"
    (folder / "design").mkdir(parents=True)
    (folder / "design" / "decision.yaml").write_text("decision: kept\n")
    monkeypatch.chdir(folder)
    return folder


@pytest.fixture
def synthetic(
    tmp_path: Path, project: Path, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[[list[str]], Calls]:
    """Install a registry of the given synthetic read tools under ``main()``, and return what their bodies see."""

    def install(tools: list[str]) -> Calls:
        preview = tmp_path / "preview"
        preview.mkdir()
        calls = Calls(preview)
        folder = _write_registry(tmp_path / "tools", tools)
        real = Host.current
        monkeypatch.setattr(Host, "current", lambda: replace(real(), registry_folder=folder))
        monkeypatch.setattr(wiring, "BODIES", {name: _body(name, calls) for name in tools})
        return calls

    return install


def _run(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _tree(root: Path) -> dict[str, bytes]:
    """Every file under ``root`` but the machine folder ``.benchhand``, which holds the audit log of every chain call,
    with its bytes: a snapshot of the project's own files."""
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file() and ".benchhand" not in path.relative_to(root).parts
    }


def test_the_options_come_from_the_tools_input_schema(
    synthetic: Callable[[list[str]], Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic([INSPECT])
    code, out, _ = _run(["inspect", "--help"], capsys)
    assert code == 0
    assert "--pn" in out
    assert "The one part to read." in out
    assert "--version" in out
    assert "--input" in out
    assert "--json" in out


def test_the_main_help_lists_the_commands_of_the_tools_that_are_built(
    synthetic: Callable[[list[str]], Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic([INSPECT])
    code, out, _ = _run(["--help"], capsys)
    assert code == 0
    assert "inspect" in out
    assert "Synthetic model.inspect" in out
    assert "measure" not in out


def test_a_command_runs_its_tool_with_the_options_as_arguments(
    synthetic: Callable[[list[str]], Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT])
    code, out, err = _run(["inspect", "--pn", "LMP-0001", "--version", "v4", "--json"], capsys)
    assert (code, err) == (0, "inspect: ok\n")
    assert calls.seen == [(INSPECT, {"pn": "LMP-0001", "version": "v4"})]
    assert json.loads(out)["status"] == "ok"


def test_a_bad_value_is_refused_by_the_validation_findings_and_the_tool_never_runs(
    synthetic: Callable[[list[str]], Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT])
    code, out, _ = _run(["inspect", "--pn", "not a part", "--json"], capsys)
    assert code == 1
    envelope = json.loads(out)
    assert envelope["status"] == "error"
    assert [finding["code"] for finding in envelope["findings"]] == [BAD_VALUE]
    assert calls.seen == []


def test_input_dash_gives_the_whole_arguments_from_stdin(
    synthetic: Callable[[list[str]], Calls],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = synthetic([INSPECT])
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b'{"pn": "LMP-0002", "version": "v1"}')))
    code, _, _ = _run(["inspect", "--input", "-", "--json"], capsys)
    assert code == 0
    assert calls.seen == [(INSPECT, {"pn": "LMP-0002", "version": "v1"})]


def test_input_file_with_text_that_is_no_json_reaches_the_chains_parse_finding(
    synthetic: Callable[[list[str]], Calls], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT])
    file = tmp_path / "arguments.json"
    file.write_text("{not json")
    code, out, _ = _run(["inspect", "--input", str(file), "--json"], capsys)
    assert code == 1
    assert json.loads(out)["status"] == "error"
    assert calls.seen == []


def test_input_with_another_argument_is_a_usage_error(
    synthetic: Callable[[list[str]], Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT])
    code, out, err = _run(["inspect", "--input", "-", "--pn", "LMP-0001"], capsys)
    assert code == 2
    assert out == ""
    assert "--input gives the whole arguments" in err
    assert calls.seen == []


def test_a_row_whose_tool_is_absent_gives_no_subcommand(
    synthetic: Callable[[list[str]], Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic([INSPECT])
    code, out, err = _run(["measure", "--json"], capsys)
    assert code == 2
    assert out == ""
    assert "No such command 'measure'" in err


def test_a_tool_the_registry_names_but_has_no_body_for_gives_no_subcommand(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The shipped registry names version.parts, which no spec has built (a placeholder body): ``parts list`` is
    named by the registry file, yet the built registry doesn't hold it, so it isn't a command."""
    assert sorted(file_rows(REGISTRY_FOLDER)) == [("parts", "list"), ("parts", "show")]
    code, out, err = _run(["parts", "list"], capsys)
    assert code == 2
    assert out == ""
    assert "No such command 'parts'" in err


def test_the_rows_of_a_built_registry_are_the_table_rows_whose_tool_is_read(
    make_edge: Callable[..., Edge], tmp_path: Path
) -> None:
    folder = _write_registry(tmp_path / "tools", [INSPECT, "docset.show"])
    calls = Calls(tmp_path)
    edge = make_edge(
        bodies={INSPECT: _body(INSPECT, calls), "docset.show": _body("docset.show", calls)},
        registry_folder=folder,
    )
    assert sorted(registry_rows(edge.registry)) == [("docset", "show"), ("inspect",)]
    assert sorted(file_rows(folder)) == [("docset", "show"), ("inspect",)]


def test_a_tool_that_is_not_read_gets_no_subcommand(tmp_path: Path, make_edge: Callable[..., Edge]) -> None:
    """FR-051: ``docset.list`` is in the table, but with access ``write`` neither the registry file nor the built
    registry gives a command for it."""
    folder = _write_registry(tmp_path / "tools", ["docset.list"], Access.write)
    edge = make_edge(bodies={"docset.list": _body("docset.list", Calls(tmp_path))}, registry_folder=folder)
    assert file_rows(folder) == {}
    assert registry_rows(edge.registry) == {}


@pytest.mark.parametrize("words", sorted(READ_ONLY_COMMANDS), ids=" ".join)
def test_a_read_only_command_writes_no_file_of_the_project(
    words: tuple[str, ...],
    project: Path,
    synthetic: Callable[[list[str]], Calls],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """SC-009: with every tool of the table built, each command leaves the project's files as they were."""
    calls = synthetic(sorted(set(READ_ONLY_COMMANDS.values())))
    before = _tree(project)
    code, _, _ = _run([*words, "--pn", "LMP-0001", "--json"], capsys)
    assert code == 0
    assert calls.seen == [(READ_ONLY_COMMANDS[words], {"pn": "LMP-0001"})]
    assert _tree(project) == before
    assert before == {"design/decision.yaml": b"decision: kept\n"}


def test_docset_preview_confined(
    project: Path, synthetic: Callable[[list[str]], Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-051: ``docset preview`` writes only to a folder outside the record; the project is as it was."""
    calls = synthetic(["docset.preview"])
    before = _tree(project)
    code, _, _ = _run(["docset", "preview", "--json"], capsys)
    assert code == 0
    assert _tree(project) == before
    assert (calls.preview / "preview.html").read_text() == "<p>preview</p>"
    assert not calls.preview.is_relative_to(project)


SCHEMA: dict[str, Any] = {
    "$defs": {"label": {"type": "string", "description": "A label."}},
    "properties": {
        "count": {"type": "integer"},
        "ratio": {"type": "number"},
        "flag": {"type": "boolean"},
        "name": {"$ref": "#/$defs/label"},
        "mode": {"enum": ["fast", "slow", 3]},
        "tags": {"type": "array", "items": {"type": "string"}},
        "sizes": {"type": "array", "items": {"type": "integer"}},
        "box": {"type": "object"},
        "either": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
        "json": {"type": "string"},
        "has space": {"type": "string"},
    },
}


def test_each_property_becomes_an_option_of_its_kind() -> None:
    options = {option.name: option for option in options_of(SCHEMA)}
    assert list(options) == ["count", "ratio", "flag", "name", "mode", "tags", "sizes", "box", "either"]
    assert options["count"].kind == Kind("integer")
    assert options["name"] == Option("name", Kind("string"), "A label.")
    assert options["mode"].kind == Kind("enum", ("fast", "slow", 3))
    assert options["tags"].kind == Kind("string", repeats=True)
    assert options["sizes"].kind == Kind("integer", repeats=True)
    assert options["box"].kind == Kind("json")
    assert options["either"].kind == Kind("json")
    assert kind_of({"$ref": "#/$defs/missing"}, SCHEMA) == Kind("json")


@pytest.mark.parametrize(
    ("text", "kind", "expected"),
    [
        ("42", Kind("integer"), 42),
        ("-7", Kind("integer"), -7),
        ("4.5", Kind("integer"), "4.5"),
        ("9" * 5000, Kind("integer"), "9" * 5000),
        ("2.5", Kind("number"), 2.5),
        ("nan", Kind("number"), "nan"),
        ("true", Kind("boolean"), True),
        ("yes", Kind("boolean"), "yes"),
        ("123", Kind("string"), "123"),
        ("slow", Kind("enum", ("fast", "slow", 3)), "slow"),
        ("3", Kind("enum", ("fast", "slow", 3)), 3),
        ("other", Kind("enum", ("fast", "slow", 3)), "other"),
        ('{"a": [1]}', Kind("json"), {"a": [1]}),
        ("{broken", Kind("json"), "{broken"),
    ],
)
def test_text_converts_to_the_schema_type_when_it_parses_and_is_otherwise_unchanged(
    text: str, kind: Kind, expected: object
) -> None:
    assert convert(text, kind) == expected


def test_arguments_hold_only_the_options_given_and_repeat_an_array() -> None:
    options = options_of(SCHEMA)
    given = {"count": "3", "tags": ["a", "b"], "sizes": ["1", "x"], "flag": None, "box": '{"k": 1}'}
    assert arguments_of(options, given) == {
        "count": 3,
        "tags": ["a", "b"],
        "sizes": [1, "x"],
        "box": {"k": 1},
    }
    assert arguments_of(options, {"tags": []}) == {}


def test_the_app_without_read_only_commands_is_left_as_it_was() -> None:
    from benchhand.cli.readonly import with_read_only

    before = [command.name for command in cli_package.cli_app.registered_commands]
    with_read_only(cli_package.cli_app, {("inspect",): file_rows(REGISTRY_FOLDER)[("parts", "list")]})
    assert [command.name for command in cli_package.cli_app.registered_commands] == before
