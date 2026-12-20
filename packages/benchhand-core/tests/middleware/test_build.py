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
from benchhand_core.flow.migration_surface import PROFILE_UNAVAILABLE
from benchhand_core.middleware import (
    BodyFactory,
    CallContext,
    CallState,
    Envelope,
    JobServicePort,
    NoJobService,
    OneShotSession,
    PlaceholderBody,
    ProjectSession,
    RegistryRefused,
    RunInputs,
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
SHIPPED_FLAGS = defined_flags(
    Path(__file__).resolve().parents[4] / "packages" / "benchhand" / "src" / "benchhand" / "flags.yaml"
)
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


def test_flow_migrate_is_bound_to_its_real_body_which_fails_closed_behind_its_flag(tmp_path: Path) -> None:
    off, _chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=())
    assert "flow.migrate" not in off.view(Surface.cli)
    on, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags={"flow-migration"})
    assert "flow.migrate" in on.view(Surface.cli)
    context = CallContext(
        project_root=tmp_path, session_id="s", call_id="c", benchhand_version="0.0.0", surface=Surface.cli
    )
    result = chain.call("flow.migrate", b"{}", context)
    # The real body, not a stub: with no hybrid profile to load yet (bhn-fl87) it fails closed.
    assert result.status == EnvelopeStatus.error
    assert [finding.code for finding in result.findings] == [PROFILE_UNAVAILABLE]


# Each case goes when its real body lands (the bead named is the one that builds it).
@pytest.mark.parametrize(
    ("tool", "bead"),
    [
        ("env.setup", "bhn-wqqi"),
        ("env.warm", "bhn-mol-rk7c.1"),
        ("flow.impact", "bhn-wn9bm"),
        ("sdk.describe", "bhn-ktmb"),
        ("selection.assess", "bhn-299p8"),
    ],
)
def test_a_stub_body_fails_with_tool_not_built_through_the_chain(
    tool: str, bead: str, tmp_path: Path
) -> None:
    assert wiring.BODIES[tool].__qualname__.split(".")[0] == "_not_built", (
        f"{tool} ({bead}) is no longer a stub"
    )
    _registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=())
    context = CallContext(
        project_root=tmp_path, session_id="s", call_id="c", benchhand_version="0.0.0", surface=Surface.cli
    )
    result = chain.call(tool, json.dumps(STUB_ARGUMENTS.get(tool, {})).encode(), context)
    assert result.status == EnvelopeStatus.error
    assert [(f.code, f.message) for f in result.findings] == [("tool.not_built", f"{tool} isn't built yet")]
    # FR-006: an error whose first finding is infra.* exits 2; a stub must stay at exit 1.
    assert not result.findings[0].code.startswith("infra.")
    assert result.next_actions == []


STUB_ARGUMENTS = {
    "flow.impact": {"since_version": "v2"},
}
"""The arguments a tool needs beyond an empty object, to pass its input schema."""


def _context(tmp_path: Path, surface: Surface) -> CallContext:
    return CallContext(
        project_root=tmp_path, session_id="s", call_id="c", benchhand_version="0.0.0", surface=surface
    )


@pytest.mark.parametrize("surface", list(Surface))
def test_version_parts_is_listed_on_no_surface_with_every_flag_on(surface: Surface) -> None:
    registry, _chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    listed = registry.view(surface)
    assert "version.parts" not in listed
    assert listed  # the view isn't empty: the placeholder alone is left out


def test_a_built_tool_is_still_listed_beside_the_placeholder() -> None:
    registry, _chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert {"config.get", "flow.migrate"} <= set(registry.view(Surface.cli))


@pytest.mark.parametrize("surface", list(Surface))
def test_a_call_to_version_parts_is_refused_as_an_unknown_tool_and_returns_no_payload(
    surface: Surface, tmp_path: Path
) -> None:
    _registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    result = chain.call("version.parts", b"{}", _context(tmp_path, surface))
    assert result.status == EnvelopeStatus.error
    assert result.payload is None
    assert result.findings[0].code == codes.DISPATCH_UNKNOWN_TOOL
    assert "tool.not_built" not in [finding.code for finding in result.findings]


def test_the_placeholder_still_satisfies_the_body_check_of_the_shipped_registry() -> None:
    assert "version.parts" in SHIPPED_TOOLS
    assert isinstance(wiring.BODIES["version.parts"](Inputs()), PlaceholderBody)
    registry, _chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=())
    assert registry.schemas("version.parts").input.id  # the generated descriptor's schemas stay loaded


