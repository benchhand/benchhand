# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The CLI-wide checks of spec 009 (bead bhn-mol-rk7c.3; plan B10; task review T11 and T12; critique C6): each runs
over every command that ``cli_app`` registers, found by walking the Typer app, so a command that lands is checked
with no edit here beyond what it needs (an argument it requires, an allowlist row, an inventory entry).

- ``test_admin_audit_matrix``: each admin command leaves one audit entry for each call it chains (FR-070), and the
  chain's ``chain.audit.not_written`` finding with the outcome unchanged when the log can't be written. Help, a usage
  error and an edge failure before dispatch make no call and leave no entry.
- ``test_write_allowlist``: each command run on a snapshot of a project writes only what FR-002 allows it.
- ``test_help_and_fix_inventory``: every command's help and every fix a scenario makes a command emit is checked
  against ``data/fix_inventory.toml``, the owner's approved inventory. A fix the inventory doesn't list fails, and
  none names mise (FR-010, FR-012, SC-001).
- ``test_flag_definitions``: one typed definition per flag (FR-016), and no setting has an option or an environment
  variable of its own (FR-061).

Not covered yet, each by the commands FR-001 lists but the app doesn't register: ``serve``, ``install``,
``policy get`` and ``policy set``. ``provider trust`` is removed (ADR-0026, cut 6.2). The read-only and the provider
subcommands are mounted per run from a registry and the providers found, so ``cli_app`` doesn't hold them."""

from __future__ import annotations

import fnmatch
import io
import json
import re
import tomllib
import typing
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, fields, replace
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

import pytest
import typer.main
import yaml
from benchhand import flags
from benchhand.cli import cli_app, main
from benchhand.cli import edge as edge_module
from benchhand.cli.edge import Host
from benchhand.server import serve as serve_module
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.env.setup_schema import SetupStep
from benchhand_core.cel import compile as celcompile
from benchhand_core.config.limits import REGISTRY, LimitEntry
from benchhand_core.env import setup_tool as env_tools
from benchhand_core.env.setup import SetupContext, StepDone, StepOutcome
from benchhand_core.env.steps import StorageSource
from benchhand_core.middleware import Chain
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.project.open import Opened, open_project
from pydantic import BaseModel
from typer._click.core import Command

REPO_ROOT = Path(__file__).resolve().parents[3]
DISPATCH = REPO_ROOT / "tests" / "fixtures" / "cel" / "stale" / "dispatch.cel.toml"
PRODUCT = REPO_ROOT / (
    "packages/benchhand-contracts/src/benchhand_contracts/examples/record/product.examples.json"
)
INVENTORY = Path(__file__).parent / "data" / "fix_inventory.toml"
AUDIT = ("project/.benchhand/logs/audit/*.jsonl", "state/benchhand/logs/audit/*.jsonl")
"""Where the chain writes the audit entry of a call, relative to a world's folder: in the project's folder for a call
that is bound to a project, else in the user's state folder (spec 011, FR-045)."""
NOT_WRITTEN = "chain.audit.not_written"
LEAVES_OK = (0, "ok")
"""The exit code and the envelope status of every command the matrix and the allowlist run."""


# --- the commands, found from the app -------------------------------------------------------------------------------


def _leaves() -> dict[tuple[str, ...], Command]:
    """Every registered leaf command by its words, such as ``("config", "get")``."""
    found: dict[tuple[str, ...], Command] = {}

    def walk(command: Command, path: tuple[str, ...]) -> None:
        children = getattr(command, "commands", None)
        if not children:
            found[path] = command
            return
        for name, child in children.items():
            walk(child, (*path, name))

    walk(typer.main.get_command(cli_app), ())
    return found


LEAVES = _leaves()
REQUIRED = {
    ("config", "get"): ("audit.retention_days",),
    ("config", "set"): ("audit.retention_days", "7"),
    ("debug", "call"): ("env.doctor",),
    ("replay",): ("--resume",),
}
"""The arguments a command can't run without. The rest of its command line is the run's."""


