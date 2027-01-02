# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``serve()``: the MCP server over stdio that ``benchhand mcp`` hands over to (spec 014, FR-001, FR-004, FR-005,
FR-010 to FR-025; design-v8.7 §14, M1.7; bead bhn-yxm1r.7).

The edge is built once before the server starts, by spec 009's edge builder with a ``ServerSession`` (FR-019,
FR-025, FR-026), so a registry that doesn't load ends the start before any message is read (FR-004). The server
then runs the SDK's low-level ``Server`` over ``bounded_stdio_server``:

- **Instructions.** ``initialize`` gives spec 008's bootstrap text, byte for byte (FR-010).
- **Listing.** ``tools/list`` is ``ToolRegistry.view(mcp)``: each tool's name, title and description from its
  descriptor, its input and output schemas from its registry entry's bundled schemas, and its annotations from the
  descriptor's (FR-011, FR-012). Nothing is written here: the descriptors and schemas are generated from
  ``contracts/`` (ADR-0017).
- **Calls.** ``tools/call`` passes the chain the name as sent, the ``arguments`` bytes the reader kept, and a call
  context on surface ``mcp`` whose project root is the session's binding at that moment (FR-015, FR-017, FR-018).
  An unknown or ``admin`` name reaches the chain like any other, which answers it. The result carries the chain's
  envelope unchanged, as structured content and as one compact JSON text block, and is a tool error exactly when
  the status is ``error`` (FR-021 to FR-024). The chain runs on a worker thread; a client's cancel doesn't
  interrupt it (FR-020).
- **End.** End of input, SIGTERM, SIGINT or SIGHUP starts shutdown, which stops intake, lets running calls finish
  within ``server.shutdown_grace_s``, closes the job service and the provider hosts, and exits 0 by one exit
  deadline (FR-006; ``benchhand.server.lifecycle``). A call counts as running until its answer is written, and every
  other request read, ``initialize`` and ``tools/list`` too, until its reply is written, so a reply the grace waits
  for is on the wire before the exit (bead bhn-zajv8).
- **Warm-up.** At start, a server whose project is bound (``--project``) starts spec 010's warm-up of the host's
  runnable provider selection on a thread of its own and never waits for it: ``initialize`` and every call that needs
  no provider answer while it runs. With no project, or no runnable provider selected, nothing warms (FR-003,
  FR-054). A project bound after start, by ``project.open`` or the root discovery, has its host made as it binds
  and starts the same warm-up on the limits of its own binding snapshot (bead bhn-qmn20).
- **Project.** Without ``--project`` the session starts unbound, and the root discovery of
  ``benchhand.server.session`` binds a client root or the working directory: after ``initialized`` it asks a
  client that advertised ``roots`` for them, again on ``notifications/roots/list_changed`` while unbound, and a
  tool call waits for it, never past its deadline (FR-026). Each call runs as a call of its client's profile, so
  ``project.open`` reports that client's sandbox state (FR-008, FR-029).

Not built here, each with its bead: the call budgets,
so calls run one at a time and none waits in a bounded queue (``bhn-l4na2``); resources and prompts (``bhn-726en``, ``bhn-5xset``); and ``--http`` (``bhn-soroj``).

No module here imports a tool body (FR-014): the server reaches a body only through the edge's registry and chain."""

from __future__ import annotations

import contextlib
import json
import logging
import threading
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, replace
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

import anyio
import anyio.to_thread
from benchhand_contracts import Envelope
from benchhand_core.config.in_force import SettingsInForce
from benchhand_core.guide.bootstrap import server_instructions
from benchhand_core.middleware import (
    Chain,
    LimitsRefused,
    ProjectBinding,
    ServerSession,
    Surface,
    ToolRegistry,
    ToolReport,
)
from benchhand_core.preview import running
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.shared.exceptions import MCPError
from mcp.shared.jsonrpc_dispatcher import progress_token_from_params
from mcp_types import (
    INTERNAL_ERROR,
    CallToolRequestParams,
    CallToolResult,
    ListToolsResult,
    NotificationParams,
    PaginatedRequestParams,
    TextContent,
    Tool,
    ToolAnnotations,
)

