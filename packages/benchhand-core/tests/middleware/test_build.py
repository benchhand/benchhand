# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``build_chain``: the chain package binds the wiring's body factories to a run's inputs and loads the registry,
so an edge never holds a body (spec 011, FR-060; lead ruling (A) on PR 124)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

import pytest
from benchhand_contracts import Finding
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_core.config.limits import ResolvedLimits, resolve_limits
from benchhand_core.config.load import ConfigRead
from benchhand_core.middleware import (
    BodyFactory,
    CallContext,
    CallState,
    Envelope,
    JobServicePort,
    NoJobService,
    OneShotSession,
    PlaceholderBody,
    ProjectBinding,
    ProjectSession,
    RegistryRefused,
    RunInputs,
    ServerSession,
    Surface,
    ToolBody,
    ToolRegistry,
    build_chain,
)
from benchhand_core.middleware import findings as codes
from benchhand_core.middleware.descriptors import defined_flags
from benchhand_core.middleware.registry import REGISTRY_FILE, REGISTRY_FOLDER
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from benchhand_core.tools import wiring
from benchhand_core.tools.wiring import contracts as wiring_contracts
from repo_support import CHECKOUT

from .conftest import tool_descriptor, write_registry


@dataclass(frozen=True)
class Inputs:
    """A run's inputs as a body factory sees them, with no configuration file."""

    project_root: Path | None = None
    config_files: tuple[ConfigRead, ...] = ()
    yaml_max_bytes: int | None = None
    session: ProjectSession = field(default_factory=lambda: OneShotSession(None))
    jobs: JobServicePort = field(default_factory=NoJobService)
    home: Path | None = None
    config_findings: tuple[Finding, ...] = ()
    environ: Mapping[str, str] = field(default_factory=dict)

    @property
    def limits(self) -> ResolvedLimits:
        return resolve_limits(())

    def config(self) -> BenchhandConfig:
        return BenchhandConfig()

    def report_config(self, call: CallState) -> None:
        return None


def _body(call: CallState) -> Envelope:
    return Envelope(
        status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
    )


def _wire(monkeypatch: pytest.MonkeyPatch, bodies: dict[str, BodyFactory]) -> None:
    monkeypatch.setattr(wiring, "BODIES", MappingProxyType(bodies))


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return write_registry(tmp_path / "tools", tool_descriptor("policy.get"))


def test_each_factory_of_the_wiring_is_bound_to_the_run_s_inputs(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: list[RunInputs] = []

    def factory(inputs: RunInputs) -> ToolBody:
        given.append(inputs)
        return _body

    _wire(monkeypatch, {"policy.get": factory})
    inputs = Inputs()
    registry, _chain = build_chain(inputs, defined_flags=(), enabled_flags=(), folder=folder)
    assert given == [inputs] and given[0] is inputs
    assert list(registry.view(Surface.cli)) == ["policy.get"]


def test_an_empty_wiring_gives_a_registry_with_no_bodies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wire(monkeypatch, {})
    empty = write_registry(tmp_path / "empty")
    registry, _chain = build_chain(Inputs(), defined_flags=(), enabled_flags=(), folder=empty)
    assert registry.view(Surface.cli) == {}


def test_a_factory_for_a_tool_with_no_descriptor_raises_what_the_registry_raises(
    folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _wire(monkeypatch, {"policy.get": lambda _inputs: _body, "ghost.tool": lambda _inputs: _body})
    with pytest.raises(RegistryRefused) as refused:
        build_chain(Inputs(), defined_flags=(), enabled_flags=(), folder=folder)
    assert [finding.subject for finding in refused.value.findings] == ["ghost.tool"]


SHIPPED_TOOLS = [
    entry["descriptor"]["name"]
    for entry in json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_bytes())["tools"]
]
SHIPPED_FLAGS = defined_flags(CHECKOUT / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml")
"""The flag keys the CLI defines, which the shipped registry's flag-gated tools name."""


def test_every_shipped_descriptor_has_a_body_in_the_wiring() -> None:
    assert SHIPPED_TOOLS
    assert set(SHIPPED_TOOLS) <= set(wiring.BODIES)


def test_the_shipped_registry_loads_with_the_real_wiring() -> None:
    registry, _chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=())
    assert set(registry.view(Surface.cli)) <= set(SHIPPED_TOOLS)


def test_jobs_start_is_listed_only_behind_its_flag_and_the_other_jobs_tools_are_not_gated() -> None:
    # Spec 014, FR-035: with jobs-start off, jobs.start is not listed; jobs.status, result and cancel don't wait on it.
    off, _chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=())
    on, _chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags={"jobs-start"})

    assert "jobs.start" not in off.view(Surface.cli)
    assert {"jobs.status", "jobs.result", "jobs.cancel"} <= set(off.view(Surface.cli))
    assert "jobs.start" in on.view(Surface.cli)


