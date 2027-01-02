# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CLI-wide checks of spec 009 (bead bhn-mol-rk7c.3; plan B10; task review T11 and T12; critique C6). Each runs
over the commands of the mounted app: the Click tree of the app that ``main`` dispatches on, with the read-only and
the provider subcommands a run mounts (``_mounted_app``). Each command's cases come from that tree, so a command
that lands, an alias or a runtime mount included, is checked at once. ``ROWS`` holds only what a command needs and
what it should do: the arguments it requires, the tool it calls and the effects it has. A mounted command with no
row fails its cases, and names the command.

- ``test_admin_audit_matrix``: each admin command leaves one audit entry for each call it chains, at the place its
  binding gives (FR-070), and the chain's ``chain.audit.not_written`` finding with the outcome unchanged when the
  log can't be written. Help, a usage error and an edge failure before dispatch make no call and leave no entry.
- ``test_write_allowlist``: each command run on a snapshot of the whole scratch world and the home folder writes only
  what FR-002 allows it, and exits with the code its row gives.
- ``test_fix_inventory``: each scenario's command emits a fix, every finding code it emits is declared in the
  catalogue of codes, none of its fixes names mise (FR-010, FR-012, SC-001), and each command a fix says to run is one
  the mounted app accepts. No list of fixes is kept here. ``test_doctor_fixes_follow_the_registry`` judges a doctor
  scenario's report by the check sources and the providers the same call registered, and by one run on a healthy host
  that has a stub of every program the doctor probes: each check once, a fix on no check that passes and on each that
  warns, fails or is unknown, the checks that fire the healthy host's plus those the scenario's condition creates, one
  finding for each check that fires, and each fix naming its own subject. A new check or provider needs no edit; a
  check that goes missing, a finding that is dropped, or a fix that moves to another subject, fails.
  ``test_help`` checks each command's declared help.
- ``test_flag_definitions``: one typed definition per flag (FR-016), and no setting has an option or an environment
  variable of its own (FR-061): a variable such as ``BENCHHAND_MAX_ARGUMENTS_BYTES`` leaves the effective value of a
  limit and of the provider selection as it was.

Not covered yet, each by the commands FR-001 lists but the app doesn't mount: ``policy get`` and ``policy set``. ``provider trust`` is removed (ADR-0026, cut 6.2)."""

from __future__ import annotations

import contextlib
import fnmatch
import io
import json
import os
import re
import shlex
import shutil
import stat
import tempfile
import typing
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import typer
import typer.main
from benchhand import flags
from benchhand.cli import edge as edge_module
from benchhand.cli import main
from benchhand.cli.edge import Host
from benchhand.cli.output import EDGE_FAILED
from benchhand.server import serve as serve_module
from benchhand_contracts import Envelope
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.env.setup_schema import SetupStep
from benchhand_contracts.models.store.gc_schema import GcCollected
from benchhand_core import codes as finding_codes
from benchhand_core.cel import compile as celcompile
from benchhand_core.config.limits import REGISTRY
from benchhand_core.env import setup_tool as env_tools
from benchhand_core.env import tools as doctor_tools
from benchhand_core.env.checks import _NO_FIX as CONFIG_FIX_FALLBACK
from benchhand_core.env.checks import VIEWER_FIX, CheckSource, ConfigCheck, ViewerCheck, provider_id_segments
from benchhand_core.env.providers import (
    ProviderEnvironmentCheck,
    ProviderManifestCheck,
)
from benchhand_core.env.setup import CONSENT_MISSING, SetupContext, StepDone, StepOutcome
from benchhand_core.freecad import host as freecad_host
from benchhand_core.freecad import versions as freecad_versions
from benchhand_core.middleware import Chain
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.preview import host as preview_host
from benchhand_core.project.open import Opened, open_project
from pydantic import BaseModel
from repo_support import CHECKOUT
from task_support import tool_caches, uv_python_dir
from typer._click.core import Command
from typer._click.exceptions import UsageError

pytestmark = pytest.mark.eval_smoke

Words = tuple[str, ...]

REPO_ROOT = CHECKOUT
DISPATCH = REPO_ROOT / "tests" / "fixtures" / "cel" / "stale" / "dispatch.cel.toml"
PRODUCT = REPO_ROOT / (
    "packages/benchhand-contracts/src/benchhand_contracts/examples/record/product.examples.json"
)
AUDIT_AT = {
    "project": "project/.benchhand/logs/audit/*.jsonl",
    "user": "state/benchhand/logs/audit/*.jsonl",
}
"""Where the chain writes the audit entry of a call, relative to a world's folder: in the project's folder for a call
that is bound to a project, else in the user's state folder (spec 011, FR-045)."""
NOT_WRITTEN = "chain.audit.not_written"
LEAVES_OK = (0, "ok")
"""The exit code and the envelope status of every admin command the matrix runs."""
PLATFORM_FOLDERS = {"XDG_CONFIG_HOME": "config", "XDG_STATE_HOME": "state", "XDG_CACHE_HOME": "cache"}
"""The platform folders of a world, and the folder of the world each one is."""


# --- the commands, found from the mounted app -----------------------------------------------------------------------


def _point_at(patch: pytest.MonkeyPatch, root: Path) -> None:
    """Direct the platform folders of the run into ``root``, so nothing of the real user's is read or written."""
    for name, folder in PLATFORM_FOLDERS.items():
        patch.setenv(name, str(root / folder))


def _mounted_app() -> typer.Typer:
    """The app ``main`` dispatches on, as a run in a project mounts it: the app of the dispatch call itself, which
    holds the read-only subcommands of the built registry and the subcommands of the providers the host found. The
    command runs nowhere: the call of the app is recorded, not made."""
    dispatched: list[typer.Typer] = []
    with tempfile.TemporaryDirectory() as scratch, pytest.MonkeyPatch.context() as patch:
        root = Path(scratch)
        _point_at(patch, root)
        patch.setenv("HOME", str(root / "home"))
        project = root / "project"
        project.mkdir()
        assert isinstance(open_project(project, init=True), Opened)
        patch.chdir(project)
        patch.setattr(typer.Typer, "__call__", lambda self, *_args, **_kwargs: dispatched.append(self))
        main(["config", "list"])
    return dispatched[-1]


def _leaves(root: Command) -> dict[Words, Command]:
    """Every leaf command of a Click tree by its words, such as ``("config", "get")``, an alias under its own name."""
    found: dict[Words, Command] = {}

    def walk(command: Command, path: Words) -> None:
        children = getattr(command, "commands", None)
        if not children:
            found[path] = command
            return
        for name, child in children.items():
            walk(child, (*path, name))

    walk(root, ())
    return found


LEAVES = _leaves(typer.main.get_command(_mounted_app()))
"""The leaf commands of the mounted app. The cases below are one for each."""


class Row(NamedTuple):
    """What a command needs and what it should do on a project of its layout."""

    args: tuple[str, ...] = ()
    """The arguments the command can't run without. ``{project}`` is the world's project folder."""
    tool: str | None = None
    """The tool the command chains, or ``None`` when it chains none."""
    calls: int = 1
    """How many calls to ``tool`` one run makes."""
    code: int = 0
    """The exit code of the run."""
    audit: str | None = "user"
    """Where the audit entry of each call goes, a key of ``AUDIT_AT``, or ``None`` for a command that chains no call."""
    writes: tuple[str, ...] = ()
    """The files, besides the audit entries, FR-002 lets the run write (patterns relative to the world's folder)."""
    must: tuple[str, ...] = ()
    """The files the run must write, which proves the snapshot sees a write."""
    layout: str = "v8"
    celcheck: bool = False
    """Whether the command needs the compile tool."""
    one_step: bool = False
    """Whether ``setup`` runs a source with one step that writes nothing."""
    stdin: bool = False
    """Whether the command serves a client that sends nothing."""
    interrupted: bool = False
    """Whether the command serves until Ctrl-C, which the run gives it as soon as it serves."""
    uv_cache: bool = False
    """Whether the command builds an environment with uv, whose cache the run keeps on the host's."""
    no_uv: bool = False
    """Whether the run has no ``uv`` on its ``PATH``: a command that would build a heavy environment (a CAD kernel, an
    optimiser) stops at the missing tool with the host's own error, and builds nothing. The provider's own tests run
    the probe in the real environment."""