from benchhand.cli.binding import Bound
from benchhand.cli.edge import APP_NAME, Edge, bound_project
from benchhand.cli.output import envelope_wire
from benchhand.server.alongside import alongside
from benchhand.server.autosave import ServerAutosave
from benchhand.server.caller import CallingClient
from benchhand.server.job_wait import Notify, live, wait_of, waited
from benchhand.server.lifecycle import Lifecycle
from benchhand.server.session import ClientProfile, RootsDiscovery
from benchhand.server.stdio import ArgumentsGone, KeptRequest, bounded_stdio_server
from benchhand.server.warm import warm_host

if TYPE_CHECKING:
    from benchhand.metrics import Metrics

__all__ = ["listed_tools", "serve"]

log = logging.getLogger("benchhand.server")

REQUEST_BOUND = "server.max_request_bytes"
"""The registered limit of one request's bytes, which the stdio reader enforces (FR-038)."""
SHUTDOWN_GRACE = "server.shutdown_grace_s"
"""The registered limit of how long shutdown lets running calls finish (FR-006)."""
SHUTTING_DOWN = "the server is shutting down, so it takes no new call"
DISCOVERY_TIMEOUT = "server.roots_discovery_timeout_s"
"""The registered limit that fixes the root discovery's deadline (FR-026)."""
INITIALIZED = "notifications/initialized"
ROOTS_CHANGED = "notifications/roots/list_changed"
PROJECT_OPEN = "project.open"
"""The tool whose call may bind the session or open its folder again, after which the autosaver is looked at again."""
NO_ARGUMENTS = "the request holds no arguments bytes, so the call wasn't made"


def listed_tools(edge: Edge) -> list[Tool]:
    """The ``tools/list`` entries: ``ToolRegistry.view(mcp)``, in name order, each from its descriptor and the
    bundled schemas of its registry entry (FR-011, FR-012)."""
    tools: list[Tool] = []
    for name, descriptor in sorted(edge.registry.view(Surface.mcp).items()):
        schemas = edge.registry.schemas(name)
        hints = descriptor.annotations
        tools.append(
            Tool(
                name=name,
                title=descriptor.title,
                description=descriptor.description,
                input_schema=schemas.input_schema,
                output_schema=schemas.output_schema,
                annotations=ToolAnnotations(
                    read_only_hint=hints.read_only,
                    destructive_hint=hints.destructive,
                    idempotent_hint=hints.idempotent,
                    open_world_hint=hints.open_world,
                ),
            )
        )
    return tools


def _result(envelope: Envelope) -> CallToolResult:
    """The tool result of ``envelope``: the envelope as structured content and as one compact JSON text block,
    a tool error exactly when its status is ``error`` (FR-021 to FR-024)."""
    wire = envelope_wire(envelope)
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(wire, separators=(",", ":")))],
        structured_content=wire,
        is_error=wire.get("status") == "error",
    )


def _notifier(ctx: ServerRequestContext[Any, Any]) -> Notify | None:
    """What sends a progress notification of the call ``ctx`` runs, when the call gave a ``progressToken``."""
    token = progress_token_from_params(ctx.params)
    if token is None:
        return None
    request_id = ctx.request_id

    async def notify(progress: float, message: str | None) -> None:
        await ctx.session.send_progress_notification(
            token,
            progress,
            total=1.0,
            message=message,
            related_request_id=None if request_id is None else str(request_id),
        )

    return notify


