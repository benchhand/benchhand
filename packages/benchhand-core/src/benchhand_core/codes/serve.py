# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of serve: the read API of ``benchhand serve`` (design-v8.8-m6 §M6.1; beads bhn-bn3w.9.1, bhn-bn3w.9.3, bhn-bn3w.9.4)."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "serve.bad_request": "a request to the read API names a malformed path, an argument it doesn't take or a version name that isn't one, so nothing is read",
    "serve.build_job_failed": "a build job of the jobs journal failed, as serve's event stream tells it in a build.failed event's reason",
    "serve.build_job_interrupted": "a build job of the jobs journal was interrupted, its owner gone while it was queued or running, as serve's event stream tells it in a build.failed event's reason",
    "serve.method_not_allowed": "a request to the read API uses a method other than GET or HEAD, which it never answers, since it only reads",
    "serve.no_project": "a serve tool's call names no project, so there is no serve of one to start, read or stop",
    "serve.not_built": "a saved version has no whole attached build, so a route that reads a build, its checks, BOM or model, has nothing to answer with",
    "serve.not_found": "a request to the read API names a route, a version, a part or a file that doesn't exist or isn't served",
    "serve.other_site": "a request to serve gives a Host or Origin header that names another site than this loopback host and port, or gives one twice, so nothing is read",
    "serve.read_failed": "a record of a saved version, or a build file, can't be read or doesn't fit the contract of the route, so the route gives no body of its own",
    "serve.start_cancelled": "the server closed while a serve was starting, so the host that start made was stopped and no serve runs for the project",
    "serve.too_many_clients": "the event stream of serve already holds its most clients open, so another is refused until one closes",
}

UNEMITTED: frozenset[str] = frozenset(
    {
        # an event's reason, never a finding's code
        "serve.build_job_failed",
        "serve.build_job_interrupted",
    }
)
