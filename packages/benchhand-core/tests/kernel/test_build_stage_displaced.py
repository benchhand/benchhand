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
in: the displacement itself needs two jobs on one shared provider that ignores its cancel past the grace, which
``api/test_build_tools.py`` runs through the real provider host (bead bhn-li8vg)."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_core.kernel.build_stage import HostPartsKernel
from benchhand_core.kernel.stage_times import StageClock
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

    def __init__(
        self, outcomes: list[HookOutcome], sent: list[str], waits: list[tuple[str, ...]] | None = None
    ) -> None:
        self._outcomes = outcomes
        self._sent = sent
        self._waits = waits or []

    def __enter__(self) -> _Lease:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    def call(self, hook: str, _params: dict[str, Any], **options: Any) -> SimpleNamespace:
        self._sent.append(hook)
        for event in self._waits.pop(0) if self._waits else ():  # what the host tells the call's slot watch
            getattr(options["watch"], event)()
        outcome = self._outcomes.pop(0)
        return SimpleNamespace(result=lambda _timeout: outcome, uses=(), dispatched=True, cancel=lambda: None)


def _kernel(
    root: Path,
    outcomes: list[HookOutcome],
    sent: list[str],
    cancelled: bool = False,
    waits: list[tuple[str, ...]] | None = None,
) -> HostPartsKernel:
    """A kernel over a stand-in host of the project folder ``root``, whose calls' slot watches hear ``waits``."""
    lease = _Lease(outcomes, sent, waits)
    host = SimpleNamespace(
        project_root=root,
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

    outcome = _kernel(tmp_path, [failed(first), ANSWERED], sent, cancelled).request(
        "kernel-build123d", out_dir, {}
    )

    found = outcome.failure if isinstance(outcome, HookOutcome) and outcome.failure is not None else outcome
    assert (len(sent), found) == (sends, answer)
    assert list(out_dir.iterdir()) == ([] if sends == 2 else [out_dir / "half"])


@pytest.mark.parametrize("linked", ["out_dir", "above"])
def test_a_displaced_request_whose_folder_is_now_a_link_is_never_sent_again_and_removes_nothing(
    tmp_path: Path, linked: str
) -> None:
    """PR #1805 review r1 (P1): when the request's output folder, or a folder above it in the project, is replaced
    by a link to another folder, as a move of the job's directory may leave, the displaced request isn't sent again
    and nothing the link leads to is removed (at ed83b73ee the retry followed the link and emptied its target)."""
    out_dir = tmp_path / "project" / "process" / "LMP-0001" / "4"
    swapped = out_dir if linked == "out_dir" else out_dir.parent
    elsewhere = tmp_path / "elsewhere"
    sentinel = (elsewhere if linked == "out_dir" else elsewhere / "4") / "kept" / "sentinel"
    sentinel.parent.mkdir(parents=True)
    sentinel.write_bytes(b"the user's file")
    swapped.parent.mkdir(parents=True)
    swapped.symlink_to(elsewhere, target_is_directory=True)
    sent: list[str] = []

    outcome = _kernel(tmp_path / "project", [failed(DISPLACED), ANSWERED], sent).request(
        "kernel-build123d", out_dir, {}
    )

    found = outcome.failure if isinstance(outcome, HookOutcome) else outcome
    assert (len(sent), found, sentinel.read_bytes()) == (1, DISPLACED, b"the user's file")


def _ticks() -> Callable[[], float]:
    """A clock that moves one second each time it is read."""
    counter = itertools.count()
    return lambda: float(next(counter))


@pytest.mark.parametrize(
    ("first", "waits", "stages"),
    [
        pytest.param(ANSWERED, [()], ["request"], id="a-free-slot-times-the-request-alone"),
        pytest.param(ANSWERED, [("queued", "sent")], ["request_wait", "request"], id="a-wait-then-the-run"),
        pytest.param(
            DISPLACED,
            [("queued",), ()],
            ["request_wait", "request"],
            id="displaced-in-the-queue-waited-and-never-ran-there",
        ),
    ],
)
def test_a_request_s_wait_for_its_provider_s_slot_is_a_stage_of_its_own_before_its_run(
    tmp_path: Path, first: HookOutcome | ProviderFailure, waits: list[tuple[str, ...]], stages: list[str]
) -> None:
    """Bead bhn-1zdp5: a request that waited for a slot behind another request of its shared provider has a
    ``request_wait`` stage, from the send to the slot it took, or to its end when the host killed the process it
    waited on, and a ``request`` stage only for a run; each on the same ``<provider> <hook>``, the wait before the
    run. The full path through the provider host and a cancelled build is ``api/test_build_tools.py``'s."""
    outcome = first if isinstance(first, HookOutcome) else failed(first)
    kernel = _kernel(tmp_path, [outcome, ANSWERED], [], waits=waits)
    kernel.stages = clock = StageClock(clock=_ticks())

    kernel.request("kernel-build123d", tmp_path / "process" / "LMP-0001" / "4", {})

    timed = clock.times()
    assert [(each.stage, each.detail) for each in timed] == [
        (stage, "kernel-build123d kernel/build") for stage in stages
    ]
    assert all(
        earlier.offset_s + earlier.seconds <= later.offset_s for earlier, later in itertools.pairwise(timed)
    ), timed
    assert all(each.seconds > 0 for each in timed), timed
