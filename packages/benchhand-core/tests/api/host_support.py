# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""How the host tests take a lease the way a tool body does: the provider's files opened through spec 011's step
interface first, over a call context that names the host's own input roots (spec 010, FR-066)."""

from __future__ import annotations

from benchhand_core.middleware.step import CallContext, Surface, ToolReport
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.residency import ProviderLease


def call_report(host: ProviderHost) -> ToolReport:
    """The report of one call whose context names the folders of the host's input roots."""
    roots = host.input_roots
    context = CallContext(
        project_root=roots.project,
        session_id="session",
        call_id="call",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        user_config_root=roots.user_config,
        package_roots=roots.package,
        provider_roots=roots.provider,
    )
    return ToolReport(context)


def call_lease(host: ProviderHost, name: str, report: ToolReport | None = None) -> ProviderLease:
    """A lease on ``name`` for a call that opened the provider's files through ``report``, a fresh one by default."""
    report = report or call_report(host)
    opened = host.open_inputs(report, [name])
    return host.lease(name, report=report, inputs=opened)
