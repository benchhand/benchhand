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
import os
import shutil
import sys
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from benchhand import cli as cli_package
from benchhand import flags
from benchhand.cli import main
from benchhand.cli.edge import Edge, Host
from benchhand.cli.readonly import (
    READ_ONLY_COMMANDS,
    RETIRED,
    V8_READ_ONLY_COMMANDS,
    Kind,
    Option,
    argument_texts,
    arguments_document,
    file_rows,
    kind_of,
    options_of,
    registry_rows,
    repeated,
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
from benchhand_core.middleware import (
    BodyFactory,
    CallState,
    Envelope,
    PlaceholderBody,
    RunInputs,
    ToolBody,
)
from benchhand_core.middleware.registry import REGISTRY_FOLDER
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from benchhand_core.project.open import Opened, open_project
from benchhand_core.tools import wiring

CONTRACTS = "https://benchhand.dev/contracts/"
PARTS_ID = f"{CONTRACTS}version/parts.schema.json"
NO_PAYLOAD_ID = f"{CONTRACTS}tool/descriptor.schema.json#/$defs/NoPayload"
ENVELOPE_SCHEMA_ID = f"{CONTRACTS}envelope/envelope.schema.json"
INSPECT = "model.inspect"
KERNEL_TOOLS = flags.KERNEL_TOOLS.key
"""The flag every model.* descriptor carries (spec 016, research R12): the synthetic model.* tools carry it too, and
the runs that use them turn it on."""
BAD_VALUE = "chain.validation.argument_invalid"
"""The finding spec 011's validation step gives a value that fails the tool's input contract."""


def _kernel_tools_on(folder: Path) -> Path:
    """A flags.json in ``folder``: the shipped one with kernel-tools turned on."""
    document = json.loads(flags.FLAGS_FILE.read_text(encoding="utf-8"))
    document["flags"][KERNEL_TOOLS]["defaultVariant"] = "on"
    path = folder / "flags.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _write_registry(
    folder: Path,
    tools: list[str],
    access: Access = Access.read,
    extra: Mapping[str, Any] | None = None,
) -> Path:
    """A registry folder with each of ``tools`` as a synthetic tool of ``access`` whose input contract is
    version.parts's, and whose bundled input schema also holds the properties of ``extra``."""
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
            flag=KERNEL_TOOLS if name.startswith("model.") else None,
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
                **(extra or {}),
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

    def __init__(self) -> None:
        self.seen: list[tuple[str, Mapping[str, Any]]] = []