# Each case goes when its real body lands (the bead named is the one that builds it).
@pytest.mark.parametrize("surface", list(Surface))
@pytest.mark.parametrize(
    ("tool", "bead", "arguments"),
    [
        ("flow.impact", "bhn-wn9bm", b'{"since_version": "v2"}'),
        ("selection.assess", "bhn-299p8", b"{}"),
    ],
)
def test_an_unbuilt_tool_is_a_hidden_placeholder_that_no_surface_lists_or_runs(
    surface: Surface, tool: str, bead: str, arguments: bytes, tmp_path: Path
) -> None:
    """Their descriptors ship, but no body does (M5.7 slice (e) deleted the old ones), so each is bound to the hidden
    placeholder, the way provider.cli is: the registry neither lists nor dispatches it, so an agent is never offered
    a tool that can only fail (bead bhn-ygz0f)."""
    assert tool in SHIPPED_TOOLS
    assert isinstance(wiring.BODIES[tool](Inputs()), PlaceholderBody)
    registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert tool not in registry.view(surface)
    result = chain.call(tool, arguments, _context(tmp_path, surface))
    assert result.status == EnvelopeStatus.error
    assert result.payload is None
    assert [finding.code for finding in result.findings] == [codes.DISPATCH_UNKNOWN_TOOL]


@pytest.mark.parametrize("tool", ["flow.impact", "selection.assess"])
def test_an_unbuilt_tool_s_published_descriptor_says_it_is_unavailable(tool: str) -> None:
    """The registry still ships the descriptor, so it must not read as a working tool (bead bhn-1frvd)."""
    shipped = json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_bytes())["tools"]
    [description] = [e["descriptor"]["description"] for e in shipped if e["descriptor"]["name"] == tool]
    assert description.startswith("Unavailable: no tool body exists yet")
    assert isinstance(wiring.BODIES[tool](Inputs()), PlaceholderBody)


def _context(tmp_path: Path, surface: Surface) -> CallContext:
    return CallContext(
        project_root=tmp_path, session_id="s", call_id="c", benchhand_version="0.0.0", surface=surface
    )


def test_a_built_tool_is_still_listed_beside_the_placeholder() -> None:
    registry, _chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert {"config.get", "jobs.start"} <= set(registry.view(Surface.cli))


@pytest.mark.parametrize("surface", list(Surface))
def test_provider_cli_and_cli_admin_are_hidden_placeholders_listed_on_no_surface(surface: Surface) -> None:
    """Spec 014, FR-062: the Phase 3 tool list holds no unbuilt tool (bhn-st9hf)."""
    for tool in ("provider.cli", "provider.cli_admin"):
        assert isinstance(wiring.BODIES[tool](Inputs()), PlaceholderBody)
    registry, _chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    listed = registry.view(surface)
    assert "provider.cli" not in listed
    assert "provider.cli_admin" not in listed
    assert listed  # the view isn't empty: only the placeholders are left out


@pytest.mark.parametrize("surface", list(Surface))
@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("provider.cli", b'{"provider": "solver-calculix", "command": "probe"}'),
        ("provider.cli_admin", b'{"provider": "solver-calculix", "command": "rebuild"}'),
    ],
)
def test_a_call_to_provider_cli_or_cli_admin_is_refused_as_an_unknown_tool(
    surface: Surface, tool: str, arguments: bytes, tmp_path: Path
) -> None:
    _registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    result = chain.call(tool, arguments, _context(tmp_path, surface))
    assert result.status == EnvelopeStatus.error
    assert result.payload is None
    assert result.findings[0].code == codes.DISPATCH_UNKNOWN_TOOL
    assert "tool.not_built" not in [finding.code for finding in result.findings]


