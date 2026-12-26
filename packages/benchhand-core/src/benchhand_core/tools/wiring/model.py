# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``model.*`` tools' body factories: spec 016's kernel tools and the v8 build, each behind the flag
``kernel-tools``."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from types import MappingProxyType

from benchhand_core.kernel.built_version import built_reader
from benchhand_core.kernel.common import resolved
from benchhand_core.kernel.diffing import diff_body
from benchhand_core.kernel.link import BoundHostLink, HostLink, KernelLink
from benchhand_core.kernel.tools import export_body, inspect_body
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import PlaceholderBody, ToolBody
from benchhand_core.providers import ProviderHost
from benchhand_core.tools.model_build import model_build_body
from benchhand_core.tools.wiring.shared import built_factory


def _kernel_tool(tool: str) -> BodyFactory:
    """A factory of the body of the kernel tool ``tool`` over the run's provider host, the ``providers`` of the edge's
    inputs, or, for a server whose session ``project.open`` bound after start, the host its ``provider_hosts`` makes
    for that project, as ``model.build`` does. An edge with neither, such as a run outside a project, binds none, so
    the tool is neither listed nor dispatched (spec 016, FR-053). A session that binds a v8 project reads a version
    from its build's job directory, credited by the run's job service (``kernel.built_version``, C-27), any other a
    sealed version or a staged build of the old layout."""

    def factory(inputs: RunInputs) -> ToolBody:
        host = getattr(inputs, "providers", None)
        hosts: Callable[[Path], ProviderHost | None] | None = getattr(inputs, "provider_hosts", None)
        link: KernelLink
        if isinstance(host, ProviderHost):
            link = HostLink(host)
        elif hosts is not None:
            link = BoundHostLink(hosts)
        else:
            return PlaceholderBody(tool)
        versions = built_reader(inputs.jobs) if inputs.session.v8_layout else resolved
        if tool == "model.diff":
            return diff_body(link, versions, v8=inputs.session.v8_layout)
        return export_body(link, versions) if tool == "model.export" else inspect_body(tool, link, versions)

    return factory


def _model_build(inputs: RunInputs) -> ToolBody:
    """``model.build`` of a saved version, as a job of the run's job service on the kernel providers of the run's
    provider host, the ``providers`` of the edge's inputs, or, for a server whose session ``project.open`` bound
    after start, the host its ``provider_hosts`` makes for that project (design-v8.7 §5 Build; bead bhn-ni4ib.8)."""
    host = getattr(inputs, "providers", None)
    found = host if isinstance(host, ProviderHost) else None
    hosts: Callable[[Path], ProviderHost | None] | None = getattr(inputs, "provider_hosts", None)
    return built_factory(lambda: model_build_body(jobs=inputs.jobs, host=found, hosts=hosts))(inputs)


BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "model.build": _model_build,
        "model.diff": _kernel_tool("model.diff"),
        "model.export": _kernel_tool("model.export"),
        "model.inspect": _kernel_tool("model.inspect"),
        "model.interference": _kernel_tool("model.interference"),
        "model.mass_props": _kernel_tool("model.mass_props"),
        "model.measure": _kernel_tool("model.measure"),
        "model.section": _kernel_tool("model.section"),
    }
)