def _body(name: str, calls: Calls) -> Callable[[RunInputs], ToolBody]:
    def factory(_inputs: RunInputs) -> ToolBody:
        def body(call: CallState) -> Envelope:
            calls.seen.append((name, dict(call.arguments or {})))
            return Envelope(
                status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
            )

        return body

    return factory


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A folder outside any project holding one file, the working directory of the run: the FR-049 commands are
    mounted there, and a project retires them (M5.7 slice (f2))."""
    folder = tmp_path / "project"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "decision.yaml").write_text("decision: kept\n")
    monkeypatch.chdir(folder)
    return folder


@pytest.fixture
def synthetic(
    tmp_path: Path, project: Path, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., Calls]:
    """Install a registry of the given synthetic read tools under ``main()`` (their input schemas also hold the
    properties of ``extra``), and return what their bodies see."""

    def install(tools: list[str], extra: Mapping[str, Any] | None = None) -> Calls:
        calls = Calls()
        folder = _write_registry(tmp_path / "tools", tools, extra=extra)
        flags_file = _kernel_tools_on(tmp_path)
        real = Host.current
        monkeypatch.setattr(
            Host,
            "current",
            lambda: replace(
                real(), registry_folder=folder, flag_provider=lambda: flags.file_provider(flags_file)
            ),
        )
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
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic([INSPECT])
    # `--help` has no `--json` form: the help is the only place the generated options show.
    code, out, _ = _run(["inspect", "--help"], capsys)
    assert code == 0
    assert "--pn" in out
    assert "The one part to read." in out
    assert "--version" in out
    assert "--input" in out
    assert "--json" in out


def test_the_main_help_lists_the_commands_of_the_tools_that_are_built(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic([INSPECT])
    # `--help` has no `--json` form: the help is the only place the built commands are listed.
    code, out, _ = _run(["--help"], capsys)
    assert code == 0
    assert "inspect" in out
    assert "Synthetic model.inspect" in out
    assert "measure" not in out


def test_a_command_runs_its_tool_with_the_options_as_arguments(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT])
    code, out, err = _run(["inspect", "--pn", "LMP-0001", "--version", "v4", "--json"], capsys)
    assert (code, err) == (0, "inspect: ok\n")
    assert calls.seen == [(INSPECT, {"pn": "LMP-0001", "version": "v4"})]
    assert json.loads(out)["status"] == "ok"


def test_a_bad_value_is_refused_by_the_validation_findings_and_the_tool_never_runs(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT])
    code, out, _ = _run(["inspect", "--pn", "not a part", "--json"], capsys)
    assert code == 1
    envelope = json.loads(out)
    assert envelope["status"] == "error"
    assert [finding["code"] for finding in envelope["findings"]] == [BAD_VALUE]
    assert calls.seen == []


def test_input_dash_gives_the_whole_arguments_from_stdin(
    synthetic: Callable[..., Calls],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = synthetic([INSPECT])
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b'{"pn": "LMP-0002", "version": "v1"}')))
    code, _, _ = _run(["inspect", "--input", "-", "--json"], capsys)
    assert code == 0
    assert calls.seen == [(INSPECT, {"pn": "LMP-0002", "version": "v1"})]


def test_input_file_with_text_that_is_no_json_reaches_the_chains_parse_finding(
    synthetic: Callable[..., Calls], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT])
    file = tmp_path / "arguments.json"
    file.write_text("{not json")
    code, out, _ = _run(["inspect", "--input", str(file), "--json"], capsys)
    assert code == 1
    assert json.loads(out)["status"] == "error"
    assert calls.seen == []


def test_input_with_another_argument_is_a_usage_error(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT])
    code, out, err = _run(["inspect", "--input", "-", "--pn", "LMP-0001"], capsys)
    assert code == 2
    assert out == ""
    assert "--input gives the whole arguments" in err
    assert calls.seen == []


def test_a_row_whose_tool_is_absent_gives_no_subcommand(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic([INSPECT])
    code, out, err = _run(["measure", "--json"], capsys)
    assert code == 2
    assert out == ""
    assert "No such command 'measure'" in err


def test_a_tool_the_registry_names_but_has_no_body_for_gives_no_subcommand(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shipped registry names version.parts, here given a placeholder body, as a tool no spec has built has:
    ``parts list`` is named by the registry file, yet the built registry doesn't hold it, so it isn't a command.
    model.diff, model.inspect and model.measure are rows of the file, which the shipped flag kernel-tools lists, but
    this registry has no body for them. The file's rows also hold the v8 commands, so a v8 project's command line
    parses before its layout is known."""
    placeholder: BodyFactory = lambda _inputs: PlaceholderBody("version.parts")  # noqa: E731
    monkeypatch.setattr(wiring, "BODIES", MappingProxyType({**wiring.BODIES, "version.parts": placeholder}))
    assert sorted(file_rows(REGISTRY_FOLDER)) == [
        ("diff",),
        ("inspect",),
        ("machine", "list"),
        ("machine", "show"),
        ("measure",),
        ("parts", "list"),
        ("parts", "show"),
        ("verify",),
        ("versions",),
    ]
    code, out, err = _run(["parts", "list"], capsys)
    assert code == 2
    assert out == ""
    assert "No such command 'parts'" in err