def _words(path: tuple[str, ...]) -> list[str]:
    return [*path, *REQUIRED.get(path, ())]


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

    def audit_files(self) -> list[Path]:
        return sorted(self.root.rglob("*.jsonl"))

    def audit_entries(self) -> list[dict[str, Any]]:
        return [json.loads(line) for file in self.audit_files() for line in file.read_text().splitlines()]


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
    directory. ``layout="v8"`` is a project ``open_project`` made, with one rule list; ``"old"`` is a project of the
    prototype's layout, with a product record that has no main line, which the storage step of setup restores."""
    counter = iter(range(100))

    def make(layout: str = "v8") -> World:
        root = tmp_path / f"world{next(counter)}"
        world = World(root)
        world.project.mkdir(parents=True)
        for name, folder in {
            "XDG_CONFIG_HOME": "config",
            "XDG_STATE_HOME": "state",
            "XDG_CACHE_HOME": "cache",
        }.items():
            monkeypatch.setenv(name, str(root / folder))
        if layout == "old":
            _old_layout(world.project)
        else:
            (world.project / "rules").mkdir()
            (world.project / "rules" / "dispatch.cel.toml").write_bytes(DISPATCH.read_bytes())
            opened = open_project(world.project, init=True)
            assert isinstance(opened, Opened), opened
        monkeypatch.chdir(world.project)
        return world

    return make


def _old_layout(project: Path) -> None:
    (project / "design").mkdir()
    cases: Any = json.loads(PRODUCT.read_text())["cases"]
    product: dict[str, Any] = cases[0]["valid"][0]
    product.pop("storage", None)
    (project / "design" / "product.yaml").write_text(yaml.safe_dump(product, sort_keys=False))
    (project / "benchhand.toml").write_text("[audit]\nretention_days = 30\n")


def run_main(argv: Sequence[str], capsys: pytest.CaptureFixture[str]) -> Result:
    """``main(argv)`` as the console script runs it: the exit code, stdout and stderr."""
    code = 0
    try:
        main(list(argv))
    except SystemExit as leave:
        code = leave.code if isinstance(leave.code, int) else 1
    captured = capsys.readouterr()
    return Result(code, captured.out, captured.err)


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
    """``mcp`` serves a client that sends nothing: standard input ends at once, as the server's tests give it."""
    real = serve_module.serve
    monkeypatch.setattr(serve_module, "serve", lambda edge: real(edge, stdin=io.BytesIO(b"")))


@pytest.fixture
def selected_celcheck(celcheck: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The compile tool built from ``tools/celcheck/``, selected as spec 002's lookup allows, with no installed wheel.
    A row that needs it names the fixture in a mark, so the session's build runs before any test changes ``HOME``."""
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
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (OneStep(),))


# --- test_admin_audit_matrix ----------------------------------------------------------------------------------------


class Admin(NamedTuple):
    """An admin command, the tool it calls, how many calls one run makes, and whether it needs the compile tool."""

    argv: tuple[str, ...]
    tool: str
    calls: int = 1
    needs_celcheck: bool = False


ADMIN = {
    "setup": Admin(("setup", "--yes"), "env.setup", calls=2),
    "rules compile": Admin(("rules", "compile"), "rules.compile", needs_celcheck=True),
    "config list": Admin(("config", "list"), "config.list"),
    "config get": Admin(("config", "get", "audit.retention_days"), "config.get"),
    "config set": Admin(("config", "set", "audit.retention_days", "7"), "config.set"),
    "recovered list": Admin(("recovered", "list"), "recovered.list"),
    "recovered clear": Admin(("recovered", "clear", "--all"), "recovered.clear"),
}
UNMOUNTED = {
    "env.warm": "`doctor --warm` isn't built",
    "provider.cli_admin": "a provider's admin subcommands are mounted per run from the providers found",
}
"""The admin tools no command of ``cli_app`` calls yet, and why."""


def _admin_tools() -> set[str]:
    registry = json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_text(encoding="utf-8"))
    return {
        entry["descriptor"]["name"] for entry in registry["tools"] if entry["descriptor"]["access"] == "admin"
    }


