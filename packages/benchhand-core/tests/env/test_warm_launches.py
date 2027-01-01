# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A warm-up is credited only to the launch it built for (bead bhn-krsec; PR #1771 review r1, P1): once the host
takes a valid edit that gives a provider another lock, the doctor and setup read the provider's environment as the
new launch's, never the earlier warm-up's, whether that warm-up had ended or still ran when the host took the edit."""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

from api.wheel_support import FakeUv, lock_for
from benchhand_contracts.models.env.doctor_schema import CheckStatus
from benchhand_core.env.providers import ProviderEnvironmentCheck, ProviderEnvironmentSource, warm_provider
from benchhand_core.env.setup import SetupPlanner
from benchhand_core.providers.discovery import DiscoveredProvider
from benchhand_core.providers.environments.builder import BuildRequest
from benchhand_core.providers.environments.warmer import PrepareOf

from .provider_support import UV, Session, manifest_text, session

WAIT_SECONDS = 120.0
LOCK = "lock.txt"


def _locked(lock: str) -> str:
    """The ``uv`` environment of a manifest that names ``lock`` by its sha256."""
    return (
        f'{UV}\n\n[environment.lock]\npath = "{LOCK}"\nsha256 = "{hashlib.sha256(lock.encode()).hexdigest()}"'
    )


def _pin(live: Session, lock: str) -> None:
    """Give beta the lock ``lock``, with a manifest that names it: a valid edit that changes how beta starts."""
    folder = live.user / "beta"
    (folder / LOCK).write_text(lock)
    (folder / "benchhand-provider.toml").write_text(manifest_text("beta", _locked(lock)))


def _environment(live: Session) -> CheckStatus:
    (check,) = ProviderEnvironmentCheck("beta", "beta", live.host).run()
    return check.status


def _planned(live: Session, home: Path) -> list[str]:
    warm = warm_provider(live.host.discover, lambda only: live.warmer.start(only), live.host.check_inputs)
    planner = SetupPlanner([ProviderEnvironmentSource(live.host, warm, live.cache)], home)
    root = home / "projects" / "lamp"
    root.mkdir(parents=True, exist_ok=True)
    return [step.id for step in planner.plan(root).result.steps]


def _live(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, prepare: PrepareOf | None = None
) -> tuple[Session, str]:
    """A session whose host reloads, with beta a ``uv`` provider whose manifest names its lock."""
    lock = lock_for(wheels, "1.0")
    live = session(tmp_path, wheels, fake_uv, {"beta": _locked(lock)}, reload=True, prepare=prepare)
    (live.user / "beta" / LOCK).write_text(lock)
    return live, lock


def test_a_finished_warm_up_of_an_earlier_lock_is_credited_to_neither_the_doctor_nor_setup(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """Over 1 s: a warm-up through the real warmer and builder. PR-justified: PR #1771 review r1 (P1), the one run of
    a warm-up credited across a live reload, which the nightly run finds too late for a doctor that reports ready
    an environment no one built."""
    live, lock = _live(tmp_path, wheels, fake_uv)
    try:
        assert live.warmer.start(live.host.discover()).ended.wait(WAIT_SECONDS)
        before = _environment(live)
        _pin(live, lock + "# another lock\n")
        assert live.host.check_inputs() is None  # the host took the new lock
        after = _environment(live)
        planned = _planned(live, tmp_path / "home")
    finally:
        live.host.close()
    assert before is CheckStatus.pass_
    assert after is not CheckStatus.pass_  # the old code read the earlier warm-up's ready folder
    assert planned == ["provider.environment.beta"]  # and planned no build for the new lock


def test_a_warm_up_of_an_earlier_lock_still_running_is_neither_joined_nor_credited(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """The earlier warm-up is held on its worker by an event until the host took the new lock; a concurrency test:
    run it 10 times on a change to the warmer.

    Over 1 s: a warm-up through the real warmer and builder. PR-justified: PR #1771 review r1 (P1), the one run of
    a setup that would join a warm-up of another lock, which the nightly run finds too late."""
    entered, release = threading.Event(), threading.Event()

    def held(provider: DiscoveredProvider, request: BuildRequest, cancel: threading.Event) -> BuildRequest:
        entered.set()
        assert release.wait(WAIT_SECONDS)
        return request

    live, lock = _live(tmp_path, wheels, fake_uv, prepare=held)
    try:
        earlier = live.warmer.start(live.host.discover())
        assert entered.wait(WAIT_SECONDS)
        _pin(live, lock + "# another lock\n")
        assert live.host.check_inputs() is None
        joined = live.warmer.start(live.host.discover())  # as setup's step asks while the earlier one runs
        release.set()
        assert earlier.ended.wait(WAIT_SECONDS)
        after = _environment(live)
    finally:
        release.set()
        live.host.close()
    assert joined.reused
    assert "beta" not in joined.providers  # the old code reported the earlier warm-up as covering beta
    assert after is not CheckStatus.pass_
