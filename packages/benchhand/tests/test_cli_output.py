# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the CLI prints for an envelope and where (spec 009, FR-007 to FR-009, FR-064, FR-065; bead bhn-x2rw).

Each test runs the production path: ``print_envelope`` and ``main()`` print, the test reads what the process's
stdout and stderr hold. The rows of FR-064 that belong to a command (an unreadable input file, JSON that doesn't
parse, an unknown ``debug call`` tool) are tested here as the envelope each prints, and in the command's own test
when the command lands."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from benchhand.cli import main
from benchhand.cli.edge import REGISTRY_UNREADABLE, Edge, Host
from benchhand.cli.output import (
    EDGE_FAILED,
    print_envelope,
    render_json,
    render_text,
)
from benchhand_contracts import Envelope
from benchhand_core.middleware import Surface
from benchhand_core.middleware.registry import REGISTRY_FILE

MakeEdge = Callable[..., Edge]

SECRET = "hunter2-SEEDED-SECRET-9f3a"


def _finding(code: str, severity: str = "error", **fields: object) -> dict[str, object]:
    located = any(name in fields for name in ("path", "argument"))
    subject = {} if located else {"subject": "tool"}
    return {"code": code, "severity": severity, "message": f"{code} happened", **subject, **fields}


def _envelope(
    status: str, *, verdict: str | None = None, findings: tuple[dict[str, object], ...] = ()
) -> Envelope:
    payload: dict[str, object] = {
        "status": status,
        "warm": True,
        "findings": list(findings),
        "next_actions": [],
    }
    if status == "refused":
        payload["reason"] = "a fixture refusal"
        payload["next_actions"] = [{"tool": "flow.guide", "reason": "see the state", "needs_user": False}]
    if verdict is not None:
        payload["verdict"] = verdict
    return Envelope.model_validate(payload)


