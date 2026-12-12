# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The edge: everything a command needs, settled once in ``main()`` before any command runs (spec 009, FR-011,
FR-013, FR-058, FR-061; research R1, R6, R14; data-model.md, "Runtime entities", ``Edge``).

It decides the flags, finds and loads both ``benchhand.toml`` files and resolves the project. ``build_chain`` of
spec 011's chain package binds the tool bodies to the run's ``EdgeInputs`` and builds the registry and the chain,
so the edge never holds a body (spec 011, FR-060). A command calls a tool through ``Edge.call``, whose
``CallContext`` has surface ``cli``, the project root or none, and the folders of the named roots
``user-config``, ``package`` and ``provider`` (spec 011, FR-065), and the user state directory from
``BENCHHAND_STATE_DIR``, read once (spec 011, FR-045). The edge evaluates every flag and reads the
host; benchhand-core takes the values.

A call that uses the configuration reports each file the loader read with the loader's digest
(``EdgeInputs.report_config``; FR-058). The configuration is read once: the file isn't read again, and the stamp
names the bytes the run used."""

from __future__ import annotations

import errno
import json
import os
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib.metadata import version
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.tool.registry_schema import BenchhandToolRegistryProvisional
from benchhand_core.config import SETTINGS_PROVIDER_PIN_IGNORED
from benchhand_core.config.limits import (
    REGISTRY,
    SETTINGS_LIMIT_NOT_APPLIED,
    ResolvedLimits,
    limit_refusals,
    resolve_limits,
)
from benchhand_core.config.load import (
    CONFIG_FILE,
    ConfigPaths,
    ConfigRead,
    LoadedConfig,
    load_config,
)
from benchhand_core.middleware import (
    CallContext,
    CallState,
    Chain,
    Envelope,
    InputModelMissing,
    NamedRoot,
    RegistryRefused,
    Surface,
    ToolRegistry,
    build_chain,
)
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.storage.layout import ProjectLayout
from platformdirs import user_config_path
from typer.core import TyperGroup

import benchhand
from benchhand.flags import FLAGS, FlagDecisions, decide, file_provider
from benchhand.state_dir import StateDirRefused, resolve_state_dir

if TYPE_CHECKING:
    from openfeature.provider import FeatureProvider

    # Typer bundles its own Click; ``typer.main.get_command`` gives its objects.
    from typer._click.core import Command, Context

APP_NAME = "benchhand"
RECORD_FOLDER = ProjectLayout(Path()).design.as_posix()
"""The record folder that marks a project, ``design/`` (spec 003, FR-001)."""
PROJECT_OPTION = "--project"
PROJECT_REQUIRED = "cli.project_required"
"""The refusal of a command that works on a project, run outside one (FR-011)."""
REGISTRY_UNREADABLE = "the tool registry can't be read"
"""Fixed text of an edge failure to read the tool registry; an OS error adds only its errno name."""
CONFIG_REPORTERS = frozenset({"doctor"})
"""The commands that report a configuration finding themselves, as a failed check (FR-063, FR-073, FR-076). Every
other command is refused when a file that exists gave no layer (``require_readable_settings``), sets a limit to a
value that can't be applied (``require_known_limits``) or has a limit in force at a value other than its default
(``require_default_limits``, ``STUB(bhn-ut5o)``), and prints any other finding on stderr and goes on. Each check
tells a reporter by ``reports_config``, the one rule."""
LIMITLESS_COMMANDS = frozenset({"version"})
"""The commands that read no limit, so a limit's value in force never reaches them: ``require_default_limits`` lets
them run with a limit raised. The invalid-value gate (``require_known_limits``) still refuses them (``STUB(bhn-ut5o)``:
every command not listed here reads every limit until its consumers read their resolved value)."""

ProjectOption = Annotated[
    Path | None,
    typer.Option(
        PROJECT_OPTION,
        metavar="DIR",
        help="The project folder, which holds design/; default: the working directory.",
    ),
]
"""The ``--project DIR`` option of a command that works on a project. ``main()`` reads the same option before
the command runs; the command passes its value to ``Edge.require_project``."""


class EdgeFailed(Exception):
    """The edge couldn't be built, such as when the tool registry refused to load; ``findings`` says why."""

    def __init__(self, findings: Sequence[Finding], message: str) -> None:
        self.findings = [finding.model_copy(deep=True) for finding in findings]
        super().__init__(message)