def test_the_matrix_covers_every_admin_tool_and_each_row_is_a_command() -> None:
    """The matrix can't drop an admin tool: each one the registry holds has a row or a stated reason, and each row
    runs a command the app registers."""
    assert _admin_tools() == {row.tool for row in ADMIN.values()} | set(UNMOUNTED)
    for row in ADMIN.values():
        assert tuple(word for word in row.argv if not word.startswith("-")) in {
            (*path, *REQUIRED.get(path, ())) for path in LEAVES
        } | set(LEAVES), row.argv


class Mode(NamedTuple):
    name: str
    tail: tuple[str, ...]
    code: int


NO_CALL = {
    "help": Mode("help", ("--help",), 0),
    "usage error": Mode("usage error", ("--no-such-option",), 2),
    "edge failure": Mode("edge failure", ("--json",), 2),
}


@pytest.mark.usefixtures("one_step_setup")
class TestAdminAuditMatrix:
    """Each case is one command in one mode, in a world of its own. The setup source is one that writes nothing."""

    @pytest.fixture(params=[name for name, row in ADMIN.items() if not row.needs_celcheck])
    def command(self, request: pytest.FixtureRequest) -> str:
        """The command of a case: each admin command that needs no compile tool."""
        return str(request.param)

    def test_admin_audit_matrix(
        self,
        command: str,
        make_world: Callable[..., World],
        capsys: pytest.CaptureFixture[str],
        chain_calls: list[str],
    ) -> None:
        """A writable log: one audit entry for each call the command chained, and no ``chain.audit.not_written``."""
        row = ADMIN[command]
        world = make_world()

        result = run_main([*row.argv, "--json"], capsys)

        assert (result.code, result.envelope()["status"]) == LEAVES_OK, result.out
        assert result.finding_codes() == []
        assert chain_calls == [row.tool] * row.calls
        assert [(entry["tool"], entry["status"]) for entry in world.audit_entries()] == [
            (row.tool, "ok")
        ] * row.calls

    def test_admin_audit_matrix_unwritable(
        self,
        command: str,
        make_world: Callable[..., World],
        capsys: pytest.CaptureFixture[str],
        chain_calls: list[str],
    ) -> None:
        """An unwritable log: the same calls, the finding of the chain, no entry, and the outcome as it was."""
        row = ADMIN[command]
        world = make_world()
        for folder in (world.project / ".benchhand", world.root / "state" / edge_module.APP_NAME):
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "logs").write_text("a file where the logs folder goes")

        result = run_main([*row.argv, "--json"], capsys)

        assert (result.code, result.envelope()["status"]) == LEAVES_OK, result.out
        assert result.finding_codes() == [NOT_WRITTEN]
        assert chain_calls == [row.tool] * row.calls
        assert world.audit_files() == []

    @pytest.mark.parametrize("mode", NO_CALL.values(), ids=NO_CALL)
    def test_help_a_usage_error_and_an_edge_failure_make_no_call(  # noqa: PLR0913  (the fixtures of one run)
        self,
        command: str,
        mode: Mode,
        make_world: Callable[..., World],
        request: pytest.FixtureRequest,
        capsys: pytest.CaptureFixture[str],
        chain_calls: list[str],
    ) -> None:
        row = ADMIN[command]
        world = make_world()
        if mode.name == "edge failure":
            request.getfixturevalue("no_registry")

        result = run_main([*row.argv, *mode.tail], capsys)

        assert result.code == mode.code, result.err
        assert chain_calls == []
        assert world.audit_files() == []


@pytest.mark.usefixtures("selected_celcheck")
class TestAdminAuditMatrixOfTheCompile(TestAdminAuditMatrix):
    """The rows that need the compile tool, which the session builds before any test changes ``HOME``."""

    @pytest.fixture(params=[name for name, row in ADMIN.items() if row.needs_celcheck])
    def command(self, request: pytest.FixtureRequest) -> str:
        """The command of a case: each admin command that needs the compile tool."""
        return str(request.param)


# --- test_write_allowlist -------------------------------------------------------------------------------------------


