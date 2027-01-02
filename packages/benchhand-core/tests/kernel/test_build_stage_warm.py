# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A build stage whose request isn't sent still says its provider started cold for the job (spec 008, FR-003; bead
bhn-qbxte; PR #1805 review r1). The host is a stand-in that leases one provider whose process started for the lease,
as ``test_build_stage_displaced`` stands one in."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_core.kernel.build_stage import HostPartsKernel
from benchhand_core.providers.calls import missing_hook
from benchhand_core.providers.residency import ProviderUse

COLD = ProviderUse("kernel-build123d", "1.0.0", None, started=True)


class _Lease:
    """A lease of a provider that started for it, whose only call is one it completes unsent: a hook it doesn't
    declare."""

    failure = None
    max_in_flight = 1
    features = frozenset[str]()

    def __init__(self) -> None:
        self._held = [COLD]

    def __enter__(self) -> _Lease:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    def held_uses(self) -> tuple[ProviderUse, ...]:
        held, self._held = tuple(self._held), []
        return held

    def call(self, hook: str, _params: dict[str, Any]) -> SimpleNamespace:
        outcome = missing_hook(*hook.split("/"))
        return SimpleNamespace(
            result=lambda _timeout: outcome, uses=(), dispatched=False, cancel=lambda: None
        )


@pytest.mark.parametrize("unsent", ["features-filter-every-part", "hook-not-declared"])
def test_a_request_never_sent_to_a_provider_that_started_for_it_counts_it_as_cold(
    tmp_path: Path, unsent: str
) -> None:
    """PR #1805 review r1 (P1): a stage whose parts the provider's features all filter out, or whose hook it doesn't
    declare, sends nothing, yet the job's report holds the provider's cold start, which its ``warm`` counts, and not
    its name, which its provenance would list (at ed83b73ee the report held no use, so the job read warm)."""
    lease = _Lease()
    host = SimpleNamespace(
        project_root=tmp_path,
        open_inputs=lambda _report, _names: (),
        lease=lambda *_, **__: lease,
        record_uses=lambda *_: None,
    )
    report = SimpleNamespace(
        context=SimpleNamespace(call_id="call"),
        uses=[],
        providers=[],
        used=lambda use: report.providers.append(use),
    )
    report.started_cold = report.uses.append
    kernel = HostPartsKernel(host, report, lambda: False)  # type: ignore[arg-type]  # only what a request reaches
    stage: dict[str, Any] | None = None if unsent == "features-filter-every-part" else {}

    kernel._send("kernel-build123d", tmp_path / "out", lambda _features: stage, "kernel/build")

    assert (report.uses, report.providers) == ([COLD], [])