@dataclass(frozen=True)
class Host:
    """What the edge reads from the host and the installation, in one place so a test can give its own."""

    cwd: Path
    user_config_dir: Path
    """The platform's user configuration directory for benchhand, the folder of the ``user-config`` root."""
    home: Path | None
    package_dir: Path
    """The installed ``benchhand`` package, the folder of the ``package`` root."""
    flag_provider: Callable[[], FeatureProvider]
    registry_folder: Traversable = REGISTRY_FOLDER
    environ: Mapping[str, str] = field(default_factory=dict)
    """The process environment, read only for ``BENCHHAND_STATE_DIR``, once, when the edge is built."""

    @classmethod
    def current(cls) -> Host:
        """This process's host: the working directory, the platform's folders, the shipped flags file and the
        process environment."""
        return cls(
            cwd=Path.cwd(),
            user_config_dir=user_config_path(APP_NAME),
            home=Path.home(),
            package_dir=Path(benchhand.__file__).parent,
            flag_provider=file_provider,
            environ=os.environ,
        )


@dataclass(frozen=True)
class EdgeInputs:
    """What a body factory may bind into a tool body: the decisions and the configuration of this run, never
    the host. The configuration files are each file the loader read, user file first, with the digest of the
    bytes it parsed, including a file it couldn't use (critique C7)."""

    flags: FlagDecisions
    config_files: tuple[ConfigRead, ...]
    project_root: Path | None
    _config: BenchhandConfig

    def config(self) -> BenchhandConfig:
        """A copy of the merged configuration."""
        return self._config.model_copy(deep=True)

    def report_config(self, call: CallState) -> None:
        """Report each configuration file the loader read to the call's provenance, under the root and contained
        path that name the path the loader resolved and read, with the digest of the bytes it parsed (FR-058). The
        path is never resolved again. A file deleted since the load can't be stamped, so the call keeps running and
        its result carries no stamp, with ``chain.provenance.not_stamped``. One outside the roots raises
        ``InputOutsideRoots``."""
        for read in self.config_files:
            root, path = _place(call.context, read.resolved)
            try:
                call.report.pre_read_input(root, path, sha256=read.sha256)
            except FileNotFoundError:
                call.report.unstampable = "a configuration file was removed after it was loaded"


def _place(context: CallContext, resolved: Path) -> tuple[NamedRoot | None, str]:
    """The root and contained path that name ``resolved``, a path with links already resolved: under the project when
    it lies there, else under ``user-config``. A file under neither is given as it is, and ``pre_read_input``
    refuses it."""
    for root, folder in ((None, context.project_root), (NamedRoot.user_config, context.user_config_root)):
        if folder is not None and resolved.is_relative_to(top := _resolved(folder)):
            return root, resolved.relative_to(top).as_posix()
    return None, str(resolved)