@pytest.mark.parametrize("surface", list(Surface))
def test_version_seal_is_a_placeholder_listed_on_no_surface_and_refused_as_an_unknown_tool(
    surface: Surface, tmp_path: Path
) -> None:
    """Its descriptor ships before its body (bhn-mol-9jv.4), so the shipped registry neither lists nor runs it."""
    assert isinstance(wiring.BODIES["version.seal"](Inputs()), PlaceholderBody)
    registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert registry.schemas("version.seal").input.id
    assert "version.seal" not in registry.view(surface)
    result = chain.call(
        "version.seal", b'{"idempotency_key": "seal:2026-03-02:01"}', _context(tmp_path, surface)
    )
    assert result.status == EnvelopeStatus.error
    assert result.payload is None
    assert result.findings[0].code == codes.DISPATCH_UNKNOWN_TOOL
    assert "tool.not_built" not in [finding.code for finding in result.findings]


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
def test_flow_guide_is_a_placeholder_listed_on_no_surface_and_refused_as_an_unknown_tool(
    surface: Surface, tmp_path: Path
) -> None:
    """Its descriptor ships before its body binding (bhn-itwi), so the shipped registry neither lists nor runs it."""
    assert isinstance(wiring.BODIES["flow.guide"](Inputs()), PlaceholderBody)
    registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert registry.schemas("flow.guide").input.id
    assert "flow.guide" not in registry.view(surface)
    result = chain.call("flow.guide", b'{"role": "lead"}', _context(tmp_path, surface))
    assert result.status.value == "error"
    assert result.payload is None
    assert result.findings[0].code == "chain.dispatch.unknown_tool"
    assert "tool.not_built" not in [finding.code for finding in result.findings]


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


WIRING_SOURCE = [line.strip() for line in Path(wiring.__file__).read_text(encoding="utf-8").splitlines()]
"""The wiring's lines, without their indent."""


@pytest.mark.parametrize(
    ("tool", "bead", "arguments"),
    [
        ("project.open", "bhn-mzzfr", b'{"folder": "/home/dev/lamp"}'),
        (
            "contracts.describe",
            "bhn-o6zcf",
            b'{"schema_id": "https://benchhand.github.io/benchhand/contracts/record/product.schema.json"}',
        ),
    ],
)
def test_spec_014_s_two_tools_are_hidden_placeholders_until_their_bodies_land(
    tool: str, bead: str, arguments: bytes, tmp_path: Path
) -> None:
    """Spec 014, B1 (FR-062; task review T8): each descriptor ships bound to the hidden placeholder, marked with the
    bead that builds its body, so the registry loads and no surface, mcp included, lists or runs it."""
    assert tool in SHIPPED_TOOLS
    assert wiring.BODIES[tool].__qualname__.split(".")[0] == "_placeholder"
    assert f'"{tool}": _placeholder("{tool}"),  # STUB({bead})' in WIRING_SOURCE
    assert isinstance(wiring.BODIES[tool](Inputs()), PlaceholderBody)
    registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert registry.schemas(tool).input.version == "0.1.0"
    assert tool not in registry.view(Surface.mcp)
    assert tool not in registry.view(Surface.cli)
    result = chain.call(tool, arguments, _context(tmp_path, Surface.mcp))
    assert result.status == EnvelopeStatus.error
    assert result.payload is None
    assert result.findings[0].code == codes.DISPATCH_UNKNOWN_TOOL


@pytest.mark.parametrize("tool", ["project.questions", "project.record_profile", "project.check_profile"])
def test_spec_005_s_profile_tools_are_hidden_placeholders_until_bhn_6bia_binds_them(
    tool: str, tmp_path: Path
) -> None:
    """Spec 005, B11 (FR-077; task review T3): each descriptor ships bound to the hidden placeholder, marked with
    bhn-6bia, the bead that binds the bodies, so the registry loads and no surface lists or runs the tool."""
    assert tool in SHIPPED_TOOLS
    assert f'"{tool}": _placeholder("{tool}"),  # STUB(bhn-6bia)' in WIRING_SOURCE
    assert isinstance(wiring.BODIES[tool](Inputs()), PlaceholderBody)
    registry, chain = build_chain(Inputs(), defined_flags=SHIPPED_FLAGS, enabled_flags=SHIPPED_FLAGS)
    assert registry.schemas(tool).input.version == "0.1.0"
    assert [surface for surface in Surface if tool in registry.view(surface)] == []
    result = chain.call(tool, b"{}", _context(tmp_path, Surface.mcp))
    assert result.status == EnvelopeStatus.error
    assert result.payload is None
    assert result.findings[0].code == codes.DISPATCH_UNKNOWN_TOOL