class _Handlers:
    """The server's request handlers over one edge and its root discovery. Calls run one at a time on a worker
    thread, each as a call of its client's profile."""

    def __init__(  # noqa: PLR0913 - the edge, its discovery, its shutdown and what runs after a bind or a call
        self,
        edge: Edge,
        discovery: RootsDiscovery,
        lifecycle: Lifecycle,
        bound: Callable[[], None],
        autosave: ServerAutosave,
    ) -> None:
        self._edge = edge
        self._bound = bound
        self._autosave = autosave
        self._discovery = discovery
        self._lifecycle = lifecycle
        self._client = CallingClient()
        self._tools = listed_tools(edge)
        self._one_at_a_time = anyio.CapacityLimiter(1)

    async def initialized(self, ctx: ServerRequestContext[Any, Any], _params: NotificationParams) -> None:
        """Fix the discovery deadline at the client's ``initialized``, and ask a client that advertised ``roots``
        for them, outside any tool call (FR-009, FR-026). Either way the project bound then has its provider host
        made, so its warm-up starts at the bind and not at the first tool call (bead bhn-qmn20): a client that can't be
        asked binds the working directory at once."""
        profile = ClientProfile.of(ctx.session)
        self._discovery.start(profile)
        if profile.advertises_roots:
            await self._discovery.ask(ctx.session)
        await anyio.to_thread.run_sync(self._bound)

    async def roots_changed(self, ctx: ServerRequestContext[Any, Any], _params: NotificationParams) -> None:
        """Ask again for the roots of a client whose roots changed, while nothing is bound (FR-026)."""
        if ClientProfile.of(ctx.session).advertises_roots:
            await self._discovery.ask(ctx.session)
            await anyio.to_thread.run_sync(self._bound)

    async def list_tools(
        self, ctx: ServerRequestContext[Any, Any], _params: PaginatedRequestParams | None
    ) -> ListToolsResult:
        profile = ClientProfile.of(ctx.session)
        self._discovery.start(profile)
        if not profile.advertises_roots:  # its first request bound the working directory: start its warm-up
            await anyio.to_thread.run_sync(self._bound)
        return ListToolsResult(tools=[tool.model_copy(deep=True) for tool in self._tools])

    async def call_tool(
        self, ctx: ServerRequestContext[Any, Any], params: CallToolRequestParams
    ) -> CallToolResult:
        kept = ctx.request
        try:
            if not isinstance(kept, KeptRequest):
                raise ArgumentsGone(NO_ARGUMENTS)
            raw = kept.take_arguments()
        except ArgumentsGone:
            raise MCPError(INTERNAL_ERROR, NO_ARGUMENTS) from None
        number = self._lifecycle.admit(params.name)
        if number is None:
            raise MCPError(INTERNAL_ERROR, SHUTTING_DOWN)
        # The call counts in flight until its answer is on the wire, or it ended unanswered: a shutdown that waits
        # for it never exits ahead of its reply (FR-006). The worker can't outlive the handler: its wait is shielded.
        kept.on_settled(lambda: self._lifecycle.done(number))
        profile = ClientProfile.of(ctx.session)
        self._discovery.start(profile)
        await self._discovery.settled()
        asked = wait_of(
            params.name, raw
        )  # before the call, so a change while it runs counts (bead bhn-etzaf)
        envelope = await anyio.to_thread.run_sync(
            self._call, params.name, raw, profile, limiter=self._one_at_a_time
        )
        # only an ok answer of a live job waits: a refusal, or a job that ended, answers at once (GPT r1 on #1836)
        if (
            asked is not None
            and live(envelope)
            and await waited(asked, _notifier(ctx), self._lifecycle.stopping)
        ):
            envelope = await anyio.to_thread.run_sync(
                self._call, params.name, raw, profile, limiter=self._one_at_a_time
            )
        return _result(envelope)

    def _call(self, name: str, raw: bytes, profile: ClientProfile) -> Envelope:
        """``name`` through the chain on surface ``mcp`` as a call of the client of ``profile``, on the one snapshot
        it was admitted under (``admitted``): a binding that a root discovery makes meanwhile reaches the next call,
        never this one."""
        with admitted(self._edge) as snapshot:
            context = replace(
                self._edge.context(Surface.mcp),
                project_root=snapshot.root,
                provider_roots=self._edge.provider_roots_of(snapshot.root),
            )
            with self._client.calling(profile):
                envelope = snapshot.chain.call(name, raw, context)
        if snapshot.root is None:
            self._bound()  # a call that bound the session, ``project.open``, starts its warm-up
        # an autosaver that ended, or one for another open of the folder after a ``project.open``, is replaced
        self._autosave.sync(opened=name == PROJECT_OPEN)
        return envelope


