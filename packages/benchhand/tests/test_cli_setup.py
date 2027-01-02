# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand setup [--yes]``, the two-call consent protocol over ``env.setup`` (spec 009, FR-032, FR-033, FR-055,
FR-058, FR-059; research R8; critique C6; bead bhn-wqqi). Every case runs the command through Typer and the chain.

The plan comes from step sources. Most cases give the body a source double, whose automatic steps write a marker
file under ``effects`` when they run and whose FreeCAD download counts the bytes it fetched, so a snapshot of the
files and the byte count show that a call without consent has no setup effect. Some cases run the real solver
source, with a host that has neither solver, on the v8 ``fea-beam`` fixture and on the parts it plans from. The old
layout's storage source went in M5.7 slice (f2)."""

from __future__ import annotations

import errno
import hashlib
import importlib.util
import json
import os
import re
import shlex
import shutil
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

import pytest
from benchhand.cli import setup as setup_cli
from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import Edge
from benchhand_contracts.models.env.setup_schema import SetupStep
from benchhand_core.env import setup_tool as env_tools
from benchhand_core.env import steps as env_steps
from benchhand_core.env.freecad_download import FreecadDownloadSource
from benchhand_core.env.setup import FREECAD_DOWNLOAD_STEP, SetupContext, StepDone, StepOutcome, StepSource
from benchhand_core.env.solvers import SOLVER_STEP, SolverSource
from benchhand_core.freecad.host import Host as MachineHost
from benchhand_core.middleware import Chain, Surface
from benchhand_core.middleware import findings as chain_codes
from benchhand_core.middleware.audit import AUDIT_PATH
from benchhand_core.providers.environments import record as record_module
from benchhand_core.providers.environments.record import RECORDS_FOLDER
from benchhand_core.providers.environments.store import cache_root
from repo_support import CHECKOUT
from typer.testing import CliRunner, Result

MakeEdge = Callable[..., Edge]
PRODUCT = CHECKOUT / (
    "packages/benchhand-contracts/src/benchhand_contracts/examples/record/product.examples.json"
)
FREECAD_BYTES = 812_646_400
RETRY = "benchhand setup --yes"
FEA_BEAM = CHECKOUT / "tests" / "fixtures" / "fea-beam"
PART = "parts/BEAM-0001/part.toml"


def planned_step(identifier: str, **fields: Any) -> SetupStep:
    values = {
        "id": identifier,
        "title": f"Set up {identifier}",
        "reason": "It is missing.",
        "kind": "automatic",
        "needs_freecad": False,
        "state": "planned",
    }
    return SetupStep.model_validate(values | fields)


@dataclass
class Source:
    """A step source double with a restore step, the FreeCAD download and a step that needs FreeCAD."""

    effects: Path
    steps: list[SetupStep] = field(default_factory=list)
    ran: list[str] = field(default_factory=list)
    downloaded_bytes: int = 0
    name: str = "double.source"

    def __post_init__(self) -> None:
        download = {
            "name": "FreeCAD 1.1",
            "url": "https://example.invalid/FreeCAD.AppImage",
            "sha256": "9a" * 32,
            "size_bytes": FREECAD_BYTES,
        }
        self.steps = self.steps or [
            planned_step("double.restore", destination="~/effects/double.restore"),
            planned_step(FREECAD_DOWNLOAD_STEP, destination="~/effects/freecad", downloads=[download]),
            planned_step("double.addons", needs_freecad=True, destination="~/effects/double.addons"),
        ]

    def plan(self, context: SetupContext) -> list[SetupStep]:
        return [item.model_copy(deep=True) for item in self.steps]

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        self.ran.append(step.id)
        (self.effects / step.id).write_text("ran")
        if step.id == FREECAD_DOWNLOAD_STEP:
            self.downloaded_bytes += FREECAD_BYTES
        return StepDone()


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project its ``benchhand.toml`` marks, the working directory of the run."""
    root = tmp_path / "project"
    root.mkdir(parents=True)
    (root / "benchhand.toml").write_text("[audit]\nretention_days = 30\n")
    monkeypatch.chdir(root)
    return root


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Source:
    """The source double, which the ``env.setup`` body takes as the only installed source."""
    effects = tmp_path / "effects"
    effects.mkdir()
    double = Source(effects)
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (double,))
    return double


@pytest.fixture
def terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """A user at a terminal, who answers the prompts."""
    monkeypatch.setattr(setup_cli, "has_terminal", lambda: True)


def snapshot(tmp_path: Path) -> dict[str, bytes]:
    """Every file under ``tmp_path`` except the audit's: the audit entry of a call is allowed (FR-032)."""
    return {
        path.relative_to(tmp_path).as_posix(): path.read_bytes()
        for path in sorted(tmp_path.rglob("*"))
        if path.is_file() and AUDIT_PATH.as_posix() not in path.as_posix()
    }


def run(make_edge: MakeEdge, args: list[str], *, answers: str | None = None) -> Result:
    edge = make_edge(args)
    return CliRunner().invoke(cli_app, args, obj=edge, input=answers)


@dataclass
class ChangingSource:
    """The source double whose plan changes between the review and the apply, as an ordinary edit can make it:
    the first plan is the double's, every later one a single other step."""

    double: Source
    plans: int = 0
    name: str = "double.source"

    def plan(self, context: SetupContext) -> list[SetupStep]:
        self.plans += 1
        if self.plans == 1:
            return self.double.plan(context)
        return [planned_step("double.extra", destination="~/effects/double.extra")]

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        return self.double.run(step, context)


def run_with(make_edge: MakeEdge, args: list[str], source: ChangingSource) -> Result:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(env_tools, "installed_sources", lambda: (source,))
        return run(make_edge, args)


def envelope_of(result: Result) -> dict[str, Any]:
    """The one JSON envelope on stdout. Click's test runner echoes the answers it types to stdout, which a terminal
    never does (the prompts go to stderr), so the text before the envelope's brace is not skipped by the command."""
    document: dict[str, Any] = json.loads(result.stdout[result.stdout.index("{") :])
    return document


def audit_entries(project: Path) -> list[dict[str, Any]]:
    lines = [
        line
        for file in sorted((project / AUDIT_PATH).glob("*.jsonl"))
        for line in file.read_text().splitlines()
    ]
    return [json.loads(line) for line in lines]