def test_the_rows_of_a_built_registry_are_the_table_rows_whose_tool_is_read(
    make_edge: Callable[..., Edge], tmp_path: Path
) -> None:
    folder = _write_registry(tmp_path / "tools", [INSPECT, "docset.show"])
    calls = Calls()
    flags_file = _kernel_tools_on(tmp_path)
    edge = make_edge(
        bodies={INSPECT: _body(INSPECT, calls), "docset.show": _body("docset.show", calls)},
        registry_folder=folder,
        provider=lambda: flags.file_provider(flags_file),
    )
    assert sorted(registry_rows(edge.registry)) == [("docset", "show"), ("inspect",)]
    assert sorted(file_rows(folder)) == [("docset", "show"), ("inspect",)]


def test_a_tool_that_is_not_read_gets_no_subcommand(tmp_path: Path, make_edge: Callable[..., Edge]) -> None:
    """FR-051: ``docset.list`` is in the table, but with access ``write`` neither the registry file nor the built
    registry gives a command for it."""
    folder = _write_registry(tmp_path / "tools", ["docset.list"], Access.write)
    edge = make_edge(bodies={"docset.list": _body("docset.list", Calls())}, registry_folder=folder)
    assert file_rows(folder) == {}
    assert registry_rows(edge.registry) == {}


AVAILABLE = {
    words: tool
    for words, tool in READ_ONLY_COMMANDS.items()
    if tool is not None and words not in V8_READ_ONLY_COMMANDS
}
"""The FR-049 commands a run outside a project mounts: a command of both tables is the v8 one there."""


@pytest.mark.parametrize("words", sorted(AVAILABLE), ids=" ".join)
def test_a_read_only_command_writes_no_file_of_the_project(
    words: tuple[str, ...],
    project: Path,
    synthetic: Callable[..., Calls],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """SC-009: with every available tool of the table built, each command leaves the project's files as they were."""
    calls = synthetic(sorted(set(AVAILABLE.values())))
    before = _tree(project)
    code, _, _ = _run([*words, "--pn", "LMP-0001", "--json"], capsys)
    assert code == 0
    assert calls.seen == [(AVAILABLE[words], {"pn": "LMP-0001"})]
    assert _tree(project) == before
    assert before == {"decision.yaml": b"decision: kept\n"}


def test_docset_preview_is_unavailable_even_with_every_tool_built(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    """FR-051: the preview's writer owns its confinement and isn't built, so ``docset preview`` gives no command
    while the table keeps its row."""
    synthetic(sorted(set(AVAILABLE.values())))
    assert READ_ONLY_COMMANDS[("docset", "preview")] is None
    code, out, err = _run(["docset", "preview", "--json"], capsys)
    assert code == 2
    assert out == ""
    assert "No such command 'preview'" in err
    _, help_out, _ = _run(["docset", "--help"], capsys)
    assert "preview" not in help_out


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
    assert options["count"].kind == Kind(quoted=False, metavar="INTEGER")
    assert options["name"] == Option("name", Kind(quoted=True, metavar="TEXT"), "A label.")
    assert options["mode"].kind == Kind(quoted=False, metavar="JSON")
    assert options["tags"].kind == Kind(quoted=False, metavar="JSON")
    assert options["box"].kind == Kind(quoted=False, metavar="JSON")
    assert options["either"].kind == Kind(quoted=False, metavar="JSON")
    assert kind_of({"$ref": "#/$defs/missing"}, SCHEMA) == Kind(quoted=False, metavar="JSON")


def test_only_a_string_property_is_quoted_and_every_other_text_is_raw_json() -> None:
    options = options_of(SCHEMA)
    given = {
        "count": ["3x"],
        "flag": ["yes"],
        "name": ['{"k": 1}'],
        "mode": ["fast"],
        "tags": ['["a", "a"]'],
        "box": ['{"a": 1, "a": 2}'],
        "ratio": None,
        "sizes": [],
    }
    assert arguments_document(argument_texts(options, given)) == (
        b'{"count":3x,"flag":yes,"name":"{\\"k\\": 1}","mode":fast,"tags":["a", "a"],"box":{"a": 1, "a": 2}}'
    )
    assert argument_texts(options, {"name": [""]}) == {"name": b'""'}


def test_any_option_given_twice_is_repeated() -> None:
    options = options_of(SCHEMA)
    given = {"count": ["1", "2"], "tags": ['["a"]', '["b"]'], "flag": ["true"], "box": None}
    assert repeated(options, given) == ["count", "tags"]


def test_a_type_that_is_a_list_of_types_is_raw_json_and_builds_no_error() -> None:
    schema = {
        "properties": {
            "maybe": {"type": ["object", "null"]},
            "either": {"type": ["string", "null"]},
            "text": {"type": ["string"]},
        }
    }
    raw = Kind(quoted=False, metavar="JSON")
    assert [option.kind for option in options_of(schema)] == [raw, raw, Kind(quoted=True, metavar="TEXT")]
    assert kind_of({"$ref": "#/$defs/x"}, {"$defs": []}) == raw


def test_the_app_without_read_only_commands_is_left_as_it_was() -> None:
    from benchhand.cli.readonly import with_read_only

    before = [command.name for command in cli_package.cli_app.registered_commands]
    with_read_only(cli_package.cli_app, {("inspect",): file_rows(REGISTRY_FOLDER)[("parts", "list")]})
    assert [command.name for command in cli_package.cli_app.registered_commands] == before


def test_a_repeated_option_is_a_usage_error_and_the_body_never_runs(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT])
    code, out, err = _run(["inspect", "--pn", "x", "--pn", "y", "--json"], capsys)
    assert code == 2
    assert out == ""
    assert "--pn" in err
    assert "give it once" in err
    assert calls.seen == []


def test_a_repeated_option_whose_last_value_is_valid_still_runs_nothing(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT])
    code, _, err = _run(["inspect", "--pn", "not a part", "--pn", "LMP-0001"], capsys)
    assert code == 2
    assert "give it once" in err
    assert calls.seen == []