class Write(NamedTuple):
    """A command line, the files FR-002 lets it write besides the audit entry of each call it chains (patterns relative
    to the world's folder), and the files it must write, which proves the snapshot sees a write."""

    argv: tuple[str, ...]
    allowed: tuple[str, ...] = ()
    must: tuple[str, ...] = ()
    audited: bool = True
    layout: str = "v8"
    needs_celcheck: bool = False
    needs_one_step: bool = False
    stdin: bool = False


RECORD = "project/design/*"
"""FR-002: the folder of the record, which only ``debug call`` writes under (through a tool)."""
USER_FILE = "config/benchhand/benchhand.toml"
ALLOWED_WRITES = [
    Write(("version",), audited=False),
    Write(("doctor",)),
    Write(("mcp",), audited=False, stdin=True),
    Write(("config", "list")),
    Write(("config", "get", "audit.retention_days")),
    # FR-002 and ADR-0024: `config set` writes only a benchhand.toml, here the user's.
    Write(("config", "set", "audit.retention_days", "7"), (USER_FILE,), (USER_FILE,)),
    Write(("debug", "call", "env.doctor"), (RECORD,)),
    Write(("recovered", "list")),
    Write(("recovered", "clear", "--all")),
    Write(("replay", "--resume")),
    # `rules compile` writes only the bundle of each list it compiles.
    Write(
        ("rules", "compile"),
        ("project/rules/*.celbundle.json",),
        ("project/rules/dispatch.celbundle.json",),
        needs_celcheck=True,
    ),
    # `setup` without a consent changes nothing; with one it writes what its steps write, here none.
    Write(("setup",)),
    Write(("setup", "--yes"), needs_one_step=True),
]


