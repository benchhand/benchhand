# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``serve.start``, ``serve.status`` and ``serve.stop`` tool bodies (design-v8.8-m6 §M6.1, serve from MCP; bead
bhn-bn3w.9.4).

Each works on the project the call names, the session's, through :mod:`~benchhand_core.preview.running`: one host
per project in this process, on ``127.0.0.1`` and a free port, which ends with the process. ``serve.start`` gives the
URL of the one running, or starts one: a project that doesn't open is the open's refusal and a port that can't be
bound ``cli.port_unavailable``, each an error with its finding. The compare route's exact partition runs on the
run's kernel provider, when the run has one, under the limits in force for the call. A call with no project is
``serve.no_project``. None of them writes the record."""

from __future__ import annotations

import dataclasses
import uuid
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.serve.tools_schema import ServeStarted, ServeStatus, ServeStopped
from pydantic import BaseModel

from benchhand_core.config import in_force
from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.kernel.link import KernelLink
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.preview import running
from benchhand_core.preview.api_diff import Kernel
from benchhand_core.project.open import Refused
from benchhand_core.record.finding import error

__all__ = ["serve_start_body", "serve_status_body", "serve_stop_body"]

_NO_PROJECT = "the call names no project, so there is no serve to start, read or stop"


def serve_start_body(link: KernelLink | None) -> ToolBody:
    """The body of ``serve.start``, whose compare route runs its exact partition on ``link``, none when None."""

    def body(call: CallState) -> Envelope:
        root = call.context.project_root
        if root is None:
            return _no_project()
        found = running.start_for(root, kernel=_kernel(call, link), limits=in_force.current())
        if isinstance(found, Refused):
            return _error(found.finding)
        if isinstance(found, Finding):
            return _error(found)
        return _ok(ServeStarted(url=found.url, started=found.started))

    return body


def serve_status_body() -> ToolBody:
    """The body of ``serve.status``."""

    def body(call: CallState) -> Envelope:
        root = call.context.project_root
        if root is None:
            return _no_project()
        url = running.running(root)
        return _ok(ServeStatus(running=url is not None, url=url))

    return body


def serve_stop_body() -> ToolBody:
    """The body of ``serve.stop``."""

    def body(call: CallState) -> Envelope:
        root = call.context.project_root
        if root is None:
            return _no_project()
        return _ok(ServeStopped(stopped=running.stop(root)))

    return body


def _kernel(call: CallState, link: KernelLink | None) -> Kernel | None:
    """The kernel of the host's compare route: ``link``, with a call state of its own for each request, of the
    starting call's context under a call id of its own."""
    if link is None:
        return None
    context = call.context

    def made() -> CallState:
        return CallState(descriptor=None, context=dataclasses.replace(context, call_id=uuid.uuid4().hex))

    return Kernel(link, made)


def _no_project() -> Envelope:
    return _error(error("serve.no_project", ".", _NO_PROJECT))


def _error(finding: Finding) -> Envelope:
    return build(ResultParts(status=EnvelopeStatus.error, findings=[finding]))


def _ok(payload: BaseModel) -> Envelope:
    dumped: dict[str, Any] = payload.model_dump(mode="json", by_alias=True)
    return build(ResultParts(status=EnvelopeStatus.ok, payload=dumped))