@pytest.mark.parametrize("surface", list(Surface))
def test_result_retrieve_is_bound_listed_and_refuses_an_unknown_handle(
    surface: Surface, tmp_path: Path
) -> None:
    """Its body is bound (spec 008, bhn-q0xm): the shipped registry lists it on every surface, and a handle no store
    holds is refused by the body, not by dispatch."""
    assert not isinstance(wiring.BODIES["result.retrieve"](Inputs()), PlaceholderBody)
    registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert registry.schemas("result.retrieve").input.id.endswith("/contracts/envelope/retrieve.schema.json")
    assert "result.retrieve" in registry.view(surface)
    result = chain.call(
        "result.retrieve", b'{"handle": "5d41402abc4b2a76b9719d911017c592"}', _context(tmp_path, surface)
    )
    assert result.status.value == "refused"
    assert result.payload is None
    assert result.findings[0].code == "envelope.handle_unknown"


@pytest.mark.parametrize("surface", list(Surface))
def test_flow_guide_is_bound_listed_on_every_surface_and_names_project_open_with_no_project(
    surface: Surface, tmp_path: Path
) -> None:
    """M1.6 binds flow.guide's body over the run's session: with no project bound, it names project.open."""
    assert not isinstance(wiring.BODIES["flow.guide"](Inputs()), PlaceholderBody)
    registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert "flow.guide" in registry.view(surface)
    result = chain.call("flow.guide", b'{"role": "lead"}', _context(tmp_path, surface))
    assert result.status.value == "ok"
    assert [action.tool for action in result.next_actions] == ["project.open"]


def test_a_placeholder_is_unlisted_and_undispatched_while_a_real_body_is_both(tmp_path: Path) -> None:
    folder = write_registry(tmp_path / "tools", tool_descriptor("built.tool"), tool_descriptor("later.tool"))
    bodies: dict[str, ToolBody] = {"built.tool": _body, "later.tool": PlaceholderBody("later.tool")}
    registry = ToolRegistry.load(bodies, defined_flags=(), enabled_flags=(), folder=folder)
    chain = registry.chain()
    assert list(registry.view(Surface.cli)) == ["built.tool"]
    assert chain.call("built.tool", b"{}", _context(tmp_path, Surface.cli)).status == EnvelopeStatus.ok
    refused = chain.call("later.tool", b"{}", _context(tmp_path, Surface.cli))
    assert refused.findings[0].code == codes.DISPATCH_UNKNOWN_TOOL
    # FR-070: the placeholder is a body, but dropping it leaves an entry with no body.
    with pytest.raises(RegistryRefused):
        ToolRegistry.load({"built.tool": _body}, defined_flags=(), enabled_flags=(), folder=folder)


CONTRACTS_WIRING_SOURCE = [
    line.strip() for line in Path(wiring_contracts.__file__).read_text(encoding="utf-8").splitlines()
]
"""The lines of the ``contracts`` area's wiring module, without their indent."""


@pytest.mark.parametrize(
    ("tool", "bead", "arguments"),
    [
        (
            "contracts.describe",
            "bhn-o6zcf",
            b'{"schema_id": "https://benchhand.dev/contracts/record/product.schema.json"}',
        ),
    ],
)
def test_spec_014_s_placeholder_tools_stay_hidden_until_their_bodies_land(
    tool: str, bead: str, arguments: bytes, tmp_path: Path
) -> None:
    """Spec 014, B1 (FR-062; task review T8): each descriptor ships bound to the hidden placeholder, marked with the
    bead that builds its body, so the registry loads and no surface, mcp included, lists or runs it. project.open's
    body landed in M1.6 (``tests/api/test_project_open.py``)."""
    assert tool in SHIPPED_TOOLS
    assert wiring.BODIES[tool].__qualname__.split(".")[0] == "placeholder"
    assert f'"{tool}": placeholder("{tool}"),  # STUB({bead})' in CONTRACTS_WIRING_SOURCE
    assert isinstance(wiring.BODIES[tool](Inputs()), PlaceholderBody)
    registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert registry.schemas(tool).input.version == "0.2.0"
    assert tool not in registry.view(Surface.mcp)
    assert tool not in registry.view(Surface.cli)
    result = chain.call(tool, arguments, _context(tmp_path, Surface.mcp))
    assert result.status == EnvelopeStatus.error
    assert result.payload is None
    assert result.findings[0].code == codes.DISPATCH_UNKNOWN_TOOL