USER_FILE = "config/benchhand/benchhand.toml"
PROJECT_FILE = "project/benchhand.toml"
PROJECT_MCP = "project/.mcp.json"
"""Claude Code's registration for a project: the file ``install`` writes at the project's root."""
CLAUDE_USER_FILE = "home/.claude.json"
"""Claude Code's user registration, in the home folder (the world's ``CLAUDE_CONFIG_DIR`` is unset)."""
PROJECT_SKILL = "project/.claude/skills/benchhand/SKILL.md"
"""The bootstrap skill a Claude Code install writes beside the project's registration."""
CLAUDE_USER_SKILL = "home/.claude/skills/benchhand/SKILL.md"
"""The bootstrap skill a Claude Code ``--user`` install writes in the user's skills folder."""
DESKTOP_FILE = "home/*claude_desktop_config.json"
"""Claude Desktop's registration, in the home folder, where the platform puts it (a folder of ``Claude``)."""
ROWS: dict[Words, tuple[Row, ...]] = {
    # `setup` with a consent runs the steps of its source, here one that writes nothing. Without a consent it changes
    # nothing and is refused, which is its outcome (exit 1, `setup.consent_missing`), not a failure to run.
    ("setup",): (
        Row(("--yes",), "env.setup", calls=2, audit="project", one_step=True),
        Row(tool="env.setup", code=1, audit="project"),
    ),
    ("version",): (Row(audit=None),),
    # bhn-hiwen: `init` in the world's project, which open_project made, opens it again: `project.open` with `init`
    # writes no new id and nothing but the project's audit entry.
    ("init",): (Row(tool="project.open", audit="project"),),
    # The doctor's verdict here is `fail`, exit 1: no FreeCAD is found, and the environment store records no built
    # provider environment (bead bhn-kv5q6).
    # #1183: `doctor` binds a v8 project, so its provider checks run there and its audit entry goes to the project.
    ("doctor",): (Row(tool="env.doctor", code=1, audit="project"),),
    ("mcp",): (Row(audit=None, stdin=True),),
    # FR-003: `serve` binds 127.0.0.1, prints its URL and serves until Ctrl-C; it chains no call and writes nothing.
    ("serve",): (Row(audit=None, interrupted=True),),
    # FR-003: `install` merges the `benchhand` server into the host's own file and, for Claude Code, writes the
    # bootstrap skill beside it (FR-030), and writes nothing else. Claude Code
    # with no option registers the working directory's project (its `.mcp.json`), which binds the project, so its
    # audit entry is the project's; `--user` and Claude Desktop write a file of the home folder.
    ("install",): (
        Row(
            ("--harness", "claude-code"),
            "harness.install",
            audit="project",
            writes=(PROJECT_MCP, PROJECT_SKILL),
            must=(PROJECT_MCP, PROJECT_SKILL),
        ),
        Row(
            ("--harness", "claude-code", "--user"),
            "harness.install",
            audit="project",
            writes=(CLAUDE_USER_FILE, CLAUDE_USER_SKILL),
            must=(CLAUDE_USER_FILE, CLAUDE_USER_SKILL),
        ),
        Row(
            ("--harness", "claude-desktop"),
            "harness.install",
            audit="project",
            writes=(DESKTOP_FILE,),
            must=(DESKTOP_FILE,),
        ),
    ),
    # No write plan is interrupted in the world, so there is nothing to resume: `write.not_interrupted`, exit 1.
    # M5.7 slice (f2): every command binds the v8 project, so its call goes to the project's audit log.
    ("replay",): (Row(("--resume",), "write.replay", code=1, audit="project"),),
    # A v8 project is found by its `benchhand.toml` (bhn-dty7n), so each of these binds it and its call goes to the
    # project's audit log, as any project-bound command's does. It writes nothing else.
    ("config", "list"): (Row(tool="config.list", audit="project"),),
    ("config", "get"): (Row(("audit.retention_days",), "config.get", audit="project"),),
    # FR-002 and ADR-0024: `config set` writes only a benchhand.toml, the user's, or with --project that project's.
    # The second row runs it on a folder only an empty benchhand.toml marks, which `--project` accepts.
    ("config", "set"): (
        Row(
            ("audit.retention_days", "7"),
            "config.set",
            audit="project",
            writes=(USER_FILE,),
            must=(USER_FILE,),
        ),
        Row(
            ("--project", "{project}", "audit.retention_days", "7"),
            "config.set",
            audit="project",
            writes=(PROJECT_FILE,),
            must=(PROJECT_FILE,),
            layout="plain",
        ),
    ),
    # `rules compile` writes only the bundle of each list it compiles.
    ("rules", "compile"): (
        Row(
            tool="rules.compile",
            audit="project",
            writes=("project/rules/*.celbundle.json",),
            must=("project/rules/dispatch.celbundle.json",),
            celcheck=True,
        ),
    ),
    # The tool it calls is the doctor's, with the doctor's verdict `fail`, exit 1.
    ("debug", "call"): (Row(("env.doctor",), "env.doctor", code=1, audit="project"),),
    ("recovered", "list"): (Row(tool="recovered.list", audit="project"),),
    ("recovered", "clear"): (Row(("--all",), "recovered.clear", audit="project"),),
    # The sweep of the world's project finds nothing to remove and writes nothing in the project folder.
    ("gc",): (Row(tool="gc.collect", audit="project"),),
    # bhn-b6npy: `jobs timing` reads the journal of the world's project, which holds no job: `jobs.unknown_job`, exit 1.
    # The lookup is read-only: it creates no journal file and writes nothing but the project's audit entry.
    ("jobs", "timing"): (Row(("job-nope",), "jobs.result", code=1, audit="project"),),
    # bhn-ttpum: the world's project has no jobs journal, so the job is `jobs.unknown_job`, outcome error, exit 5
    # (jobs_watch.py), with no call made and no journal made to say so.
    ("jobs", "watch"): (Row(("01KDG0A1B2C3D4E5F6G7H8J9K0",), code=5, audit=None),),
    # bhn-ve3j8: `prime` reads the map, then the topic of the stage the world's project is at: two flow.guide calls.
    ("prime",): (Row(tool="flow.guide", calls=2, audit="project"),),
    ("providers",): (Row(tool="provider.list", audit="project"),),
    ("completion",): (Row(("bash",), audit=None),),
    # The read-only commands a v8 project keeps: each runs its MCP tool on the project it binds and writes nothing
    # but the project's audit entry.
    ("versions",): (Row(tool="version.list", audit="project"),),
    ("diff",): (Row(("--from", "@working", "--to", "@working"), "version.diff", audit="project"),),
    ("machine", "list"): (Row(tool="machine.list", audit="project"),),
    # The world's project has no saved version, so `version.verify` refuses with `verify.version_unknown`, exit 1.
    ("verify",): (Row(tool="version.verify", code=1, audit="project"),),
    # M5.7 slice (f2): a command binds a v8 project, and its registry keeps provider.cli, so each built-in provider's
    # `read` entry is mounted there. A probe's coverage is unknown, so it exits 1 (exit_codes.py).
    ("freecad", "probe"): (Row(tool="provider.cli", code=1, audit="project"),),
    # The solver probe builds its environment in the user's cache (`cache/benchhand/`); uv's own cache and its CPython
    # installs are the host's, not the world's (``Row.uv_cache``).
    ("solver-calculix", "probe"): (
        Row(tool="provider.cli", code=1, audit="project", writes=("cache/benchhand/*",), uv_cache=True),
    ),
    # The other providers' probes build a heavy environment (a CAD kernel, an optimiser), so these rows run with no
    # `uv`: the host stops at the missing tool, builds nothing and says so (exit 2). Each provider's own tests run its
    # probe in its real environment.
    ("dynamics-mujoco", "probe"): (Row(tool="provider.cli", code=2, audit="project", no_uv=True),),
    ("sheet-flatmat", "probe"): (Row(tool="provider.cli", code=2, audit="project", no_uv=True),),
    ("topopt-scikit", "probe"): (Row(tool="provider.cli", code=2, audit="project", no_uv=True),),
    ("kernel-build123d", "probe"): (Row(tool="provider.cli", code=2, audit="project", no_uv=True),),
    ("kernel-cadquery", "probe"): (Row(tool="provider.cli", code=2, audit="project", no_uv=True),),
    # The world's project has no machine in use, so `machine.show` refuses with `machine.missing`, exit 1.
    ("machine", "show"): (
        Row(tool="machine.show", code=1, audit="project"),
        Row(("--process", "fdm"), "machine.show", code=1, audit="project"),
    ),
}
"""Each command's rows by its words. The first row is the one the audit matrix runs; the write allowlist runs every
row. A command of the mounted app with no row fails its cases."""


def _rows(path: Words) -> tuple[Row, ...]:
    """The rows of a command, or a failure that names the command: it has no row."""
    if path not in ROWS:
        pytest.fail(
            f"the command `{' '.join(path)}` has no row in ROWS: give it its arguments and its effects"
        )
    return ROWS[path]


def _admin_tools() -> set[str]:
    registry = json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_text(encoding="utf-8"))
    return {
        entry["descriptor"]["name"] for entry in registry["tools"] if entry["descriptor"]["access"] == "admin"
    }


ADMIN_TOOLS = _admin_tools()