@dataclass(frozen=True)
class Edge:
    """One run's settled state (data-model.md, ``Edge``): the flag decisions, the loaded configuration, the
    project root or none, the named roots' folders, the registry and the chain."""

    flags: FlagDecisions
    loaded: LoadedConfig[BenchhandConfig]
    limits: ResolvedLimits
    """Each registered limit's value in force from the user's and the project's file, and a finding for each value
    refused (FR-072, FR-073). No ``--limit`` layer yet (bhn-ut5o)."""
    project_given: Path | None
    """The ``--project`` value of the command line, or None."""
    project_root: Path | None
    """The resolved project folder, or None outside a project."""
    user_config_root: Path
    package_root: Path
    provider_root: Path | None
    state_dir: Path | None
    """The user state directory from ``BENCHHAND_STATE_DIR``, or None for the platform's user state folder (spec
    011, FR-045)."""
    registry: ToolRegistry
    chain: Chain
    benchhand_version: str
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    """One id for every call of this run."""

    def context(self) -> CallContext:
        """The context of one call from this run, with its own call id."""
        return CallContext(
            project_root=self.project_root,
            session_id=self.session_id,
            call_id=uuid.uuid4().hex,
            benchhand_version=self.benchhand_version,
            surface=Surface.cli,
            user_config_root=self.user_config_root,
            package_root=self.package_root,
            provider_root=self.provider_root,
            state_dir=self.state_dir,
        )

    def call(self, tool_name: str, raw_arguments: bytes) -> Envelope:
        """Run ``tool_name`` on the JSON bytes ``raw_arguments`` through the chain (spec 011, FR-022)."""
        return self.chain.call(tool_name, raw_arguments, self.context())

    def require_project(self, given: Path | None) -> Path:
        """The project root for a command that works on a project, whose ``--project`` value is ``given``. Outside
        a project, print the refusal with its fix and exit 1 (FR-011). A value that isn't the one ``main()`` read
        is a usage error, so a command never runs on a project the edge didn't resolve."""
        if given != self.project_given:
            raise typer.BadParameter(f"{PROJECT_OPTION}: give it once, as {PROJECT_OPTION} DIR")
        if self.project_root is None:
            where = "the folder given" if given is not None else "the working directory"
            typer.echo(
                f"error {PROJECT_REQUIRED}: {where} is not a project: it has no {RECORD_FOLDER}/ folder"
            )
            typer.echo(f"  fix: run this in a project folder, or name one with {PROJECT_OPTION} DIR")
            raise typer.Exit(1)
        return self.project_root


@dataclass(frozen=True)
class Invocation:
    """What the command line asks for, as the edge reads it before the command runs."""

    project: Path | None
    """The ``--project`` value of the command that runs, or None."""
    help: bool
    """Whether a command's ``--help`` was given, or a group that shows its help when given nothing was given
    nothing: no command runs, so the edge isn't built."""


def read_invocation(app: typer.Typer, argv: Sequence[str]) -> Invocation:
    """What ``argv`` asks of ``app``, read by Typer's own parser before any command runs: the command each word
    names, and each option with the arity it declares. It parses with ``resilient_parsing``, so no callback runs
    and nothing is printed. A command line the parser refuses asks for neither a project nor help; Typer then
    refuses it as a usage error, exit 2."""
    try:
        parsed = _parse(typer.main.get_command(app), list(argv))
    except typer.TyperException:
        return Invocation(project=None, help=False)
    project = _project_of(ctx for ctx, _ in reversed(parsed))
    last, words = parsed[-1]
    asks_help = any(_help_given(ctx) for ctx, _ in parsed) or (last.command.no_args_is_help and not words)
    return Invocation(project=project, help=asks_help)


def _project_of(contexts: Iterable[Context]) -> Path | None:
    """The ``--project`` value parsed by the first of ``contexts`` whose command has that option, or None."""
    for ctx in contexts:
        option = next((param for param in ctx.command.params if PROJECT_OPTION in param.opts), None)
        if option is not None and option.name is not None:
            value = ctx.params.get(option.name)
            return None if value is None else Path(value)
    return None


def _parse(command: Command, args: list[str]) -> list[tuple[Context, list[str]]]:
    """The context of each command ``args`` names, root first, each with the words it was given."""
    ctx = command.make_context(APP_NAME, list(args), resilient_parsing=True)
    parsed = [(ctx, args)]
    # The words left after a group's options are its command's name and words, as Typer's own invoke reads them.
    while isinstance(ctx.command, TyperGroup) and (rest := [*ctx._protected_args, *ctx.args]):
        name, sub, rest = ctx.command.resolve_command(ctx, rest)
        if sub is None:
            break
        ctx = sub.make_context(name, list(rest), parent=ctx, resilient_parsing=True)
        parsed.append((ctx, rest))
    return parsed


def _help_given(ctx: Context) -> bool:
    """Whether the command line gave the help option of the command of ``ctx``. The help option exposes no
    value, so its parameter source says it; Typer doesn't export the source enum, so its member is named."""
    option = ctx.command.get_help_option(ctx)
    source = None if option is None or option.name is None else ctx.get_parameter_source(option.name)
    return source is not None and source.name == "COMMANDLINE"