def test_an_empty_plan_exits_0(
    project: Path, make_edge: MakeEdge, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env_tools, "installed_sources", lambda: ())
    before = snapshot(tmp_path)

    result = run(make_edge, ["setup", "--yes"])

    assert result.exit_code == 0, result.output
    assert result.stdout == f"Nothing to set up for {project.as_posix().replace(str(tmp_path), '~')}.\n"
    assert snapshot(tmp_path) == before
    assert [entry["status"] for entry in audit_entries(project)] == ["ok"]  # the plan call alone


def test_yes_prints_the_plan_then_runs_it(
    project: Path, make_edge: MakeEdge, source: Source, tmp_path: Path
) -> None:
    result = run(make_edge, ["setup", "--yes"])

    assert result.exit_code == 0, result.output
    lines = result.stdout.splitlines()
    assert lines[0] == f"Setup plan for {project.as_posix().replace(str(tmp_path), '~')}:"
    assert "2. Set up freecad.download (setup runs this step)" in lines
    assert lines[lines.index("done double.restore") :] == [
        "done double.restore",
        "done freecad.download",
        "done double.addons",
    ]
    assert source.ran == ["double.restore", "freecad.download", "double.addons"]
    assert source.downloaded_bytes == FREECAD_BYTES
    assert result.stderr == "setup: ok\n"


def test_no_terminal_without_yes_refuses_and_changes_nothing(
    project: Path, make_edge: MakeEdge, source: Source, tmp_path: Path
) -> None:
    before = snapshot(tmp_path)

    result = run(make_edge, ["setup", "--json"])

    assert result.exit_code == 1
    envelope = json.loads(result.stdout)
    assert (envelope["status"], [finding["code"] for finding in envelope["findings"]]) == (
        "refused",
        ["setup.consent_missing"],
    )
    assert f"{RETRY} --project" in envelope["findings"][0]["action"]
    [action] = envelope["next_actions"]
    assert (action["tool"], action["needs_user"], RETRY in action["reason"]) == ("env.setup", True, True)
    assert (source.ran, source.downloaded_bytes, snapshot(tmp_path)) == ([], 0, before)


