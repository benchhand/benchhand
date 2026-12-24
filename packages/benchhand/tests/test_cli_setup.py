# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand setup [--yes]``, the two-call consent protocol over ``env.setup`` (spec 009, FR-032, FR-033, FR-055,
FR-058, FR-059; research R8; critique C6; bead bhn-wqqi). Every case runs the command through Typer and the chain.

The plan comes from step sources. Most cases give the body a source double, whose automatic steps write a marker
file under ``effects`` when they run and whose FreeCAD download counts the bytes it fetched, so a snapshot of the
files and the byte count show that a call without consent has no setup effect. Some cases run the real sources:
spec 003's storage source on a project of the old layout, and the solver source, with a host that has neither
solver, on the v8 ``fea-beam`` fixture and on the parts it plans from."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
import yaml
from benchhand.cli import setup as setup_cli
from benchhand.cli.app import app as cli_app
from benchhand.cli.edge import Edge
from benchhand_contracts.models.env.setup_schema import SetupStep
from benchhand_core.env import setup_tool as env_tools
from benchhand_core.env import steps as env_steps
from benchhand_core.env.freecad_download import FreecadDownloadSource
from benchhand_core.env.setup import FREECAD_DOWNLOAD_STEP, SetupContext, StepDone, StepOutcome, StepSource
from benchhand_core.env.solvers import SOLVER_STEP, SolverSource
from benchhand_core.env.steps import MANAGED_FILES_STEP, StorageSource, SystemLibrariesSource
from benchhand_core.freecad.host import Host as MachineHost
from benchhand_core.middleware import Chain, Surface
from benchhand_core.middleware import findings as chain_codes
from benchhand_core.middleware.audit import AUDIT_PATH
from typer.testing import CliRunner, Result

MakeEdge = Callable[..., Edge]
PRODUCT = Path(__file__).resolve().parents[3] / (
    "packages/benchhand-contracts/src/benchhand_contracts/examples/record/product.examples.json"
)
FREECAD_BYTES = 812_646_400
RETRY = "benchhand setup --yes"
FEA_BEAM = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "fea-beam"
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
    """A project with a valid product record and a project ``benchhand.toml``, the working directory of the run."""
    root = tmp_path / "project"
    (root / "design").mkdir(parents=True)
    cases: Any = json.loads(PRODUCT.read_text())["cases"]
    product: dict[str, Any] = cases[0]["valid"][0]
    product.pop("storage", None)
    (root / "design" / "product.yaml").write_text(yaml.safe_dump(product, sort_keys=False))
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
    assert RETRY in envelope["findings"][0]["action"]
    [action] = envelope["next_actions"]
    assert (action["tool"], action["needs_user"], RETRY in action["reason"]) == ("env.setup", True, True)
    assert (source.ran, source.downloaded_bytes, snapshot(tmp_path)) == ([], 0, before)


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
    assert f"  fix: Run {RETRY}, or answer yes at its prompt." in result.stdout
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


def test_the_stamp_names_the_product_bytes_the_real_storage_source_planned_from(
    project: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ordinary edit of ``design/product.yaml`` lands in each call just before the plan reads the record: the
    stamp of every call must name the bytes that plan read, not an earlier read's."""
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (StorageSource(),))
    product = project / "design" / "product.yaml"
    settled = env_steps.settled_transaction_state
    edits: list[str] = []

    def edited_then_settled(root: Path) -> Any:
        edits.append(f"# edit {len(edits) + 1}\n")
        product.write_text(product.read_text() + edits[-1])
        return settled(root)

    monkeypatch.setattr(env_steps, "settled_transaction_state", edited_then_settled)

    result = run(make_edge, ["setup", "--yes", "--json"])

    assert result.exit_code == 0, result.output
    assert len(edits) == 2  # one plan for each call
    inputs = json.loads(result.stdout)["provenance"]["inputs"]
    [stamped] = [item for item in inputs if item["path"] == "design/product.yaml"]
    assert (stamped.get("root"), stamped["sha256"]) == (
        None,
        hashlib.sha256(product.read_bytes()).hexdigest(),
    )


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


def test_the_real_storage_source_restores_the_managed_files(
    project: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (StorageSource(),))
    assert not (project / ".benchhand" / ".gitignore").exists()

    result = run(make_edge, ["setup", "--yes", "--json"])

    assert result.exit_code == 0, result.output
    steps = json.loads(result.stdout)["payload"]["steps"]
    assert [(step["id"], step["state"]) for step in steps] == [(MANAGED_FILES_STEP, "done")]
    assert (project / ".benchhand" / ".gitignore").read_text().startswith("# Managed by benchhand")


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
    Linux machine with an empty ``PATH`` and no FreeCAD install, so neither gmsh nor ccx is there, and the system
    libraries' probe off, so no step of this machine's own runs."""
    machine = MachineHost("linux", "x86_64", tmp_path, {"PATH": ""}, tmp_path / "data")
    return (StorageSource(), SystemLibrariesSource(dict, linux=False), SolverSource(machine))


def test_setup_on_a_v8_project_plans_the_solver_step_and_downloads_nothing(
    tmp_path: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A project on the v8 layout, ``fea-beam`` as it ships with no ``design/``, is bound and planned: the storage
    source, whose steps are the old layout's, plans none and never fails on the product record it has none of, and
    the solver step stays manual and planned, so nothing is downloaded or written."""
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


def test_the_stamp_names_the_managed_files_the_storage_plan_compared(
    project: Path, make_edge: MakeEdge, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whether a managed file matches its content decides the managed-files step, so each one the plan read for that
    comparison is an input of the call, stamped with the bytes it read (FR-058)."""
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (StorageSource(),))
    gitignore = project / ".benchhand" / ".gitignore"
    gitignore.parent.mkdir()
    gitignore.write_bytes(b"an edited managed file\n")
    read = hashlib.sha256(gitignore.read_bytes()).hexdigest()

    result = run(make_edge, ["setup", "--yes", "--json"])

    assert result.exit_code == 0, result.output
    inputs = json.loads(result.stdout)["provenance"]["inputs"]
    assert [
        (item.get("root"), item["sha256"]) for item in inputs if item["path"] == ".benchhand/.gitignore"
    ] == [(None, read)]
    assert gitignore.read_bytes().startswith(b"# Managed by benchhand")  # the step restored it after the read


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