def resolve_project(given: Path | None, cwd: Path) -> Path | None:
    """The project folder: ``given`` (relative to ``cwd``), else ``cwd``, resolved, when it holds the record
    folder; else None."""
    try:
        folder = (cwd / given if given is not None else cwd).resolve()
        return folder if (folder / RECORD_FOLDER).is_dir() else None
    except (OSError, RuntimeError):
        return None


def build_edge(given: Path | None, host: Host) -> Edge:
    """Build the run's edge from the command line's ``--project`` value ``given`` and ``host``: decide every
    flag once, resolve the project, load the configuration and have the chain package bind the tool bodies and
    build the chain, so the edge never holds a body (spec 011, FR-060). Raises ``EdgeFailed`` when
    ``BENCHHAND_STATE_DIR`` is relative or when the tool registry or the chain can't be built. The edge checks the
    state directory first: before it decides a flag, reads a configuration file, runs a call or writes anything."""
    state_dir = _state_dir(host.environ)
    decisions = decide(host.flag_provider())
    project = resolve_project(given, host.cwd)
    user_config_root = _resolved(host.user_config_dir)
    paths = ConfigPaths(
        user_file=user_config_root / CONFIG_FILE,
        project_file=None if project is None else project / CONFIG_FILE,
        home=None if host.home is None else _resolved(host.home),
    )
    loaded = load_config(paths, limit_paths=REGISTRY.key_paths())
    limits = resolve_limits(loaded.layers)
    inputs = EdgeInputs(
        flags=decisions,
        config_files=loaded.reads,
        project_root=project,
        _config=loaded.config,
    )
    registry, chain = _chain(inputs, host.registry_folder)
    return Edge(
        flags=decisions,
        loaded=loaded,
        limits=limits,
        project_given=given,
        project_root=project,
        user_config_root=user_config_root,
        package_root=_resolved(host.package_dir),
        # STUB(bhn-cy83.1): no spec names the installed-provider root folder yet, so the provider root holds none.
        provider_root=None,
        state_dir=state_dir,
        registry=registry,
        chain=chain,
        benchhand_version=version(APP_NAME),
    )


def _state_dir(environ: Mapping[str, str]) -> Path | None:
    """The run's user state directory from ``environ`` (FR-045), a refusal mapped to ``EdgeFailed``."""
    try:
        return resolve_state_dir(environ)
    except StateDirRefused as refused:
        raise EdgeFailed([refused.finding], "the user state directory is refused") from None


def _chain(inputs: EdgeInputs, folder: Traversable) -> tuple[ToolRegistry, Chain]:
    """The registry and chain ``build_chain`` builds over ``inputs``, each failure mapped to ``EdgeFailed``."""
    try:
        _require_object_schemas(folder)
        return build_chain(
            inputs,
            defined_flags={flag.key for flag in FLAGS},
            enabled_flags=inputs.flags.enabled,
            folder=folder,
        )
    except RegistryRefused as refused:
        raise EdgeFailed(refused.findings, "the tool registry refused to load") from None
    except InputModelMissing:
        raise EdgeFailed([], "a tool's input contract has no generated model") from None
    except OSError as error:
        # A missing or unreadable registry.json or bundled schema; only the errno name is kept, since the error's
        # text can name a host path.
        raise EdgeFailed([], f"{REGISTRY_UNREADABLE}: {_errno_name(error)}") from None
    except ValueError:
        # A malformed registry.json or bundled schema; the error's text can quote the file.
        raise EdgeFailed([], REGISTRY_UNREADABLE) from None


def _errno_name(error: OSError) -> str:
    """The symbolic name of ``error``'s errno, such as ``ENOENT``, never its text; ``unknown`` when it has none."""
    return "unknown" if error.errno is None else errno.errorcode.get(error.errno, "unknown")


def _require_object_schemas(folder: Traversable) -> None:
    """Raise ``ValueError`` when a bundled schema the registry in ``folder`` names isn't a JSON object, before
    the registry reads a field of it."""
    registry = BenchhandToolRegistryProvisional.model_validate_json((folder / REGISTRY_FILE).read_bytes())
    for entry in registry.tools:
        for name in (entry.input_schema, entry.output_schema):
            if not isinstance(json.loads((folder / name).read_bytes()), dict):
                raise ValueError("a bundled schema is not a JSON object")


