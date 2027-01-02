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

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from benchhand_core.kernel.build_stage import HostPartsKernel
from benchhand_core.kernel.stage_times import StageClock
from benchhand_core.providers import ProviderFailure
from benchhand_core.providers.calls import HookOutcome, failed
from benchhand_core.providers.diagnostics import DISPLACED_BY, PROVIDER_EXITED, host_failure
from metrics_support import collected, drained, reader

DISPLACED = host_failure(PROVIDER_EXITED, "the provider was killed", detail={DISPLACED_BY: 3})
CRASHED = host_failure(PROVIDER_EXITED, "the provider exited: its output ended")
ANSWERED = HookOutcome("pass", None, result={"output": {"stage": "parts"}})


class _Timeline:
    """A clock the stand-in host sets to each moment of a call's script, so each stage's times are exact."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


Script = tuple[tuple[tuple[str, float], ...], float]
"""What the host tells one call's slot watch, each event at its moment, and the moment the call ends."""


class _Lease:
    """A leased provider whose calls take the next outcome of ``outcomes``, each counted in ``sent``; with
    ``timeline``, each call plays the next of ``scripts`` on it."""

    failure = None
    features = frozenset[str]()

    def __init__(
        self,
        outcomes: list[HookOutcome],
        sent: list[str],
        scripts: list[Script] | None = None,
        timeline: _Timeline | None = None,
    ) -> None:
        self._outcomes = outcomes
        self._sent = sent
        self._scripts = scripts or []
        self._timeline = timeline or _Timeline()

    def __enter__(self) -> _Lease:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    def call(self, hook: str, _params: dict[str, Any], **options: Any) -> SimpleNamespace:
        self._sent.append(hook)
        events, ended = self._scripts.pop(0) if self._scripts else ((), self._timeline.now)
        for event, at in events:  # what the host tells the call's slot watch, and when
            self._timeline.now = at
            getattr(options["watch"], event)()
        outcome = self._outcomes.pop(0)

        def result(_timeout: object) -> HookOutcome:
            self._timeline.now = ended
            return outcome

        return SimpleNamespace(result=result, uses=(), dispatched=True, cancel=lambda: None)


def _kernel(
    root: Path,
    outcomes: list[HookOutcome],
    sent: list[str],
    cancelled: bool = False,
    scripts: tuple[list[Script], _Timeline] | None = None,
) -> HostPartsKernel:
    """A kernel over a stand-in host of the project folder ``root``, whose calls play ``scripts`` on its timeline."""
    lease = _Lease(outcomes, sent, *scripts) if scripts is not None else _Lease(outcomes, sent)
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


@pytest.mark.parametrize(
    ("first", "scripts", "stages"),
    [
        pytest.param(
            ANSWERED,
            [((("sent", 11.0),), 20.0)],
            [("request", 1.0, 9.0)],
            id="a-free-slot-times-the-request-alone-from-the-call",
        ),
        pytest.param(
            ANSWERED,
            [((), 20.0)],
            [],
            id="a-free-slot-and-the-deadline-passed-before-the-send-never-ran",
        ),
        pytest.param(
            ANSWERED,
            [((("queued", 11.0), ("admitted", 13.0), ("sent", 14.0)), 20.0)],
            [("request_wait", 1.0, 3.0), ("request", 4.0, 6.0)],
            id="a-wait-until-the-send-then-the-run",
        ),
        pytest.param(
            ANSWERED,
            [((("admitted", 13.0), ("queued", 13.0), ("sent", 14.0)), 20.0)],
            [("request_wait", 1.0, 3.0), ("request", 4.0, 6.0)],
            id="handed-a-slot-before-its-caller-heard-it-queued",
        ),
        pytest.param(
            ANSWERED,
            [((("queued", 11.0), ("admitted", 13.0)), 20.0)],
            [("request_wait", 1.0, 9.0)],
            id="a-slot-taken-and-the-deadline-passed-before-the-send-never-ran",
        ),
        pytest.param(
            DISPLACED,
            [((("queued", 11.0),), 20.0), ((("sent", 21.0),), 25.0)],
            [("request_wait", 1.0, 9.0), ("request", 10.0, 5.0)],
            id="displaced-in-the-queue-waited-and-never-ran-there",
        ),
    ],
)
def test_a_request_s_wait_for_its_provider_s_slot_is_a_stage_of_its_own_until_it_is_sent(
    tmp_path: Path,
    first: HookOutcome | ProviderFailure,
    scripts: list[Script],
    stages: list[tuple[str, float, float]],
) -> None:
    """Bead bhn-1zdp5, PR #1888 review r1: a request that waited for a slot behind another request of its shared
    provider has a ``request_wait`` stage, from the call to the moment it went out, or to its end when it never did,
    and a ``request`` stage only from that moment, for a run; each on the same ``<provider> <hook>``. A slot taken
    is no run: the request may still end unsent. A request that found its slot free is timed from the call, when it
    went out, and has no stage when it never did (bead bhn-uoykc). The
    build starts at 10 s on the timeline and calls at 11 s. The full paths through the provider host are
    ``api/provider_discovery/test_send_budget.py``'s and ``api/test_build_tools.py``'s. Each stage is also its
    metric, by its own name and its provider (ADR-0035), so a wait is never recorded as ``other``."""
    reader()
    drained()
    outcome = first if isinstance(first, HookOutcome) else failed(first)
    timeline = _Timeline()
    kernel = _kernel(tmp_path, [outcome, ANSWERED], [], scripts=(scripts, timeline))
    timeline.now = 10.0
    kernel.stages = clock = StageClock(clock=timeline)
    timeline.now = 11.0

    kernel.request("kernel-build123d", tmp_path / "process" / "LMP-0001" / "4", {})

    assert [(each.stage, each.detail, each.offset_s, each.seconds) for each in clock.times()] == [
        (stage, "kernel-build123d kernel/build", offset, seconds) for stage, offset, seconds in stages
    ]
    assert sorted(
        (point.attributes["stage"], point.attributes.get("provider"))
        for point in collected()
        if point.metric == "benchhand.build.stage.duration"
    ) == sorted((stage, "kernel-build123d") for stage, _offset, _seconds in stages)
