# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""``benchhand mcp --serve``: ``benchhand serve`` beside the MCP server (design-v8.8-m6 §M6.1, serve from MCP; bead
bhn-bn3w.9.4).

Once the session is bound to a project, at start with ``--project`` or later when the root discovery or
``project.open`` binds it, the project's serve starts in this process on ``127.0.0.1`` and a free port
(:mod:`benchhand_core.preview.running`), the one ``serve.start`` would start, and its URL goes to stderr. Shutdown
stops it before the provider hosts close; the process ending, however it ends, ends it too, since it is a thread of
the process. A serve that can't start is logged and the server goes on without it.

The serve starts on a thread of its own (:func:`~benchhand_core.preview.running.start_behind`), so its first read of
the project never holds the transport's start or a request, and anything it raises is logged there and ends only that
start (bead bhn-bwoeb). A ``serve.status`` asked while it runs waits for it. It starts once for each
project the session binds: a ``serve.stop`` stays stopped, however many requests bind the session again after it.
One that didn't start is tried again at the next bind. Its compare runs with the bound project's provider roots, as
the server's own calls do."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_core.kernel.link import BoundHostLink, HostLink, KernelLink
from benchhand_core.middleware import CallState, Surface
from benchhand_core.preview import running
from benchhand_core.preview.api_diff import Kernel
from benchhand_core.project.open import Refused

from benchhand.cli.edge import Edge

__all__ = ["alongside"]

log = logging.getLogger("benchhand.server")


def alongside(edge: Edge, *, serve: bool) -> Callable[[], None]:
    """What the server runs each time the session may have been bound: the bound project's provider host, the
    stderr line of each value its snapshot ignored, and with ``serve`` its serve, each made once."""

    tried: set[Path] = set()
    lock = threading.Lock()

    def bound() -> None:
        edge.start_bound_host()
        binding = edge.session.binding()
        if binding is not None and edge.bound_limits is not None:
            edge.bound_limits.published(binding.root)  # a value the published binding ignored, logged once
        if not serve or binding is None:
            return
        root = binding.root
        with lock:
            if root in tried:
                return
            tried.add(root)

        def failed() -> None:
            with lock:
                tried.discard(root)

        try:
            running.start_behind(
                root, lambda found: _outcome(found, failed), kernel=_kernel(edge, root), limits=edge.limits
            )
        except Exception as raised:  # noqa: BLE001 - an optional service: whatever it raises ends only its start
            _outcome(raised, failed)

    return bound


def _outcome(found: running.Started | Refused | Finding | Exception, failed: Callable[[], None]) -> None:
    """Log the start's URL, or why it didn't start; one that didn't start calls ``failed``, so the next bind tries
    again."""
    if isinstance(found, running.Started):
        if found.started:
            log.warning("benchhand serve: %s", found.url)
        return
    failed()
    if isinstance(found, Exception):
        log.warning("benchhand serve didn't start: %s", type(found).__name__)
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
        context = replace(
            edge.context(Surface.mcp), project_root=root, provider_roots=edge.provider_roots_of(root)
        )
        return CallState(descriptor=None, context=context)

    return Kernel(link, made)