def _resolved(folder: Path) -> Path:
    """``folder`` with links resolved, as the containment walk compares it (spec 011, FR-065)."""
    return Path(os.path.realpath(folder))


def command_word(argv: Sequence[str]) -> str | None:
    """The first word of ``argv`` that isn't an option: the command."""
    return next((word for word in argv if not word.startswith("-")), None)


def reports_config(argv: Sequence[str]) -> bool:
    """Whether the command of ``argv`` is a config reporter (``CONFIG_REPORTERS``), which reports each configuration
    finding and each limit's value in force itself and goes on, so no settings check of the edge refuses it."""
    return command_word(argv) in CONFIG_REPORTERS


def print_config_findings(edge: Edge, argv: Sequence[str]) -> None:
    """Print each configuration finding on stderr, unless the command reports it itself (FR-063), then each limit
    finding of the registry; the command goes on with the value in force. A limit value the loader or
    the registry refused never gets here: ``require_known_limits`` refuses the command first (FR-073). The line
    is fixed text with the finding's code and which file it is in: never a host path, a value or an error string
    from the system (FR-065)."""
    if reports_config(argv):
        return
    _print_load_findings(edge.loaded.findings)
    _print_limit_findings(edge.limits.findings)


_NOTICES = {
    SETTINGS_PROVIDER_PIN_IGNORED: (
        "pins a provider manifest, but the pin is no longer checked, so the entry loads as its path"
    ),
}
"""The fixed text of each info notice of the loader, by its code, which the edge prints in place of the generic
line: a pinned manifest isn't a setting that takes its default (security cut S20)."""


def _print_load_findings(findings: Sequence[Finding]) -> None:
    """Print each finding with a fix, then each info notice the edge knows (``_NOTICES``) in its fixed text, then
    one line per other setting the loader couldn't use. Every line is fixed text (FR-065)."""
    notices = [finding for finding in findings if finding.action is None and finding.code in _NOTICES]
    settings = [finding for finding in findings if finding.action is None and finding not in notices]
    for finding in findings:
        if finding.action is not None:
            _print_with_fix(finding)
    for finding in notices:
        typer.echo(
            f"info {finding.code}: the {_whose(finding)} {CONFIG_FILE} {_NOTICES[finding.code]}", err=True
        )
    for finding in settings:
        typer.echo(
            f"{finding.severity.value} {finding.code}: the {_whose(finding)} {CONFIG_FILE} has a setting benchhand "
            "can't use, so that setting takes its default",
            err=True,
        )
    if settings:
        typer.echo(f"  fix: run `{APP_NAME} doctor` to see each file, line and key", err=True)


def _print_limit_findings(findings: Sequence[Finding]) -> None:
    """Print each limit finding with the resolver's own message: the file's label and line, the limit's name and
    its allowed range (FR-073). It never quotes the refused value, and names a file only by its
    label, ``~/…``, ``<user-config>/…`` or ``benchhand.toml`` (FR-065)."""
    for finding in findings:
        typer.echo(f"{finding.severity.value} {finding.code}: {finding.message}", err=True)


def _whose(finding: Finding) -> str:
    return "project's" if finding.path is not None else "user's"


LIMIT_NOT_APPLIED_MESSAGE = "a limit is set to a value benchhand can't apply yet"
"""Fixed text of the refusal of a run whose limits aren't all at their defaults."""

UNREADABLE_SETTINGS_MESSAGE = (
    "a benchhand.toml that exists can't be read, parsed or checked, so the settings in it can't be known"
)
"""Fixed text of the refusal of a run whose user or project file exists and gave the loader no layer."""


