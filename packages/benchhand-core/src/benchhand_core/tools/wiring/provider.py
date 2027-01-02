# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``provider.*`` tools' body factories."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import PlaceholderBody, ToolBody
from benchhand_core.providers import ProviderHost
from benchhand_core.tools.provider_cli import provider_cli_body
from benchhand_core.tools.provider_list import provider_list_factory


def _provider_cli(tool: str) -> BodyFactory:
    """A factory of the body of ``tool``, ``provider.cli`` or ``provider.cli_admin``, over the run's provider host,
    the ``providers`` of the edge's inputs. An edge with no host, such as a run outside a project, binds none, so the
    tool is neither listed nor dispatched (FR-051, FR-053; spec 010 B11)."""

    def factory(inputs: RunInputs) -> ToolBody:
        host = getattr(inputs, "providers", None)
        if not isinstance(host, ProviderHost):
            return PlaceholderBody(tool)
        return provider_cli_body(host)

    return factory


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "provider.cli": _provider_cli("provider.cli"),
        "provider.cli_admin": _provider_cli("provider.cli_admin"),
        "provider.list": provider_list_factory,
    }
)
