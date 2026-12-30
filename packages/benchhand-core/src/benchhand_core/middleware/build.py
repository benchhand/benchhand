# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Build a run's registry and chain inside the gate, so an edge never holds a tool body (spec 011, FR-060; spec
009, FR-013; proposal on PR 124, lead ruling (A)).

The edge gives ``build_chain`` the run's inputs and its flag decisions. ``build_chain`` binds each body factory of
``benchhand_core.tools.wiring.BODIES`` to those inputs and loads the registry over the bodies. The edge gets the
registry, which hands a body only to the chain, and the chain.

The inputs also carry the ports a body may need from its edge, ``benchhand_core.tools.ports``: the session's
project and the job service (spec 014, research R3). This package re-exports the ports, so an edge reaches them
through the gate and never imports a tool module."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Collection, Mapping
from typing import TYPE_CHECKING, Protocol

from benchhand_core.middleware.chain import Chain, ChainSlots, ToolBody
from benchhand_core.middleware.registry import REGISTRY_FOLDER, ToolRegistry
from benchhand_core.tools.ports import JobServicePort, OneShotSession, ProjectSession

if TYPE_CHECKING:
    from importlib.resources.abc import Traversable
    from pathlib import Path

    from benchhand_contracts import Finding
    from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig

    from benchhand_core.config.limits import ResolvedLimits
    from benchhand_core.config.load import ConfigRead
    from benchhand_core.middleware.step import CallState


class RunInputs(Protocol):
    """What a body factory may bind into a tool body: the run's decisions and configuration, never the host."""

    @property
    def project_root(self) -> Path | None:
        """The resolved project folder, or None outside a project."""
        ...

    @property
    def config_files(self) -> tuple[ConfigRead, ...]:
        """Each configuration file the loader read, user file first, with the digest of the bytes it parsed."""
        ...

    @property
    def yaml_max_bytes(self) -> int | None:
        """The record YAML file bound the run resolved, ``record.yaml_max_bytes`` from the user's file, the
        project's file or ``--limit``; None for its registry default. The wiring puts it in force around each
        built body."""
        ...

    @property
    def session(self) -> ProjectSession:
        """The session's project binding, which ``project.open`` reads and sets (spec 014, FR-027)."""
        ...

    @property
    def jobs(self) -> JobServicePort:
        """The process's job service, each operation run on the job thread that owns it (spec 014, research R4)."""
        ...

    @property
    def limits(self) -> ResolvedLimits:
        """Each registered limit's value in force for this run and the source that set it, ``--limit`` values
        included (spec 009, FR-072)."""
        ...

    @property
    def home(self) -> Path | None:
        """The home folder, which a report shows the user's configuration file below as ``~`` (FR-065)."""
        ...

    @property
    def config_findings(self) -> tuple[Finding, ...]:
        """Each finding the loader made about a configuration file, which ``doctor`` reports as its ``config``
        check (spec 009, FR-063)."""
        ...

    @property
    def environ(self) -> Mapping[str, str]:
        """The process environment the edge read, which ``doctor`` looks up programs in. A body reads no other
        variable."""
        ...

    def config(self) -> BenchhandConfig:
        """A copy of the merged configuration."""
        ...

    def report_config(self, call: CallState) -> None:
        """Report each configuration file to ``call``'s provenance."""
        ...


BodyFactory = Callable[[RunInputs], ToolBody]
"""Binds a tool body to one run's inputs."""


def build_chain(
    inputs: RunInputs,
    *,
    defined_flags: Collection[str],
    enabled_flags: Collection[str],
    folder: Traversable = REGISTRY_FOLDER,
    slots: ChainSlots | None = None,
) -> tuple[ToolRegistry, Chain]:
    """The registry in ``folder`` with every factory of the wiring bound to ``inputs``, and its chain over ``slots``
    (the run's argument bounds and audit settings, spec 009 FR-072), which hands each call ``enabled_flags``
    (``CallFacts.enabled_flags``). When the run's session is ``benchhand mcp``'s, which binds only a v8 project
    (``ProjectSession.v8_layout``), the registry holds only the tools that work on the v8 layout
    (``ToolRegistry.load``'s ``v8_only``), so an agent is offered no other. A command's session (``OneShotSession``)
    keeps the CLI's own tools, such as ``provider.cli``, which the ``<provider> <name>`` commands run; a placeholder
    is still neither listed nor dispatched (M5.7 slice (f2)). Raises what ``ToolRegistry.load`` raises, such as
    ``RegistryRefused``."""
    # Imported here, not at the top: the wiring imports tool bodies, which import this package.
    from benchhand_core.tools import wiring  # noqa: PLC0415

    bodies = {name: factory(inputs) for name, factory in wiring.BODIES.items()}
    registry = ToolRegistry.load(
        bodies,
        defined_flags=defined_flags,
        enabled_flags=enabled_flags,
        folder=folder,
        v8_only=inputs.session.v8_layout and not isinstance(inputs.session, OneShotSession),
    )
    flagged = dataclasses.replace(slots or ChainSlots(), enabled_flags=frozenset(enabled_flags))
    return registry, registry.chain(flagged)