def require_readable_settings(edge: Edge, argv: Sequence[str]) -> None:
    """Raise ``EdgeFailed`` with the loader's own finding when the user's or the project's ``benchhand.toml`` exists
    and gave no layer (``LoadedConfig.unusable``): it can't be read (``settings.unreadable``), it is a link out of
    its folder, which the loader refuses before it reads (``settings.outside_roots``), it isn't UTF-8 text or valid
    TOML (``settings.parse_error``), or it can't be checked as a whole (``settings.invalid_value``). Each leaves
    every setting the file may set unknown, a limit the user lowered there included, so only a missing file gives
    the defaults (spec 009, FR-061, FR-063, FR-065; PR #184 review r5, P1, lead ruling 2026-12-05). The finding names the file alone, never its
    text. The config reporter, ``doctor``, is exempt: it reports each finding itself."""
    if reports_config(argv):
        return
    unusable = edge.loaded.unusable
    if unusable:
        raise EdgeFailed(unusable[:1], UNREADABLE_SETTINGS_MESSAGE)


LIMIT_SETTINGS_MESSAGE = (
    "a benchhand.toml sets a limit to a value benchhand refuses, so the limits in force can't be known"
)
"""Fixed text of the refusal of a run whose settings set a limit it reads to a value that can't be applied."""


def require_known_limits(edge: Edge, argv: Sequence[str]) -> None:
    """Raise ``EdgeFailed`` when the user's or the project's file sets a registered limit to a value that can't be
    applied, by the one rule every reader of a limit refuses by (``config.limit_refusals``; spec 009, FR-073, owner
    ruling REFUSE of 2026-12-05): a value of the wrong type, one the contract check pruned, or one
    out of its range. Today every command reads every limit, through ``require_default_limits``, so any such value
    refuses it, journal bounds included; when ``config get`` / ``config set`` land (bhn-4fhw), they pass only the
    limits they read to ``limit_refusals`` (FR-075). The findings are the loader's or the resolver's own,
    each naming the file and the key and never the value, so no run takes the layer below for a limit a file set.
    The config reporter, ``doctor``, is exempt: it reports each finding itself and goes on. A file that exists and
    gave the loader no layer is refused earlier, by ``require_readable_settings``."""
    if reports_config(argv):
        return
    refusals = limit_refusals(edge.loaded.layers, edge.limits, edge.limits.values)
    if refusals:
        raise EdgeFailed(refusals, LIMIT_SETTINGS_MESSAGE)


def require_default_limits(edge: Edge, argv: Sequence[str]) -> None:
    """Raise ``EdgeFailed`` when a limit's value in force isn't its entry's default, with one
    ``settings.limit_not_applied`` finding per such limit, naming only the limit. The config reporter, ``doctor``,
    is exempt, by the same rule as every other settings check (``reports_config``): it shows each limit's value in
    force and each layer's finding and goes on (spec 009, FR-073, FR-076; PR #210 review r1, P1). A command in
    ``LIMITLESS_COMMANDS``, such as ``version``, reads no limit and is exempt too."""
    # STUB(bhn-ut5o): each consumer reads its entry's default, not its resolved value, so a run that sets a limit
    # is refused rather than run with a value it would silently ignore. This check goes when the consumers read it.
    # The reporter runs no consumer today. Doctor's probes use the fixed bounds of benchhand_core.env.limits.
    if reports_config(argv) or command_word(argv) in LIMITLESS_COMMANDS:
        return
    defaults = {entry.name: entry.default for entry in REGISTRY.entries()}
    changed = sorted(name for name, value in edge.limits.values.items() if value.value != defaults[name])
    if changed:
        raise EdgeFailed([_not_applied(name) for name in changed], LIMIT_NOT_APPLIED_MESSAGE)


def _not_applied(name: str) -> Finding:
    return Finding.model_validate(
        {
            "code": SETTINGS_LIMIT_NOT_APPLIED,
            "severity": "error",
            "subject": CONFIG_FILE,
            "message": f"the limit {name} can't be changed from its default yet",
        }
    )


def _print_with_fix(finding: Finding) -> None:
    """Print a finding that carries its own fix, such as ``settings.outside_roots`` about a whole file or
    ``settings.retired_key`` about one key, which needs no other command (``doctor`` is bhn-wh1k). Its message and fix are the loader's fixed text, which names the
    file and its folder as ``~/…``, ``<user-config>`` or the project folder, never a host path (FR-065)."""
    typer.echo(f"{finding.severity.value} {finding.code}: {finding.message}", err=True)
    typer.echo(f"  fix: {finding.action}", err=True)
