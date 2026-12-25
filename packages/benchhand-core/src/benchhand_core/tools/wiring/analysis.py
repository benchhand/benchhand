# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``analysis.*`` tools' body factories: ``analysis.topopt``, the topology run on a built part (design-v8.7 §6
Topology optimisation, §14 M3.22; bead bhn-ni4ib.23)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType

from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import PlaceholderBody, ToolBody
from benchhand_core.providers import ProviderHost
from benchhand_core.tools.analysis_topopt import TOOL, analysis_topopt_body
from benchhand_core.tools.wiring.shared import built_factory


def _topopt(inputs: RunInputs) -> ToolBody:
    """``analysis.topopt`` as a job of the run's job service on the solver providers of the run's provider host, the
    ``providers`` of the edge's inputs, or, for a server whose session ``project.open`` bound after start, the host
    its ``provider_hosts`` makes for that project. An edge with neither, such as a run outside a project, binds
    none, so the tool is neither listed nor dispatched."""
    host = getattr(inputs, "providers", None)
    found = host if isinstance(host, ProviderHost) else None
    hosts: Callable[[Path], ProviderHost | None] | None = getattr(inputs, "provider_hosts", None)
    if found is None and hosts is None:
        return PlaceholderBody(TOOL)
    return built_factory(lambda: analysis_topopt_body(jobs=inputs.jobs, host=found, hosts=hosts))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType({TOOL: _topopt})