def test_the_retry_of_a_refused_consent_keeps_the_project_it_was_given(
    project: Path, make_edge: MakeEdge, source: Source, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-1m7qy: ``setup --project DIR`` run from another folder is refused for consent, and the retry its fix
    and its next action name carries that ``--project``. Run as printed, from the same other folder, it applies the
    plan; without ``--project`` it would be ``cli.project_required``."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    refused = run(make_edge, ["setup", "--project", str(project), "--json"])

    assert refused.exit_code == 1
    envelope = json.loads(refused.stdout)
    assert [finding["code"] for finding in envelope["findings"]] == ["setup.consent_missing"]
    [action] = envelope["next_actions"]
    fix = envelope["findings"][0]["action"]
    for text in (fix, action["reason"]):
        command = shlex.split(re.search(r"benchhand setup [^,`]+", text).group(0))  # type: ignore[union-attr]
        assert command[:3] == ["benchhand", "setup", "--yes"]
        shown = command[command.index("--project") + 1]
        assert Path(shown.replace("~", str(tmp_path), 1)) == project
    assert source.ran == []

    retry = shlex.split(re.search(r"benchhand setup [^,]+", fix).group(0))  # type: ignore[union-attr]
    retry[retry.index("--project") + 1] = str(project)
    applied = run(make_edge, retry[1:] + ["--json"])

    assert applied.exit_code == 0, applied.output
    assert json.loads(applied.stdout)["status"] == "ok"
    assert source.ran == ["double.restore", "freecad.download", "double.addons"]


def test_the_retry_of_a_refused_consent_runs_as_printed_for_a_project_path_with_spaces(
    make_edge: MakeEdge, source: Source, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1681 review, P2: the retry the fix prints, split as a shell splits it and with only its tilde expanded,
    carries the project folder whole when its path holds a space. The replay uses nothing the test knows of the
    folder."""
    folder = tmp_path / "my projects" / "lamp project"
    folder.mkdir(parents=True)
    (folder / "benchhand.toml").write_text("[audit]\nretention_days = 30\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setenv("HOME", str(tmp_path))
    refused = run(make_edge, ["setup", "--project", str(folder), "--json"])
    fix = json.loads(refused.stdout)["findings"][0]["action"]
    printed = re.search(r"benchhand setup [^,]+?(?=, |$)", fix)
    assert printed is not None

    words = [os.path.expanduser(word) for word in shlex.split(printed.group(0))]  # noqa: PTH111 - the shell's tilde

    assert words[words.index("--project") + 1] == str(folder)
    applied = run(make_edge, [*words[1:], "--json"])
    assert applied.exit_code == 0, applied.output
    assert source.ran == ["double.restore", "freecad.download", "double.addons"]


def test_setup_without_consent_downloads_0_bytes_with_the_real_download_step(
    project: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """SC-004, FR-033: the real FreeCAD download source, over a transport that counts what it opens, plans the
    download for a machine with no FreeCAD, and a run with no terminal and no ``--yes`` opens no connection."""
    served: list[str] = []

    def transport(url: str, deadline: float) -> Any:
        served.append(url)
        raise AssertionError("a call without consent must not open a connection")

    machine = MachineHost(
        system="linux",
        machine="x86_64",
        home=tmp_path / "home",
        environ={"PATH": "/nonexistent"},
        data_dir=tmp_path / "data",
    )
    download = FreecadDownloadSource(machine, transport=transport)
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (download,))
    before = snapshot(tmp_path)

    result = run(make_edge, ["setup", "--json"])

    assert result.exit_code == 1
    envelope = json.loads(result.stdout)
    assert [finding["code"] for finding in envelope["findings"]] == ["setup.consent_missing"]
    assert [step["id"] for step in envelope["payload"]["steps"]] == [FREECAD_DOWNLOAD_STEP]
    assert (served, snapshot(tmp_path)) == ([], before)


def test_no_terminal_without_yes_prints_the_plan_and_the_retry(
    project: Path, make_edge: MakeEdge, source: Source
) -> None:
    result = run(make_edge, ["setup"])

    assert result.exit_code == 1
    assert "1. Set up double.restore (setup runs this step)" in result.stdout
    assert "error setup.consent_missing setup.consent_missing" not in result.stdout
    assert f"  fix: Run {RETRY} --project ~/project, or answer yes at its prompt." in result.stdout
    assert result.stdout.endswith("refused: Setup changes nothing without consent to the plan.\n")


def test_a_no_at_the_prompt_ends_with_the_plan_and_no_effect(
    project: Path, make_edge: MakeEdge, source: Source, terminal: None, tmp_path: Path
) -> None:
    before = snapshot(tmp_path)

    result = run(make_edge, ["setup"], answers="n\n")

    assert result.exit_code == 0, result.output
    assert "Setup plan for" in result.stdout
    assert PLAN_QUESTION_SHOWN in result.stderr
    assert (source.ran, source.downloaded_bytes, snapshot(tmp_path)) == ([], 0, before)
    assert [entry["status"] for entry in audit_entries(project)] == ["ok"]  # call 1 only


PLAN_QUESTION_SHOWN = "Apply this plan? [y/N]"


def test_a_yes_with_the_download_declined_runs_the_rest(
    project: Path, make_edge: MakeEdge, source: Source, terminal: None
) -> None:
    result = run(make_edge, ["setup", "--json"], answers="y\nn\n")

    assert result.exit_code == 0, result.output
    envelope = envelope_of(result)
    assert envelope["status"] == "ok"
    assert [(step["id"], step["state"]) for step in envelope["payload"]["steps"]] == [
        ("double.restore", "done"),
        ("freecad.download", "skipped"),
        ("double.addons", "skipped"),
    ]
    assert [finding["code"] for finding in envelope["findings"]] == ["setup.freecad_declined"]
    assert (source.ran, source.downloaded_bytes) == (["double.restore"], 0)
    assert "Download FreeCAD? [y/N]" in result.stderr


def test_a_yes_to_both_prompts_downloads_and_runs_the_plan(
    project: Path, make_edge: MakeEdge, source: Source, terminal: None
) -> None:
    result = run(make_edge, ["setup"], answers="y\ny\n")

    assert result.exit_code == 0, result.output
    assert source.ran == ["double.restore", "freecad.download", "double.addons"]
    assert source.downloaded_bytes == FREECAD_BYTES


def test_with_json_the_plan_goes_to_stderr_and_stdout_holds_one_envelope(
    project: Path, make_edge: MakeEdge, source: Source
) -> None:
    result = run(make_edge, ["setup", "--yes", "--json"])

    assert result.exit_code == 0, result.output
    assert result.stderr.startswith("Setup plan for ")
    envelope = json.loads(result.stdout)  # nothing else is on stdout
    assert [step["state"] for step in envelope["payload"]["steps"]] == ["done", "done", "done"]
    assert envelope["payload"]["applied"] is True


def test_a_source_that_cannot_plan_refuses_the_plan(
    project: Path, make_edge: MakeEdge, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Broken:
        name = "double.broken"

        def plan(self, context: SetupContext) -> list[SetupStep]:
            raise RuntimeError("not built")

        def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
            raise AssertionError("nothing runs")

    monkeypatch.setattr(env_tools, "installed_sources", lambda: (Broken(),))

    result = run(make_edge, ["setup", "--yes"])

    assert result.exit_code == 1
    assert "error setup.source_failed double.broken" in result.stdout
    assert "The setup plan for" in result.stdout  # an incomplete plan is never "nothing to set up"
    assert [entry["status"] for entry in audit_entries(project)] == ["refused"]  # no second call


def test_setup_audit_per_call(project: Path, make_edge: MakeEdge, source: Source) -> None:
    run(make_edge, ["setup", "--yes"])

    entries = audit_entries(project)
    assert [(entry["tool"], entry["status"], entry["finding_codes"]) for entry in entries] == [
        ("env.setup", "ok", []),
        ("env.setup", "ok", []),
    ]


def test_a_refused_apply_leaves_its_own_audit_entry(
    project: Path, make_edge: MakeEdge, source: Source
) -> None:
    run(make_edge, ["setup"])

    assert [(entry["status"], entry["finding_codes"]) for entry in audit_entries(project)] == [
        ("ok", []),
        ("refused", ["setup.consent_missing"]),
    ]


def test_setup_audit_not_written_keeps_the_outcome(
    project: Path, make_edge: MakeEdge, source: Source
) -> None:
    (project / ".benchhand").mkdir()
    (project / ".benchhand" / "logs").write_text("a file where the logs folder goes")

    result = run(make_edge, ["setup", "--yes", "--json"])

    envelope = json.loads(result.stdout)
    assert (result.exit_code, envelope["status"]) == (0, "ok")
    assert [finding["code"] for finding in envelope["findings"]] == [chain_codes.AUDIT_NOT_WRITTEN]
    assert source.ran == ["double.restore", "freecad.download", "double.addons"]


def test_setup_stamp_inputs(
    project: Path, make_edge: MakeEdge, source: Source, user_config_dir: Path
) -> None:
    """The stamp names what the call read: the source double reads no project file, so only the configuration."""
    (user_config_dir / "benchhand.toml").write_text("[audit]\nretention_days = 20\n")

    result = run(make_edge, ["setup", "--yes", "--json"])

    assert result.exit_code == 0, result.output
    inputs = json.loads(result.stdout)["provenance"]["inputs"]
    # the managed files are rendered by code, so no file of the package is read for them
    assert [(item.get("root"), item["path"]) for item in inputs] == [
        (None, "benchhand.toml"),
        ("user-config", "benchhand.toml"),
    ]


def test_a_plan_that_changed_after_review_prints_the_new_plan_and_applies_nothing(
    project: Path, make_edge: MakeEdge, source: Source, tmp_path: Path
) -> None:
    changing = ChangingSource(source)
    before = snapshot(tmp_path)

    result = run_with(make_edge, ["setup", "--yes"], changing)

    assert result.exit_code == 1
    out = result.stdout
    assert "1. Set up double.restore (setup runs this step)" in out  # the plan reviewed
    assert "The plan changed after it was reviewed. The new plan:" in out
    new_plan = out[out.index("The new plan:") :]
    assert "1. Set up double.extra (setup runs this step)" in new_plan
    assert "error setup.plan_changed" in new_plan
    assert out.endswith("refused: The plan changed after it was reviewed, so no step ran.\n")
    assert (source.ran, snapshot(tmp_path)) == ([], before)


def test_with_json_a_changed_plan_is_the_envelopes_payload_and_shown_on_stderr(
    project: Path, make_edge: MakeEdge, source: Source
) -> None:
    result = run_with(make_edge, ["setup", "--yes", "--json"], ChangingSource(source))

    assert result.exit_code == 1
    envelope = json.loads(result.stdout)  # nothing else is on stdout
    assert (envelope["status"], envelope["findings"][0]["code"]) == ("refused", "setup.plan_changed")
    assert [step["id"] for step in envelope["payload"]["steps"]] == ["double.extra"]
    assert envelope["payload"]["applied"] is False
    assert "1. Set up double.extra (setup runs this step)" in result.stderr
    assert source.ran == []


@pytest.mark.parametrize("args", [["setup", "--json"], ["setup", "--yes", "--json"]])
def test_setup_outside_a_project_prints_the_refusal_envelope(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    monkeypatch.chdir(tmp_path)

    result = run(make_edge, args)

    assert result.exit_code == 1
    envelope = json.loads(result.stdout)  # stdout is the one envelope
    assert (envelope["status"], [f["code"] for f in envelope["findings"]]) == (
        "refused",
        ["cli.project_required"],
    )
    assert [(a["tool"], a["needs_user"]) for a in envelope["next_actions"]] == [("env.setup", True)]
    assert result.stderr == ""


def test_env_setup_is_not_reachable_on_the_mcp_or_debug_surface(make_edge: MakeEdge, project: Path) -> None:
    edge = make_edge(["setup"])

    assert "env.setup" in edge.registry.view(Surface.cli)
    assert "env.setup" not in edge.registry.view(Surface.mcp)
    assert "env.setup" not in edge.registry.view(Surface.debug)
    for surface in (Surface.mcp, Surface.debug):
        refused = edge.chain.call("env.setup", b"{}", replace(edge.context(), surface=surface))
        assert [finding.code for finding in refused.findings][0] == "chain.dispatch.admin_refused"


def test_help_and_usage_errors_make_no_call(
    project: Path, make_edge: MakeEdge, source: Source, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    original = Chain.call

    def spy(self: Chain, tool_name: str, raw_arguments: bytes, context: Any) -> Any:
        calls.append(tool_name)
        return original(self, tool_name, raw_arguments, context)

    monkeypatch.setattr(Chain, "call", spy)

    helped = run(make_edge, ["setup", "--help"])
    misused = run(make_edge, ["setup", "--no-such-option"])

    assert (helped.exit_code, misused.exit_code, calls) == (0, 2, [])


def no_solver_sources(tmp_path: Path) -> tuple[StepSource, ...]:
    """The installed sources in their order (``env.setup.installed_sources``), each over a host that is injected: a
    Linux machine with an empty ``PATH`` and no FreeCAD install, so neither gmsh nor ccx is there."""
    machine = MachineHost("linux", "x86_64", tmp_path, {"PATH": ""}, tmp_path / "data")
    return (SolverSource(machine),)


def test_setup_on_a_v8_project_plans_the_solver_step_and_downloads_nothing(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project on the v8 layout, ``fea-beam`` as it ships, is bound and planned: the solver step stays manual and
    planned, so nothing is downloaded or written."""
    project = tmp_path / "fea-beam"
    shutil.copytree(FEA_BEAM, project)
    sources = no_solver_sources(tmp_path)
    monkeypatch.setattr(env_tools, "installed_sources", lambda: sources)
    monkeypatch.chdir(tmp_path)
    before = snapshot(tmp_path)

    result = run(make_edge, ["setup", "--yes", "--json", "--project", str(project)])

    assert result.exit_code == 0, result.output
    envelope = json.loads(result.stdout)
    assert envelope["status"] == "ok"
    steps = envelope["payload"]["steps"]
    assert [(step["id"], step["kind"], step["state"]) for step in steps] == [
        (SOLVER_STEP, "manual", "planned")
    ]
    assert [step.get("downloads", []) for step in steps] == [[]]
    assert snapshot(tmp_path) == before  # no download, and no file written but the audit's


def test_the_stamp_names_the_part_files_the_solver_plan_read(
    project: Path, make_edge: MakeEdge, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whether a part has a ``[[load_case]]`` decides the solver step, so each part file the plan reads is an input
    of the call, stamped with the bytes read (FR-058): adding the load case adds the step and changes the entry. The
    solver source alone plans, so no other step comes and goes."""
    solver = no_solver_sources(tmp_path)[-1]
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (solver,))
    shutil.copytree(FEA_BEAM / "parts", project / "parts")
    part = project / PART
    with_load_case = part.read_text()
    part.write_text(with_load_case[: with_load_case.index("# Fixed at")])

    def stamped() -> tuple[list[str], tuple[Any, str]]:
        result = run(make_edge, ["setup", "--yes", "--json"])
        assert result.exit_code == 0, result.output
        envelope = json.loads(result.stdout)
        [entry] = [item for item in envelope["provenance"]["inputs"] if item["path"] == PART]
        assert entry["sha256"] == hashlib.sha256(part.read_bytes()).hexdigest()
        steps = [step["id"] for step in (envelope["payload"] or {}).get("steps", [])]
        return steps, (entry.get("root"), entry["sha256"])

    steps_without, entry_without = stamped()
    part.write_text(with_load_case)
    steps_with, entry_with = stamped()

    assert (steps_without, steps_with) == ([], [SOLVER_STEP])
    assert entry_without[0] is entry_with[0] is None  # the project root
    assert entry_without != entry_with


@pytest.fixture
def host_without_uv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A ``PATH`` of one empty absolute folder, so no ``uv`` is found, as on a host that never installed it."""
    empty = tmp_path / "bin-without-uv"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))


@pytest.mark.usefixtures("host_without_uv")
def test_setup_without_consent_on_a_host_without_uv_shows_one_manual_uv_install_step(
    project: Path, make_edge: MakeEdge
) -> None:
    """The installed command, over the installed step sources and no double, as bhn-tkym wired it (#1149, P0 2)."""
    result = run(make_edge, ["setup", "--json"])

    assert result.exit_code == 1  # the apply call has no consent, so it is refused
    envelope = json.loads(result.stdout)
    assert (envelope["status"], [finding["code"] for finding in envelope["findings"]]) == (
        "refused",
        ["setup.consent_missing"],
    )
    steps = [step for step in envelope["payload"]["steps"] if step["id"] == env_steps.UV_STEP]
    assert [(step["id"], step["kind"], step["state"]) for step in steps] == [
        ("uv.install", "manual", "planned")
    ]


@pytest.mark.usefixtures("host_without_uv")
def test_the_uv_install_step_gives_installation_guidance(project: Path, make_edge: MakeEdge) -> None:
    result = run(make_edge, ["setup", "--json"])

    [step] = [s for s in json.loads(result.stdout)["payload"]["steps"] if s["id"] == env_steps.UV_STEP]
    assert step["reason"] == (
        "benchhand builds provider environments with uv, and no uv is on PATH: install uv with its official "
        "installer or your system's package manager, then run benchhand setup again."
    )


@pytest.mark.usefixtures("host_without_uv")
def test_setup_on_a_host_without_uv_writes_nothing_and_raises_no_traceback(
    project: Path, make_edge: MakeEdge, tmp_path: Path
) -> None:
    before = snapshot(tmp_path)

    result = run(make_edge, ["setup", "--json"])

    # The plan goes to stderr with --json, and the output holds both streams.
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert "Traceback" not in result.output
    assert snapshot(tmp_path) == before  # not even the managed files of the old layout's storage step


# --- bhn-vlrmb: setup plans and builds the provider environments, through the run's provider host ----------------------

UV_PROGRAM = shutil.which("uv")
CORE_TESTS = CHECKOUT / "packages" / "benchhand-core" / "tests"
PROVIDER_LOCK = "locks/requirements.txt"


def _wheel_support() -> ModuleType:
    """The core tests' wheel helpers, which import nothing of their own package."""
    spec = importlib.util.spec_from_file_location(
        "bhn_setup_wheel_support", CORE_TESTS / "api" / "wheel_support.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def uv_provider(tmp_path: Path, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The user lists one ``uv`` provider, ``beta``, and selects it alone, whose lock pins a wheel the real ``uv``
    reads offline; its lock's text."""
    if UV_PROGRAM is None:
        pytest.skip("needs uv")
    support = _wheel_support()
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    support.make_wheel(wheels, "synthpkg", "1.0")
    for name in [name for name in os.environ if name.startswith("UV_")]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setenv("UV_NO_CONFIG", "1")
    monkeypatch.setenv("UV_CACHE_DIR", str(tmp_path / "uv-cache"))
    monkeypatch.setenv("UV_PYTHON_DOWNLOADS", "never")
    lock = support.lock_for(wheels, "1.0")
    _list_beta(user_config_dir, lock, monkeypatch)
    return lock


def _list_beta(user_config_dir: Path, lock: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The user lists one ``uv`` provider, ``beta``, with the lock ``lock``, and selects it alone."""
    folder = user_config_dir / "beta"
    (folder / "locks").mkdir(parents=True)
    (folder / PROVIDER_LOCK).write_text(lock)
    requires = f"=={sys.version_info.major}.{sys.version_info.minor}.*"
    environment = (
        f'kind = "uv"\nrequires-python = "{requires}"\ndependencies = ["synthpkg"]\n\n[environment.lock]\n'
        f'path = "{PROVIDER_LOCK}"\nsha256 = "{hashlib.sha256(lock.encode()).hexdigest()}"'
    )
    manifest = (
        'name = "beta"\nversion = "1.0.0"\nkinds = ["solver"]\ncommand = ["python", "provider.py"]\n\n'
        '[protocol]\nmin = 1\nmax = 1\n\n[[hooks]]\nkind = "solver"\nid = "solve"\n\n'
        f"[environment]\n{environment}\n\n[needs]\nfreecad = false\nchromium = false\nnetwork = false\n"
    )
    (folder / "benchhand-provider.toml").write_text(manifest)
    (user_config_dir / "benchhand.toml").write_text(
        '[providers]\nmanifests = ["beta/benchhand-provider.toml"]\nselect = ["beta"]\n'
    )
    monkeypatch.setattr(env_tools, "installed_sources", tuple)  # the provider step alone


def test_setup_plans_a_step_for_a_provider_environment_and_its_apply_builds_it_and_stamps_its_inputs(
    project: Path, make_edge: MakeEdge, uv_provider: str
) -> None:
    """Before bhn-vlrmb setup planned no provider environment and said there was nothing to set up, while the
    doctor's fix sent the user to it. The plan now holds one automatic step for the runnable ``uv`` provider whose
    environment isn't built, and builds nothing; the apply builds it through the run's provider host, and the stamp
    names the provider's manifest and lock, which the warm-up opened through the call's report (FR-058)."""
    assert UV_PROGRAM is not None
    envs = cache_root({}) / "envs"

    def setup(args: list[str]) -> Result:
        return CliRunner().invoke(cli_app, args, obj=make_edge(args, uv=UV_PROGRAM, provider_dirs=()))

    preview = setup(["setup", "--json"])
    planned = json.loads(preview.stdout)
    assert [(step["id"], step["kind"], step["state"]) for step in planned["payload"]["steps"]] == [
        ("provider.environment.beta", "automatic", "planned")
    ]
    assert not envs.exists()  # the plan builds nothing

    applied = setup(["setup", "--yes", "--json"])

    envelope = json.loads(applied.stdout)
    assert applied.exit_code == 0, applied.output
    assert [(step["id"], step["state"]) for step in envelope["payload"]["steps"]] == [
        ("provider.environment.beta", "done")
    ]
    assert len(list(envs.glob("*/benchhand-environment.json"))) == 1
    inputs = {
        (item.get("root"), item["path"]): item.get("sha256") for item in envelope["provenance"]["inputs"]
    }
    assert (
        inputs[("user-config", f"beta/{PROVIDER_LOCK}")] == hashlib.sha256(uv_provider.encode()).hexdigest()
    )
    assert ("user-config", "beta/benchhand-provider.toml") in inputs


def _environment_check(result: Result, name: str = "beta") -> dict[str, Any]:
    envelope = json.loads(result.stdout)
    [check] = [each for each in envelope["payload"]["checks"] if each["id"] == f"provider.environment.{name}"]
    return check


WARM_FIX = "Run benchhand doctor --warm, which builds or checks the environment of beta."


def test_a_plain_doctor_after_a_warm_up_in_another_process_reads_the_environment_built_and_passes(
    project: Path, make_edge: MakeEdge, uv_provider: str
) -> None:
    """Bead bhn-kv5q6: a warm-up in one process built the environment, and a plain ``doctor`` in a new one read it
    ``unknown`` (bhn-z49g3), so its verdict was unknown. The builder now records the provider's key, and a plain doctor
    reads that record: built, as of when, with no resolution or build. A locked provider passes; the warm-up built
    nothing the plain doctor then rebuilt."""
    assert UV_PROGRAM is not None
    envs = cache_root({}) / "envs"

    def command(args: list[str]) -> Result:
        return CliRunner().invoke(cli_app, args, obj=make_edge(args, uv=UV_PROGRAM, provider_dirs=()))

    warmed = command(["doctor", "--warm"])
    assert "  beta: finished, ready\n" in warmed.stdout, warmed.output
    [marker] = envs.glob("*/benchhand-environment.json")
    built = marker.read_bytes(), marker.stat().st_mtime_ns

    plain = command(["doctor", "--json"])

    check = _environment_check(plain)
    facts = {fact["name"]: fact["value"] for fact in check["facts"]}
    assert (check["status"], check["required"], facts["recorded"]) == ("pass", True, "built")
    assert check["reason"] == f"Built as of {facts['built_at']}."
    assert "ready" not in check["reason"]
    blocking = {
        each["subject"] for each in json.loads(plain.stdout)["findings"] if each["severity"] == "error"
    }
    assert not {each for each in blocking if each.startswith("provider.environment.")}, blocking
    payload = json.loads(plain.stdout)["payload"]
    failing = {
        each["id"] for each in payload["checks"] if each["required"] and each["status"] in ("fail", "unknown")
    }
    # the verdict fails on the fixture's own checks only, never on the environment the receipt credits
    assert (payload["status"], sorted(failing)) == ("fail", ["provider.manifests", "uv"])
    assert [
        (each.read_bytes(), each.stat().st_mtime_ns) for each in envs.glob("*/benchhand-environment.json")
    ] == [built]  # read, not built again

    args = ["doctor", "--json"]
    without_uv = CliRunner().invoke(cli_app, args, obj=make_edge(args, provider_dirs=()))
    check = _environment_check(without_uv)  # review of PR #1862: the store is read whether or not uv is found
    assert (check["status"], check["reason"]) == ("pass", f"Built as of {facts['built_at']}.")


def test_a_plain_doctor_with_no_warm_up_reads_the_environment_not_built(
    project: Path, make_edge: MakeEdge, uv_provider: str
) -> None:
    """Bead bhn-kv5q6: with no warm-up or build at all the store records nothing, so the environment is not built:
    a failed check with the one-sentence fix that names the warm-up, not an unknown."""
    assert UV_PROGRAM is not None
    args = ["doctor", "--json"]
    plain = CliRunner().invoke(cli_app, args, obj=make_edge(args, uv=UV_PROGRAM, provider_dirs=()))

    check = _environment_check(plain)
    assert (check["status"], check["fix"]) == ("fail", WARM_FIX)
    assert check["reason"] == "The environment store holds no finished environment of the provider."
    assert (json.loads(plain.stdout)["payload"]["status"], plain.exit_code) == ("fail", 1)
    assert not (cache_root({}) / "envs").exists()  # the plain doctor built nothing


def test_a_plain_doctor_reads_the_environment_unknown_with_the_reason_when_the_store_cant_be_read(
    project: Path, make_edge: MakeEdge, uv_provider: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bead bhn-kv5q6: unknown only when the store can't be read, and then with why and no path. The access error
    is made at the read boundary; the warm-to-cold path is the test above."""
    assert UV_PROGRAM is not None

    def denied(*_: object) -> bytes:
        raise PermissionError(errno.EACCES, "Permission denied", str(cache_root({}) / RECORDS_FOLDER))

    monkeypatch.setattr(record_module, "read_file_at", denied)
    (cache_root({}) / RECORDS_FOLDER).mkdir(parents=True)
    args = ["doctor", "--json"]
    plain = CliRunner().invoke(cli_app, args, obj=make_edge(args, uv=UV_PROGRAM, provider_dirs=()))

    check = _environment_check(plain)
    assert (check["status"], check["fix"]) == ("unknown", WARM_FIX)
    assert check["reason"] == (
        "The environment store can't be read (the provider's record can't be read: Permission denied), so whether "
        "the environment is built is unknown."
    )
    assert str(cache_root({})) not in plain.stdout


@pytest.mark.parametrize("damage", ["removed", "dangling"])
def test_a_plain_doctor_fails_an_environment_whose_interpreter_is_gone_and_repairs_nothing(
    project: Path, make_edge: MakeEdge, uv_provider: str, damage: str
) -> None:
    """Review of PR #1862 (P1): a partial cache cleanup removed ``bin/python`` or left its link dangling, the marker
    and the receipt survived, and a plain doctor said "Built as of" though a launch refuses. It now fails the
    required check, and so the verdict, and writes nothing: the interpreter stays gone and the receipt unchanged."""
    assert UV_PROGRAM is not None

    def command(args: list[str]) -> Result:
        return CliRunner().invoke(cli_app, args, obj=make_edge(args, uv=UV_PROGRAM, provider_dirs=()))

    assert "  beta: finished, ready\n" in command(["doctor", "--warm"]).stdout
    [marker] = (cache_root({}) / "envs").glob("*/benchhand-environment.json")
    python = marker.parent / "bin" / "python"
    python.unlink()
    if damage == "dangling":
        python.symlink_to(marker.parent / "gone")
    receipt = cache_root({}) / RECORDS_FOLDER / "beta.json"
    kept = receipt.read_bytes(), receipt.stat().st_mtime_ns

    plain = command(["doctor", "--json"])

    check = _environment_check(plain)
    assert (check["status"], check["required"], check["fix"]) == ("fail", True, WARM_FIX)
    assert check["reason"] == (
        "The environment store holds no environment of the provider that a launch can use: the environment has no "
        "bin/python."
    )
    assert (json.loads(plain.stdout)["payload"]["status"], plain.exit_code) == ("fail", 1)
    assert not python.exists()
    assert (receipt.read_bytes(), receipt.stat().st_mtime_ns) == kept


@pytest.fixture
def unlocked_provider(
    tmp_path: Path, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Callable[[str], None], dict[str, str]]:
    """The user lists one ``uv`` provider, ``beta``, with no lock, whose wheel of ``synthpkg`` 1.0 a simple index of
    the test's own gives ``uv`` offline. It returns a function that adds a newer wheel to that index, and the host
    environment that makes ``uv`` use it."""
    if UV_PROGRAM is None:
        pytest.skip("needs uv")
    support = _wheel_support()
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    support.make_wheel(wheels, "synthpkg", "1.0")
    for name in [name for name in os.environ if name.startswith("UV_")]:
        monkeypatch.delenv(name)
    environ = {
        "UV_OFFLINE": "1",
        "UV_NO_CONFIG": "1",
        "UV_CACHE_DIR": str(tmp_path / "uv-cache"),
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_DEFAULT_INDEX": support.simple_index(wheels, tmp_path / "index"),
    }
    folder = user_config_dir / "beta"
    folder.mkdir(parents=True)
    requires = f"=={sys.version_info.major}.{sys.version_info.minor}.*"
    (folder / "benchhand-provider.toml").write_text(
        'name = "beta"\nversion = "1.0.0"\nkinds = ["solver"]\ncommand = ["python", "provider.py"]\n\n'
        '[protocol]\nmin = 1\nmax = 1\n\n[[hooks]]\nkind = "solver"\nid = "solve"\n\n'
        f'[environment]\nkind = "uv"\nrequires-python = "{requires}"\ndependencies = ["synthpkg"]\n\n'
        "[needs]\nfreecad = false\nchromium = false\nnetwork = false\n"
    )
    (user_config_dir / "benchhand.toml").write_text(
        '[providers]\nmanifests = ["beta/benchhand-provider.toml"]\nselect = ["beta"]\n'
    )
    monkeypatch.setattr(env_tools, "installed_sources", tuple)  # the provider step alone

    def publish(version: str) -> None:
        support.make_wheel(wheels, "synthpkg", version)
        support.simple_index(wheels, tmp_path / "index")

    return publish, environ


def test_doctor_warm_builds_a_second_environment_when_an_unlocked_provider_resolves_a_newer_wheel(
    project: Path, make_edge: MakeEdge, unlocked_provider: tuple[Callable[[str], None], dict[str, str]]
) -> None:
    """PR #1681 review, P0: the warm-up resolves the provider's key before it looks at the cache, so it reuses an
    environment only for the same key. An unlocked provider that now resolves a newer wheel has a new key, and the
    warm-up builds a second environment beside the first, which the setup hint and the doctor's fix must allow. The
    doctor report ``--warm --json`` prints on stdout is the one from before the warm-up, still ``unknown``; each
    environment's final state is a separate line, on stderr."""
    assert UV_PROGRAM is not None
    publish, uv_environ = unlocked_provider
    envs = cache_root({}) / "envs"

    def command(args: list[str]) -> Result:
        edge = make_edge(args, uv=UV_PROGRAM, provider_dirs=(), environ=uv_environ)
        return CliRunner().invoke(cli_app, args, obj=edge)

    applied = command(["setup", "--yes"])
    assert applied.exit_code == 0, applied.output
    assert "builds a new one when the key changed" in applied.stdout
    [first] = envs.glob("*/benchhand-environment.json")
    publish("2.0")

    warmed = command(["doctor", "--warm", "--json"])

    check = _environment_check(warmed)  # stdout is the one doctor envelope, from before the warm-up
    facts = {fact["name"]: fact["value"] for fact in check["facts"]}
    assert (check["status"], facts["recorded"]) == (
        "pass",
        "built",
    )  # the record of setup's build, in another host
    assert check["reason"] == (
        f"Built as of {facts['built_at']}. The provider has no lock, so benchhand doctor --warm checks for a newer "
        "wheel."
    )
    assert "  beta: finished, ready\n" in warmed.stderr
    assert len(list(envs.glob("*/benchhand-environment.json"))) == 2
    assert first.exists()


@pytest.mark.parametrize("edge_environ", [{"BENCHHAND_CACHE_DIR": "relative"}])
def test_setup_with_a_cache_folder_that_names_no_cache_fails_with_the_caches_finding_not_nothing_to_set_up(
    project: Path, make_edge: MakeEdge, uv_provider: str
) -> None:
    """With uv present, a relative BENCHHAND_CACHE_DIR leaves the host no builder. Setup can't build the selected
    provider's environment then, so it fails with the cache's own finding rather than plan nothing and exit
    successfully (PR #1572 review, P0)."""
    assert UV_PROGRAM is not None
    for args in (["setup", "--json"], ["setup", "--yes", "--json"]):
        result = CliRunner().invoke(cli_app, args, obj=make_edge(args, uv=UV_PROGRAM, provider_dirs=()))
        envelope = json.loads(result.stdout)
        assert result.exit_code != 0, result.output
        assert envelope["status"] == "refused"
        assert [finding["code"] for finding in envelope["findings"]] == ["cache.dir_not_absolute"]
        assert not Path("relative").exists()


@pytest.mark.parametrize(
    ("edge_environ", "expected"),
    [
        ({}, "https://pypi.org/simple"),
        ({"UV_INDEX_URL": "https://user:s3cret@mirror.test/simple"}, "https://mirror.test/simple"),
    ],
    ids=["pypi", "mirror"],
)
def test_the_edges_environment_builder_keys_an_index_less_lock_by_the_index_uv_is_configured_with(
    project: Path, make_edge: MakeEdge, uv_provider: str, expected: str
) -> None:
    """PR #1572 review, P1: the builder keyed a lock with no index as PyPI's whatever mirror uv was set to."""
    assert UV_PROGRAM is not None
    edge = make_edge(["setup"], uv=UV_PROGRAM, provider_dirs=())
    assert edge.providers is not None
    builder = edge.providers._builder  # noqa: SLF001 - the one object the edge wires from the host's environment
    assert builder is not None
    assert builder.default_index == expected


@pytest.mark.usefixtures("project")
@pytest.mark.parametrize("edit", ["edited", "removed"])
def test_setup_with_real_uv_never_credits_a_build_whose_lock_changed_during_it_and_plans_it_again(
    make_edge: MakeEdge,
    uv_provider: str,
    user_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    edit: str,
) -> None:
    """PR #1572 delta review, P2: the lock-race regression ran on a fake uv with a lock the warmer was handed. Here
    the production path, ``env.setup`` over the run's provider host, builds with the real uv from the bytes it
    opened, then the user changes the lock: the step fails, and the next preview plans the build again."""
    assert UV_PROGRAM is not None
    lock = user_config_dir / "beta" / PROVIDER_LOCK
    warm_provider = env_tools.warm_provider

    def warm_then_change(*args: Any, **kwargs: Any) -> Callable[[str, float], bool]:
        warm = warm_provider(*args, **kwargs)

        def changed(name: str, wait_s: float) -> bool:
            ended = warm(name, wait_s)
            lock.write_text(uv_provider + "# edited\n") if edit == "edited" else lock.unlink()
            return ended

        return changed

    def setup(args: list[str]) -> Result:
        return CliRunner().invoke(cli_app, args, obj=make_edge(args, uv=UV_PROGRAM, provider_dirs=()))

    monkeypatch.setattr(env_tools, "warm_provider", warm_then_change)
    applied = setup(["setup", "--yes", "--json"])
    monkeypatch.setattr(env_tools, "warm_provider", warm_provider)

    envelope = json.loads(applied.stdout)
    assert applied.exit_code != 0, applied.output
    assert [(step["id"], step["state"]) for step in envelope["payload"]["steps"]] == [
        ("provider.environment.beta", "failed")
    ]
    built = list((cache_root({}) / "envs").glob("*/benchhand-environment.json"))
    assert len(built) == 1  # the opened bytes built
    again = json.loads(setup(["setup", "--json"]).stdout)
    assert [(step["id"], step["state"]) for step in again["payload"]["steps"]] == [
        ("provider.environment.beta", "planned")
    ]


@dataclass(frozen=True)
class Indexes:
    """Two loopback simple indexes: ``full`` holds ``synthpkg`` 1.0, the only pin of beta's lock, ``empty`` holds
    nothing; each by its URL, ending in ``/``."""

    full: str
    empty: str


@pytest.fixture
def indexes(
    tmp_path: Path, uv_provider: str, user_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Indexes]:
    """beta's lock names no index and pins ``synthpkg`` 1.0 by its sha256; the wheel is on the ``full`` index only.
    uv may reach the loopback indexes, so it isn't offline."""
    support = _wheel_support()
    monkeypatch.delenv("UV_OFFLINE")
    lock = f"synthpkg==1.0 --hash=sha256:{support.wheel_sha(tmp_path / 'wheels', '1.0')}\n"
    shutil.rmtree(user_config_dir / "beta")
    _list_beta(user_config_dir, lock, monkeypatch)
    support.served_index(tmp_path / "wheels", tmp_path / "full")
    support.served_index(tmp_path / "no-wheels", tmp_path / "empty")
    with support.served_folder(tmp_path / "full") as full, support.served_folder(tmp_path / "empty") as empty:
        yield Indexes(f"{full}/", f"{empty}/")


def _setup_under(
    make_edge: MakeEdge, environ: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    """``benchhand setup --yes --json`` with ``environ`` as the host's environment and in the server's own, as a
    user's shell gives both: its envelope."""
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    args = ["setup", "--yes", "--json"]
    result = CliRunner().invoke(
        cli_app, args, obj=make_edge(args, uv=UV_PROGRAM, provider_dirs=(), environ=environ)
    )
    return json.loads(result.stdout)


def _steps(envelope: dict[str, Any]) -> list[tuple[str, str]]:
    return [(step["id"], step["state"]) for step in envelope["payload"]["steps"]]


@pytest.mark.enable_socket  # two loopback indexes
@pytest.mark.usefixtures("project")
@pytest.mark.parametrize("switch", ["UV_INDEX", "UV_EXTRA_INDEX_URL", "uv.toml"])
def test_setup_never_credits_an_index_less_environment_once_uv_is_given_another_source(
    make_edge: MakeEdge, indexes: Indexes, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, switch: str
) -> None:
    """PR #1581 review, P0: the key of a lock with no index named the configured default, but uv also took the
    sources of ``UV_INDEX``, ``UV_EXTRA_INDEX_URL`` and its settings files, so a cached environment was reused
    under a source its key didn't name. Built from index A, the one source, then given index B as well: setup
    fails with the setting's refusal, and nothing is built or reused."""
    assert UV_PROGRAM is not None
    environ = {"UV_DEFAULT_INDEX": indexes.full}
    built = _setup_under(make_edge, environ, monkeypatch)
    assert _steps(built) == [("provider.environment.beta", "done")]
    markers = sorted((cache_root({}) / "envs").glob("*/benchhand-environment.json"))
    assert len(markers) == 1
    if switch == "uv.toml":
        config = tmp_path / "xdg" / "uv" / "uv.toml"
        config.parent.mkdir(parents=True)
        config.write_text(f'[[index]]\nurl = "{indexes.empty}"\n', encoding="utf-8")
        environ["XDG_CONFIG_HOME"] = str(tmp_path / "xdg")
        monkeypatch.delenv("UV_NO_CONFIG")  # uv reads the user's settings again
        named = f"Remove index from {config}"
    else:
        environ[switch] = indexes.empty
        named = f"Unset {switch}"
    again = _setup_under(make_edge, environ, monkeypatch)
    assert _steps(again) == [("provider.environment.beta", "failed")]
    assert sorted((cache_root({}) / "envs").glob("*/benchhand-environment.json")) == markers
    [step] = again["payload"]["steps"]
    assert step["fix"].startswith(named), step["fix"]


@pytest.mark.enable_socket  # two loopback indexes
@pytest.mark.usefixtures("project")
def test_setup_refuses_a_default_index_whose_backslash_names_another_host_and_reuses_no_environment(
    make_edge: MakeEdge, indexes: Indexes, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1581 review, P0: ``http://A\\x@B/`` addresses A to a URL parser that reads the backslash as a path
    separator, and the user-name regex cut it to ``http://B/``, the key of an environment built from B. Setup now
    refuses the ambiguous URL rather than reuse B's environment for it."""
    assert UV_PROGRAM is not None
    environ = {"UV_DEFAULT_INDEX": indexes.full}
    assert _steps(_setup_under(make_edge, environ, monkeypatch)) == [("provider.environment.beta", "done")]
    markers = sorted((cache_root({}) / "envs").glob("*/benchhand-environment.json"))
    empty, full = (urlsplit(url).netloc for url in (indexes.empty, indexes.full))
    environ["UV_DEFAULT_INDEX"] = f"http://{empty}\\x@{full}/"
    again = _setup_under(make_edge, environ, monkeypatch)
    assert _steps(again) == [("provider.environment.beta", "failed")]
    assert sorted((cache_root({}) / "envs").glob("*/benchhand-environment.json")) == markers
    [step] = again["payload"]["steps"]
    assert step["fix"].startswith("Set UV_DEFAULT_INDEX to an http, https or file URL"), step["fix"]
    assert empty not in json.dumps(again)  # no refusal quotes the URL
