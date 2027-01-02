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
import functools
import json
import os
import re
import shutil
import sys
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from importlib.metadata import version
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import benchhand_core
import typer
from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeNextAction, EnvelopeStatus
from benchhand_contracts.models.server.project_open_schema import BindingSource
from benchhand_contracts.models.tool import registry_schema
from benchhand_contracts.models.tool.audit_schema import AuditSettings
from benchhand_core.cel.host import PACKAGED_PROFILES
from benchhand_core.cel.rules_compile import TOOL as RULES_COMPILE
from benchhand_core.cel.rules_compile import (
    PolicyFolders,
    needs_provider_authority,
    provider_unreported,
    provider_unstampable,
)
from benchhand_core.config import SETTINGS_PROVIDER_PIN_IGNORED, in_force
from benchhand_core.config.limits import (
    CLI_DISPLAY,
    REGISTRY,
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
from benchhand_core.jobs.lookup import JournalLookup
from benchhand_core.middleware import (
    BoundProject,
    CallContext,
    CallState,
    Chain,
    ChainSlots,
    ClientState,
    Envelope,
    InputModelMissing,
    InputOutsideRoots,
    JobServicePort,
    JournalReadPort,
    NamedRoot,
    NoClientState,
    NoJobService,
    NoQueuedBuilds,
    OneShotSession,
    ProjectBinding,
    ProjectSession,
    QueuedBuilds,
    RegistryRefused,
    ReportedInput,
    ServerSession,
    Surface,
    ToolRegistry,
    ToolReport,
    build_chain,
)
from benchhand_core.middleware.parse import ArgumentBounds, ArgumentsRefused, parse_arguments
from benchhand_core.middleware.provenance import ProviderHost as StampHost
from benchhand_core.middleware.provenance import input_wire
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.project.init_gate import InitGate
from benchhand_core.project.job_service import project_job_service
from benchhand_core.project.open import (
    Opened,
    SettingsWrite,
    SettingsWritten,
    inspect_project,
    old_layout_finding,
)
from benchhand_core.providers import (
    InputRoots,
    ProviderFailure,
    ProviderHost,
    builtin,
    discovery,
    failure_finding,
)
from benchhand_core.providers.environments.builder import EnvironmentBuilder
from benchhand_core.providers.environments.store import CacheDirRefused, cache_root, wheelhouse_root
from benchhand_core.providers.inputs import open_inputs, read_file, settings_file
from benchhand_core.record.finding import error as finding_error
from platformdirs import user_config_path
from typer.core import TyperGroup

from benchhand.cli.binding import ProjectLimits
from benchhand.cli.output import NO_PROVIDER, print_envelope
from benchhand.flags import FLAGS, FlagDecisions, decide, file_provider
from benchhand.server.caller import CallingClient, new_session_id
from benchhand.server.jobs_port import BUILD_TOOL, ChainBuilds, ServerRuntime, SessionHosts, SessionJobs
from benchhand.server.warm import warm_host
from benchhand.state_dir import StateDirRefused, resolve_state_dir

if TYPE_CHECKING:
    from benchhand_core.jobs.service import JobService
    from openfeature.provider import FeatureProvider

    # Typer bundles its own Click; ``typer.main.get_command`` gives its objects.
    from typer._click.core import Command, Context

APP_NAME = "benchhand"
PROJECT_FILE = "benchhand.toml"
"""The file that marks a project on the v8 layout, which ``benchhand mcp`` binds (design-v8.7 §1; spec 014, FR-055)."""
SERVER_NO_PROJECT = "the --project folder holds no benchhand.toml, so the server doesn't start on it"
"""Fixed text of the start error of ``benchhand mcp --project DIR`` on a folder that isn't a v8 project (FR-026)."""
PROJECT_OPTION = "--project"
PROJECT_REQUIRED = "cli.project_required"
"""The refusal of a command that works on a project, run outside one (FR-011)."""
REGISTRY_UNREADABLE = "the tool registry can't be read"
"""Fixed text of an edge failure to read the tool registry; an OS error adds only its errno name."""
PROVIDER_AUTHORITY = frozenset({RULES_COMPILE})
"""The tools whose call may need the provider authority a discovery of the run's settings gives: ``rules.compile``,
which may write beside a policy provider's lists (spec 009, FR-043). Such a call runs that discovery only when its
classification needs it, inside a project or outside one, and outside a project no other call runs it, so none reads a
provider manifest it neither needs nor reports (``Edge.provider_authority``)."""
DEBUG_CALL = ("debug", "call")
"""The command path of ``debug call``, the one command that runs a job service (FR-048)."""
JOBS_TIMING = ("jobs", "timing")
"""The command path of ``benchhand jobs timing``, whose ``jobs.result`` reads the project's journal read-only
(``JournalReadPort``): no job service opens, so no start's prune deletes the result it was asked for."""
JOBS_WATCH = ("jobs", "watch")
"""The command path of ``benchhand jobs watch``, which follows a job through the project's journal read-only, as
``jobs timing`` reads it (bead bhn-ttpum)."""
JOURNAL_READERS = frozenset({JOBS_TIMING, JOBS_WATCH})
"""The commands whose ``jobs.result`` reads the journal read-only (``JournalReadPort``), with no job service."""
INIT_COMMAND = ("init",)
"""The command path of ``benchhand init [FOLDER]``, the one command whose run binds a folder that holds no project
yet: its ``FOLDER`` argument, or the working directory, is the run's project folder, so its ``project.open`` call with
``init`` is the session's own folder (``_session``; bead bhn-hiwen)."""
INIT_FOLDER_PARAM = "folder"
"""The name of ``benchhand init``'s ``FOLDER`` argument, which ``read_invocation`` reads as the run's project."""
CONFIG_REPORTERS = frozenset({("doctor",)})
"""The commands that report a configuration finding themselves, as a failed check (FR-063, FR-073, FR-076), each by
its command path: the names the parser resolved, root excluded. Every other command is refused when a file that
exists gave no layer (``require_readable_settings``) or sets a limit to a value that can't be applied
(``require_known_limits``), and prints any other finding on stderr and goes on. Each check tells a reporter by
``reports_config``, the one rule. Each name is a core command's (``cli.app.CORE_COMMANDS``), which no provider is
mounted under, so the path names the core command whenever the parser resolves it."""
OPEN_JUDGES_PROJECT_SETTINGS = frozenset({("serve",)})
"""The commands whose project ``benchhand.toml`` the open judges, by its command path: one that exists and gave the
loader no layer is the open's refusal, with the open's finding and exit 1 (FR-003), not the edge's exit 2, and
isn't printed as a setting that takes its default either (``_left_to_open``). The user's file is still the edge's
to refuse, and so is every flag (PR #1407 review r1, P1)."""
LIMIT_OPTION = "--limit"
LIMIT_USAGE = "--limit takes NAME=VALUE, a limit's name and a whole number, given once per limit"
"""Fixed text of the usage error of a malformed ``--limit`` (FR-064, FR-073); it never quotes the value given."""
_LIMIT_VALUE = re.compile(r"([+-]?)([0-9]+)")
_LIMIT_DIGITS = 18
_LIMIT_BEYOND = 10**_LIMIT_DIGITS
"""A whole number of more digits than this (zeros before the first other digit not counted) is read as ±this bound, far
past every limit's ceiling, so it is out of range with no unbounded integer conversion (FR-073)."""

ProjectOption = Annotated[
    Path | None,
    typer.Option(
        PROJECT_OPTION,
        metavar="DIR",
        help="The project folder, which holds benchhand.toml; default: the working directory.",
    ),
]
"""The ``--project DIR`` option of a command that works on a project. ``main()`` reads the same option before
the command runs; the command passes its value to ``Edge.require_project``."""
LimitOption = Annotated[
    list[str] | None,
    typer.Option(
        LIMIT_OPTION,
        metavar="NAME=VALUE",
        help="Set a limit for this run only, such as chain.max_arguments_bytes=4096; give it once per limit.",
    ),
]
"""The ``--limit NAME=VALUE`` option every command takes, more than once (spec 009, FR-072). ``main()`` reads it
before the command runs, so the command itself ignores the value: it is in force through ``Edge.limits``."""
JSON_OPTION = "--json"
JsonOption = Annotated[
    bool,
    typer.Option(
        JSON_OPTION, help="Print the result as one JSON envelope on stdout, and nothing else there."
    ),
]
"""The ``--json`` option of a command that prints an envelope (spec 009, FR-007, FR-008). ``main()`` reads the
parsed value of the command that runs before it builds the edge, as an edge failure before dispatch prints an
envelope only for a command that has this option and was given it (FR-064); the command passes its value to
``print_envelope``. A word spelled ``--json`` that is an option's value or an argument after ``--`` is not it."""


class EdgeFailed(Exception):
    """The edge couldn't be built, such as when the tool registry refused to load; ``findings`` says why."""

    def __init__(self, findings: Sequence[Finding], message: str) -> None:
        self.findings = [finding.model_copy(deep=True) for finding in findings]
        super().__init__(message)


class UsageFailed(EdgeFailed):
    """The command line is wrong, such as a malformed ``--limit``: a usage error by FR-064, whose stdout is empty
    in both modes, unlike another edge failure, which prints an envelope with ``--json``."""


@dataclass(frozen=True)
class Host:
    """What the edge reads from the host and the installation, in one place so a test can give its own."""

    cwd: Path
    user_config_dir: Path
    """The platform's user configuration directory for benchhand, the folder of the ``user-config`` root."""
    home: Path | None
    package_dir: Path
    """The installed ``benchhand_core`` package, the first folder of the ``package`` root: its guides and the manifests
    and locks of the built-in providers, which are its package data (spec 010, FR-042). Never the ``site-packages``
    that holds it, which holds every other distribution too, nor the ``benchhand`` package. It authorizes no write
    (``rules_compile.PACKAGED_RULES``)."""
    flag_provider: Callable[[], FeatureProvider]
    registry_folder: Traversable = REGISTRY_FOLDER
    environ: Mapping[str, str] = field(default_factory=dict)
    """The process environment, read for ``BENCHHAND_STATE_DIR`` and ``BENCHHAND_CACHE_DIR``, once, when the edge is
    built."""
    provider_dirs: tuple[Path, ...] = ()
    """The site-packages folders discovery searches for an installed provider's package: ``purelib`` and, when it
    differs, ``platlib``. Empty: no installed provider is read. They are never a root of a call's I/O: the
    ``provider`` root is the package folders discovery verified below them (spec 002, FR-046)."""
    builtin_dir: Path = field(default_factory=lambda: Path(builtin.__file__).parent)
    """The built-in providers' folder, ``benchhand_core.providers.builtin``: discovery's built-in folder, and a folder
    of the ``package`` root, so a built-in manifest is named under ``package`` (spec 010, FR-066)."""
    profiles_dir: Path = field(default_factory=lambda: Path(str(PACKAGED_PROFILES)))
    """The packaged CEL profiles, ``benchhand_contracts/cel``, which ``rules.compile`` reads: a folder of the
    ``package`` root, mounted alone, so ``package_dir`` need not hold ``benchhand_contracts`` (spec 002, FR-046;
    spec 009, FR-058)."""
    uv: str | None = None
    """The ``uv`` program the environment builder runs, found once as an absolute path, or None: then no ``uv``
    provider is started."""

    def resolved_home(self) -> Path | None:
        """The home folder with links resolved, as the loader labels a path under it and the text output shows it
        as ``~`` (FR-065), or None when the host has none."""
        return None if self.home is None else _resolved(self.home)

    @classmethod
    def current(cls) -> Host:
        """This process's host: the working directory, the platform's folders, the shipped flags file, the process
        environment, the server environment's site-packages, where discovery looks for an installed provider's
        package (``purelib`` and, when it differs, ``platlib``), the built-in providers' and the CEL profiles'
        folders, and the ``uv`` on ``PATH``, made absolute."""
        return cls(
            cwd=Path.cwd(),
            user_config_dir=user_config_path(APP_NAME),
            home=Path.home(),
            package_dir=Path(benchhand_core.__file__).parent,
            flag_provider=file_provider,
            environ=os.environ,
            provider_dirs=discovery.provider_roots(),
            builtin_dir=Path(builtin.__file__).parent,
            profiles_dir=Path(str(PACKAGED_PROFILES)),
            uv=_absolute(shutil.which("uv", path=os.environ.get("PATH"))),
        )


@dataclass(frozen=True)
class EdgeInputs:
    """What a body factory may bind into a tool body: the decisions and the configuration of this run, never
    the host. The configuration files are each file the loader read, user file first, with the digest of the
    bytes it parsed, including a file it couldn't use (critique C7).

    ``session`` is the run's one-shot session, bound at start to the project the run resolved, or never, and
    ``bind`` changes nothing after start (spec 014, FR-019). ``jobs`` is the run's job port: for ``benchhand mcp``,
    the job service of the session's bound project on its job thread, and for a command, one that refuses every
    operation. ``builds`` is the runner of the versions an open queues, which a command doesn't run."""

    flags: FlagDecisions
    config_files: tuple[ConfigRead, ...]
    project_root: Path | None
    limits: ResolvedLimits
    """Each registered limit's value in force, ``--limit`` values included (``config.list`` and ``config.get``)."""
    home: Path | None
    """The home folder the user's file is shown below as ``~`` (FR-065)."""
    config_findings: tuple[Finding, ...]
    """Each finding the loader made about a configuration file, which ``doctor`` reports as its ``config`` check."""
    environ: Mapping[str, str]
    """The process environment the host gave, which ``doctor`` looks programs up in."""
    _config: BenchhandConfig
    session: ProjectSession
    jobs: JobServicePort = field(default_factory=NoJobService)
    providers: ProviderHost | None = None
    """The run's provider host, whose inspection the CLI mounts the providers' subcommands from and whose lease
    each of them takes (spec 010, FR-051, FR-052). None outside a project: no provider subcommand is mounted."""
    provider_hosts: Callable[[Path], ProviderHost | None] | None = None
    """For a server started with no project, the provider host of the project ``project.open`` binds, made once;
    None otherwise."""
    builds: QueuedBuilds = field(default_factory=NoQueuedBuilds)
    settings_written: SettingsWritten | None = None
    """For a server whose start made a provider host, what ``project.open`` tells once it wrote the bound project's
    ``benchhand.toml``, with the digests of the bytes the write started from and installed: the settings are loaded
    again and the host takes them only when that write is the one change and its providers, deadlines and limits
    are unchanged (``ProviderHost.adopt_settings``, bead bhn-9v7xw). None otherwise."""
    client: ClientState = field(default_factory=NoClientState)
    """What the calling client's host reports, which ``project.open`` gives as ``read_only``: for ``benchhand mcp``
    the profile of the client that makes each call (spec 014, FR-029); never read-only for a command."""
    settle_binding: Callable[[Path], tuple[Finding, ...]] | None = None
    """For a server, how ``project.open`` reads the settings of a folder it would newly bind as that binding's
    snapshot (``ProjectLimits.read``): the errors that refuse the folder, or the warnings of the values the snapshot
    ignored, with which the binding goes ahead (FR-040). None for a command."""
    init_gate: InitGate | None = None
    """For a server, what confirms the ``init`` of a ``project.open`` that would create a project: the token only
    that call's refusal gives (bead bhn-4qttp). None for a command, whose user is the one who asked."""
    reserved_names: frozenset[str] = frozenset()
    """The CLI's core command names (``cli.app.CORE_COMMANDS``), which no provider is mounted under; ``doctor``'s
    manifest check of a provider named like one shows ``cli.provider_name_reserved`` (spec 009, FR-053)."""
    policy_folders: PolicyFolders = lambda _call, _target: ()
    """The folder of each policy provider the host discovers for a call, the only provider folders ``rules
    compile`` may write a bundle in (spec 009, FR-043): the run's one discovery, inside or outside a project, gives
    them, and the call's ``provider`` root, the provider package folders it verified, in which alone it reads an entry
    point's manifest. It gives them only for a call the edge classified as needing a provider's authority
    (``Edge.authorized``), and no folder, with no discovery, for any other. A folder that is or holds a
    site-packages folder it searches is none. Each file it and the loader read goes into the call's stamp first, or
    the call is refused (``_policy_folders``)."""

    def config(self) -> BenchhandConfig:
        """A copy of the merged configuration."""
        return self._config.model_copy(deep=True)

    def report_config(self, call: CallState) -> None:
        """Report each configuration file the loader read to the call's provenance, under the root and contained
        path that name the path the loader resolved and read, with the digest of the bytes it parsed (FR-058). The
        path is never resolved again. A file deleted since the load can't be stamped, so the call keeps running and
        its result carries no stamp, with ``chain.provenance.not_stamped``. One outside the roots raises
        ``InputOutsideRoots``. A call on a project bound after start reports the files its binding's snapshot was read
        from (``config.in_force.reads``)."""
        for read in in_force.reads(self.config_files):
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
    refused (FR-072, FR-073), over the user's file, the project's file and the run's ``--limit`` values. The chain
    reads its own bounds from it (``_slots``); a command that reads another limit reads it here, never its default."""
    project_given: Path | None
    """The ``--project`` value of the command line, or None."""
    project_root: Path | None
    """The resolved project folder, or None outside a project."""
    user_config_root: Path
    package_roots: tuple[Path, ...]
    """The folders of the ``package`` root, resolved: the ``benchhand_core`` package, the built-in providers and the
    CEL profiles."""
    home: Path | None
    """The host's home folder, resolved, which every human-readable output shows as ``~`` (FR-065), or None."""
    state_dir: Path | None
    """The user state directory from ``BENCHHAND_STATE_DIR``, or None for the platform's user state folder (spec
    011, FR-045)."""
    registry: ToolRegistry
    chain: Chain
    benchhand_version: str
    providers: ProviderHost | None = None
    """The run's provider host, or None outside a project. ``main()`` closes it when the command is done."""
    session_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    """One id for every call of this run."""
    session: ProjectSession = field(default_factory=lambda: OneShotSession(None))
    """The run's project binding, the one the tool bodies were bound over: a ``OneShotSession`` for a command, and
    for ``benchhand mcp`` a ``ServerSession``, which ``project.open`` may bind after start."""
    project_marker: str = PROJECT_FILE
    """What marks a project, which a command's refusal outside one names: ``benchhand.toml``."""

    discovered: Callable[[], discovery.Discovery] | None = None
    """The run's one discovery of its settings, run once when first asked, the provider host's in a project, or None.
    The provider package folders it verified are the ``provider`` root of a call of a tool in ``PROVIDER_AUTHORITY``
    that needs a provider's authority (``provider_authority``), inside a project or outside one, so ``rules compile``
    can stamp a registered policy provider's manifest and lists, and the same discovery decides its policy folders
    (spec 009, FR-043, FR-058)."""
    authorized: set[str] = field(default_factory=set)
    """The call id of each call of this run that ``provider_authority`` classified as needing a policy provider's
    authority, which the run's ``policy_folders`` reads: it discovers and reports for such a call alone, and gives
    any other no folder, so the body's discovery is the edge's one classification (spec 009, FR-058)."""

    runtime: ServerRuntime | None = None
    """``benchhand mcp``'s job thread, its provider host of a project bound after start and its build runner, which
    ``close`` ends; None for a command."""
    bound_limits: ProjectLimits | None = None
    """The binding snapshot of each project the run's calls are on, which the transport reads the request bound of
    the bound project from (``ProjectLimits.request_bound``); None for an edge built without them."""
    working_directory: Path | None = None
    """For ``benchhand mcp`` started with no ``--project``, the working directory, which binds once the client's
    roots are known or unavailable and no root holds a record (spec 014, FR-026); None otherwise."""
    provisional_root: bool = False
    """Whether ``project_root`` is ``benchhand init``'s folder, which holds no project until its ``project.open``
    call admits it: each call's context says so (``CallContext.provisional_root``), so a call rejected before the open
    writes nothing into that folder (bead bhn-hiwen)."""

    def close(self) -> None:
        """End what the run still holds: every serve the run started, the server's job thread and later provider host,
        then the start's host."""
        try:
            _stop_every_serve()
            if self.runtime is not None:
                self.runtime.close()
        finally:
            if self.providers is not None:
                self.providers.close()

    def provider_roots_of(self, root: Path | None) -> tuple[Path, ...]:
        """The ``provider`` root's folders of a call on the project ``root``: the start's host's, or, for a server
        whose session ``project.open`` bound after start, those of that project's host."""
        if self.providers is not None or self.runtime is None or root is None:
            return self.provider_roots()
        host = self.runtime.hosts(root)
        return () if host is None else host.input_roots.provider

    def start_bound_host(self) -> None:
        """Make the provider host of the project the session is bound to now, for a server whose session was bound
        after start, so its warm-up starts when the project binds and not at the next call that asks for the host
        (bead bhn-qmn20). A start host, a session still unbound and a command have nothing to make. A host that
        can't be made is logged, and the next call that asks for it makes it again."""
        binding = self.session.binding()
        if self.providers is not None or self.runtime is None or binding is None:
            return
        self.runtime.hosts.make_at_bind(binding.root)

    def provider_authority(
        self, tool: str | None = None, surface: Surface = Surface.cli, arguments: bytes | None = None
    ) -> bool:
        """Whether a call of ``tool`` needs a policy provider's authority, inside a project or outside one: the one
        classification of the call that decides both whether the run's discovery runs for its ``provider`` root and
        whether the run's ``policy_folders`` gives its body any (``authorized``). True for a tool in ``PROVIDER_AUTHORITY``
        that ``surface`` offers and whose ``arguments`` may need it (``_needs_authority``), and False for any other:
        such a call reads no provider manifest, and an admin tool asked on ``debug`` is refused before any
        discovery runs (spec 009, FR-043, FR-058; spec 010, FR-074)."""
        if tool not in PROVIDER_AUTHORITY or self.discovered is None:
            return False
        if tool not in self.registry.view(surface):
            return False
        return arguments is None or self._needs_authority(arguments)

    def provider_roots(self, tool: str | None = None, authority: bool = False) -> tuple[Path, ...]:
        """The folders of the ``provider`` root of a call of ``tool``: the provider package folders the run's
        discovery verified (``ProviderHost.input_roots``, ``Discovery.packages``), the folders its files are placed
        under. For a tool in ``PROVIDER_AUTHORITY`` they are given, and the discovery run, only with ``authority``,
        the call's classification (``provider_authority``), inside a project as outside one; any other tool has a
        project's host's, and none outside a project, which has no host. Asking runs the discovery, which starts
        nothing (spec 010, FR-074)."""
        if tool in PROVIDER_AUTHORITY:
            return self.discovered().packages if authority and self.discovered is not None else ()
        return () if self.providers is None else self.providers.input_roots.provider

    def _needs_authority(self, arguments: bytes) -> bool:
        """Whether ``arguments``, the raw arguments of a ``rules.compile`` call, name a root whose origin a policy
        provider may decide (``rules_compile.needs_provider_authority``). Arguments the chain's parser or the tool's
        contract refuses need none: dispatch refuses them before the body runs. A root of the project or of
        benchhand's shipped lists needs none either, so its compile runs no discovery and reads no provider manifest
        that its stamp would leave out (spec 009, FR-058)."""
        bounds = ArgumentBounds(
            max_bytes=self.limits.values["chain.max_arguments_bytes"].value,
            max_depth=self.limits.values["chain.max_arguments_depth"].value,
        )
        try:
            root = parse_arguments(arguments, bounds).get("root")
        except ArgumentsRefused:
            return False
        return isinstance(root, str) and needs_provider_authority(root, self.project_root)

    def context(
        self, surface: Surface = Surface.cli, tool: str | None = None, arguments: bytes | None = None
    ) -> CallContext:
        """The context of one call of ``tool`` from this run, with its own call id, on ``surface``: ``cli`` for a
        command, and ``debug`` for ``debug call``, which calls as an MCP client does. ``tool``, with ``surface`` and
        the call's raw ``arguments`` when given, is classified once (``provider_authority``), and that one answer
        decides the ``provider`` root, so whether the discovery runs, and whether the body gets policy folders: a
        call that needs a provider's authority is kept in ``authorized`` by its call id."""
        call_id = uuid.uuid4().hex
        authority = self.provider_authority(tool, surface, arguments)
        if authority:
            self.authorized.add(call_id)
        return CallContext(
            project_root=self.project_root,
            session_id=self.session_id,
            call_id=call_id,
            benchhand_version=self.benchhand_version,
            surface=surface,
            user_config_root=self.user_config_root,
            package_roots=self.package_roots,
            provider_roots=self.provider_roots(tool, authority),
            state_dir=self.state_dir,
            provisional_root=self.provisional_root,
        )

    def call(self, tool_name: str, raw_arguments: bytes, *, surface: Surface = Surface.cli) -> Envelope:
        """Run ``tool_name`` on the JSON bytes ``raw_arguments`` through the chain on ``surface`` (spec 011,
        FR-022)."""
        return self.chain.call(tool_name, raw_arguments, self.context(surface, tool_name, raw_arguments))

    def check_project_given(self, given: Path | None) -> None:
        """A usage error when ``given`` isn't the ``--project`` value ``main()`` read, so a command never runs on a
        project the edge didn't resolve."""
        if given != self.project_given:
            raise typer.BadParameter(f"{PROJECT_OPTION}: give it once, as {PROJECT_OPTION} DIR")

    def require_project(self, given: Path | None, *, tool: str, as_json: bool) -> Path:
        """The project root for a command that works on a project, whose ``--project`` value is ``given`` and
        which runs ``tool``. Outside a project, print the refusal with its fix through the shared printer, the one
        ``refused`` envelope on stdout with ``as_json``, and exit 1 (FR-008, FR-011). A value that isn't the one ``main()`` read is a usage
        error, so a command never runs on a project the edge didn't resolve."""
        self.check_project_given(given)
        if self.project_root is None:
            where = "the folder given" if given is not None else "the working directory"
            refusal = project_refusal(f"{where} is not a project: it has no {self.project_marker}", tool)
            raise typer.Exit(print_envelope(refusal, command="", as_json=as_json, home=self.home))
        return self.project_root


def project_refusal(message: str, tool: str) -> Envelope:
    """The ``refused`` envelope of a command that works on a project, run outside one (FR-011): the finding
    ``cli.project_required`` with its fix, which names ``--project``, and the call of ``tool`` again, which waits
    for the user to name a project. No call ran."""
    finding = Finding(
        code=PROJECT_REQUIRED,
        severity=Severity.error,
        subject=PROJECT_OPTION,
        message=message,
        action=f"run this in a project folder, or name one with {PROJECT_OPTION} DIR",
    )
    return Envelope(
        status=EnvelopeStatus.refused,
        warm=True,
        warm_reason=NO_PROVIDER,
        reason="the command works on a project, and there is none here",
        findings=[finding],
        next_actions=[
            EnvelopeNextAction(
                tool=tool,
                reason=f"Run the command again in a project folder, or name one with {PROJECT_OPTION} DIR.",
                needs_user=True,
            )
        ],
    )


@dataclass(frozen=True)
class Invocation:
    """What the command line asks for, as the edge reads it before the command runs."""

    project: Path | None
    """The ``--project`` value of the command that runs, or None."""
    limits: tuple[str, ...]
    """Each ``--limit`` value of the command line, as given."""
    help: bool
    """Whether a command's ``--help`` was given, or a group that shows its help when given nothing was given
    nothing: no command runs, so the edge isn't built."""
    json: bool = False
    """Whether the command that runs has the ``--json`` option and was given it, as the parser read it."""
    command: tuple[str, ...] = ()
    """The path of the command that runs, as the parser resolved it, the root's name left out, such as
    ``("config", "get")``: empty when the parser refused the command line or resolved no command, such as for a
    word that names none."""


def read_invocation(app: typer.Typer, argv: Sequence[str]) -> Invocation:
    """What ``argv`` asks of ``app``, read by Typer's own parser before any command runs: the command each word
    names, and each option with the arity it declares. It parses with ``resilient_parsing``, so no callback runs
    and nothing is printed. A command line the parser refuses asks for neither a project nor help; Typer then
    refuses it as a usage error, exit 2."""
    try:
        parsed = _parse(typer.main.get_command(app), list(argv))
    except typer.TyperException:
        return Invocation(project=None, limits=(), help=False)
    project = _project_of(ctx for ctx, _ in reversed(parsed))
    last, words = parsed[-1]
    command = tuple(ctx.info_name or "" for ctx, _ in parsed[1:])
    if command == INIT_COMMAND:
        value = last.params.get(INIT_FOLDER_PARAM)
        project = None if value is None else Path(value)
    asks_help = any(_help_given(ctx) for ctx, _ in parsed) or (last.command.no_args_is_help and not words)
    return Invocation(
        project=project,
        limits=_limits_of(ctx for ctx, _ in parsed),
        help=asks_help,
        json=_json_of(ctx for ctx, _ in reversed(parsed)),
        command=command,
    )


def _json_of(contexts: Iterable[Context]) -> bool:
    """Whether the first of ``contexts`` whose command has the ``--json`` option was given it. The parser decides,
    so a word spelled ``--json`` that is another option's value or follows ``--`` is not the option, and a
    command with no such option never asks for JSON."""
    for ctx in contexts:
        option = next((param for param in ctx.command.params if JSON_OPTION in param.opts), None)
        if option is not None and option.name is not None:
            return bool(ctx.params.get(option.name))
    return False


def _project_of(contexts: Iterable[Context]) -> Path | None:
    """The ``--project`` value parsed by the first of ``contexts`` whose command has that option, or None."""
    for ctx in contexts:
        option = next((param for param in ctx.command.params if PROJECT_OPTION in param.opts), None)
        if option is not None and option.name is not None:
            value = ctx.params.get(option.name)
            return None if value is None else Path(value)
    return None


def _limits_of(contexts: Iterable[Context]) -> tuple[str, ...]:
    """Each ``--limit`` value that the parser read for ``contexts``, in the order given."""
    found: list[str] = []
    for ctx in contexts:
        option = next((param for param in ctx.command.params if LIMIT_OPTION in param.opts), None)
        if option is not None and option.name is not None:
            found.extend(ctx.params.get(option.name) or ())
    return tuple(found)


def _limit_number(sign: str, digits: str) -> int:
    """The whole number of `sign` and `digits`, without converting a digit string past the bound."""
    stripped = digits.lstrip("0") or "0"
    magnitude = _LIMIT_BEYOND if len(stripped) > _LIMIT_DIGITS else int(stripped)
    return -magnitude if sign == "-" else magnitude


def parse_limit_number(text: str) -> int | None:
    """The whole number ``text`` writes, or None when it isn't one: an optional sign and digits, as ``--limit``
    takes it. A number of more than ``_LIMIT_DIGITS`` digits is read as the bound, so it is out of every range."""
    match = _LIMIT_VALUE.fullmatch(text)
    return None if match is None else _limit_number(match.group(1), match.group(2))


def parse_limit_options(given: Sequence[str]) -> dict[str, int]:
    """The ``--limit NAME=VALUE`` values of ``given`` by name. Raises ``UsageFailed``, a usage error by FR-064, for a
    value with no name or no whole number, and for a name given twice. The text never quotes a value."""
    limits: dict[str, int] = {}
    for item in given:
        name, _, number = item.partition("=")
        parsed = parse_limit_number(number)
        if not name or parsed is None or name in limits:
            raise UsageFailed([], LIMIT_USAGE)
        limits[name] = parsed
    return limits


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


def _folder(given: Path | None, cwd: Path) -> Path | None:
    """The folder a command runs on: ``given`` (relative to ``cwd``), else ``cwd``, resolved; None when it can't be
    resolved."""
    try:
        return (cwd / given if given is not None else cwd).resolve()
    except (OSError, RuntimeError, ValueError):  # ValueError: a path that holds a NUL
        return None


def resolve_server_project(given: Path | None, cwd: Path) -> Path | None:
    """The project folder ``benchhand mcp`` binds, on the v8 layout: ``given`` (relative to ``cwd``), else ``cwd``,
    resolved, when its ``benchhand.toml``, with links resolved, is a regular file inside it (spec 014, FR-026,
    FR-055) and it holds none of the prototype's layout markers, ``design/`` or ``.benchhand/sealed/``
    (``old_layout_finding``; M5.7 slice (f2)); else None. So root discovery never binds a mixed-layout folder. The
    file isn't read."""
    folder = _folder(given, cwd)
    if folder is None or old_layout_finding(folder) is not None:
        return None
    try:
        marker = (folder / PROJECT_FILE).resolve()
        return folder if marker.is_relative_to(folder) and marker.is_file() else None
    except (OSError, RuntimeError, ValueError):  # ValueError: a path that holds a NUL
        return None


OLD_LAYOUT_REFUSED = "the folder holds the prototype's layout, which benchhand no longer opens"
"""Fixed text of the edge failure of a one-shot command on a folder that holds ``design/`` or
``.benchhand/sealed/`` (design-v8.7 §1)."""


def _refuse_old_layout(given: Path | None, cwd: Path) -> None:
    """Raise ``EdgeFailed`` with the opener's ``project.old_layout`` finding and its fix when the folder a one-shot
    command runs on, ``given`` or ``cwd``, holds the prototype's layout, before the run binds or writes anything, as
    ``benchhand mcp``'s ``project.open`` refuses it (design-v8.7 §1; M5.7 slice (f2))."""
    folder = _folder(given, cwd)
    finding = None if folder is None else old_layout_finding(folder)
    if finding is not None:
        raise EdgeFailed([finding], OLD_LAYOUT_REFUSED)


def _session(
    given: Path | None, host: Host, *, server: bool, command: Sequence[str] = ()
) -> tuple[Path | None, ProjectSession]:
    """The run's project and session. A command's is bound once at start, to the folder ``benchhand mcp`` would bind,
    ``given`` or the working directory, when its ``benchhand.toml`` marks it (``resolve_server_project``;
    design-v8.7 §1), with a v8 session; outside a project it binds none. Before it binds anything, a command refuses a
    folder that holds the prototype's layout with the opener's ``project.old_layout`` finding (``_refuse_old_layout``;
    M5.7 slice (f2)). The folder's project state is judged where a command writes it, by the opener's
    ``inspect_project`` (``cel.compile.publish_project_bundle``). The server's is resolved on the v8 layout and may
    bind later; a ``--project`` folder that holds the prototype's layout is refused as a one-shot command's is, before
    any binding, and one that isn't a v8 project is a start error, ``EdgeFailed`` (FR-026). Without
    ``--project`` the server's session starts unbound: the working directory binds only once the client's roots are
    known or unavailable (``benchhand.server.session.RootsDiscovery``), because a client root outranks it.

    ``benchhand init`` (``INIT_COMMAND``) binds its folder, ``given`` or the working directory, whatever else it
    holds, so that its ``project.open`` call, which creates the project, opens the session's own folder. It refuses
    the prototype's layout first, as every one-shot command does."""
    if tuple(command) == INIT_COMMAND:
        _refuse_old_layout(given, host.cwd)
        folder = _folder(given, host.cwd)
        return folder, _one_shot_session(folder, given, on_v8=folder is not None)
    if not server:
        _refuse_old_layout(given, host.cwd)
        project = resolve_server_project(given, host.cwd)
        return project, _one_shot_session(project, given, on_v8=project is not None)
    if given is None:
        return None, ServerSession()
    _refuse_old_layout(given, host.cwd)
    project = resolve_server_project(given, host.cwd)
    if project is None:
        raise EdgeFailed(
            [finding_error(PROJECT_REQUIRED, PROJECT_FILE, SERVER_NO_PROJECT)], SERVER_NO_PROJECT
        )
    root = Path(os.path.realpath(project))
    return project, ServerSession(ProjectBinding(root, BindingSource.option.value, bound_project(root)))


def bound_project(root: Path) -> BoundProject | None:
    """The project and worktree an earlier open recorded in ``root``, read with nothing written, which the server's
    session keeps from start; None when no open recorded it yet, or the folder can't be read now, and the first
    ``project.open`` records them."""
    try:
        opened = inspect_project(root)
    except OSError:
        return None
    return BoundProject(opened.project_id, opened.worktree_id) if isinstance(opened, Opened) else None


def build_edge(
    given: Path | None,
    host: Host,
    cli_limits: Mapping[str, int] | None = None,
    *,
    server: bool = False,
    command: Sequence[str] = (),
) -> Edge:
    """Build the run's edge from the command line's ``--project`` value ``given``, its ``--limit`` values
    ``cli_limits`` by name and ``host``: decide every
    flag once, resolve the project, load the configuration and have the chain package bind the tool bodies and
    build the chain, so the edge never holds a body (spec 011, FR-060). Raises ``EdgeFailed`` when
    ``BENCHHAND_STATE_DIR`` is relative or when the tool registry or the chain can't be built. The edge checks the
    state directory first: before it decides a flag, reads a configuration file, runs a call or writes anything.
    With ``server``, the edge is ``benchhand mcp``'s: its session is a ``ServerSession`` over a v8 project
    (``_session``), so its registry and chain hold only the tools that work on the v8 layout. ``command`` is the path
    of the command that runs (``Invocation.command``): ``debug call`` runs a job service, and ``jobs timing`` reads the
    journal without one."""
    state_dir = _state_dir(host.environ)
    decisions = decide(host.flag_provider())
    project, session = _session(given, host, server=server, command=command)
    user_config_root = _resolved(host.user_config_dir)
    paths = ConfigPaths(
        user_file=user_config_root / CONFIG_FILE,
        project_file=None if project is None else project / CONFIG_FILE,
        home=host.resolved_home(),
    )
    loaded = load_config(paths, limit_paths=REGISTRY.key_paths())
    limits = resolve_limits(loaded.layers, cli_limits)
    bound_limits = ProjectLimits(loaded, limits, project, paths, cli_limits)
    settle = _settle_bindings(session, bound_limits)
    package_roots = tuple(
        dict.fromkeys(
            _resolved(each)
            for each in (
                host.package_dir,
                host.builtin_dir,
                host.profiles_dir,
            )
        )
    )
    roots = InputRoots(project=project, user_config=user_config_root, package=package_roots)
    providers = _provider_host(
        loaded,
        roots,
        host,
        limits,
        cli_limits,
        reload=lambda: load_config(paths, limit_paths=REGISTRY.key_paths()),
    )
    search = _search(loaded, host, providers)
    authorized: set[str] = set()
    binding = session.binding()
    jobs_wanted = server or (tuple(command) == DEBUG_CALL and binding is not None)
    runtime = _runtime(session, (paths, roots, host), bound_limits) if jobs_wanted else None
    reader: dict[str, Any] = (
        {"jobs": JournalReadPort(JournalLookup(binding.root))}
        if not server and tuple(command) in JOURNAL_READERS and binding is not None
        else {}
    )
    inputs = EdgeInputs(
        flags=decisions,
        config_files=loaded.reads,
        project_root=project,
        limits=limits,
        home=paths.home,
        config_findings=tuple(loaded.findings),
        environ=host.environ,
        _config=loaded.config,
        session=session,
        providers=providers,
        reserved_names=_core_commands(),
        policy_folders=lambda call, target: (
            _policy_folders(loaded, search, call, target, providers)
            if call.context.call_id in authorized
            else ()
        ),
        **_runtime_inputs(runtime, providers, server=server),
        **reader,
        settings_written=_settings_written(paths, (project, providers), runtime, bound_limits)
        if server
        else None,
        settle_binding=settle,
        init_gate=InitGate() if server else None,
    )
    try:
        registry, chain = _chain(
            inputs, host.registry_folder, _slots(bound_limits, _stamp_host(providers, runtime))
        )
    except EdgeFailed:
        if runtime is not None:
            runtime.close()
        raise
    edge = Edge(
        flags=decisions,
        loaded=loaded,
        limits=limits,
        project_given=given,
        project_root=project,
        user_config_root=user_config_root,
        package_roots=package_roots,
        home=host.resolved_home(),
        state_dir=state_dir,
        registry=registry,
        chain=chain,
        benchhand_version=version(APP_NAME),
        providers=providers,
        session=session,
        discovered=search.found,
        authorized=authorized,
        project_marker=PROJECT_FILE,
        runtime=runtime,
        bound_limits=bound_limits,
        provisional_root=tuple(command) == INIT_COMMAND,
        **_server_fields(server, given, host),
    )
    if server and runtime is not None:
        _wire_server_runtime(edge, runtime)
    return edge


def _wire_server_runtime(edge: Edge, runtime: ServerRuntime) -> None:
    """Give a server's runtime what it needs of the edge, which exists only now: the chain and the provider roots of
    the builds an open queues, and the warm-up of each project host it makes (bead bhn-qmn20)."""
    if BUILD_TOOL in edge.registry.view(Surface.mcp):
        runtime.builds.chain = edge.chain  # with model.build off, an open dispatches nothing
        runtime.builds.roots_of = edge.provider_roots_of  # each build has its own project's provider roots
    runtime.hosts.warm = _bound_warm(edge)


def _bound_warm(edge: Edge) -> Callable[[ProviderHost, Path], None]:
    """What starts the warm-up of the host of a project bound after start: ``warm_host`` over the files that host
    builds from, opened as a call on the bound project (bead bhn-qmn20). The host was made from the project's own
    binding snapshot, so the warm-up runs on its limits."""

    def warm(host: ProviderHost, root: Path) -> None:
        context = replace(
            edge.context(Surface.mcp), project_root=root, provider_roots=host.input_roots.provider
        )
        warm_host(host, ToolReport(context))

    return warm


def _settle_bindings(
    session: ProjectSession, limits: ProjectLimits
) -> Callable[[Path], tuple[Finding, ...]] | None:
    """How a binding after start reads its folder's settings as the snapshot it publishes (``ProjectLimits.read``;
    spec 014, FR-040, FR-056): set on a server's session for the root discovery, and given to ``project.open``. None
    for a command, whose session binds nothing after start."""
    if not isinstance(session, ServerSession):
        return None
    session.settle_with(limits.read)
    limits.discovery_refusal = lambda: tuple(
        finding for finding in session.refusal() if isinstance(finding, Finding)
    )

    def settled(folder: Path) -> tuple[Finding, ...]:
        refusals = tuple(finding for finding in session.settle(folder) if isinstance(finding, Finding))
        if refusals:  # whatever its severity, a refusal refuses: the open reads an error as one
            return tuple(each.model_copy(update={"severity": Severity.error}) for each in refusals)
        return limits.ignored_of(Path(os.path.realpath(folder)))

    return settled


def _runtime(
    session: ProjectSession, start: tuple[ConfigPaths, InputRoots, Host], limits: ProjectLimits
) -> ServerRuntime:
    """``benchhand mcp``'s job port over the session's bound project, the provider host of a project bound after
    start, over that project's configuration, and the runner of the versions an open queues (design-v8.7 §5 Build,
    Open step 5). The job service opens on the first job operation, and the host is made on the first call that asks
    for it, each from the snapshot its project's binding published (``ProjectLimits``): the chain's own. A project
    whose settings can't be known gets neither, and each is made again on the next ask (``LimitsRefused``)."""
    _paths, roots, host = start

    def open_service(root: Path) -> JobService:
        held = limits.bound(root).limits

        def value(name: str) -> int:
            return held.values[name].value

        return project_job_service(
            root,
            log_max_bytes=value("jobs.log_max_bytes"),
            max_running_jobs=value("jobs.max_running_jobs"),
            writer_hold_ms=value("jobs.writer_hold_ms"),
            writer_wait_ms=value("jobs.writer_wait_ms"),
            journal_max_rows=value("jobs.journal_max_rows"),
            journal_retention_days=value("jobs.journal_retention_days"),
        )

    def make_host(root: Path) -> ProviderHost | None:
        bound = limits.bound(root)
        return _provider_host(
            bound.loaded,
            replace(roots, project=root),
            host,
            bound.limits,
            limits.cli,
            reload=lambda: limits.load(root),
        )

    def bound_root() -> Path | None:
        binding = session.binding()
        return None if binding is None else binding.root

    hosts = SessionHosts(make_host, bound_root)
    return ServerRuntime(SessionJobs(session, open_service), hosts, ChainBuilds())


def _stop_every_serve() -> None:
    """Stop each serve this process runs, when a serve tool or ``--serve`` loaded the module that holds them: a run
    that never did loads none of it."""
    serving = sys.modules.get("benchhand_core.preview.running")
    if serving is not None:
        serving.stop_all()


def _runtime_inputs(
    runtime: ServerRuntime | None, providers: ProviderHost | None, *, server: bool
) -> dict[str, Any]:
    """The edge inputs a runtime supplies. A server's: its job port, its build runner and, when the start made no
    provider host, its maker of the bound project's host. ``debug call``'s: its job port alone, so a job tool it
    calls starts a job it then waits for (FR-048), and no open queues a build."""
    if runtime is None:
        return {}
    if not server:
        return {"jobs": runtime.jobs}
    found: dict[str, Any] = {"jobs": runtime.jobs, "builds": runtime.builds, "client": CallingClient()}
    if providers is None:
        found["provider_hosts"] = runtime.hosts
    return found


def _settings_written(
    paths: ConfigPaths,
    start: tuple[Path | None, ProviderHost | None],
    runtime: ServerRuntime | None,
    limits: ProjectLimits,
) -> SettingsWritten:
    """What a server's ``project.open``, ``flow.advance`` and ``flow.loop_back`` tell once they wrote
    ``benchhand.toml`` in ``folder``: the provider host that read the file before, the start's for the project bound
    at start or the one made for a project bound later, is offered the files it read, loaded again as it loaded them,
    with the digests of the bytes the write started from and installed, and takes them only when that write is the one
    change (``ProviderHost.adopt_settings``; beads bhn-9v7xw, bhn-l33a3). A folder with no host made yet has nothing
    to tell: its host is made later from the file as it is then."""
    project, providers = start

    def written(folder: Path, write: SettingsWrite) -> None:
        if providers is not None and folder == project:
            providers.adopt_settings(
                load_config(paths, limit_paths=REGISTRY.key_paths()),
                start=write.start,
                installed=write.installed,
            )
            return
        host = None if runtime is None or providers is not None else runtime.hosts.made(folder)
        if host is not None:
            host.adopt_settings(limits.load(folder), start=write.start, installed=write.installed)

    return written


def _server_fields(server: bool, given: Path | None, host: Host) -> dict[str, Any]:
    """The edge fields of ``benchhand mcp``: its session id of 32 random bytes (FR-025) and, with no ``--project``,
    the working directory its root discovery may bind (FR-026)."""
    if not server:
        return {}
    return {"session_id": new_session_id(), "working_directory": host.cwd if given is None else None}


def _core_commands() -> frozenset[str]:
    """The CLI's core command names. Read here, not at the top: the app imports this module."""
    from benchhand.cli.app import CORE_COMMANDS  # noqa: PLC0415

    return CORE_COMMANDS


def _provider_host(  # noqa: PLR0913 - the loaded settings, their roots, the host, the limits and the reload
    loaded: LoadedConfig[BenchhandConfig],
    roots: InputRoots,
    host: Host,
    limits: ResolvedLimits,
    cli: Mapping[str, int] | None = None,
    *,
    reload: Callable[[], LoadedConfig[BenchhandConfig]] | None = None,
) -> ProviderHost | None:
    """The run's provider host over the loaded settings, whose files the chain's opener places under ``roots``, the
    roots of the call's context, or None outside a project: a provider runs in the project folder (FR-052), so a run
    with none mounts no provider subcommand. Discovery searches the host's site-packages folders for an installed
    provider's package, and the host gives the package folders it verified as the ``provider`` root; it reads the
    built-in providers from the host's built-in folder, a folder of the ``package`` root. The host's environment
    builder (``_builder``) builds a ``uv`` provider's environment. Discovery runs when the host is first
    asked, and starts nothing (FR-074). ``reload`` loads the settings again as ``loaded`` was loaded, which the host
    runs when a settings or manifest file changed, so it takes a valid edit with no restart (bead bhn-krsec)."""
    if roots.project is None:
        return None
    return ProviderHost(
        loaded,
        project_root=roots.project,
        builtin_root=_resolved(host.builtin_dir),
        roots=[_resolved(each) for each in host.provider_dirs],
        builder=_builder(host, limits),
        input_roots=roots,
        uv_missing=host.uv is None,
        cli_limits=cli,
        cache_refusal=_cache_refusal(host),
        reload=reload,
        record_cache=_record_cache(host),
    )


@dataclass(frozen=True)
class _Search:
    """The run's one discovery of its settings, as the provider host's: ``found`` runs it when first asked and gives
    the same snapshot after, the provider host's own in a project. ``roots`` are the site-packages folders it
    searches, which an installed provider's package must lie strictly below (``Host.provider_dirs``): never a root
    of a call, and never a policy folder's (``_outside_search``)."""

    roots: tuple[Path, ...]
    found: Callable[[], discovery.Discovery]


def _taken(providers: ProviderHost) -> discovery.Discovery:
    """The provider host's discovery once its input check took any change (bead bhn-krsec), so the ``provider``
    root of a ``rules.compile`` call and the manifests its body judges come from the same refreshed snapshot."""
    providers.check_inputs()  # a refusal keeps the snapshot held, and the body reports it
    return providers.discover()


def _search(loaded: LoadedConfig[BenchhandConfig], host: Host, providers: ProviderHost | None) -> _Search:
    """The run's discovery of ``loaded`` in the host's built-in providers' folder and its site-packages folders: the
    provider host's, or outside a project, which has none, one run once when first asked. It starts nothing (spec 010,
    FR-074)."""
    roots = tuple(_resolved(each) for each in host.provider_dirs)
    if providers is not None:
        return _Search(roots, functools.partial(_taken, providers))
    builtin_root = _resolved(host.builtin_dir)

    def found() -> discovery.Discovery:
        return discovery.discover(loaded, builtin_root=builtin_root, roots=roots)

    return _Search(roots, functools.cache(found))


def _policy_folders(
    loaded: LoadedConfig[BenchhandConfig],
    search: _Search,
    call: CallState,
    target: Path | None,
    host: ProviderHost | None = None,
) -> tuple[Path, ...] | Finding:
    """The folders of the policy providers that the user's settings list or an entry point registers, found by the
    run's discovery of ``loaded`` (``search.found``), the one whose provider package folders are the call's
    ``provider`` root, so the roots and the inputs reported are one snapshot: it reads an entry point's manifest
    only in a provider package folder it verified, as the provider host's does, and starts nothing (spec 010,
    FR-074). A folder that is or holds a site-packages folder of ``search`` authorizes nothing
    (``_outside_search``).

    The inputs that decide them go into the call's stamp first (spec 009, FR-058): each ``benchhand.toml`` the
    loader read, the user's file that lists a provider among them, and each manifest the discovery read, the
    manifest that authorizes the write among them, each opened through the call's report and checked against the
    bytes read before. One that lies outside every root, is gone or changed refuses the call with its finding. Each
    input that authorizes a folder that holds ``target``, the call's resolved root (every discovered provider's when it
    didn't resolve), a policy provider's manifest and the settings file that lists it, is then
    judged by the entry the call's report holds for it, as the provenance step will stamp it (``input_wire``): one
    the stamp would leave out, such as a project path with a backslash that a link resolves to, or a profiles path
    that starts like a drive, refuses the call with ``rules.compile.provider_unstampable``, and no folder is
    authorized (fail closed). Another file the stamp leaves out refuses nothing: provenance reports it with
    ``chain.provenance.field_invalid``. The folders it gives are exactly those of the providers it judged, as
    ``_snapshot`` resolved them once, so the body authorizes a write by the folders whose authority was checked.

    In a project, the settings and the discovery are the provider host's snapshot, read once after its input check
    took any change (bead bhn-krsec), so a valid edit since the start is judged as the host now holds it, and one
    the host can't take refuses the call with its finding; outside a project, the start's ``loaded``."""
    context = call.context
    if host is not None:
        if (refused := host.check_inputs()) is not None:
            return failure_finding(refused, None)
        held = host.snapshot()
        loaded, found = held.loaded, held.discovery
    else:
        found = search.found()
    roots = InputRoots(
        project=context.project_root,
        user_config=context.user_config_root,
        package=context.package_roots,
        provider=context.provider_roots,
    )
    files = [settings_file(read, roots) for read in loaded.reads]
    files += [read_file(read, roots) for read in found.reads]
    before = call.report.input_count
    try:
        open_inputs(call.report, files)
    except InputOutsideRoots:
        return provider_unreported()
    except ProviderFailure as failure:
        return failure_finding(failure, None)
    opened = list(dict.fromkeys(file.real for file in files))  # open_inputs reports each path once, in order
    entries = call.report.inputs_from(before)
    if len(entries) != len(opened):
        return provider_unreported()
    named = dict(zip(opened, entries, strict=True))
    snapshot = _snapshot(discovery.policy_providers(found))
    candidates = _authorizing(snapshot, target)
    refused = _unstamped_authority(call.report, [provider for provider, _ in candidates], loaded.reads, named)
    if refused is not None:
        return refused
    folders = (folder for _, folder in candidates if folder is not None)
    return _outside_search(tuple(dict.fromkeys(folders)), search.roots)


_Snapshot = list[tuple[discovery.DiscoveredProvider, Path | None]]
"""Each policy provider with its folder resolved once, or None when it doesn't resolve."""


def _snapshot(providers: Sequence[discovery.DiscoveredProvider]) -> _Snapshot:
    """The one canonical resolution of each provider's folder that both the authority decision and the body use: the
    body gets these paths as they are and resolves no folder of the list again, so a folder replaced by a link after
    this point can't name a new destination."""
    return [(provider, _resolved(provider.path.parent)) for provider in providers]


def _authorizing(snapshot: _Snapshot, target: Path | None) -> _Snapshot:
    """The providers of ``snapshot`` whose folder holds ``target``, the resolved root of the call, and so may
    authorize a write in it: another provider's manifest, such as an unrelated one at a path the stamp can't name,
    decides nothing about this compile, and its folder isn't given to the body. A ``target`` that didn't resolve is
    held by none, so every provider is judged (fail closed), and the body then refuses the root. A folder that
    doesn't resolve holds no target and is given to no body."""
    if target is None:
        return list(snapshot)
    return [
        (provider, folder)
        for provider, folder in snapshot
        if folder is not None and target.is_relative_to(folder)
    ]


def _outside_search(folders: Sequence[Path], roots: Sequence[Path]) -> tuple[Path, ...]:
    """``folders``, as ``_snapshot`` resolved them, less each that is or holds a site-packages folder of ``roots``:
    such a folder would authorize a write in every distribution installed there, as one that holds a root of the call
    would (``rules_compile``)."""
    return tuple(folder for folder in folders if not any(root.is_relative_to(folder) for root in roots))


def _unstamped_authority(
    report: ToolReport,
    providers: Sequence[discovery.DiscoveredProvider],
    reads: Sequence[ConfigRead],
    named: Mapping[Path, ReportedInput],
) -> Finding | None:
    """The ``rules.compile.provider_unstampable`` refusal of the first input that authorizes one of ``providers``
    and that the stamp of ``report`` would leave out, or None when it names each. A provider is authorized by its
    manifest and, for one the user's settings list, the ``benchhand.toml`` that lists it, found by its folder; each
    is judged by the entry ``named`` gives its resolved path, the one the call's report opened it as. A file with no
    entry, an entry the stamp contract refuses, a listed provider whose listing file isn't found, or a report that
    will carry no stamp at all, is left out."""
    for provider in providers:
        for real, subject in _authority(provider, reads):
            refused = _unstamped(report, None if real is None else named.get(real), subject)
            if refused is not None:
                return refused
    return None


def _unstamped(report: ToolReport, entry: ReportedInput | None, subject: str) -> Finding | None:
    """The ``rules.compile.provider_unstampable`` refusal of ``subject`` when the stamp of ``report`` would leave
    out ``entry``, the report's entry of the file: no entry, one the stamp contract refuses, or no stamp at all."""
    if entry is None:
        return provider_unstampable(subject, None)
    if report.unstampable is not None or input_wire(entry)[1]:
        return provider_unstampable(subject, "project" if entry.root is None else entry.root.value)
    return None


def _authority(
    provider: discovery.DiscoveredProvider, reads: Sequence[ConfigRead]
) -> list[tuple[Path | None, str]]:
    """The files that authorize ``provider``, each by its resolved path and what a refusal calls it: its manifest,
    and for one the user's settings list, the ``benchhand.toml`` that lists it, or None for a listing not found."""
    authority: list[tuple[Path | None, str]] = [(provider.path, f"the manifest of {provider.name}")]
    if provider.source is discovery.Source.SETTINGS:
        listing: list[tuple[Path | None, str]] = [
            (read.resolved, "a benchhand.toml") for read in reads if read.file.parent == provider.holder
        ]
        authority += listing or [(None, "the benchhand.toml that lists it")]
    return authority


def _cache_refusal(host: Host) -> Finding | None:
    """The finding of a ``BENCHHAND_CACHE_DIR`` that can't name the cache, when the host has ``uv``: the reason
    ``_builder`` gives the host none, which setup reports rather than plan no provider step (PR #1572 review)."""
    if host.uv is None:
        return None
    try:
        cache_root(host.environ)
    except CacheDirRefused as refused:
        return refused.finding
    return None


def _record_cache(host: Host) -> Path | None:
    """The user cache folder a plain doctor reads the environment receipts from, with its links resolved, whether
    or not the host has ``uv`` (bead bhn-kv5q6), or None when ``BENCHHAND_CACHE_DIR`` can't name it."""
    try:
        return _resolved(cache_root(host.environ))
    except CacheDirRefused:
        return None


def _builder(host: Host, limits: ResolvedLimits) -> EnvironmentBuilder | None:
    """The environment builder of the run's provider host: the host's ``uv``, the user cache folder of
    ``BENCHHAND_CACHE_DIR`` or the platform's with its links resolved, which the tool body checks before any build,
    the limits the run resolved, and ``BENCHHAND_WHEELHOUSE`` relative to the working directory, with its links
    resolved: the folder of a release candidate's wheels, which a locked build installs benchhand's own pins from
    (docs/release/candidates.md). None when the host has no ``uv``, or when ``BENCHHAND_CACHE_DIR`` can't name the
    cache: no ``uv`` provider is started then, and the tool body refuses the call with the cache's own finding first
    (spec 010, FR-030, FR-075; A-3)."""
    if host.uv is None:
        return None
    try:
        cache = _resolved(cache_root(host.environ))
    except CacheDirRefused:
        return None

    def value(name: str) -> int:
        return limits.values[name].value

    wheelhouse = wheelhouse_root(host.environ)
    return EnvironmentBuilder(
        host.uv,
        cache,
        environ=host.environ,
        wheelhouse=None if wheelhouse is None else _resolved(host.cwd / wheelhouse),
        build_timeout_s=value("providers.build_timeout_s"),
        lock_wait_s=value("providers.build_lock_wait_s"),
        download_timeout_s=value("providers.download_timeout_s"),
        download_max_bytes=value("providers.download_max_bytes"),
        tail_bytes=value("providers.stderr_tail_bytes"),
    )


def _one_shot_session(project: Path | None, given: Path | None, *, on_v8: bool = False) -> OneShotSession:
    """The run's session: bound at start to ``project``, by the ``--project`` option when ``given`` names it and
    else by the working directory, or never bound outside a project (spec 014, FR-019). ``on_v8`` says the project
    is on the v8 layout."""
    if project is None:
        return OneShotSession(None)
    source = BindingSource.option if given is not None else BindingSource.working_directory
    return OneShotSession(ProjectBinding(project, source.value), on_v8=on_v8)


def _state_dir(environ: Mapping[str, str]) -> Path | None:
    """The run's user state directory from ``environ`` (FR-045), a refusal mapped to ``EdgeFailed``."""
    try:
        return resolve_state_dir(environ)
    except StateDirRefused as refused:
        raise EdgeFailed([refused.finding], "the user state directory is refused") from None


def _stamp_host(providers: ProviderHost | None, runtime: ServerRuntime | None) -> StampHost | None:
    """The host the provenance step asks for the providers a call used: the start's, or, for a server that made none
    at start, the hosts its session makes for the project ``project.open`` binds, so a job that ran on one of them,
    such as ``analysis.topopt``, is stamped with its providers (PR #1269 review r1, P2)."""
    if providers is not None or runtime is None:
        return providers
    return runtime.hosts


def _slots(limits: ProjectLimits, providers: StampHost | None = None) -> ChainSlots:
    """The chain's limits in force: the bounds on a call's arguments, the audit's retention and rotation, and the
    bound on a result the MCP surface sends (spec 008 FR-037) from the start's limits, and by project from
    ``limits`` (``ChainSlots.limits_for``: the limits a server resolves when a project binds), and the provider host
    the provenance step asks for the providers a call used (spec 010, FR-066)."""

    def value(name: str) -> int:
        return limits.start.limits.values[name].value

    return ChainSlots(
        arguments=ArgumentBounds(
            max_bytes=value("chain.max_arguments_bytes"), max_depth=value("chain.max_arguments_depth")
        ),
        audit=AuditSettings(
            retention_days=value("audit.retention_days"), rotate_bytes=value("audit.rotate_bytes")
        ),
        result_bound=value("envelope.result_bound_bytes"),
        providers=providers,
        limits_for=limits,
    )


def _chain(inputs: EdgeInputs, folder: Traversable, slots: ChainSlots) -> tuple[ToolRegistry, Chain]:
    """The registry and chain ``build_chain`` builds over ``inputs``, each failure mapped to ``EdgeFailed``."""
    try:
        _require_object_schemas(folder)
        return build_chain(
            inputs,
            defined_flags={flag.key for flag in FLAGS},
            enabled_flags=inputs.flags.enabled,
            folder=folder,
            slots=slots,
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
    registry = registry_schema.ToolRegistry.model_validate_json((folder / REGISTRY_FILE).read_bytes())
    for entry in registry.tools:
        for name in (entry.input_schema, entry.output_schema):
            if not isinstance(json.loads((folder / name).read_bytes()), dict):
                raise ValueError("a bundled schema is not a JSON object")


def _absolute(program: str | None) -> str | None:
    """``program``, as ``shutil.which`` found it, made absolute against the working directory of the lookup, so a
    ``PATH`` entry that is relative still names it when a build runs it in another folder; None stays None."""
    return None if program is None else os.path.abspath(program)


def _resolved(folder: Path) -> Path:
    """``folder`` with links resolved, as the containment walk compares it (spec 011, FR-065)."""
    return Path(os.path.realpath(folder))


def reports_config(command: Sequence[str]) -> bool:
    """Whether ``command``, the path of the command that runs as the parser resolved it (``Invocation.command``), is
    a config reporter (``CONFIG_REPORTERS``), which reports each configuration finding and each limit's value in
    force itself and goes on, so no settings check of the edge refuses it. It is never told by a word of the command
    line: a word that names no command resolves to no path, and gets no exemption."""
    return tuple(command) in CONFIG_REPORTERS


def print_config_findings(edge: Edge, command: Sequence[str]) -> None:
    """Print each configuration finding on stderr, unless the command reports it itself (FR-063), then each limit
    finding of the registry; the command goes on with the value in force. A limit value the loader or
    the registry refused never gets here: ``require_known_limits`` refuses the command first (FR-073). The line
    is fixed text with the finding's code and which file it is in: never a host path, a value or an error string
    from the system (FR-065)."""
    if reports_config(command):
        return
    left = _left_to_open(edge, command)
    _print_load_findings([finding for finding in edge.loaded.findings if finding not in left])
    _print_limit_findings(edge.limits.findings)


def _left_to_open(edge: Edge, command: Sequence[str]) -> tuple[Finding, ...]:
    """The loader's findings of a project file that gave no layer, for a command whose open judges it
    (``OPEN_JUDGES_PROJECT_SETTINGS``); none for any other command."""
    if tuple(command) not in OPEN_JUDGES_PROJECT_SETTINGS:
        return ()
    return tuple(finding for finding in edge.loaded.unusable if finding.path is not None)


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


UNREADABLE_SETTINGS_MESSAGE = (
    "a benchhand.toml that exists can't be read, parsed or checked, so the settings in it can't be known"
)
"""Fixed text of the refusal of a run whose user or project file exists and gave the loader no layer."""


def require_readable_settings(edge: Edge, command: Sequence[str]) -> None:
    """Raise ``EdgeFailed`` with the loader's own finding when the user's or the project's ``benchhand.toml`` exists
    and gave no layer (``LoadedConfig.unusable``): it can't be read (``settings.unreadable``), it is a link out of
    its folder, which the loader refuses before it reads (``settings.outside_roots``), it isn't UTF-8 text or valid
    TOML (``settings.parse_error``), or it can't be checked as a whole (``settings.invalid_value``). Each leaves
    every setting the file may set unknown, a limit the user lowered there included, so only a missing file gives
    the defaults (spec 009, FR-061, FR-063, FR-065; PR #184 review r5, P1, lead ruling 2026-12-05). The finding names the file alone, never its
    text. The config reporter, ``doctor``, is exempt when it is the ``command`` that runs (``reports_config``): it
    reports each finding itself. A project file of a command whose open judges it (``OPEN_JUDGES_PROJECT_SETTINGS``)
    is left to that open."""
    if reports_config(command):
        return
    left = _left_to_open(edge, command)
    unusable = [finding for finding in edge.loaded.unusable if finding not in left]
    if unusable:
        raise EdgeFailed(unusable[:1], UNREADABLE_SETTINGS_MESSAGE)


LIMIT_SETTINGS_MESSAGE = (
    "a benchhand.toml sets a limit to a value benchhand refuses, so the limits in force can't be known"
)
"""Fixed text of the refusal of a run whose settings set a limit it reads to a value that can't be applied."""


def require_known_limits(edge: Edge, command: Sequence[str]) -> None:
    """Raise ``EdgeFailed`` when the user's or the project's file sets a registered limit to a value that can't be
    applied, by the one rule every reader of a limit refuses by (``config.limit_refusals``; spec 009, FR-073, owner
    ruling REFUSE of 2026-12-05): a value of the wrong type, one the contract check pruned, or one
    out of its range. Every command reads every limit today, so any such value refuses it, journal bounds included,
    and so do ``config get`` and ``config set`` (they could pass only the limits they read to
    ``limit_refusals``, FR-075). The findings are the loader's or the resolver's own,
    each naming the file and the key and never the value, so no run takes the layer below for a limit a file set.
    The config reporter, ``doctor``, is exempt when it is the ``command`` that runs (``reports_config``): it reports
    each finding itself and goes on. A file that exists and gave the loader no layer is refused earlier, by
    ``require_readable_settings``."""
    if reports_config(command):
        return
    refusals = limit_refusals(edge.loaded.layers, edge.limits, edge.limits.values)
    if refusals:
        raise EdgeFailed(refusals, LIMIT_SETTINGS_MESSAGE)


def require_valid_cli_limits(edge: Edge) -> None:
    """Raise ``UsageFailed``, a usage error by FR-064, with the resolver's own finding for each ``--limit`` that
    names no limit (``settings.limit_unknown``) or is out of its range (``settings.limit_out_of_range``). It holds
    for every command, ``doctor`` included, and runs before any call. The finding never quotes the value."""
    refused = [finding for finding in edge.limits.findings if finding.subject == CLI_DISPLAY]
    if refused:
        raise UsageFailed(refused, f"{LIMIT_OPTION} can't be used")


def _print_with_fix(finding: Finding) -> None:
    """Print a finding that carries its own fix, such as ``settings.outside_roots`` about a whole file or
    ``settings.retired_key`` about one key, which needs no other command (``doctor`` is bhn-wh1k). Its message and fix are the loader's fixed text, which names the
    file and its folder as ``~/…``, ``<user-config>`` or the project folder, never a host path (FR-065)."""
    typer.echo(f"{finding.severity.value} {finding.code}: {finding.message}", err=True)
    typer.echo(f"  fix: {finding.action}", err=True)
