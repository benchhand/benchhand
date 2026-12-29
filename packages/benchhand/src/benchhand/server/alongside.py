# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp --serve``: ``benchhand serve`` beside the MCP server (design-v8.8-m6 §M6.1, serve from MCP; bead
bhn-bn3w.9.4).

Once the session is bound to a project, at start with ``--project`` or later when the root discovery or
``project.open`` binds it, the project's serve starts in this process on ``127.0.0.1`` and a free port
(:mod:`benchhand_core.preview.running`), the one ``serve.start`` would start, and its URL goes to stderr. Shutdown
stops it before the provider hosts close; the process ending, however it ends, ends it too, since it is a thread of
the process. A serve that can't start is logged and the server goes on without it."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_core.kernel.link import BoundHostLink, HostLink, KernelLink
from benchhand_core.middleware import CallState, Surface
from benchhand_core.preview import running
from benchhand_core.preview.api_diff import Kernel

from benchhand.cli.edge import Edge

__all__ = ["alongside"]

log = logging.getLogger("benchhand.server")


def alongside(edge: Edge, *, serve: bool) -> Callable[[], None]:
    """What the server runs each time the session may have been bound: the bound project's provider host, and with
    ``serve`` its serve, each made once."""

    def bound() -> None:
        edge.start_bound_host()
        binding = edge.session.binding()
        if serve and binding is not None:
            _start(edge, binding.root)

    return bound


def _start(edge: Edge, root: Path) -> None:
    found = running.start_for(root, kernel=_kernel(edge, root), limits=edge.limits)
    if isinstance(found, running.Started):
        if found.started:
            log.warning("benchhand serve: %s", found.url)
        return
    finding = found if isinstance(found, Finding) else found.finding
    log.warning("benchhand serve didn't start: %s (%s)", finding.code, finding.message)


def _kernel(edge: Edge, root: Path) -> Kernel | None:
    link: KernelLink | None = None
    if edge.providers is not None:
        link = HostLink(edge.providers)
    elif edge.runtime is not None:
        link = BoundHostLink(edge.runtime.hosts)
    if link is None:
        return None

    def made() -> CallState:
        return CallState(descriptor=None, context=replace(edge.context(Surface.mcp), project_root=root))

    return Kernel(link, made)