def _admin_cases(*, compile_tool: bool) -> list[Any]:
    """Each leaf of the mounted app whose tool is an admin tool, as a parameter; a leaf with no row is among the cases
    that need no compile tool, and fails there by naming the command."""
    wanted: list[Words] = []
    for path in LEAVES:
        row = ROWS[path][0] if path in ROWS else None
        if row is None:
            if not compile_tool:
                wanted.append(path)
        elif row.tool in ADMIN_TOOLS and row.celcheck == compile_tool:
            wanted.append(path)
    return [pytest.param(path, id=" ".join(path)) for path in wanted]


def _write_cases(*, compile_tool: bool) -> list[Any]:
    """Each row of each leaf of the mounted app, as a parameter; a leaf with no row gives one case, which fails by
    naming it, among the cases that need no compile tool."""
    return [
        pytest.param((path, row), id=" ".join([*path, *(row.args if row else ())]))
        for path in LEAVES
        for row in (ROWS.get(path) or (None,))
        if (row.celcheck if row else False) == compile_tool
    ]


# --- a world to run in ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class World:
    """One run's folders: a project, the user's configuration folder and the user's state folder, all under ``root``,
    so a snapshot of ``root`` sees every write of the run."""

    root: Path

    @property
    def project(self) -> Path:
        return self.root / "project"

    @property
    def config(self) -> Path:
        return self.root / "config" / edge_module.APP_NAME

    def audit_entries(self, where: str) -> list[dict[str, Any]]:
        """The entries of the audit logs at ``where``, a key of ``AUDIT_AT``."""
        files = sorted(self.root.glob(AUDIT_AT[where]))
        return [json.loads(line) for file in files for line in file.read_text().splitlines()]

    def audit_files(self) -> list[Path]:
        return sorted(file for where in AUDIT_AT.values() for file in self.root.glob(where))


class Result(NamedTuple):
    code: int
    out: str
    err: str

    def envelope(self) -> dict[str, Any]:
        document: dict[str, Any] = json.loads(self.out)
        return document

    def finding_codes(self) -> list[str]:
        return [finding["code"] for finding in self.envelope().get("findings", [])]


@pytest.fixture
def make_world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., World]:
    """Build a world and work in it: the folders of the platform point into it, and its project is the working
    directory. ``layout="v8"`` is a project ``open_project`` made, with one rule list; ``"plain"`` is a folder that only
    an empty ``benchhand.toml`` marks, which no open has recorded and a ``--project`` setting accepts."""
    counter = iter(range(100))

    def make(layout: str = "v8", name: str | None = None) -> World:
        return _build_world(tmp_path / (name or f"world{next(counter)}"), monkeypatch, layout)

    return make


def _build_world(root: Path, monkeypatch: pytest.MonkeyPatch, layout: str = "v8") -> World:
    """The world of ``make_world`` at ``root``, for a ``monkeypatch`` that undoes the platform folders and the working
    directory."""
    world = World(root)
    world.project.mkdir(parents=True)
    _point_at(monkeypatch, root)
    if layout == "plain":
        (world.project / "benchhand.toml").write_text('[project]\ntitle = "Lamp"\n', encoding="utf-8")
    else:
        (world.project / "rules").mkdir()
        (world.project / "rules" / "dispatch.cel.toml").write_bytes(DISPATCH.read_bytes())
        opened = open_project(world.project, init=True)
        assert isinstance(opened, Opened), opened
    monkeypatch.chdir(world.project)
    return world


def run_main(argv: Sequence[str], capsys: pytest.CaptureFixture[str]) -> Result:
    """``main(argv)`` as the console script runs it: the exit code, stdout and stderr."""
    code = 0
    try:
        main(list(argv))
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    captured = capsys.readouterr()
    return Result(code, captured.out, captured.err)


def _argv(path: Words, row: Row, world: World) -> list[str]:
    """The command line of a row: the command's words, its arguments, and ``--json`` where the command takes it."""
    argv = [*path, *(argument.format(project=world.project) for argument in row.args)]
    takes_json = any("--json" in getattr(param, "opts", ()) for param in LEAVES[path].params)
    return [*argv, *(["--json"] if takes_json else [])]


@pytest.fixture
def chain_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The name of each tool the chain is called with, in order."""
    calls: list[str] = []
    original = Chain.call

    def spy(self: Chain, tool_name: str, raw_arguments: bytes, context: Any) -> Any:
        calls.append(tool_name)
        return original(self, tool_name, raw_arguments, context)

    monkeypatch.setattr(Chain, "call", spy)
    return calls


@pytest.fixture
def no_registry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A host whose tool registry can't be read: the edge fails before it dispatches anything (FR-064)."""
    real = Host.current
    monkeypatch.setattr(Host, "current", lambda: replace(real(), registry_folder=tmp_path / "no-registry"))


@pytest.fixture
def served_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """``mcp`` serves a client that sends nothing: standard input ends at once, as the server's tests give it. The
    process exit and the signal handlers ``benchhand mcp`` passes are dropped, so the shutdown returns to the test."""
    real = serve_module.serve
    monkeypatch.setattr(serve_module, "serve", lambda edge, **_process: real(edge, stdin=io.BytesIO(b"")))


