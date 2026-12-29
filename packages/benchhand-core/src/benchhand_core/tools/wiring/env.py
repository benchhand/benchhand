# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``env.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType

from benchhand_core.env.setup_tool import env_setup_body
from benchhand_core.env.tools import env_doctor_body
from benchhand_core.env.warm import env_warm_body
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import PlaceholderBody, ToolBody
from benchhand_core.providers import ProviderHost
from benchhand_core.tools.wiring.shared import built_factory


def _env_doctor(inputs: RunInputs) -> ToolBody:
    """The ``env.doctor`` body over the run's provider host, the ``providers`` of the edge's inputs, or, for a server
    whose session ``project.open`` bound after start, the host its ``provider_hosts`` makes for that project, as the
    ``model.*`` tools do, and the CLI's core command names, their ``reserved_names``, which no provider is mounted
    under (spec 009, FR-053). An edge with neither, such as a run outside a project, gives no provider checks."""
    host = getattr(inputs, "providers", None)
    hosts: Callable[[Path], ProviderHost | None] | None = getattr(inputs, "provider_hosts", None)
    reserved = getattr(inputs, "reserved_names", frozenset())
    if isinstance(host, ProviderHost):
        return env_doctor_body(inputs, providers=host, reserved=reserved)
    return env_doctor_body(inputs, reserved=reserved, hosts=hosts)


def _env_warm(inputs: RunInputs) -> ToolBody:
    """The body of ``env.warm`` over the run's provider host. An edge with no host, such as a run outside a project,
    binds none, so the tool is neither listed nor dispatched, as the provider tools are (spec 009, FR-024)."""
    host = getattr(inputs, "providers", None)
    if not isinstance(host, ProviderHost):
        return PlaceholderBody("env.warm")
    return env_warm_body(host)


def _env_setup(inputs: RunInputs) -> ToolBody:
    """Spec 009's ``env.setup`` body, over the run's inputs, with the run's record bound in force."""
    return built_factory(lambda: env_setup_body(inputs))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "env.doctor": _env_doctor,
        "env.setup": _env_setup,
        "env.warm": _env_warm,
    }
)