def test_a_repeated_input_is_a_usage_error_and_stdin_is_not_read(
    synthetic: Callable[..., Calls],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = synthetic([INSPECT])
    file = tmp_path / "arguments.json"
    file.write_text('{"pn": "LMP-0001"}')
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b'{"pn": "LMP-0002"}')))
    code, out, err = _run(["inspect", "--input", "-", "--input", str(file)], capsys)
    assert code == 2
    assert out == ""
    assert "--input" in err
    assert "give it once" in err
    assert calls.seen == []
    assert sys.stdin.buffer.tell() == 0


def test_a_duplicate_nested_key_in_a_json_option_gets_the_chains_finding_and_the_body_never_runs(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT], {"box": {"type": "object"}})
    code, out, _ = _run(["inspect", "--box", '{"a": {"k": 1, "k": 2}}', "--json"], capsys)
    assert code == 1
    envelope = json.loads(out)
    assert [finding["code"] for finding in envelope["findings"]] == ["chain.validation.argument_not_json"]
    assert "repeat a key" in envelope["findings"][0]["message"]
    assert calls.seen == []


def _findings(out: str) -> list[tuple[str, str]]:
    return [(finding["code"], finding["message"]) for finding in json.loads(out)["findings"]]


NOT_JSON = "chain.validation.argument_not_json"
TOO_LARGE = "chain.validation.arguments_too_large"


DIGIT_LIMIT = 4300
"""A finite integer digit limit, the interpreter's default, which the digit test sets so it doesn't depend on the
interpreter's own."""


@pytest.fixture
def digit_limit() -> Iterator[None]:
    """Set ``DIGIT_LIMIT`` as the interpreter's integer digit limit for one test, and restore the old one."""
    old = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(DIGIT_LIMIT)
    try:
        yield
    finally:
        sys.set_int_max_str_digits(old)