def _print(
    capsys: pytest.CaptureFixture[str], envelope: Envelope, *, as_json: bool, home: Path | None = None
) -> tuple[int, str, str]:
    code = print_envelope(envelope, command="access", as_json=as_json, home=home)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _main(args: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = 0
    try:
        main(args)
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    captured = capsys.readouterr()
    return code, captured.out, captured.err


RESULTS = [
    pytest.param(_envelope("ok", verdict="pass"), 0, "access: pass\n", id="pass"),
    pytest.param(
        _envelope("ok", verdict="fail", findings=(_finding("access.denied", action="grant it"),)),
        1,
        "access: fail\n",
        id="fail",
    ),
    pytest.param(_envelope("refused", findings=(_finding("flow.out_of_order"),)), 1, "", id="refused"),
    pytest.param(_envelope("error", findings=(_finding("tool.failed"),)), 1, "", id="error"),
]


@pytest.mark.parametrize(("envelope", "expected_exit", "expected_err"), RESULTS)
def test_json_stdout_is_exactly_one_envelope(
    envelope: Envelope, expected_exit: int, expected_err: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Bead bhn-x2rw (test-project tool issue 78): the access result printed its JSON and then an ``access: fail``
    line that a caller reading stdout couldn't parse past. With ``--json`` stdout parses as one envelope for a
    pass, a fail, a refusal and an error, and the status line is on stderr only."""
    code, out, err = _print(capsys, envelope, as_json=True)

    assert code == expected_exit
    assert Envelope.model_validate(json.loads(out)) == envelope
    assert out.count("\n") == 1
    assert err == expected_err


def test_json_stdout_holds_the_whole_result_with_the_contracts_names(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """FR-008: the CLI prints the whole result and drops only the fields that are unset."""
    envelope = _envelope(
        "ok", verdict="pass", findings=(_finding("a.b", "info", line=3, host_path="/etc/x"),)
    )

    _, out, _ = _print(capsys, envelope, as_json=True)

    assert json.loads(out) == {
        "status": "ok",
        "verdict": "pass",
        "warm": True,
        "findings": [
            {
                "code": "a.b",
                "severity": "info",
                "host_path": "/etc/x",
                "line": 3,
                "message": "a.b happened",
                "subject": "tool",
            }
        ],
        "next_actions": [],
    }


def test_text_prints_each_finding_on_a_line_and_its_fix_on_the_next(
    capsys: pytest.CaptureFixture[str],
) -> None:
    envelope = _envelope(
        "ok",
        verdict="fail",
        findings=(
            _finding(
                "record.invalid",
                path="design/product.yaml",
                line=4,
                column=2,
                pointer="/name",
                action="fix it",
            ),
            _finding("note.only", "info"),
        ),
    )

    code, out, err = _print(capsys, envelope, as_json=False)

    assert (code, err) == (1, "access: fail\n")
    assert out == (
        "error record.invalid design/product.yaml:4:2#/name: record.invalid happened\n"
        "  fix: fix it\n"
        "info note.only tool: note.only happened\n"
    )


def test_the_first_actionable_finding_comes_first() -> None:
    envelope = _envelope(
        "ok",
        verdict="fail",
        findings=(
            _finding("a.info_note", "info"),
            _finding("b.error_no_fix"),
            _finding("c.warning_fix", "warning", action="do c"),
            _finding("d.error_fix", action="do d"),
        ),
    )

    lines = render_text(envelope).splitlines()

    assert [line.split()[1].rstrip(":") for line in lines if not line.startswith("  ")] == [
        "d.error_fix",
        "c.warning_fix",
        "b.error_no_fix",
        "a.info_note",
    ]
    assert lines[1] == "  fix: do d"


def test_text_locates_a_file_by_the_file_alone_and_an_argument_by_its_pointer() -> None:
    envelope = _envelope(
        "error",
        findings=(
            _finding("cli.input.unreadable", path="design/part.yaml"),
            _finding(
                "cli.debug.json_invalid",
                argument={"pointer": "/arguments", "schema_path": "x.schema.json#/properties"},
            ),
        ),
    )

    assert render_text(envelope).splitlines() == [
        "error cli.input.unreadable design/part.yaml: cli.input.unreadable happened",
        "error cli.debug.json_invalid arguments#/arguments: cli.debug.json_invalid happened",
    ]


def test_a_host_path_under_home_prints_as_a_tilde() -> None:
    """FR-065: a path under the user's home is ``~`` in the text; another folder with the same prefix is not."""
    home = Path("/home/ada")
    envelope = _envelope(
        "error",
        findings=(
            _finding("settings.parse_error", host_path="/home/ada/.config/benchhand/benchhand.toml", line=2),
            _finding("other.place", message="in /home/adam/x and /home/ada", action="see /home/ada/notes"),
        ),
    )

    assert render_text(envelope, home).splitlines() == [
        "error other.place tool: in /home/adam/x and ~",
        "  fix: see ~/notes",
        "error settings.parse_error ~/.config/benchhand/benchhand.toml:2: settings.parse_error happened",
    ]


def test_each_status_of_a_tool_result_has_a_stderr_line_and_a_refusal_has_none(
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, _, err = _print(capsys, _envelope("ok"), as_json=False)
    assert err == "access: ok\n"
    pending = Envelope.model_validate(
        {
            "status": "pending",
            "warm": True,
            "findings": [],
            "next_actions": [],
            "job": {
                "jobId": "job-1",
                "kind": "env/warm",
                "idempotencyKey": None,
                "inputsDigest": "44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a",
                "status": "running",
                "progress": {"fraction": None, "message": None},
                "resultPath": None,
                "logPath": "/tmp/job-1.log",
                "exitCode": None,
                "error": None,
                "createdAt": "2026-01-01T00:00:00Z",
                "startedAt": "2026-01-01T00:00:01Z",
                "finishedAt": None,
            },
        }
    )
    code, _, err = _print(capsys, pending, as_json=True)
    assert (code, err) == (0, "access: pending\n")


# FR-064's table. Each row: the outcome's stdout, stderr and exit, as a function of the mode.


@pytest.fixture
def broken_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "registry"
    folder.mkdir()
    (folder / REGISTRY_FILE).write_text("{not json")
    real = Host.current
    monkeypatch.setattr(Host, "current", lambda: replace(real(), registry_folder=folder))


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "project"
    (folder / "design").mkdir(parents=True)
    monkeypatch.chdir(folder)
    return folder


def test_output_table_usage_error(capsys: pytest.CaptureFixture[str], project: Path) -> None:
    for extra in ([], ["--json"]):
        code, out, err = _main(["version", "--no-such-option", *extra], capsys)
        assert (code, out) == (2, "")
        assert "No such option" in err


@pytest.mark.usefixtures("broken_registry", "project")
def test_output_table_corrupt_registry_with_json(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _main(["version", "--json"], capsys)

    assert code == 2
    envelope = Envelope.model_validate(json.loads(out))
    assert envelope.status.value == "error"
    assert [finding.code for finding in envelope.findings] == [EDGE_FAILED]
    assert envelope.findings[0].message == REGISTRY_UNREADABLE
    assert err == f"error {REGISTRY_UNREADABLE}\n"


@pytest.mark.usefixtures("broken_registry", "project")
def test_output_table_corrupt_registry_without_json(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = _main(["version"], capsys)

    assert (code, out) == (2, "")
    assert err == f"error {REGISTRY_UNREADABLE}\n"


def test_output_table_unreadable_input_file(capsys: pytest.CaptureFixture[str]) -> None:
    """Located by the file alone, exit 1, the envelope on stdout and nothing more on stderr."""
    envelope = _envelope("error", findings=(_finding("cli.input.unreadable", path="inputs/spec.yaml"),))

    code, out, err = _print(capsys, envelope, as_json=True)

    assert (code, err) == (1, "")
    finding = json.loads(out)["findings"][0]
    assert finding == {
        "code": "cli.input.unreadable",
        "severity": "error",
        "path": "inputs/spec.yaml",
        "message": "cli.input.unreadable happened",
    }


def test_output_table_inline_json_that_does_not_parse(
    make_edge: MakeEdge, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Input that doesn't parse as the tool's arguments: spec 011's finding is on stdout as the error envelope,
    located by the argument's pointer, with nothing more on stderr and exit 1."""
    edge = make_edge(["version"])
    envelope = edge.call("selection.assess", b'{"pad": 1}')

    code, out, err = _print(capsys, envelope, as_json=True)

    assert (code, err) == (1, "")
    assert json.loads(out)["findings"][0]["argument"]["pointer"] == ""
    text_code, text_out, text_err = _print(capsys, envelope, as_json=False)
    assert (text_code, text_err) == (1, "")
    assert text_out == (
        "error chain.validation.argument_invalid arguments: "
        "The arguments object holds an argument its input contract doesn't declare.\n"
    )


def test_output_table_arguments_that_are_not_json(
    make_edge: MakeEdge, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    edge = make_edge(["version"])
    envelope = edge.call("selection.assess", b'{"pad": ')

    code, out, err = _print(capsys, envelope, as_json=False)

    assert (code, err) == (1, "")
    assert (
        out
        == "error chain.validation.argument_not_json selection.assess: The arguments are not valid JSON.\n"
    )


def test_output_table_refusal(capsys: pytest.CaptureFixture[str]) -> None:
    envelope = _envelope("refused", findings=(_finding("flow.out_of_order", action="finish the gate first"),))

    code, out, err = _print(capsys, envelope, as_json=True)
    assert (code, err) == (1, "")
    assert json.loads(out)["status"] == "refused"

    code, out, err = _print(capsys, envelope, as_json=False)
    assert (code, err) == (1, "")
    assert out == "error flow.out_of_order tool: flow.out_of_order happened\n  fix: finish the gate first\n"


def test_output_table_tool_result(capsys: pytest.CaptureFixture[str]) -> None:
    envelope = _envelope("ok", verdict="pass")

    code, out, err = _print(capsys, envelope, as_json=True)
    assert (code, err) == (0, "access: pass\n")
    assert json.loads(out)["verdict"] == "pass"

    code, out, err = _print(capsys, envelope, as_json=False)
    assert (code, out, err) == (0, "", "access: pass\n")


# S3: a seeded secret in a call's arguments or a configuration value appears in no output.


@pytest.mark.parametrize("surface", [Surface.cli, Surface.mcp])
@pytest.mark.parametrize("as_json", [True, False])
def test_seeded_secret_absent_from_a_refused_call(
    surface: Surface,
    as_json: bool,
    make_edge: MakeEdge,
    project: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A secret in the arguments of a call the chain refuses is in no stream, in text or JSON, on the CLI or the
    ``mcp`` surface. The call is a real one, through the chain."""
    edge = make_edge(["version"])
    for arguments in (json.dumps({"pad": SECRET}), json.dumps({"pad": SECRET}) + SECRET):
        envelope = edge.chain.call(
            "selection.assess", arguments.encode(), replace(edge.context(), surface=surface)
        )
        code, out, err = _print(capsys, envelope, as_json=as_json)
        assert code == 1
        assert SECRET not in out + err
        assert out.strip()


@pytest.mark.parametrize("args", [["version"], ["version", "--json"]])
def test_seeded_secret_absent_from_a_malformed_config(
    args: list[str], project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A secret as the value of a wrongly typed setting is in neither stdout nor stderr, in either mode."""
    (project / "benchhand.toml").write_text(f'[flow]\nmax_issues = "{SECRET}"\n', encoding="utf-8")

    code, out, err = _main(args, capsys)

    assert code == 2
    assert SECRET not in out + err
    assert "max_issues" in err
    assert ("--json" in args) == bool(out)
    if out:
        assert json.loads(out)["findings"][0]["code"] == EDGE_FAILED


def test_render_json_and_text_agree_on_the_findings() -> None:
    envelope = _envelope("ok", verdict="fail", findings=(_finding("x.y", action="do it"),))

    assert [f["code"] for f in json.loads(render_json(envelope))["findings"]] == ["x.y"]
    assert render_text(envelope).startswith("error x.y tool: ")
