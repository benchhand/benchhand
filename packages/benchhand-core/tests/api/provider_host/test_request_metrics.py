# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider request path's metrics (ADR-0035, bead bhn-rtqgr): a hook request that is sent records its wait and
its time, by provider and hook."""

from __future__ import annotations

from collections.abc import Callable

from metrics_support import collected, drained, reader

from .support import KILLED_SECONDS, Session, build_request

REQUEST_METRICS = ("benchhand.provider.request.wait", "benchhand.provider.request.duration")


def test_a_sent_request_records_its_wait_and_its_time_by_provider_and_hook(
    session: Callable[..., Session],
) -> None:
    reader()
    each = session({})
    each.connection.start()
    drained()

    each.connection.call(build_request()).result(timeout=KILLED_SECONDS)

    recorded = [(point.metric, point.attributes, point.amount) for point in collected()]
    assert sorted(recorded) == sorted(
        (name, {"provider": "synthetic", "hook": "kernel.build"}, 1) for name in REQUEST_METRICS
    )
