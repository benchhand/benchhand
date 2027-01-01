# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build job's kept result says which providers started cold for it however the job ends (spec 008, FR-003; bead
bhn-qbxte; PR #1805 review r1), through the shipped chain, a real job service and the real provider host of
``test_build_tools``."""

from __future__ import annotations

from typing import Any

import pytest
from benchhand_core.kernel import build_job

from api.test_build_tools import PROVIDER, Server, lamp, locked, server

__all__ = ["lamp", "locked", "server"]  # the fixtures of test_build_tools this module's tests use


class _WorkerFailed(RuntimeError):
    """The failure injected into the build's worker after its parts were built."""


def _fails(*_args: Any) -> None:
    raise _WorkerFailed("the worker failed before it wrote its output")


def test_a_build_whose_worker_fails_before_writing_its_output_says_its_kernel_provider_started_cold(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1805 review r1 (P1): the kernel provider starts cold and answers the parts' build, then the worker fails
    before it writes any output. The kept error result is not warm and names that provider (at ed83b73ee it read
    ``warm: true``, "no provider ran"). Over 1 s: a provider process."""
    monkeypatch.setattr(build_job, "_assemble", _fails)
    job_id = server.build({"version": server.version})

    assert server.finished(job_id)["payload"]["status"] == "failed"
    kept = server.call("jobs.result", {"job_id": job_id})["payload"]["result"]
    assert kept["status"] == "error", kept
    assert kept["warm"] is False, kept
    assert PROVIDER in kept["warm_reason"], kept