@pytest.mark.parametrize("surface", list(Surface))
@pytest.mark.parametrize(
    "tool",
    [
        "project.check_profile",
        "project.questions",
        "project.record_profile",
        "record.validate",
        "version.parts",
    ],
)
def test_an_old_layout_tool_is_a_hidden_placeholder_that_no_surface_lists_or_runs(
    surface: Surface, tool: str, tmp_path: Path
) -> None:
    """M5.7 slice (f2): these five read the old layout's record, which benchhand no longer opens (design-v8.7 §1), so
    their bodies went and their descriptors, which slice (h) drops, are bound to the hidden placeholder: the registry
    neither lists nor dispatches them, so an agent is never offered a tool that can only fail."""
    assert tool in SHIPPED_TOOLS
    assert isinstance(wiring.BODIES[tool](Inputs()), PlaceholderBody)
    registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert tool not in registry.view(surface)
    result = chain.call(tool, b"{}", _context(tmp_path, surface))
    assert result.status == EnvelopeStatus.error
    assert result.payload is None
    assert [finding.code for finding in result.findings] == [codes.DISPATCH_UNKNOWN_TOOL]


def _stand_in(call: CallState) -> Envelope:
    """A body that answers ok, standing for ``provider.cli`` over a provider host."""
    return Envelope(
        status=EnvelopeStatus.ok, warm=True, warm_reason=NO_PROVIDER_RAN, findings=[], next_actions=[]
    )


@pytest.fixture
def provider_cli_built(monkeypatch: pytest.MonkeyPatch) -> None:
    """``provider.cli`` bound to a real body, as a run with a provider host binds it: a non-admin tool whose
    descriptor sets no ``v8_layout``."""
    monkeypatch.setattr(wiring, "BODIES", {**wiring.BODIES, "provider.cli": lambda _inputs: _stand_in})


def _v8_command_session(root: Path) -> OneShotSession:
    return OneShotSession(ProjectBinding(root.resolve(), "working_directory"), on_v8=True)


@pytest.mark.usefixtures("provider_cli_built")
def test_on_a_v8_project_the_mcp_server_offers_no_tool_its_layout_lacks_and_a_command_keeps_the_cli_s_own(
    tmp_path: Path,
) -> None:
    """M5.7 slice (f2): ``benchhand mcp``'s registry holds only the tools that work on the v8 layout, so an agent is
    never offered ``provider.cli``, nor any other non-admin tool whose descriptor sets no ``v8_layout``. A command's
    registry on the same v8 project keeps the CLI's own, which ``benchhand <provider> <name>`` runs."""
    descriptors = {
        entry["descriptor"]["name"]: entry["descriptor"]
        for entry in json.loads((REGISTRY_FOLDER / REGISTRY_FILE).read_bytes())["tools"]
    }
    not_v8 = sorted(
        name
        for name, descriptor in descriptors.items()
        if not descriptor.get("v8_layout") and descriptor["access"] != "admin"
    )
    assert "provider.cli" in not_v8
    server, server_chain = build_chain(
        Inputs(project_root=tmp_path, session=ServerSession()),
        defined_flags=SHIPPED_FLAGS,
        enabled_flags=SHIPPED_FLAGS,
    )
    for surface in Surface:
        assert sorted(set(not_v8) & set(server.view(surface))) == [], surface
    refused = server_chain.call("provider.cli", b"{}", _context(tmp_path, Surface.mcp))
    assert [finding.code for finding in refused.findings] == [codes.DISPATCH_UNKNOWN_TOOL]

    command, _chain = build_chain(
        Inputs(project_root=tmp_path, session=_v8_command_session(tmp_path)),
        defined_flags=SHIPPED_FLAGS,
        enabled_flags=SHIPPED_FLAGS,
    )
    assert "provider.cli" in command.view(Surface.cli)


@pytest.mark.parametrize("tool", ["contracts.describe", "record.validate", "version.parts"])
def test_on_a_v8_project_a_command_still_neither_lists_nor_dispatches_a_placeholder(
    tool: str, tmp_path: Path
) -> None:
    """The command's registry keeps the CLI's own tools, never a placeholder: one is refused on the CLI as an unknown
    tool (M5.7 slice (f2))."""
    registry, chain = build_chain(
        Inputs(project_root=tmp_path, session=_v8_command_session(tmp_path)),
        defined_flags=SHIPPED_FLAGS,
        enabled_flags=SHIPPED_FLAGS,
    )
    assert isinstance(wiring.BODIES[tool](Inputs()), PlaceholderBody)
    assert tool not in registry.view(Surface.cli)
    result = chain.call(tool, b"{}", _context(tmp_path, Surface.cli))
    assert [finding.code for finding in result.findings] == [codes.DISPATCH_UNKNOWN_TOOL]
