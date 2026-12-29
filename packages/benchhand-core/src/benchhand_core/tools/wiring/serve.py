# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``serve.*`` tools' body factories (design-v8.8-m6 §M6.1, serve from MCP; bead bhn-bn3w.9.4)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType

from benchhand_core.kernel.link import BoundHostLink, HostLink, KernelLink
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import ToolBody
from benchhand_core.providers import ProviderHost
from benchhand_core.tools.serve_tools import serve_start_body, serve_status_body, serve_stop_body
from benchhand_core.tools.wiring.shared import built_factory


def _serve_start(inputs: RunInputs) -> ToolBody:
    """``serve.start``, whose compare route runs on the run's provider host, the ``providers`` of the edge's inputs,
    or the host its ``provider_hosts`` makes for the bound project, as the ``model.*`` tools do; none without one."""
    host = getattr(inputs, "providers", None)
    hosts: Callable[[Path], ProviderHost | None] | None = getattr(inputs, "provider_hosts", None)
    link: KernelLink | None = None
    if isinstance(host, ProviderHost):
        link = HostLink(host)
    elif hosts is not None:
        link = BoundHostLink(hosts)
    return built_factory(lambda: serve_start_body(link))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "serve.start": _serve_start,
        "serve.status": built_factory(serve_status_body),
        "serve.stop": built_factory(serve_stop_body),
    }
)
