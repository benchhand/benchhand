# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""One job's cancel never fails another job's request on a shared kernel provider (the owner's rc.11 walkthrough,
``agent-scratch/walkthrough/findings-2.md`` finding 2; bead bhn-y8hlu).

When one request's cancel isn't honoured within the protocol's grace, the host kills the provider's group and every
other request on it fails ``provider-exited`` (spec 010 FR-023), marked as displaced by that request
(``tests/api/provider_host/test_deadlines.py`` pins the mark). A build's request that was only displaced is sent
again, into its emptied output folder; one whose own job was cancelled meanwhile, or that failed on its own, is not.
The host here is a stand-in that gives each call the next outcome of a list, as ``test_build_sheets`` stands one
in: the displacement itself needs two jobs on one resident provider that ignores its cancel past the grace."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_core.kernel.build_stage import HostPartsKernel
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import HookOutcome, failed
from benchhand_core.providers.diagnostics import DISPLACED_BY, PROVIDER_EXITED, host_failure

DISPLACED = host_failure(PROVIDER_EXITED, "the provider was killed", detail={DISPLACED_BY: 3})
CRASHED = host_failure(PROVIDER_EXITED, "the provider exited: its output ended")
ANSWERED = HookOutcome("pass", None, result={"output": {"stage": "parts"}})


class _Lease:
    """A leased provider whose calls take the next outcome of ``outcomes``, each counted in ``sent``."""

    failure = None
    features = frozenset[str]()

    def __init__(self, outcomes: list[HookOutcome], sent: list[str]) -> None:
        self._outcomes = outcomes
        self._sent = sent

    def __enter__(self) -> _Lease:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    def call(self, hook: str, _params: dict[str, Any]) -> SimpleNamespace:
        self._sent.append(hook)
        outcome = self._outcomes.pop(0)
        return SimpleNamespace(result=lambda _timeout: outcome, uses=(), dispatched=True, cancel=lambda: None)


def _kernel(outcomes: list[HookOutcome], sent: list[str], cancelled: bool = False) -> HostPartsKernel:
    lease = _Lease(outcomes, sent)
    host = SimpleNamespace(
        project_root=Path("/project"),
        open_inputs=lambda _report, _names: (),
        lease=lambda *_, **__: lease,
        record_uses=lambda *_: None,
    )
    report = SimpleNamespace(context=SimpleNamespace(call_id="call"), used=lambda _use: None)
    return HostPartsKernel(host, report, lambda: cancelled)  # type: ignore[arg-type]  # only what a request reaches


@pytest.mark.parametrize(
    ("first", "cancelled", "sends", "answer"),
    [
        pytest.param(DISPLACED, False, 2, ANSWERED, id="displaced-is-sent-again"),
        pytest.param(DISPLACED, True, 1, DISPLACED, id="displaced-of-a-cancelled-job-is-not"),
        pytest.param(CRASHED, False, 1, CRASHED, id="its-own-failure-is-not"),
    ],
)
def test_a_request_displaced_by_another_jobs_stop_is_sent_again_into_its_emptied_folder(
    tmp_path: Path, first: ProviderFailure, cancelled: bool, sends: int, answer: object
) -> None:
    out_dir = tmp_path / "process" / "LMP-0001" / "4"
    (out_dir / "half").mkdir(parents=True)
    (out_dir / "half" / "LMP-0001.3mf.part").write_bytes(b"half of a print file")
    sent: list[str] = []

    outcome = _kernel([failed(first), ANSWERED], sent, cancelled).request("kernel-build123d", out_dir, {})

    found = outcome.failure if isinstance(outcome, HookOutcome) and outcome.failure is not None else outcome
    assert (len(sent), found) == (sends, answer)
    assert list(out_dir.iterdir()) == ([] if sends == 2 else [out_dir / "half"])
