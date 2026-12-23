# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``model.*`` tools' body factories: spec 016's kernel tools, each behind the flag ``kernel-tools``."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from benchhand_core.kernel.link import HostLink
from benchhand_core.kernel.tools import export_body, inspect_body
from benchhand_core.middleware.build import BodyFactory, RunInputs
from benchhand_core.middleware.chain import PlaceholderBody, ToolBody
from benchhand_core.providers import ProviderHost
from benchhand_core.tools.wiring.shared import not_built


def _kernel_tool(tool: str) -> BodyFactory:
    """A factory of the body of the kernel tool ``tool`` over the run's provider host, the ``providers`` of the edge's
    inputs. An edge with no host, such as a run outside a project, binds none, so the tool is neither listed nor
    dispatched (spec 016, FR-053)."""

    def factory(inputs: RunInputs) -> ToolBody:
        host = getattr(inputs, "providers", None)
        if not isinstance(host, ProviderHost):
            return PlaceholderBody(tool)
        link = HostLink(host)
        return export_body(link) if tool == "model.export" else inspect_body(tool, link)

    return factory


# STUB(bhn-ktmb): each not-built body lands with its K-block.
BODIES: Mapping[str, BodyFactory] = MappingProxyType(
    {
        "model.build": not_built("model.build"),  # STUB(bhn-ktmb)
        "model.diff": not_built("model.diff"),  # STUB(bhn-ktmb)
        "model.export": _kernel_tool("model.export"),
        "model.inspect": _kernel_tool("model.inspect"),
        "model.interference": _kernel_tool("model.interference"),
        "model.mass_props": _kernel_tool("model.mass_props"),
        "model.measure": _kernel_tool("model.measure"),
        "model.section": _kernel_tool("model.section"),
    }
)