@dataclass(frozen=True)
class CallSnapshot:
    """What one MCP call runs on, taken once as it is admitted to run (spec 014, FR-040): the session's binding, the
    settings in force for that binding's project, or their refusal, and the registry and chain. The edge builds the
    registry and chain once at start and never replaces them, so each call's snapshot shares them."""

    binding: ProjectBinding | None
    settings: SettingsInForce | LimitsRefused | None
    """The settings of the binding's project, the refusal of settings that can't be known, or None for an edge that
    holds no binding snapshots."""
    registry: ToolRegistry
    chain: Chain

    @property
    def root(self) -> Path | None:
        return None if self.binding is None else self.binding.root


@contextlib.contextmanager
def admitted(edge: Edge) -> Iterator[CallSnapshot]:
    """Take the snapshot of one call of ``edge``'s server and hold it for the block: every read of the session's
    binding and of the settings of its project in the call gives the snapshot's, the chain's limits, ``env.doctor``
    and ``flow.guide`` included, while the root discovery binds the session in force (``ServerSession.admitted``,
    ``ProjectLimits.admitted``). The call's own ``project.open`` bind changes its binding, not its settings."""
    session = edge.session
    if not isinstance(session, ServerSession):
        raise TypeError("a server's call runs only on a server's session")
    limits = edge.bound_limits
    with session.admitted() as binding:
        root = None if binding is None else binding.root
        with contextlib.nullcontext(None) if limits is None else limits.admitted(root) as found:
            settings = found.settings if isinstance(found, Bound) else found
            yield CallSnapshot(binding, settings, edge.registry, edge.chain)


def _lifecycle(
    edge: Edge,
    autosave: ServerAutosave,
    exit: Callable[[int], None] | None,  # noqa: A002
    metering: Metrics | None = None,
) -> Lifecycle:
    """The shutdown of ``edge``'s server: at the first end signal the job queue closes; at the end of the grace the
    job service, the autosaver and the provider hosts close, each on a thread of its own (research R11). The metrics
    of ``metering`` are flushed once the job service closed, so the jobs it ended are counted, within what is left of
    the exit deadline: a last export that doesn't fit it is dropped."""
    runtime = edge.runtime

    def close_metrics() -> None:
        if metering is not None:
            metering.shutdown(lifecycle.seconds_left())  # the last export takes no more than the exit leaves

    def close_jobs() -> None:
        try:
            if runtime is not None:
                runtime.jobs.close()
        finally:
            close_metrics()

    def close_providers() -> None:
        try:
            if runtime is not None:
                runtime.hosts.close()
        finally:
            if edge.providers is not None:
                edge.providers.close()

    cleanup: list[tuple[str, Callable[[], None]]] = [
        ("serve", running.stop_all),
        ("autosave", autosave.stop),
        ("provider", close_providers),
    ]
    cleanup.insert(0, ("job service" if runtime is not None else "metrics", close_jobs))
    lifecycle = Lifecycle(
        bound_value(edge, SHUTDOWN_GRACE),
        cleanup,
        stop_intake=None if runtime is None else runtime.jobs.stop_intake,
        exit=exit,
    )
    return lifecycle


def bound_root(edge: Edge) -> Path | None:
    """The root of the project ``edge``'s session is bound to, or None while none is: where its metrics go."""
    binding = edge.session.binding()
    return None if binding is None else binding.root


def bound_value(edge: Edge, name: str) -> Callable[[], int]:
    """The value of the limit ``name`` for the project bound when it is read, from its binding's snapshot; the
    start's while none is bound or its settings can't be known (spec 014, FR-040, FR-056)."""

    def value() -> int:
        if edge.bound_limits is None:
            return edge.limits.values[name].value
        try:
            return edge.bound_limits.bound(bound_root(edge)).limits.values[name].value
        except LimitsRefused:
            return edge.limits.values[name].value

    return value


def _request_bound(edge: Edge) -> Callable[[], int]:
    """The request bound the transport reads the next request under: the bound project's, never above the start's
    (``ProjectLimits.request_bound``; FR-038, FR-040)."""
    start = edge.limits.values[REQUEST_BOUND].value
    limits = edge.bound_limits
    if limits is None:
        return lambda: start
    return lambda: limits.request_bound(bound_root(edge))