def _snapshot(roots: Mapping[str, Path]) -> dict[str, bytes]:
    """Every file under each root, by its root's label and its path."""
    return {
        f"{label}/{path.relative_to(root).as_posix()}": path.read_bytes()
        for label, root in roots.items()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _changed(before: Mapping[str, bytes], after: Mapping[str, bytes]) -> set[str]:
    return {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}


def _unlisted(changed: set[str], patterns: Sequence[str]) -> list[str]:
    return sorted(name for name in changed if not any(fnmatch.fnmatchcase(name, p) for p in patterns))


def _snapshot_roots(world: World, home: Path) -> dict[str, Path]:
    """The world's folders, labelled as the allowlist names them, and the home folder, where nothing may be written."""
    return {
        "project": world.project,
        "config": world.root / "config",
        "state": world.root / "state",
        "home": home,
    }


def _matches(name: str, patterns: Sequence[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


def _takes_json(argv: Sequence[str]) -> bool:
    """Whether the command ``argv`` starts with has ``--json``."""
    [path] = [path for path in LEAVES if tuple(argv[: len(path)]) == path]
    return any("--json" in getattr(param, "opts", ()) for param in LEAVES[path].params)


def _check_writes(row: Write, world: World, home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    roots = _snapshot_roots(world, home)
    before = _snapshot(roots)

    result = run_main([*row.argv, *(["--json"] if _takes_json(row.argv) else [])], capsys)

    assert result.code in {0, 1}, result.err
    changed = _changed(before, _snapshot(roots))
    audit = AUDIT if row.audited else ()
    assert _unlisted(changed, (*audit, *row.allowed)) == []
    assert row.audited == any(_matches(name, AUDIT) for name in changed), sorted(changed)
    for pattern in row.must:
        assert _matches_any(changed, pattern), (pattern, sorted(changed))


def _matches_any(names: set[str], pattern: str) -> bool:
    return any(fnmatch.fnmatchcase(name, pattern) for name in names)


@pytest.mark.parametrize(
    "row", [row for row in ALLOWED_WRITES if not row.needs_celcheck], ids=lambda row: " ".join(row.argv)
)
def test_write_allowlist(
    row: Write,
    make_world: Callable[..., World],
    request: pytest.FixtureRequest,
    capsys: pytest.CaptureFixture[str],
    private_user_state: Path,
) -> None:
    """Each command, run on a snapshot of a project, changes no file but those FR-002 lets it write."""
    for needed, fixture in ((row.needs_one_step, "one_step_setup"), (row.stdin, "served_empty")):
        if needed:
            request.getfixturevalue(fixture)
    _check_writes(row, make_world(row.layout), private_user_state, capsys)


@pytest.mark.usefixtures("selected_celcheck")
def test_write_allowlist_of_rules_compile(
    make_world: Callable[..., World], capsys: pytest.CaptureFixture[str], private_user_state: Path
) -> None:
    """``rules compile`` writes only the bundle of each list it compiles (FR-002)."""
    [row] = [row for row in ALLOWED_WRITES if row.needs_celcheck]
    _check_writes(row, make_world(row.layout), private_user_state, capsys)


def test_every_command_has_a_row_in_the_allowlist() -> None:
    """The allowlist can't miss a command: each leaf the app registers is the start of a row's command line."""
    rows = [row.argv for row in ALLOWED_WRITES]
    assert [path for path in LEAVES if not any(argv[: len(path)] == path for argv in rows)] == []


def test_setup_writes_the_managed_files_the_storage_step_restores(
    make_world: Callable[..., World],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    private_user_state: Path,
) -> None:
    """FR-002 lets ``setup`` write the main line and, through project storage, the managed files (FR-039). A run with
    consent and the real storage step, on a project with no managed files, writes them and nothing else."""
    monkeypatch.setattr(env_tools, "installed_sources", lambda: (StorageSource(),))
    world = make_world("old")
    roots = _snapshot_roots(world, private_user_state)
    before = _snapshot(roots)

    result = run_main(["setup", "--yes", "--json"], capsys)

    assert (result.code, result.envelope()["status"]) == LEAVES_OK, result.out
    changed = _changed(before, _snapshot(roots))
    managed = (
        "project/.benchhand/.gitignore",
        "project/.benchhand/.gitattributes",
        "project/.benchhand/lock",
    )
    assert _unlisted(changed, (*AUDIT, *managed, "project/design/product.yaml")) == []
    assert "project/.benchhand/.gitignore" in changed


# --- test_help_and_fix_inventory ------------------------------------------------------------------------------------


def _inventory() -> dict[str, Any]:
    return tomllib.loads(INVENTORY.read_text(encoding="utf-8"))


def _first_sentence(text: str) -> str:
    return " ".join(text.split())


def _mentions_mise(text: str) -> bool:
    return re.search(r"\bmise\b", text, re.IGNORECASE) is not None


def _help_texts(command: Command) -> list[str]:
    """The help a command carries: its own and each option's and argument's."""
    texts = [command.help or "", *(getattr(param, "help", None) or "" for param in command.params)]
    for child in getattr(command, "commands", {}).values():
        texts.extend(_help_texts(child))
    return texts


def test_help_and_fix_inventory_lists_every_command_with_its_approved_help() -> None:
    """FR-012: each command's help says what it does. The inventory holds the opening of each command's help, and the
    commands it lists are the ones the app registers, so a command that lands needs an approved entry."""
    approved = {tuple(entry["path"].split()): entry["help"] for entry in _inventory()["command"]}
    assert set(approved) == set(LEAVES)
    for path, command in LEAVES.items():
        assert _first_sentence(command.help or "").startswith(approved[path]), path


def test_no_command_help_mentions_mise() -> None:
    """FR-010, FR-012: each command has help, and none of it, an option's included, mentions mise."""
    assert [path for path, command in LEAVES.items() if not (command.help or "").strip()] == []
    texts = _help_texts(typer.main.get_command(cli_app))
    assert [text for text in texts if _mentions_mise(text)] == []


def _runs_a_command(runs: str) -> bool:
    """Whether ``runs`` is a command line of this CLI: ``benchhand``, the words of a registered command and only
    options that command has."""
    words = runs.split()
    if not words or words[0] != "benchhand":
        return False
    path = tuple(word for word in words[1:] if not word.startswith("-"))
    command = LEAVES.get(path)
    options = {opt for param in (command.params if command else ()) for opt in getattr(param, "opts", ())}
    return command is not None and all(word in options for word in words[1:] if word.startswith("-"))


def test_every_inventory_entry_is_runnable_or_a_listed_manual_step() -> None:
    """SC-001: a fix in the inventory names a command of this CLI that its text holds, or one of the inventory's
    manual steps. It names no mise."""
    inventory = _inventory()
    manual = {step["id"] for step in inventory["manual_step"]}
    assert len(manual) == len(inventory["manual_step"])
    for entry in inventory["fix"]:
        assert ("runs" in entry) != ("manual" in entry), entry["text"]
        if "runs" in entry:
            assert _runs_a_command(entry["runs"]), entry["runs"]
            assert entry["runs"] in entry["text"].replace("`", ""), entry["text"]
        else:
            assert entry["manual"] in manual, entry["text"]
    texts = [entry["text"] for entry in inventory["fix"]] + [
        step["text"] for step in inventory["manual_step"]
    ]
    assert len(set(texts)) == len(texts)
    assert [text for text in texts if _mentions_mise(text)] == []


def _fixes_in(node: Any) -> Iterator[str]:
    """Each fix an envelope holds: a finding's action, a check's or a step's fix, and the retry of an action that
    needs the user."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in {"fix", "action"} and isinstance(value, str):
                yield value
            elif key == "next_actions":
                yield from (item["reason"] for item in value if item.get("needs_user"))
            else:
                yield from _fixes_in(value)
    elif isinstance(node, list):
        for item in node:
            yield from _fixes_in(item)


def _manual_steps_in(node: Any) -> Iterator[str]:
    """The id of each manual step of a setup plan an envelope holds."""
    if isinstance(node, dict):
        if node.get("kind") == "manual" and isinstance(node.get("id"), str):
            yield node["id"]
        for value in node.values():
            yield from _manual_steps_in(value)
    elif isinstance(node, list):
        for item in node:
            yield from _manual_steps_in(item)


class Scenario(NamedTuple):
    """A command line that makes a command emit fixes, on a host that lacks what the fixes are for."""

    argv: tuple[str, ...]
    bare_path: bool = False
    """The host has no tool on ``PATH``: no uv, git or FreeCAD."""
    no_registry: bool = False
    user_config: str | None = None
    """The text of the user's ``benchhand.toml``."""
    outside_project: bool = False


SCENARIOS = {
    "doctor, no tools on PATH": Scenario(("doctor",), bare_path=True),
    "setup, no consent, no tools on PATH": Scenario(("setup",), bare_path=True),
    "rules compile, no compile tool": Scenario(("rules", "compile")),
    "config get, an unknown limit": Scenario(("config", "get", "no.such")),
    "config set, a value out of range": Scenario(("config", "set", "chain.max_arguments_bytes", "0")),
    "config list, a folder that is no project": Scenario(("config", "list", "--project", "nowhere")),
    "doctor, an unreadable registry": Scenario(("doctor",), no_registry=True),
    "doctor, a user file that doesn't parse": Scenario(("doctor",), user_config="[providers\n"),
    "config list, a user file that doesn't parse": Scenario(("config", "list"), user_config="[providers\n"),
    "rules compile outside a project": Scenario(("rules", "compile"), outside_project=True),
}


@pytest.mark.parametrize("scenario", SCENARIOS.values(), ids=SCENARIOS)
def test_help_and_fix_inventory(  # noqa: PLR0913  (the fixtures of one run)
    scenario: Scenario,
    make_world: Callable[..., World],
    request: pytest.FixtureRequest,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Each fix the scenario makes a command emit is in the approved inventory, each manual step of a setup plan is
    one of its manual steps, and none names mise. The inventory lists the fixes a command can emit; a fix that is
    new, or whose text changed, fails until the owner approves its entry."""
    monkeypatch.setattr(celcompile, "_installed", lambda: None)
    monkeypatch.delenv(celcompile.ENVIRONMENT_VARIABLE, raising=False)
    world = make_world()
    if scenario.bare_path:
        (tmp_path / "bare").mkdir()
        monkeypatch.setenv("PATH", str(tmp_path / "bare"))
    if scenario.no_registry:
        request.getfixturevalue("no_registry")
    if scenario.user_config is not None:
        world.config.mkdir(parents=True)
        (world.config / "benchhand.toml").write_text(scenario.user_config)
    if scenario.outside_project:
        outside = tmp_path / "outside"
        outside.mkdir()
        monkeypatch.chdir(outside)

    envelope = run_main([*scenario.argv, "--json"], capsys).envelope()

    inventory = _inventory()
    approved = {entry["text"] for entry in inventory["fix"]}
    emitted = sorted(set(_fixes_in(envelope)))
    assert emitted, "the scenario emits no fix, so it checks nothing"
    assert [fix for fix in emitted if fix not in approved] == []
    assert [fix for fix in emitted if _mentions_mise(fix)] == []
    steps = {step["setup_step"] for step in inventory["manual_step"] if "setup_step" in step}
    assert set(_manual_steps_in(envelope)) <= steps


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
    """FR-016: each flag has one typed definition, with its key, default, kind, owner and removal date, and the
    flags file that chooses the variants holds those flags and no other."""
    defined = [value for value in vars(flags).values() if isinstance(value, flags.BooleanFlag)]
    assert sorted(flag.key for flag in defined) == sorted(flag.key for flag in flags.FLAGS)
    assert len({flag.key for flag in flags.FLAGS}) == len(flags.FLAGS)
    hints = typing.get_type_hints(flags.BooleanFlag)
    assert [field.name for field in fields(flags.BooleanFlag)] == [
        "key",
        "default",
        "kind",
        "owner",
        "remove_by",
    ]
    assert (hints["key"], hints["default"], hints["owner"], hints["remove_by"]) == (str, bool, str, date)
    for flag in flags.FLAGS:
        assert flag.key and flag.owner, flag
        assert type(flag.default) is bool
        assert flag.kind == "release"
        assert type(flag.remove_by) is date
    shipped = yaml.safe_load(flags.FLAGS_FILE.read_text(encoding="utf-8"))["flags"]
    assert sorted(shipped) == sorted(flag.key for flag in flags.FLAGS)


def test_flag_definitions_no_setting_has_an_option_or_a_variable(
    make_world: Callable[..., World],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FR-061: a layer sets a setting by file precedence, and `--limit` is the one option that sets a limit. No setting
    has an option named after it, and no environment variable named after a limit changes its value."""
    keys = _settings_keys() | {entry.name for entry in REGISTRY.entries()}
    assert {"audit.retention_days", "providers.select"} <= keys
    options = _option_names()
    spellings = {
        f"--{spelling}"
        for key in keys
        for table, _, name in [key.partition(".")]
        for spelling in (key.replace("_", "-"), name.replace("_", "-"), f"{table}-{name}".replace("_", "-"))
    }
    assert sorted(options & spellings) == []
    world = make_world()
    for entry in REGISTRY.entries():
        table, name = entry.key_path
        for variable in (
            entry.name,
            f"{table}_{name}",
            f"BENCHHAND_{table}_{name}",
            f"BENCHHAND_{table}__{name}",
            name,
        ):
            monkeypatch.setenv(variable.upper().replace(".", "_"), str(entry.minimum))
    assert world.project.is_dir()

    result = run_main(["config", "list", "--json"], capsys)

    limits = result.envelope()["payload"]["limits"]
    assert {limit["name"] for limit in limits} == {entry.name for entry in REGISTRY.entries()}
    assert {limit["source"] for limit in limits} == {"default"}


def test_flag_definitions_a_limit_entry_declares_no_option_or_variable() -> None:
    """A registered limit is its name, owner, settings model, unit and ceiling: it has no field for an option or an
    environment variable, so none can be declared by it."""
    assert [field.name for field in fields(LimitEntry)] == [
        "name",
        "owner",
        "settings",
        "unit",
        "stated_ceiling",
    ]