@pytest.fixture
def interrupted_at_once(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """``serve`` gets Ctrl-C as soon as it serves: its bound server's loop raises ``KeyboardInterrupt`` at once. It
    binds a loopback socket, so the run allows sockets."""
    request.getfixturevalue("socket_enabled")

    def interrupt(*_args: Any, **_kwargs: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(preview_host.ThreadingHTTPServer, "serve_forever", interrupt)


@pytest.fixture
def selected_celcheck(celcheck: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The compile tool built from ``tools/celcheck/``, selected as spec 002's lookup allows, with no installed wheel."""
    monkeypatch.setattr(celcompile, "_installed", lambda: None)
    monkeypatch.setenv(celcompile.ENVIRONMENT_VARIABLE, str(celcheck))


class OneStep:
    """A setup source with one automatic step that writes nothing, so a run of ``setup`` makes its two calls and
    changes no file but the audit."""

    name = "wide.source"

    def plan(self, context: SetupContext) -> list[SetupStep]:
        step = {
            "id": "wide.step",
            "title": "Set up the wide step",
            "reason": "It is missing.",
            "kind": "automatic",
            "needs_freecad": False,
            "state": "planned",
            "destination": "~/wide",
        }
        return [SetupStep.model_validate(step)]

    def run(self, step: SetupStep, context: SetupContext) -> StepOutcome:
        return StepDone()


@pytest.fixture
def one_step_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Setup's one source is ``OneStep``: the provider-environment source over the run's host is left out too, so
    no real provider build runs in these command-wide cases (``test_cli_setup.py`` covers it)."""
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (OneStep(),))
    monkeypatch.setattr(env_tools, "_provider_sources", lambda inputs, report: ())


# --- test_admin_audit_matrix ----------------------------------------------------------------------------------------

NO_CALL = {
    "help": ("--help", 0),
    "usage error": ("--no-such-option", 2),
    "edge failure": ("--json", 2),
}
"""A run that makes no call: its last word and its exit code. The last of them runs with no registry."""
VOLATILE = frozenset({"findings", "provenance", "guidance"})
"""The keys of an envelope that name the run, not the outcome: the findings (the chain adds one when it can't write
the log), the provenance and the guidance that quotes the findings."""


def _outcome(result: Result) -> dict[str, Any]:
    """What the command did, as its envelope says it: everything but ``VOLATILE``."""
    return {key: value for key, value in result.envelope().items() if key not in VOLATILE}


@pytest.mark.usefixtures("one_step_setup")
class TestAdminAuditMatrix:
    """Each case is one admin command in one mode, in a world of its own. The setup source is one that writes nothing."""

    @pytest.fixture(params=_admin_cases(compile_tool=False))
    def path(self, request: pytest.FixtureRequest) -> Words:
        """The words of the command of a case: each admin command that needs no compile tool."""
        words: Words = request.param
        return words

    def test_admin_audit_matrix(
        self,
        path: Words,
        make_world: Callable[..., World],
        capsys: pytest.CaptureFixture[str],
        chain_calls: list[str],
    ) -> None:
        """A writable log: one audit entry for each call the command chained, at the place its row gives, and no
        ``chain.audit.not_written``."""
        row = _rows(path)[0]
        assert row.audit is not None
        world = make_world(row.layout)

        result = run_main(_argv(path, row, world), capsys)

        assert (result.code, result.envelope()["status"]) == LEAVES_OK, result.out
        assert result.finding_codes() == []
        assert chain_calls == [row.tool] * row.calls
        assert [(entry["tool"], entry["status"]) for entry in world.audit_entries(row.audit)] == [
            (row.tool, "ok")
        ] * row.calls

    def test_admin_audit_matrix_unwritable(
        self,
        path: Words,
        make_world: Callable[..., World],
        capsys: pytest.CaptureFixture[str],
        chain_calls: list[str],
    ) -> None:
        """An unwritable log: the same calls, the finding of the chain added to the findings, no entry, and the
        outcome, payload and verdict, as the writable run of the same command gave it."""
        row = _rows(path)[0]
        written = make_world(row.layout, name="world")
        expected = run_main(_argv(path, row, written), capsys)
        assert (expected.code, expected.envelope()["status"]) == LEAVES_OK, expected.out
        chain_calls.clear()
        shutil.rmtree(written.root)
        world = make_world(row.layout, name="world")  # the same folder, so a digest of a path is the same
        for folder in (world.project / ".benchhand", world.root / "state" / edge_module.APP_NAME):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "logs").write_text("a file where the logs folder goes")

        result = run_main(_argv(path, row, world), capsys)

        assert (result.code, result.envelope()["status"]) == LEAVES_OK, result.out
        assert result.finding_codes() == [*expected.finding_codes(), NOT_WRITTEN]
        assert _outcome(result) == _outcome(expected)
        assert chain_calls == [row.tool] * row.calls
        assert world.audit_files() == []

    @pytest.mark.parametrize("mode", NO_CALL)
    def test_help_a_usage_error_and_an_edge_failure_make_no_call(  # noqa: PLR0913  (the fixtures of one run)
        self,
        path: Words,
        mode: str,
        make_world: Callable[..., World],
        request: pytest.FixtureRequest,
        capsys: pytest.CaptureFixture[str],
        chain_calls: list[str],
    ) -> None:
        row = _rows(path)[0]
        tail, code = NO_CALL[mode]
        world = make_world(row.layout)
        if mode == "edge failure":
            request.getfixturevalue("no_registry")

        result = run_main([*path, *(a.format(project=world.project) for a in row.args), tail], capsys)

        assert result.code == code, result.err
        assert chain_calls == []
        assert world.audit_files() == []


@pytest.mark.usefixtures("selected_celcheck")
class TestAdminAuditMatrixOfTheCompile(TestAdminAuditMatrix):
    """The admin commands that need the compile tool, which the session builds before any test changes ``HOME``."""

    @pytest.fixture(params=_admin_cases(compile_tool=True))
    def path(self, request: pytest.FixtureRequest) -> Words:
        words: Words = request.param
        return words


# --- test_write_allowlist -------------------------------------------------------------------------------------------


def _snapshot(world: World, home: Path) -> dict[str, bytes]:
    """Every file of the scratch world by its path in it, and of the home folder under ``home/``: the platform's
    config, state and cache folders are in the world, and nothing may be written in the home."""

    def files(root: Path, prefix: str) -> dict[str, bytes]:
        return {
            f"{prefix}{path.relative_to(root).as_posix()}": path.read_bytes()
            for path in sorted(root.rglob("*"))
            if path.is_file()
        }

    return {**files(world.root, ""), **files(home, "home/")}


def _changed(before: Mapping[str, bytes], after: Mapping[str, bytes]) -> set[str]:
    return {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}


def _matches(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


@pytest.fixture(scope="session")
def host_tool_caches() -> dict[str, str]:
    """Where the host's tools keep their caches, asked (bounded) before any test moves ``HOME`` or ``PATH``. CI's uv
    setup exports ``UV_CACHE_DIR``, so there the cache lies outside the test's home; on a host without it uv would
    fill ``<home>/cache/uv`` instead. The same goes for the CPython uv installs: ``UV_PYTHON_INSTALL_DIR`` is where
    ``uv python dir`` points, which on a host without it lies under the data folder the test moves."""
    caches = tool_caches()
    python_dir = uv_python_dir()
    return caches if python_dir is None else {**caches, "UV_PYTHON_INSTALL_DIR": python_dir}


class TestWriteAllowlist:
    """Each case is one row of one command, in a world of its own."""

    @pytest.fixture(params=_write_cases(compile_tool=False))
    def case(self, request: pytest.FixtureRequest) -> tuple[Words, Row | None]:
        """A command and one of its rows, or a command with no row: each that needs no compile tool."""
        case: tuple[Words, Row | None] = request.param
        return case

    def test_write_allowlist(  # noqa: PLR0913  (the fixtures of one run)
        self,
        case: tuple[Words, Row | None],
        make_world: Callable[..., World],
        request: pytest.FixtureRequest,
        capsys: pytest.CaptureFixture[str],
        private_user_state: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        host_tool_caches: dict[str, str],
    ) -> None:
        """Each row, run on a snapshot of the scratch world and the home folder, exits with the code of the row and
        changes no file but those FR-002 lets it write: the audit entry at its place, and what the row lists. The
        host is the one the fix inventory runs on: its home, data folder and ``FREECADCMD`` are the test's own
        (``private_user_state``), and a ``PATH`` with no FreeCAD, so a FreeCAD on the machine doesn't change the
        outcome of ``setup`` and ``doctor``. The uv cache is the host's, as in CI, so a build of a provider's environment
        doesn't write into the test's home."""
        path, row = case
        if row is None:
            _rows(path)
            return
        _controlled_path(tmp_path, monkeypatch, uv=not row.no_uv)
        if row.uv_cache:
            for name in ("UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR"):
                if (found := host_tool_caches.get(name)) is not None:
                    monkeypatch.setenv(name, found)
        for needed, fixture in (
            (row.one_step, "one_step_setup"),
            (row.stdin, "served_empty"),
            (row.interrupted, "interrupted_at_once"),
        ):
            if needed:
                request.getfixturevalue(fixture)
        world = make_world(row.layout)
        before = _snapshot(world, private_user_state)

        result = run_main(_argv(path, row, world), capsys)

        assert result.code == row.code, (result.out, result.err)
        changed = _changed(before, _snapshot(world, private_user_state))
        audit = (AUDIT_AT[row.audit],) if row.audit else ()
        assert sorted(name for name in changed if not _matches(name, (*audit, *row.writes))) == []
        assert (row.audit is not None) == any(_matches(name, AUDIT_AT.values()) for name in changed), sorted(
            changed
        )
        for pattern in row.must:
            assert any(_matches(name, [pattern]) for name in changed), (pattern, sorted(changed))


@pytest.mark.usefixtures("selected_celcheck")
class TestWriteAllowlistOfTheCompile(TestWriteAllowlist):
    """The rows that need the compile tool, which the session builds before any test changes ``HOME``."""

    @pytest.fixture(params=_write_cases(compile_tool=True))
    def case(self, request: pytest.FixtureRequest) -> tuple[Words, Row | None]:
        case: tuple[Words, Row | None] = request.param
        return case


class JsonResult(NamedTuple):
    """What a command's ``--json`` output holds on its first row: the envelope's status, its finding codes, and the
    keys of its payload (``()`` for a result with none)."""

    status: str
    codes: tuple[str, ...]
    payload: tuple[str, ...]


CONFIG_LIMITS = JsonResult("ok", (), ("limits",))
RECOVERED = JsonResult("ok", (), ("goals_kept", "slots", "total_bytes"))
DOCTOR = JsonResult("ok", (), ("benchhand_version", "checks", "elapsed_ms", "results_unknown", "status"))


def _own_codes(expected: JsonResult, codes: Iterable[str]) -> list[str]:
    """The codes a command's result is judged by: a doctor result's one finding per check depends on the host's
    tools, so its ``doctor.`` check codes are left out; any other code still counts."""
    return [code for code in codes if expected is not DOCTOR or not code.startswith("doctor.")]


INSTALLED = JsonResult("ok", (), ("change", "config_file", "dry_run", "harness", "registration", "skill"))
SETUP_KEYS = ("applied", "plan_sha256", "project_root", "steps", "unavailable")
JSON_RESULTS: dict[Words, JsonResult | None] = {
    ("setup",): JsonResult("ok", (), SETUP_KEYS),
    ("version",): None,  # prints the version alone: it takes no --json
    ("init",): JsonResult("ok", (), ("project_id", "read_only", "root", "source")),
    ("doctor",): DOCTOR,
    ("mcp",): None,  # serves stdio: it takes no --json
    ("serve",): None,  # prints its URL and serves HTTP: it takes no --json
    ("install",): INSTALLED,
    ("replay",): JsonResult("error", ("write.not_interrupted",), ()),
    ("config", "list"): CONFIG_LIMITS,
    ("config", "get"): CONFIG_LIMITS,
    ("config", "set"): CONFIG_LIMITS,
    ("rules", "compile"): JsonResult("ok", (), ("bundles",)),
    ("debug", "call"): DOCTOR,
    ("recovered", "list"): RECOVERED,
    ("recovered", "clear"): RECOVERED,
    ("gc",): JsonResult("ok", (), tuple(sorted(GcCollected.model_fields))),  # the contract's keys
    ("jobs", "timing"): JsonResult("error", ("jobs.unknown_job",), ()),
    ("jobs", "watch"): None,  # prints jobs/watch lines: it takes no --json
    ("prime",): JsonResult("ok", (), ("overview", "stage", "topics")),
    ("providers",): JsonResult("ok", (), ("all", "providers")),
    ("completion",): None,  # prints a shell script: it takes no --json
    ("versions",): JsonResult("ok", (), ("previous", "total", "versions")),
    ("diff",): JsonResult("ok", (), ("bump", "changes", "from", "machines", "reasons", "to")),
    ("machine", "list"): JsonResult("ok", (), ("in_use", "library", "project", "uncalibrated")),
    ("machine", "show"): JsonResult("refused", ("machine.missing",), ()),
    ("verify",): JsonResult("error", ("verify.version_unknown",), ()),
    ("freecad", "probe"): JsonResult("ok", ("provider.external_missing",), ()),
    ("solver-calculix", "probe"): JsonResult("ok", (), ("artifacts", "coverage", "output")),
    ("dynamics-mujoco", "probe"): JsonResult("error", ("infra.provider.environment_failed",), ()),
    ("sheet-flatmat", "probe"): JsonResult("error", ("infra.provider.environment_failed",), ()),
    ("topopt-scikit", "probe"): JsonResult("error", ("infra.provider.environment_failed",), ()),
    ("kernel-build123d", "probe"): JsonResult("error", ("infra.provider.environment_failed",), ()),
    ("kernel-cadquery", "probe"): JsonResult("error", ("infra.provider.environment_failed",), ()),
}
"""Each command's first row's ``--json`` result, by its words (bhn-axlq1). A command with no entry fails the
collection of ``TestEachCommandResult``."""


def _first_rows(*, compile_tool: bool) -> list[Any]:
    """Each leaf of the mounted app as a parameter. A leaf with no row in ``ROWS`` or no result in ``JSON_RESULTS``
    fails the collection of this module, naming it."""
    lacking = [
        f"`{' '.join(path)}` has no {', and no '.join(names)}"
        for path in LEAVES
        if (
            names := [
                n
                for n, table in (("row in ROWS", ROWS), ("result in JSON_RESULTS", JSON_RESULTS))
                if path not in table
            ]
        )
    ]
    if lacking:
        pytest.fail("; ".join(lacking) + ": give each command its cases", pytrace=False)
    return [
        pytest.param(path, id=" ".join(path)) for path in LEAVES if ROWS[path][0].celcheck == compile_tool
    ]


class TestEachCommandResult:
    """One case for each command: its first row, run in a world of its own, exits with the row's code and, where the
    command takes ``--json``, prints an envelope that passes its contract and holds the result of ``JSON_RESULTS``."""

    @pytest.fixture(params=_first_rows(compile_tool=False))
    def path(self, request: pytest.FixtureRequest) -> Words:
        words: Words = request.param
        return words

    def test_each_command_exits_with_its_code_and_prints_its_structured_result(  # noqa: PLR0913  (the fixtures of one run)
        self,
        path: Words,
        make_world: Callable[..., World],
        request: pytest.FixtureRequest,
        capsys: pytest.CaptureFixture[str],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        row = _rows(path)[0]
        _controlled_path(tmp_path, monkeypatch, uv=not row.no_uv)
        for needed, fixture in (
            (row.one_step, "one_step_setup"),
            (row.stdin, "served_empty"),
            (row.interrupted, "interrupted_at_once"),
        ):
            if needed:
                request.getfixturevalue(fixture)
        world = make_world(row.layout)

        result = run_main(_argv(path, row, world), capsys)

        assert result.code == row.code, (result.out, result.err)
        expected = JSON_RESULTS[path]
        takes_json = any("--json" in getattr(param, "opts", ()) for param in LEAVES[path].params)
        assert takes_json == (expected is not None)
        if expected is None:
            return
        envelope = result.envelope()
        Envelope.model_validate(envelope)
        assert (
            JsonResult(
                envelope["status"],
                tuple(dict.fromkeys(_own_codes(expected, result.finding_codes()))),
                tuple(sorted(envelope.get("payload") or {})),
            )
            == expected
        )


@pytest.mark.usefixtures("selected_celcheck")
class TestEachCommandResultOfTheCompile(TestEachCommandResult):
    """The commands that need the compile tool, which the session builds before any test changes ``HOME``."""

    @pytest.fixture(params=_first_rows(compile_tool=True))
    def path(self, request: pytest.FixtureRequest) -> Words:
        words: Words = request.param
        return words


# --- test_help and test_fix_inventory -------------------------------------------------------------------------------


def _mentions_mise(text: str) -> bool:
    return re.search(r"\bmise\b", text, re.IGNORECASE) is not None


def _help_texts(command: Command) -> list[str]:
    """The help a command carries: its own and each option's and argument's."""
    return [command.help or "", *(getattr(param, "help", None) or "" for param in command.params)]


@pytest.mark.parametrize("path", list(LEAVES), ids=" ".join)
def test_help(path: Words) -> None:
    """FR-010, FR-012: each mounted command declares help, and none of it, an option's included, mentions mise. This
    reads the help the Click tree declares; it doesn't render it."""
    command = LEAVES[path]
    assert (command.help or "").strip(), f"`{' '.join(path)}` declares no help"
    assert [text for text in _help_texts(command) if _mentions_mise(text)] == []


Pair = tuple[str, str]


def _fixes_in(node: Any, owner: str = "") -> Iterator[Pair]:
    """Each fix an envelope holds, with what it is the fix of: a finding's action under its code, a check's or a
    step's fix under its id, and the reason of an action that needs the user under its tool."""
    if isinstance(node, dict):
        named = node.get("code") or node.get("id")
        label = named if isinstance(named, str) else owner
        for key, value in node.items():
            if key in {"fix", "action"} and isinstance(value, str):
                yield (label, value)
            elif key == "next_actions":
                yield from (
                    (f"next_action {item['tool']}", item["reason"])
                    for item in value
                    if item.get("needs_user")
                )
            else:
                yield from _fixes_in(value, label)
    elif isinstance(node, list):
        for item in node:
            yield from _fixes_in(item, owner)


_PATH = r"""(?=[/~'"])(?:'[^']*'|"[^"]*"|[^\s`,'"])+"""
"""A path a fix gives an option, bare, or quoted for a shell when it holds a space, with a leading ``~/`` bare."""

RUNS = re.compile(rf"\brun `?(benchhand(?: [a-z][a-z-]*)*(?: --[a-z-]+(?: {_PATH})?)*)")
"""An instruction to run this CLI in a fix: ``run`` and ``benchhand``, then the command's words, then options, each
with the path it names, such as the folder of ``--project``, when one follows. A word after an option that isn't a
path is prose, so it ends the instruction."""


def _options_with_values(leaf: Command, words: list[str]) -> list[str]:
    """The options among ``words``, each with the one word after it when the leaf's option takes a value, such as
    ``--project DIR``; every other word is prose. ``words`` are a shell's, so a quoted path is one word."""
    takes_value = {
        name
        for param in leaf.params
        if param.param_type_name == "option" and not getattr(param, "is_flag", False)
        for name in getattr(param, "opts", ())
    }
    options: list[str] = []
    for index, word in enumerate(words):
        if not word.startswith("--"):
            continue
        options.append(word)
        if word in takes_value and index + 1 < len(words):
            options.append(words[index + 1])
    return options


def _unrunnable(fix: str) -> list[str]:
    """Each command line a fix tells the user to run that the mounted app doesn't accept: its words aren't a leaf
    command, or Click refuses its options. Words after the command that aren't options are prose."""
    refused: list[str] = []
    for line in (match.group(1) for match in RUNS.finditer(fix)):
        words = [os.path.expanduser(word) for word in shlex.split(line)[1:]]  # noqa: PTH111 - the shell's tilde
        command = next(
            (words[:size] for size in range(len(words), 0, -1) if tuple(words[:size]) in LEAVES), None
        )
        if command is None:
            refused.append(line)
            continue
        leaf = LEAVES[tuple(command)]
        options = _options_with_values(leaf, words[len(command) :])
        try:
            leaf.make_context(" ".join(command), options)
        except UsageError:
            refused.append(line)
    return refused


class Scenario(NamedTuple):
    """A command line that makes a command emit fixes, on a host that lacks what the fixes are for."""

    argv: tuple[str, ...]
    bare_path: bool = False
    """The host has none of the programs the doctor probes on ``PATH``."""
    broken_uv: bool = False
    """``BROKEN_PROGRAM`` on ``PATH`` exits 1 and says nothing, and the other programs are there, as on the healthy
    host."""
    no_registry: bool = False
    user_config: str | None = None
    """The text of the user's ``benchhand.toml``."""
    outside_project: bool = False
    must_emit: str | None = None
    """A finding code the command must emit, for a scenario whose next action could stand in for it: the pairs of
    fixes alone can't tell a dropped finding from a kept one."""


BROKEN_PROGRAM = "uv"
"""The program a ``broken_uv`` scenario puts on ``PATH`` in place of the healthy host's."""
SCENARIOS = {
    "doctor, no tools on PATH": Scenario(("doctor",), bare_path=True),
    "doctor, a uv that fails": Scenario(("doctor",), broken_uv=True),
    "setup, no consent, no tools on PATH": Scenario(("setup",), bare_path=True, must_emit=CONSENT_MISSING),
    "rules compile, no compile tool": Scenario(("rules", "compile")),
    "config get, an unknown limit": Scenario(("config", "get", "no.such")),
    "config set, a value out of range": Scenario(("config", "set", "chain.max_arguments_bytes", "0")),
    "config list, a folder that is no project": Scenario(("config", "list", "--project", "nowhere")),
    "doctor, an unreadable registry": Scenario(("doctor",), no_registry=True),
    "doctor, a user file that doesn't parse": Scenario(("doctor",), user_config="[providers\n"),
    "config list, a user file that doesn't parse": Scenario(("config", "list"), user_config="[providers\n"),
    "rules compile outside a project": Scenario(
        ("rules", "compile"), outside_project=True, must_emit=edge_module.PROJECT_REQUIRED
    ),
}

VERSION_OUTPUT = {"uv": "uv 0.9.7 (0adb44480 2025-10-30)", "git": "git version 2.50.0"}
"""What a healthy host's program prints for ``--version``, for the programs whose check reads a line of its own
shape. Any other program the doctor probes prints ``<program> <version>``, with the newest version FreeCAD's shipped
list supports, which the FreeCAD check reads. The fixture refuses a stub whose check doesn't pass."""


def _stub_output(program: str) -> str:
    return VERSION_OUTPUT.get(program) or f"{program} {freecad_versions.shipped().supported()[0]}"


def _program_stub(folder: Path, program: str, *, broken: bool = False) -> None:
    """A ``program`` in ``folder`` that prints its version, or with ``broken`` exits 1 and says nothing."""
    body = "exit 1" if broken else f"echo '{_stub_output(program)}'"
    stub = folder / program
    stub.write_text(f"#!/bin/sh\n{body}\n")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)


def _host_folders(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """A home and a data folder of the world's own, and no ``FREECADCMD``, so no FreeCAD of the machine the test runs
    on (one in ``~/.local/bin``, one the user installed, one in ``/Applications`` on a Mac) changes the fixes: the
    lookup's system folder for ``FreeCAD.app`` is an empty one of the world's own."""
    monkeypatch.setattr(freecad_host, "_MACOS_APPLICATIONS", (world.root / "Applications",))
    monkeypatch.setenv("HOME", str(world.root / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(world.root / "data"))
    monkeypatch.delenv("FREECADCMD", raising=False)


def _controlled_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, with_host_tools: bool = True, uv: bool = True
) -> Path:
    """Make the ``PATH`` a folder of the test's own: the host's ``uv`` and ``git`` linked into it, unless
    ``with_host_tools`` is false, and nothing else, so no FreeCAD on the host's ``PATH`` is found, nor one in
    ``/Applications`` (the lookup's system folder is an empty one of ``tmp_path``). Returns the folder."""
    tools = tmp_path / "bare"
    tools.mkdir()
    monkeypatch.setattr(freecad_host, "_MACOS_APPLICATIONS", (tmp_path / "Applications",))
    host_path = os.environ["PATH"]
    monkeypatch.setenv("PATH", str(tools))
    if with_host_tools:
        for name in ("uv", "git") if uv else ("git",):
            if (found := shutil.which(name, path=host_path)) is not None:
                (tools / name).symlink_to(found)
    return tools


def _prepare(
    scenario: Scenario, world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tools: HostTools
) -> None:
    """Make the host of a scenario: a ``PATH`` of one folder of the test's own that links each stub of the healthy
    host's ``tools``, the programs the doctor probes, unless the scenario's ``PATH`` is bare or breaks one. Nothing of
    the machine's is on it."""
    path = tmp_path / "bin"
    path.mkdir()
    monkeypatch.setenv("PATH", str(path))
    _host_folders(world, monkeypatch)
    for program in () if scenario.bare_path else tools.programs:
        broken = scenario.broken_uv and program == BROKEN_PROGRAM
        (path / program).symlink_to((tools.broken if broken else tools.working) / program)
    if scenario.user_config is not None:
        world.config.mkdir(parents=True)
        (world.config / "benchhand.toml").write_text(scenario.user_config)
    if scenario.outside_project:
        outside = tmp_path / "outside"
        outside.mkdir()
        monkeypatch.chdir(outside)


def _run_captured(argv: Sequence[str]) -> Result:
    """``main(argv)`` as the console script runs it, its output taken without a fixture, so a module-scoped fixture
    can run it: the exit code, stdout and stderr."""
    out, err = io.StringIO(), io.StringIO()
    code = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            main(list(argv))
        except SystemExit as leave:
            code = leave.code if isinstance(leave.code, int) else 1
    return Result(code, out.getvalue(), err.getvalue())


class Run(NamedTuple):
    """One run of a scenario's command: its envelope, the ``PATH`` of the host it ran on, and, when the command is
    the doctor, the registry that call read: the check sources the doctor ran and the provider names it found."""

    envelope: dict[str, Any]
    path: str
    sources: tuple[CheckSource, ...]
    provider_names: tuple[str, ...]

    @property
    def checks(self) -> list[dict[str, Any]]:
        """The checks of the doctor's report, or none when the envelope holds no report."""
        payload = self.envelope.get("payload")
        checks = payload.get("checks") if isinstance(payload, dict) else None
        return checks if isinstance(checks, list) else []


def _run_recording_doctor(argv: Sequence[str]) -> Run:
    """``argv`` with ``--json``, run as the console script runs it. The check sources and the provider names the
    doctor reads (``env_doctor_body``) are recorded as it builds them, so the registry the test judges a report by is
    the one that call used."""
    sources: tuple[CheckSource, ...] = ()
    names: tuple[str, ...] = ()
    build_sources = doctor_tools.phase3_sources
    find_names = doctor_tools.provider_names

    def record_sources(**inputs: Any) -> tuple[CheckSource, ...]:
        nonlocal sources
        sources = build_sources(**inputs)
        return sources

    def record_names(inspection: Any) -> tuple[str, ...]:
        nonlocal names
        names = find_names(inspection)
        return names

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(doctor_tools, "phase3_sources", record_sources)
        patch.setattr(doctor_tools, "provider_names", record_names)
        result = _run_captured([*argv, "--json"])
    return Run(result.envelope(), os.environ["PATH"], sources, names)


class HostTools(NamedTuple):
    """The programs the doctor probes, and where a healthy host's stubs of them are: the stubs that print a version,
    in ``working``, and in ``broken`` the ones that exit 1. A scenario's ``PATH`` links them, so each stub is written
    once and a new file is not the cost of each case."""

    programs: tuple[str, ...]
    working: Path
    broken: Path


class Healthy(NamedTuple):
    """The doctor on a host that has every program it probes, and the programs' stubs."""

    tools: HostTools
    run: Run


@pytest.fixture(scope="module")
def healthy(tmp_path_factory: pytest.TempPathFactory) -> Healthy:
    """The doctor's report on a healthy host, run once for the module: a world of its own and a ``PATH`` that holds a
    stub of each program the doctor probes. A first run on an empty ``PATH`` finds those programs, from the
    ``probe`` of each check source the doctor builds, so no list of them is kept here.

    PR-justified: the two doctor runs and the first exec of each new stub take 1 s on a laptop, once for the module;
    the contract is that every doctor check and fix agrees with the registry, and a PR that adds a check or a fix
    must see its own break, as the merge queue ejected seven groups for lack of it, so the nightly run is too late."""
    root = tmp_path_factory.mktemp("healthy")
    with pytest.MonkeyPatch.context() as patch:
        world = _build_world(root / "world", patch)
        _host_folders(world, patch)
        empty = root / "empty"
        empty.mkdir()
        patch.setenv("PATH", str(empty))
        found = _run_recording_doctor(("doctor",))
        programs = tuple(
            dict.fromkeys(source.probe.program for source in found.sources if source.probe is not None)
        )
        tools = HostTools(programs, root / "working", root / "broken")
        for folder, broken in ((tools.working, False), (tools.broken, True)):
            folder.mkdir()
            for program in programs:
                _program_stub(folder, program, broken=broken)
        patch.setenv("PATH", str(tools.working))
        baseline = _run_recording_doctor(("doctor",))
    refused = {
        program: check["status"]
        for program in programs
        for source in baseline.sources
        if source.probe is not None and source.probe.program == program
        for check in baseline.checks
        if check["id"] == source.id and check["status"] != "pass"
    }
    if refused:
        pytest.fail(
            "the healthy host's stub is not accepted by the check that probes it: "
            + ", ".join(f"{program} ({status})" for program, status in refused.items()),
            pytrace=False,
        )
    return Healthy(tools, baseline)


def _observe(  # noqa: PLR0913  (the fixtures of one run)
    name: str,
    tools: HostTools,
    make_world: Callable[..., World],
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Run:
    """Scenario ``name``'s command on a host that ``_prepare`` made from the healthy host's ``tools``."""
    scenario = SCENARIOS[name]
    monkeypatch.setattr(celcompile, "_installed", lambda: None)
    monkeypatch.delenv(celcompile.ENVIRONMENT_VARIABLE, raising=False)
    world = make_world()
    _prepare(scenario, world, tmp_path, monkeypatch, tools)
    if scenario.no_registry:
        request.getfixturevalue("no_registry")
    return _run_recording_doctor(scenario.argv)


EDGE_CODES = {
    edge_module.PROJECT_REQUIRED: "the edge refuses a command that needs a project, before any tool runs",
    EDGE_FAILED: "the edge fails before it dispatches, and no tool's catalogue could hold the code",
}
"""The two codes the CLI's edge raises itself, which the catalogue of ``benchhand_core`` doesn't hold, each with why:
``benchhand.cli`` declares them as constants."""


def _undeclared_codes(envelope: Mapping[str, Any]) -> list[str]:
    """The finding codes of an envelope that the catalogue of codes (``benchhand_core.codes``) and the edge
    (``EDGE_CODES``) don't declare: the code of each finding, and the ``code`` fact of each doctor check."""
    emitted = [finding["code"] for finding in envelope.get("findings", [])]
    payload = envelope.get("payload")
    checks = payload.get("checks", []) if isinstance(payload, dict) else []
    emitted += [
        fact["value"] for check in checks for fact in check.get("facts", []) if fact["name"] == "code"
    ]
    return sorted(set(emitted) - finding_codes.CODES.keys() - EDGE_CODES.keys())


@pytest.mark.parametrize("name", SCENARIOS)
def test_fix_inventory(  # noqa: PLR0913  (the fixtures of one run)
    name: str,
    healthy: Healthy,
    make_world: Callable[..., World],
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Each scenario's command emits a fix, every finding code it emits is one the catalogue declares, no fix names
    mise, and each command a fix tells the user to run is one the app accepts. A scenario that names a finding it
    must emit (``must_emit``) emits it, for its next action carries a fix of its own. The fixes themselves aren't
    listed here: a doctor scenario's are judged against the registry in ``test_doctor_fixes_follow_the_registry``."""
    run = _observe(name, healthy.tools, make_world, request, monkeypatch, tmp_path)
    pairs = sorted(_fixes_in(run.envelope))

    assert pairs, "the scenario emits no fix, so it checks nothing"
    assert [pair for pair in pairs if _mentions_mise(pair[1])] == []
    assert [pair for pair in pairs if _unrunnable(pair[1])] == []
    assert _undeclared_codes(run.envelope) == []
    must_emit = SCENARIOS[name].must_emit
    assert must_emit is None or must_emit in [finding["code"] for finding in run.envelope["findings"]]


FIRING = frozenset({"warn", "fail", "unknown"})
"""The statuses of a check that says something is wrong and so carries a fix."""
DOCTOR_SCENARIOS = [
    name for name, scenario in SCENARIOS.items() if scenario.argv == ("doctor",) and not scenario.no_registry
]
"""The scenarios whose doctor makes a report: the one with an unreadable registry stops before the doctor runs."""


def _firing(checks: Iterable[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    """The checks that say something is wrong, by id."""
    return {check["id"]: check for check in checks if check["status"] in FIRING}


def _names(fix: str, subject: str) -> bool:
    """Whether ``fix`` names ``subject`` as a word, in any case: ``git`` is in "Install git," and not in "gitignore",
    and ``kernel`` is not in ``kernel-cadquery``."""
    return re.search(rf"(?<![\w-]){re.escape(subject)}(?![\w-])", fix, re.IGNORECASE) is not None


def _created_by(scenario: Scenario, run: Run, healthy: Run) -> set[str]:
    """The ids of the checks whose condition the scenario creates, read from the registry the doctor ran: the checks
    that probe a program the healthy host has on its ``PATH`` and this host lacks or has broken, and the
    configuration check when the scenario writes a user file. A check that fires on the healthy host already, such as
    one that doesn't read a stub's version, is not created by the scenario."""
    probed = {source.probe.program for source in run.sources if source.probe is not None}
    lost = {
        program
        for program in probed
        if shutil.which(program, path=healthy.path) and not shutil.which(program, path=run.path)
    }
    if scenario.broken_uv:
        lost.add(BROKEN_PROGRAM)
    created = {
        source.id for source in run.sources if source.probe is not None and source.probe.program in lost
    }
    if scenario.user_config is not None:
        created |= {source.id for source in run.sources if isinstance(source, ConfigCheck)}
    return created - _firing(healthy.checks).keys()


def _provider_of(run: Run) -> dict[str, str]:
    """The provider each provider check of the registry is for, by the check's id: the last segment of the id is the
    provider's id segment."""
    by_segment = {segment: name for name, segment in provider_id_segments(run.provider_names).items()}
    return {
        source.id: by_segment[source.id.rsplit(".", 1)[-1]]
        for source in run.sources
        if isinstance(source, ProviderEnvironmentCheck | ProviderManifestCheck)
        and source.id.rsplit(".", 1)[-1] in by_segment
    }


def _shape_problems(run: Run) -> list[str]:
    """Each registered check, and each provider's environment and manifest check, is in the report once, and a check
    that passes has no fix while one that warns, fails or is unknown has one."""
    ids = [check["id"] for check in run.checks]
    registered = {source.id: source for source in run.sources}
    problems = [
        f"{each} is in the report {count} times" for each, count in Counter(ids).items() if count != 1
    ]
    problems += [
        f"the registered check {each} is not in the report" for each in registered if each not in ids
    ]
    provider_of = _provider_of(run)
    for kind, label in ((ProviderManifestCheck, "manifest"), (ProviderEnvironmentCheck, "environment")):
        held = Counter(provider_of.get(source.id) for source in run.sources if isinstance(source, kind))
        problems += [
            f"the provider {name} has {held[name]} {label} checks"
            for name in run.provider_names
            if held[name] != 1
        ]
        problems += [
            f"{held[None]} {label} checks are for no provider the doctor found" for _ in [0] if held[None]
        ]
    for check in run.checks:
        fix = check.get("fix")
        if check["status"] == "pass" and fix:
            problems.append(f"{check['id']} passes and has the fix {fix!r}")
        if check["status"] in FIRING and not fix:
            problems.append(f"{check['id']} is {check['status']} and has no fix")
    return problems


def _condition_problems(scenario: Scenario, run: Run, healthy: Run) -> list[str]:
    """The checks that fire and didn't on the healthy host are those the scenario's condition creates, and the check
    of a program it lacks is ``fail`` when it is required and ``warn`` when it isn't: never the doctor's ``unknown``
    for a source that returned nothing. A scenario that only changes the ``PATH`` changes nothing else, so a check
    that fires on the healthy host fires here too; a user file can change which providers are selected, so a
    scenario that writes one is judged by what it adds alone."""
    registered = {source.id: source for source in run.sources}
    fired = _firing(run.checks)
    before = _firing(healthy.checks)
    expected = _created_by(scenario, run, healthy)
    created = fired.keys() - before.keys()
    problems = [f"{each} fires, and nothing in the scenario makes it" for each in sorted(created - expected)]
    problems += [f"{each} doesn't fire, and the scenario makes it" for each in sorted(expected - created)]
    if scenario.user_config is None:
        problems += [
            f"{each} fires on the healthy host, and not here" for each in sorted(before.keys() - fired.keys())
        ]
    for each in sorted(expected & created):
        source = registered[each]
        if source.probe is not None and fired[each]["status"] != ("fail" if source.required else "warn"):
            problems.append(f"{each} lacks its program and is {fired[each]['status']}")
    return problems


def _fix_problem(
    source: CheckSource | None, check: Mapping[str, Any], provider_of: Mapping[str, str]
) -> str | None:
    """What is wrong with the fix of ``check``, a check of ``source``, as the subject of its fix: see
    ``_subject_problems``."""
    each, fix = check["id"], check.get("fix") or ""
    if isinstance(source, ViewerCheck):
        return None if fix == VIEWER_FIX else f"{each} says {fix!r}, and its source declares {VIEWER_FIX!r}"
    if isinstance(source, ConfigCheck):
        lead = source.lead
        if lead is not None and fix == (lead.action if lead.action is not None else CONFIG_FIX_FALLBACK):
            return None
        return f"{each} says {fix!r}, and its finding says {lead and lead.action!r}"
    if source is not None and source.probe is not None:
        subjects = tuple(dict.fromkeys((source.probe.program, check["title"])))
        if any(_names(fix, subject) for subject in subjects):
            return None
        return f"the fix of {each} names neither {' nor '.join(subjects)}: {fix!r}"
    selects = isinstance(source, ProviderManifestCheck) and check["status"] == "skip"
    if (isinstance(source, ProviderEnvironmentCheck) or selects) and each in provider_of:
        if not _names(fix, provider_of[each]):
            return f"the fix of {each} doesn't name {provider_of[each]}: {fix!r}"
    return None


def _subject_problems(run: Run) -> list[str]:
    """A fix names its subject, whatever the check's status:
    - the viewer check's is the reinstall it declares (``VIEWER_FIX``);
    - the configuration check's is the action of the finding it takes its status from (``ConfigCheck.lead``), or the
      fallback it declares for a finding with none;
    - a program's names the program or the check's title;
    - a provider environment's, and a skipped provider manifest's (the provider is not selected, and the fix says to
      select it), names the provider, which the registration gives."""
    registered = {source.id: source for source in run.sources}
    provider_of = _provider_of(run)
    problems = [
        problem
        for check in run.checks
        if check.get("fix")
        or (check["status"] == "skip" and isinstance(registered.get(check["id"]), ProviderManifestCheck))
        if (problem := _fix_problem(registered.get(check["id"]), check, provider_of)) is not None
    ]
    return problems


def _finding_problems(run: Run) -> list[str]:
    """The doctor's findings (the codes that start ``doctor.``) are one for each check that fired, and none for any
    other subject; each says the fix of its check."""
    checks = {check["id"]: check for check in run.checks}
    found = [finding for finding in run.envelope.get("findings", []) if finding["code"].startswith("doctor.")]
    subjects = Counter(finding.get("subject") for finding in found)
    fired = _firing(run.checks).keys()
    problems = [
        f"{each} fired and has {subjects[each]} findings" for each in sorted(fired) if subjects[each] != 1
    ]
    problems += [
        f"{each} has {count} findings and didn't fire"
        for each, count in subjects.items()
        if each not in fired
    ]
    problems += [
        f"the finding {finding['code']} says {finding.get('action')!r}, and its check {finding['subject']} says "
        f"{checks[finding['subject']].get('fix')!r}"
        for finding in found
        if finding.get("subject") in checks and finding.get("action") != checks[finding["subject"]].get("fix")
    ]
    return problems


def _doctor_problems(scenario: Scenario, run: Run, healthy: Run) -> list[str]:
    """What is wrong with the doctor's report of ``run``, judged by the registry it ran and by the ``healthy`` run,
    with no list of checks or of fixes of its own. The rules hold for any check a registry holds."""
    return [
        *_shape_problems(run),
        *_condition_problems(scenario, run, healthy),
        *_subject_problems(run),
        *_finding_problems(run),
    ]


@pytest.mark.parametrize("name", DOCTOR_SCENARIOS)
def test_doctor_fixes_follow_the_registry(  # noqa: PLR0913  (the fixtures of one run)
    name: str,
    healthy: Healthy,
    make_world: Callable[..., World],
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """FR-010, FR-012: the checks the doctor reports in a scenario, and the fix of each, agree with the check sources
    and the providers the same call registered (``_doctor_problems``) and with the healthy host's report, not with a
    list kept here: a check or a provider that lands, or a fix reworded, needs no edit, and a check that goes missing,
    a finding that is dropped or invented, or a check that carries another subject's fix, fails."""
    run = _observe(name, healthy.tools, make_world, request, monkeypatch, tmp_path)
    assert run.checks, "the doctor made no report"

    assert _doctor_problems(SCENARIOS[name], run, healthy.run) == []


# --- test_flag_definitions ------------------------------------------------------------------------------------------


def _settings_keys() -> set[str]:
    """Each key of ``benchhand.toml`` at its place, ``<table>.<key>``, from the generated contract model."""
    keys: set[str] = set()
    for table, info in BenchhandConfig.model_fields.items():
        for model in (
            arg
            for arg in typing.get_args(info.annotation)
            if isinstance(arg, type) and issubclass(arg, BaseModel)
        ):
            keys.update(f"{table}.{key}" for key in model.model_fields)
    return keys


def _option_names() -> set[str]:
    return {
        opt for command in LEAVES.values() for param in command.params for opt in getattr(param, "opts", ())
    }


def test_flag_definitions() -> None:
    """FR-016: each flag has one typed definition, with its key, default, kind, owner and removal date."""
    defined = [value for value in vars(flags).values() if isinstance(value, flags.BooleanFlag)]
    assert sorted(flag.key for flag in defined) == sorted(flag.key for flag in flags.FLAGS)
    assert len({flag.key for flag in flags.FLAGS}) == len(flags.FLAGS)
    for flag in flags.FLAGS:
        assert flag.key and flag.owner, flag
        assert type(flag.default) is bool
        assert flag.kind == "release"
        assert type(flag.remove_by) is date


def _payload(result: Result) -> dict[str, Any]:
    """The payload of an envelope whose status is ``ok``."""
    envelope = result.envelope()
    assert envelope["status"] == "ok", result.out
    payload: dict[str, Any] = envelope["payload"]
    return payload


def _limits(result: Result) -> dict[str, tuple[Any, Any]]:
    """The value and the source of each limit a ``config list`` envelope holds."""
    return {limit["name"]: (limit["value"], limit["source"]) for limit in _payload(result)["limits"]}


def _provider_checks(result: Result) -> dict[str, str]:
    """The status of each provider check a ``doctor`` envelope holds."""
    checks = _payload(result)["checks"]
    return {check["id"]: check["status"] for check in checks if check["id"].startswith("provider.")}


PROVIDER_SELECT_VARIABLES = (
    "BENCHHAND_PROVIDERS_SELECT",
    "BENCHHAND_PROVIDERS__SELECT",
    "BENCHHAND_PROVIDER_SELECT",
    "BENCHHAND_PROVIDER",
    "BENCHHAND_SELECT",
    "PROVIDERS_SELECT",
)
"""The variables an override of ``providers.select`` could read: the table and the key, in the spellings of a limit's."""


def _limit_variables(key_path: tuple[str, str]) -> list[str]:
    table, name = key_path
    spellings = [f"{table}_{name}", f"{table}.{name}", name, f"BENCHHAND_{table}_{name}", f"BENCHHAND_{name}"]
    return [
        *(spelling.upper().replace(".", "_") for spelling in spellings),
        f"BENCHHAND_{table}__{name}".upper(),
    ]


def test_flag_definitions_no_setting_has_an_option_or_a_variable(
    make_world: Callable[..., World],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-061: a layer sets a setting by file precedence, and `--limit` is the one option that sets a limit. No setting
    has an option named after it, and no environment variable that an override would read changes what a command
    reports as effective: the value and source of each limit, and the provider checks that ``providers.select`` would
    narrow."""
    keys = _settings_keys() | {entry.name for entry in REGISTRY.entries()}
    assert {"audit.retention_days", "providers.select"} <= keys
    spellings = {
        f"--{spelling}"
        for key in keys
        for table, _, name in [key.partition(".")]
        for spelling in (key.replace("_", "-"), name.replace("_", "-"), f"{table}-{name}".replace("_", "-"))
    }
    assert sorted(_option_names() & spellings) == []
    make_world()
    limits = _limits(run_main(["config", "list", "--json"], capsys))
    checks = _provider_checks(run_main(["doctor", "--json"], capsys))
    assert checks["provider.manifest.freecad"] == "pass", (
        "the shipped providers are selected, so a narrowing shows"
    )
    assert {name: source for name, (_, source) in limits.items()} == dict.fromkeys(limits, "default")
    for entry in REGISTRY.entries():
        default = limits[entry.name][0]
        other = (
            default - 1 if default > entry.minimum else default + 1
        )  # a value the limit allows, but not its own
        for variable in _limit_variables(entry.key_path):
            monkeypatch.setenv(variable, str(other))
    for variable in PROVIDER_SELECT_VARIABLES:
        monkeypatch.setenv(variable, "kernel-cadquery")

    assert _limits(run_main(["config", "list", "--json"], capsys)) == limits
    got = run_main(["config", "get", "chain.max_arguments_bytes", "--json"], capsys)
    assert [(limit["value"], limit["source"]) for limit in _payload(got)["limits"]] == [
        limits["chain.max_arguments_bytes"]
    ]
    assert _provider_checks(run_main(["doctor", "--json"], capsys)) == checks