def _warm(edge: Edge) -> None:
    """Start the warm-up of the start host's runnable provider selection (``warm_host``); with no host, nothing
    warms."""
    if edge.providers is None:
        return
    warm_host(edge.providers, ToolReport(edge.context(Surface.mcp)))


def _new_server(handlers: _Handlers, enabled_flags: Collection[str]) -> Server[Any]:
    """The low-level ``Server`` over ``handlers``, with spec 008's instructions (FR-010), which name only the tools
    the run serves, those of its ``enabled_flags`` (bead bhn-nipd6). The SDK's default middleware,
    its ``OpenTelemetryMiddleware``, is dropped: spec 011's telemetry slot stays a pass-through, so nothing leaves
    the machine and no span is made (FR-043, research R6)."""
    server = Server(
        APP_NAME,
        version=version(APP_NAME),
        instructions=server_instructions(enabled_flags),
        on_list_tools=handlers.list_tools,
        on_call_tool=handlers.call_tool,
    )
    server.middleware.clear()
    server.add_notification_handler(INITIALIZED, NotificationParams, handlers.initialized)
    server.add_notification_handler(ROOTS_CHANGED, NotificationParams, handlers.roots_changed)
    return server


def serve(  # noqa: PLR0913 - the transport, the process exit and the two switches and the metrics of benchhand mcp
    edge: Edge,
    *,
    stdin: BinaryIO | None = None,
    stdout: anyio.AsyncFile[str] | None = None,
    exit: Callable[[int], None] | None = None,  # noqa: A002 - the name the process exit goes by
    signals: bool = False,
    serve_alongside: bool = False,
    metering: Metrics | None = None,
) -> int:
    """Serve MCP over ``edge`` until the first end signal, shut down as ``benchhand.server.lifecycle`` says, and give
    the exit status, 0 (FR-001, FR-006): on descriptors 0 and 1, which the transport claims, or on ``stdin`` and
    ``stdout`` when given. With ``signals``, SIGTERM, SIGINT and SIGHUP are end signals too (main thread only). With
    ``exit``, ``os._exit`` for ``benchhand mcp``, shutdown ends the process through it and this never returns.
    Diagnostics go to stderr, never stdout (FR-005). With ``serve_alongside``, ``benchhand mcp --serve``, the bound
    project's serve runs beside the server (:mod:`benchhand.server.alongside`); every serve ends at shutdown.
    ``metering`` is the metrics SDK ``benchhand mcp`` set up (:mod:`benchhand.metrics`), flushed at shutdown."""
    bound = _request_bound(edge)
    alongside_bound = alongside(edge, serve=serve_alongside)
    autosave = ServerAutosave(edge.session)

    def on_bound() -> None:
        alongside_bound()
        autosave.sync()  # the drafts of the project the session is bound to (M5.1)

    timeout = edge.limits.values[DISCOVERY_TIMEOUT].value  # discovery runs before any project binds
    lifecycle = _lifecycle(edge, autosave, exit, metering)
    lifecycle.start()
    # before the warm-up starts, so no end signal finds the default disposition; the handlers end with the serve
    with lifecycle.signal_handlers() if signals else contextlib.nullcontext():
        threading.Thread(target=_warm, args=(edge,), name="benchhand-warm-up", daemon=True).start()
        if (
            serve_alongside
        ):  # a session bound at start serves before the first request; one bound later, when it binds
            alongside_bound()
        autosave.sync()  # a session bound at start drafts before any request too; one bound later, when it binds

        async def run() -> None:
            if not isinstance(edge.session, ServerSession):
                raise TypeError("benchhand mcp serves only a server's session")
            discovery = RootsDiscovery(edge.session, edge.working_directory, timeout, bound_project)
            server = _new_server(
                _Handlers(edge, discovery, lifecycle, on_bound, autosave), edge.flags.enabled
            )
            async with bounded_stdio_server(bound, stdin=stdin, stdout=stdout, shutdown=lifecycle) as (
                read,
                write,
            ):
                await server.run(read, write, server.create_initialization_options())

        try:
            anyio.run(run)
        finally:
            lifecycle.end_of_input()  # the serving ended however it did; after the first end signal this changes nothing
        lifecycle.wait()
        return 0