@pytest.mark.usefixtures("digit_limit")
def test_an_integer_past_pythons_digit_limit_in_an_object_option_gets_the_chains_finding(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    """The digits pass the chain's byte bound but not the integer limit of Python's decoder, which the CLI must not
    run first: the chain's own parse names the refusal."""
    calls = synthetic([INSPECT], {"box": {"type": "object"}})
    digits = "9" * (DIGIT_LIMIT + 10)
    code, out, _ = _run(["inspect", "--box", f'{{"n": {digits}}}', "--json"], capsys)
    assert code == 1
    assert _findings(out) == [
        (NOT_JSON, "The arguments hold an integer with more digits than the parser takes.")
    ]
    assert calls.seen == []


def test_nesting_past_the_chains_depth_bound_in_an_object_option_gets_the_chains_finding(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    """Deep enough that Python's recursive decoder gives up, yet well inside the chain's byte bound."""
    calls = synthetic([INSPECT], {"box": {"type": "array"}})
    levels = 100_000
    code, out, _ = _run(["inspect", "--box", "[" * levels + "]" * levels, "--json"], capsys)
    assert code == 1
    assert _findings(out) == [(TOO_LARGE, "The arguments are nested deeper than 64 levels.")]
    assert calls.seen == []


@pytest.mark.parametrize(
    ("option", "argv"),
    [("--pn", b"LMP-\x80001"), ("--box", b'{"a": "\xff"}')],
    ids=["string", "object"],
)
def test_an_invalid_utf8_byte_in_an_option_gets_the_chains_utf8_finding(
    option: str, argv: bytes, synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    """argv decodes an invalid byte to a surrogate; the chain gets the byte back and refuses it."""
    calls = synthetic([INSPECT], {"box": {"type": "object"}})
    code, out, _ = _run(["inspect", option, os.fsdecode(argv), "--json"], capsys)
    assert code == 1
    assert _findings(out) == [(NOT_JSON, "The arguments are not valid UTF-8.")]
    assert calls.seen == []


def test_a_string_option_that_is_not_utf8_gets_the_utf8_finding_under_a_tight_byte_limit(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    """The document is 10 bytes as typed and 12 once the quote is escaped: the escape must not push it past the
    bound ahead of the UTF-8 check."""
    calls = synthetic([INSPECT])
    argv = os.fsdecode(b'a"\x80')
    code, out, _ = _run(
        ["inspect", "--pn", argv, "--limit", "chain.max_arguments_bytes=10", "--json"], capsys
    )
    assert code == 1
    assert _findings(out) == [(NOT_JSON, "The arguments are not valid UTF-8.")]
    assert calls.seen == []


def test_the_text_of_a_string_option_that_is_not_utf8_is_not_quoted() -> None:
    options = [Option("pn", Kind(quoted=True, metavar="TEXT"), None)]
    given = {"pn": [os.fsdecode(b'a"\x80')]}
    assert argument_texts(options, given) == {"pn": b'a"\x80'}


@pytest.mark.parametrize(
    "fragment",
    ['{"a": 1}, "pn": "x"', '1}, "pn": {"a": 1', '{"a": 1', '"a": 2', '"open', "[1, 2]]"],
    ids=["member", "closes", "unclosed", "colon", "string", "bracket"],
)
def test_a_raw_fragment_that_is_not_one_json_value_is_a_usage_error(
    fragment: str, synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    """Spliced into the arguments object, each of these would close it or add a member of its own."""
    calls = synthetic([INSPECT], {"box": {"type": "object"}})
    code, out, err = _run(["inspect", "--box", fragment, "--json"], capsys)
    assert code == 2
    assert out == ""
    assert "--box" in err
    assert "isn't one JSON value" in err
    assert calls.seen == []


@pytest.mark.parametrize(
    "fragment",
    ['{"a": [1, {"b": "}, :"}]}', '"a\\"}, "b": 1"', "[]", "three", ""],
    ids=["nested", "escaped quote in a string", "array", "not json", "empty"],
)
def test_a_raw_fragment_of_one_value_shape_goes_to_the_chain_as_written(fragment: str) -> None:
    options = [Option("box", Kind(quoted=False, metavar="JSON"), None)]
    assert argument_texts(options, {"box": [fragment]}) == {"box": fragment.encode()}


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, bytes]]:
    """The tool and the argument bytes of each ``Edge.call``, which returns ``ok`` without running the chain."""
    calls: list[tuple[str, bytes]] = []

    def call(_edge: Edge, tool: str, raw: bytes) -> Envelope:
        calls.append((tool, raw))
        return Envelope(
            status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
        )

    monkeypatch.setattr(Edge, "call", call)
    return calls


def test_the_text_of_a_string_property_is_quoted_as_written_even_when_it_looks_like_json(
    synthetic: Callable[..., Calls], sent: list[tuple[str, bytes]], capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic(
        [INSPECT],
        {"mode": {"type": "string", "enum": ["fast", "slow"]}, "text": {"type": ["string"]}},
    )
    cases = [
        (["--pn", "LMP-0001"], b'{"pn":"LMP-0001"}'),
        (["--pn", "[1]"], b'{"pn":"[1]"}'),
        (["--mode", '"fast"'], b'{"mode":"\\"fast\\""}'),
        (["--text", "[1]"], b'{"text":"[1]"}'),
        (["--pn", "é"], '{"pn":"é"}'.encode()),
    ]
    for args, raw in cases:
        code, _, err = _run(["inspect", *args], capsys)
        assert (code, err) == (0, "inspect: ok\n"), args
        assert sent[-1] == (INSPECT, raw), args


def test_a_value_that_is_not_a_string_is_raw_json_for_the_chain_to_judge(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    calls = synthetic([INSPECT], {"count": {"type": "integer"}})
    code, out, _ = _run(["inspect", "--count", "three", "--json"], capsys)
    assert code == 1
    assert _findings(out) == [(NOT_JSON, "The arguments are not valid JSON.")]
    assert calls.seen == []


def test_a_tool_whose_schema_has_a_union_type_still_builds_its_help(
    synthetic: Callable[..., Calls], capsys: pytest.CaptureFixture[str]
) -> None:
    synthetic([INSPECT], {"maybe": {"type": ["object", "null"]}})
    code, out, _ = _run(["--help"], capsys)
    assert code == 0
    assert "inspect" in out
    code, out, _ = _run(["inspect", "--help"], capsys)
    assert code == 0
    assert "--maybe" in out


def test_a_property_named_like_a_command_option_is_reached_through_input_and_not_mixed_with_the_controls(
    synthetic: Callable[..., Calls],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The chain's own contract for the synthetic tool declares no ``json`` or ``limit``, so the chain would refuse
    them; the adapter's part is that the stdin text reaches the chain unchanged and ``--json`` stays its control."""
    synthetic(
        [INSPECT], {"json": {"type": "string"}, "limit": {"type": "integer"}, "project": {"type": "string"}}
    )
    _, out, _ = _run(["inspect", "--help"], capsys)
    assert out.count("--json") == 1
    assert out.count("--limit") == 1
    assert out.count("--project") == 1
    sent: list[tuple[str, bytes]] = []

    def call(_edge: Edge, tool: str, raw: bytes) -> Envelope:
        sent.append((tool, raw))
        return Envelope(
            status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
        )

    monkeypatch.setattr(Edge, "call", call)
    text = b'{"json": "kept", "limit": 5, "project": "p", "pn": "LMP-0003"}'
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(text)))
    code, out, err = _run(["inspect", "--input", "-", "--json"], capsys)
    assert (code, err) == (0, "inspect: ok\n")
    assert sent == [(INSPECT, text)]
    assert json.loads(out)["status"] == "ok"
    code, out, _ = _run(["inspect", "--json", "--json"], capsys)
    assert code == 0
    assert sent[-1] == (INSPECT, b"{}")


# --- a project on the v8 layout (design-v8.7 §13, cli/; bead bhn-i04ke) -----------------------------------------


@pytest.fixture
def v8_project(tmp_path: Path, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project that ``open_project`` made, marked by ``benchhand.toml``, the working directory of the run, with
    the user's state under ``tmp_path``."""
    del user_config_dir  # main() reads the scratch one
    monkeypatch.setenv("BENCHHAND_STATE_DIR", str(tmp_path / "state"))
    folder = tmp_path / "v8"
    folder.mkdir()
    assert isinstance(open_project(folder, init=True), Opened)
    monkeypatch.chdir(folder)
    return folder


def _envelope(out: str) -> dict[str, Any]:
    envelope = json.loads(out)
    assert isinstance(envelope, dict)
    return envelope


@pytest.mark.parametrize(
    ("words", "instead"),
    [
        (["inspect"], "model.inspect"),
        (["measure"], "model.measure"),
        (["parts", "list"], "flow.guide"),
        (["parts", "show"], "flow.guide"),
    ],
)
def test_on_a_v8_project_a_retired_command_is_refused_before_any_tool_runs(
    v8_project: Path,
    words: list[str],
    instead: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    del v8_project
    called: list[str] = []
    monkeypatch.setattr(Edge, "call", lambda _edge, tool, _raw, **_kw: called.append(tool))
    code, out, _ = _run([*words, "--json"], capsys)
    envelope = _envelope(out)
    assert (code, envelope["status"], called) == (1, "refused", [])
    assert [(finding["code"], finding["subject"]) for finding in envelope["findings"]] == [
        (RETIRED, " ".join(words))
    ]
    assert [(action["tool"], action["needs_user"]) for action in envelope["next_actions"]] == [
        (instead, True)
    ]


@pytest.mark.parametrize(
    ("words", "tool", "arguments"),
    [
        (["versions"], "version.list", {}),
        (["machine", "list"], "machine.list", {}),
        (
            ["diff", "--from", "@working", "--to", "@working"],
            "version.diff",
            {"from": "@working", "to": "@working"},
        ),
    ],
)
def test_on_a_v8_project_a_kept_command_gives_the_mcp_tools_result(
    v8_project: Path,
    words: list[str],
    tool: str,
    arguments: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The command binds the project as ``benchhand mcp`` does and answers as ``debug call``, the MCP surface, does:
    the same status, findings and payload."""
    del v8_project
    code, out, _ = _run([*words, "--json"], capsys)
    command = _envelope(out)
    debug_code, debug_out, _ = _run(["debug", "call", tool, json.dumps(arguments), "--json"], capsys)
    served = _envelope(debug_out)
    assert (code, command["status"]) == (debug_code, served["status"]) == (0, "ok")
    assert command["provenance"]["tool"] == tool
    assert (command["findings"], command["payload"]) == (served["findings"], served["payload"])


def test_on_a_v8_project_verify_runs_version_verify_s_v8_body_with_its_recompose_option(
    v8_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``benchhand verify --recompose true`` binds the project and runs ``version.verify``'s v8 body, as the MCP
    surface does (design-v8.7 §5 Verify; M4.7): with no saved version, the same error and finding."""
    del v8_project
    code, out, _ = _run(["verify", "--recompose", "true", "--json"], capsys)
    command = _envelope(out)
    _, debug_out, _ = _run(["debug", "call", "version.verify", '{"recompose": true}', "--json"], capsys)
    served = _envelope(debug_out)
    assert (code, command["status"], command["provenance"]["tool"]) == (1, "error", "version.verify")
    assert [finding["code"] for finding in command["findings"]] == ["verify.version_unknown"]
    assert command["findings"] == served["findings"]


def test_outside_a_project_a_v8_command_refuses_with_the_project_it_needs(
    tmp_path: Path, user_config_dir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    del user_config_dir
    monkeypatch.setenv("BENCHHAND_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    code, out, _ = _run(["versions", "--json"], capsys)
    envelope = _envelope(out)
    assert (code, envelope["status"]) == (1, "refused")
    assert [finding["code"] for finding in envelope["findings"]] == ["cli.project_required"]
    assert [action["tool"] for action in envelope["next_actions"]] == ["version.list"]


def test_a_union_of_text_alone_is_quoted_and_one_with_another_type_is_raw_json() -> None:
    """version.diff's side is a semver or ``@working``: every branch is text, so ``@working`` is typed as it is."""
    root = {
        "$defs": {
            "Semver": {"type": "string", "pattern": "^[0-9.]+$"},
            "Ref": {"anyOf": [{"$ref": "#/$defs/Semver"}, {"const": "@working"}]},
        }
    }
    assert kind_of({"$ref": "#/$defs/Ref"}, root) == Kind(quoted=True, metavar="TEXT")
    assert kind_of({"oneOf": [{"type": "string"}, {"const": 3}]}, root).quoted is False
    assert kind_of({"anyOf": []}, root).quoted is False


def test_an_enum_of_text_is_quoted_and_one_with_another_type_in_it_is_raw_json() -> None:
    """machine.show's process is ``fdm`` or ``sheet`` with no ``type`` beside the list, so ``fdm`` is typed as it is."""
    root = {"$defs": {"Process": {"enum": ["fdm", "sheet"]}}}
    assert kind_of({"$ref": "#/$defs/Process"}, root) == Kind(quoted=True, metavar="TEXT")
    assert kind_of({"enum": ["fdm", 3]}, root).quoted is False
    assert kind_of({"enum": []}, root).quoted is False


def test_machine_show_takes_a_process_as_plain_text_and_gives_the_machine_missing_refusal(
    v8_project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--process fdm`` on a project with no machine in use is the tool's own refusal, not an argument error."""
    del v8_project
    code, out, _ = _run(["machine", "show", "--process", "fdm", "--json"], capsys)
    envelope = _envelope(out)
    assert (code, envelope["status"]) == (1, "refused")
    assert [finding["code"] for finding in envelope["findings"]] == ["machine.missing"]
    assert envelope["provenance"]["tool"] == "machine.show"


def test_a_linked_audit_folder_on_a_v8_project_is_refused_and_the_files_it_leads_to_are_kept(
    v8_project: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``versions`` reaches the chain's audit step. An audit folder that is a link to an archive gets no line and no
    pruning there: the archive's day-named file past retention keeps its bytes, and the command still answers."""
    archive = tmp_path / "archive"
    archive.mkdir()
    sentinel = archive / "2020-01-01.jsonl"
    sentinel.write_bytes(b'{"kept": true}\n')
    then = time.time() - 90 * 86_400
    os.utime(sentinel, (then, then))
    logs = v8_project / ".benchhand" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(logs / "audit", ignore_errors=True)
    (logs / "audit").symlink_to(archive, target_is_directory=True)

    code, out, _ = _run(["versions", "--json"], capsys)

    envelope = _envelope(out)
    assert (code, envelope["status"], envelope["provenance"]["tool"]) == (0, "ok", "version.list")
    assert sentinel.read_bytes() == b'{"kept": true}\n'
    assert sorted(path.name for path in archive.iterdir()) == ["2020-01-01.jsonl"]


@pytest.mark.parametrize(
    "words", [["versions"], ["machine", "list"], ["diff", "--from", "@working", "--to", "@working"]]
)
def test_on_a_v8_project_a_kept_command_prints_its_result_without_json(
    v8_project: Path, words: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """The text output ends with the payload, as indented JSON, so no ``--json`` is needed to see the answer."""
    del v8_project
    code, out, _ = _run([*words, "--json"], capsys)
    payload = _envelope(out)["payload"]
    text_code, text, err = _run(words, capsys)
    assert (code, text_code) == (0, 0)
    assert text.endswith(json.dumps(payload, indent=2) + "\n")
    assert err.strip().endswith(": ok")
