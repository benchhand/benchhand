# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A warm-up is credited only to the launch it built for (bead bhn-krsec; PR #1771 review r1, P1): once the host
takes a valid edit that gives a provider another lock, the doctor and setup read the provider's environment as the
new launch's, never the earlier warm-up's, whether that warm-up had ended or still ran when the host took the edit."""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from api.host_support import call_report
from api.wheel_support import FakeUv, lock_for
from benchhand_contracts import Envelope
from benchhand_contracts.models.env.doctor_schema import CheckStatus, DoctorCheck
from benchhand_contracts.models.env.setup_schema import SetupInput
from benchhand_core.config import ConfigPaths, load_config
from benchhand_core.env.providers import ProviderEnvironmentCheck, ProviderEnvironmentSource, warm_provider
from benchhand_core.env.setup import SetupContext, SetupPlanner, StepFailed
from benchhand_core.middleware import CallContext, Surface
from benchhand_core.providers import ProviderHost
from benchhand_core.providers.diagnostics import ProviderFailure
from benchhand_core.providers.discovery import DiscoveredProvider
from benchhand_core.providers.environments.builder import BuildRequest, EnvironmentBuilder
from benchhand_core.providers.environments.warmer import POOL_SIZE, PrepareOf
from benchhand_core.providers.inputs import InputRoots
from benchhand_core.providers.inspection import ProviderInspection

from .provider_support import SYSTEM, UV, Session, manifest_text, session
from .test_warm import Machine, machine_of

WAIT_SECONDS = 120.0
LOCK = "lock.txt"


def _locked(lock: str, path: str = LOCK) -> str:
    """The ``uv`` environment of a manifest that names ``lock``, at ``path``, by its sha256."""
    return (
        f'{UV}\n\n[environment.lock]\npath = "{path}"\nsha256 = "{hashlib.sha256(lock.encode()).hexdigest()}"'
    )


def _pin(live: Session, lock: str, path: str = LOCK) -> None:
    """Give beta the lock ``lock`` at ``path``, with a manifest that names it: a valid edit that changes how beta
    starts. At another path than ``LOCK``, the earlier lock stays as it was, so a check of it still passes."""
    folder = live.user / "beta"
    (folder / path).write_text(lock)
    (folder / "benchhand-provider.toml").write_text(manifest_text("beta", _locked(lock, path)))


@contextmanager
def _running_build(host: ProviderHost) -> Iterator[None]:
    """Work admitted by the host on a thread of its own for the length of the block, as a running build is: a launch
    change found meanwhile is queued, not adopted."""
    admitted, done = threading.Event(), threading.Event()

    def work() -> None:
        with host.admit():
            admitted.set()
            done.wait(WAIT_SECONDS)

    worker = threading.Thread(target=work)
    worker.start()
    try:
        assert admitted.wait(WAIT_SECONDS)
        yield
    finally:
        done.set()
        worker.join(WAIT_SECONDS)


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


def _doctor(machine: Machine) -> Envelope:
    """``env.doctor`` on the cli surface, over the machine's host."""
    live = machine.live
    context = CallContext(
        project_root=live.project,
        session_id="session",
        call_id="call-env.doctor",
        benchhand_version="0.0.0",
        surface=Surface.cli,
        user_config_root=live.user,
        package_roots=(machine.package_root,),
        provider_roots=live.host.input_roots.provider,
    )
    return machine.chain.call("env.doctor", b"{}", context)


NEW_LOCKS = pytest.mark.parametrize("path", [LOCK, "lock-b.txt"], ids=["lock-in-place", "separate-lock"])


@NEW_LOCKS
def test_a_doctor_that_inspected_a_ready_launch_neither_passes_nor_stamps_a_lock_another_call_found(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """PR #1771 review r2 (P1.3): the doctor's environment check of beta reads the ready warm-up of beta's lock.
    Then, before the check reads the lock, another call finds a valid new lock and manifest. The doctor is admitted
    work, so the host adopts no launch while it runs: the check judges the launch it inspected, whose lock no longer
    holds its bytes, so it doesn't pass, and the call carries no stamp, since a change is queued. The other call's
    check is made as the inspection returns, on a thread of its own, so no timing decides it. The old code adopted
    the new lock there, so the check passed an environment no one warmed for it. With the new lock at another path
    (PR #1771 review r3, P1), the earlier lock still holds its bytes, so the check of the launch it inspected
    passes; the doctor's last input check finds the change queued since, and the check reads ``unknown``: a change
    is pending (bead bhn-6esof). The fix2 code passed it, unstamped.

    Over 1 s: a warm-up through the real warmer and builder, then a doctor call through the chain. PR-justified:
    the one run of a doctor check across a concurrent adoption, which the nightly run finds too late."""
    live, lock = _live(tmp_path, wheels, fake_uv)
    machine = machine_of(live, tmp_path)
    real_entries = ProviderEnvironmentCheck._entries
    found: list[object] = []

    def entries_then_change(self: ProviderEnvironmentCheck) -> list[ProviderInspection]:
        entries = real_entries(self)
        if not found:
            _pin(live, lock + "# another lock\n", path)
            other = threading.Thread(target=lambda: found.append(live.host.check_inputs()))
            other.start()
            other.join(WAIT_SECONDS)
        return entries

    monkeypatch.setattr(ProviderEnvironmentCheck, "_entries", entries_then_change)
    try:
        assert live.warmer.start(live.host.discover()).ended.wait(WAIT_SECONDS)
        envelope = _doctor(machine)
    finally:
        live.host.close()
    assert found == [None]  # the other call's check took or queued the valid change
    assert envelope.payload is not None
    (check,) = [each for each in envelope.payload["checks"] if each["id"] == "provider.environment.beta"]
    assert check["status"] != "pass", check
    assert envelope.provenance is None


def test_a_limit_edit_is_refused_until_a_restart_and_the_first_warmer_takes_the_held_bounds(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """PR #1784 review r1 (P1): the server binding and the build read every limit at start, so an edit of
    ``providers.warm_pool_size`` is refused, naming the limit, and applies when the server restarts. The host keeps
    its limits: the warmer it makes at its first warm-up takes the pool size the host held, never the edited one."""
    live, _lock = _live(tmp_path, wheels, fake_uv)
    live.host.close()
    paths = ConfigPaths(
        user_file=live.user / "benchhand.toml",
        project_file=live.project / "benchhand.toml",
        home=tmp_path / "home",
    )
    host = ProviderHost(
        load_config(paths),
        project_root=live.project,
        builder=EnvironmentBuilder(str(fake_uv.path), live.cache),
        builtin_root=tmp_path / "builtin",
        roots=[tmp_path / "site"],
        input_roots=InputRoots(project=live.project, user_config=live.user),
        reload=lambda: load_config(paths),
    )
    try:
        listing = live.user / "benchhand.toml"
        held = listing.read_text()
        listing.write_text(held + "warm_pool_size = 2\n")
        refused = host.check_inputs()
        assert refused is not None
        assert refused.code == "infra.provider.manifest_changed", refused
        assert "providers.warm_pool_size" in refused.message, refused.message
        assert "applies when the benchhand server restarts" in refused.message, refused.message
        listing.write_text(held)  # the edit taken back: the host holds what it had
        opened = host.open_inputs(call_report(host), ["beta"])
        started = host.warm(opened)
        assert started.ended.wait(WAIT_SECONDS)
        warmer = host._warmer  # noqa: SLF001 - the bounds the warmer was made with
        assert warmer is not None
        pool = warmer._pool_size  # noqa: SLF001
    finally:
        host.close()
    assert pool == POOL_SIZE


def _beta_checks(envelope: Envelope) -> dict[str, str]:
    assert envelope.payload is not None
    return {each["id"]: each["status"] for each in envelope.payload["checks"] if each["id"].endswith(".beta")}


def test_a_doctor_the_barrier_held_back_past_its_wait_passes_nothing_and_stamps_nothing(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """PR #1771 review r3 (P1): beta's ready launch A is warmed; while a build runs, a valid edit gives beta a new lock
    at another path and is queued. The doctor waits at the barrier and gives up: its admission is refused, and the
    refusal is every provider check's, so none passes and the call carries no stamp. The fix2 code dropped the
    refusal and passed A, whose lock still held its bytes.

    Over 1 s: a warm-up through the real warmer and builder, then a doctor call through the chain. PR-justified:
    the one run of a refused doctor admission, which the nightly run finds too late."""
    live, lock = _live(tmp_path, wheels, fake_uv)
    machine = machine_of(live, tmp_path)
    live.host._reload_wait_s = 0.2  # noqa: SLF001 - the barrier's wait, short so the doctor gives up at once
    try:
        assert live.warmer.start(live.host.discover()).ended.wait(WAIT_SECONDS)
        with _running_build(live.host):
            _pin(live, lock + "# another lock\n", "lock-b.txt")
            assert live.host.check_inputs() is None and live.host.queued()
            envelope = _doctor(machine)
    finally:
        live.host.close()
    checks = _beta_checks(envelope)
    assert checks == {"provider.manifest.beta": "fail", "provider.environment.beta": "fail"}, checks
    assert envelope.provenance is None


def test_a_doctor_stamps_no_unselected_declaration_taken_after_its_checks(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR #1771 review r3 (P1): the doctor's checks judged the unselected provider gamma's manifest; then gamma's
    declared hook changes. No launch changes, so the host takes the edit live as the checks end. The stamp names the
    bytes the checks judged or none: the last input check finds the host holds another snapshot, so gamma's check
    reads ``unknown`` and the call carries no stamp. The fix2 code stamped the new digest against the old facts.

    Over 1 s: a doctor call through the chain. PR-justified: the one run of the doctor's stamp across a live
    adoption, which the nightly run finds too late."""
    live = session(
        tmp_path, wheels, fake_uv, {"beta": SYSTEM, "gamma": SYSTEM}, select=("beta",), reload=True
    )
    machine = machine_of(live, tmp_path)
    gamma = live.user / "gamma" / "benchhand-provider.toml"
    checked = hashlib.sha256(gamma.read_bytes()).hexdigest()
    real_run = ProviderEnvironmentCheck.run

    def run_then_declare(self: ProviderEnvironmentCheck) -> Sequence[DoctorCheck]:
        result = list(real_run(self))
        if self.id == "provider.environment.gamma":
            gamma.write_text(gamma.read_text().replace('id = "solve"', 'id = "solve-more"'))
        return result

    monkeypatch.setattr(ProviderEnvironmentCheck, "run", run_then_declare)
    try:
        envelope = _doctor(machine)
        taken = live.host.check_inputs() is None and not live.host.queued()
    finally:
        live.host.close()
    assert taken  # a declaration edit of an unselected provider is live
    assert envelope.payload is not None
    (check,) = [each for each in envelope.payload["checks"] if each["id"] == "provider.manifest.gamma"]
    assert check["status"] == "unknown", check
    edited = hashlib.sha256(gamma.read_bytes()).hexdigest()
    assert edited != checked
    assert envelope.provenance is None


def test_setup_never_plans_or_reports_done_a_launch_a_queued_change_replaces(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv
) -> None:
    """PR #1771 review r3 (P1): beta's launch A is ready, and while a build runs a valid edit gives beta a new lock B
    at another path, queued. Setup's plan waits at the barrier and is refused with the pending change, never an
    empty plan that reads A's ready folder as B's. Then, with A's step planned before the edit, the step's warm-up
    ends and the edit is queued before the step reports: the step fails as a pending change, never done. The fix2
    code planned nothing for B, and reported A's step done while B was queued.

    Over 1 s: warm-ups through the real warmer and builder. PR-justified: the one run of setup across a queued launch
    change, which the nightly run finds too late."""
    live, lock = _live(tmp_path, wheels, fake_uv)
    live.host._reload_wait_s = 0.2  # noqa: SLF001 - the barrier's wait, short so the plan gives up at once
    context = SetupContext(live.project.resolve(), tmp_path / "home")
    warm = warm_provider(live.host.discover, lambda only: live.warmer.start(only), live.host.check_inputs)
    try:
        source = ProviderEnvironmentSource(live.host, warm, live.cache)
        ((step, launch),) = source.plan_bound(context)  # nothing is built yet
        with _running_build(live.host):

            def warm_then_edit(name: str, wait_s: float) -> bool:
                ended = warm(name, wait_s)
                _pin(live, lock + "# another lock\n", "lock-b.txt")
                assert live.host.check_inputs() is None and live.host.queued()
                return ended

            outcome = ProviderEnvironmentSource(live.host, warm_then_edit, live.cache).run_bound(
                step, context, launch
            )
            assert live.warmer.state("beta", live.host.launch_digests()["beta"]).availability == "ready"
            with pytest.raises(ProviderFailure) as refused:
                source.plan(context)
    finally:
        live.host.close()
    assert isinstance(outcome, StepFailed), outcome
    assert outcome.code == "infra.provider.manifest_changed"
    assert refused.value.code == "infra.provider.manifest_changed"


def _evidence_then(live: Session, at: int, edit: Callable[[], None]) -> None:
    """Run ``edit`` just before the ``at``-th admission of the host's evidence, counted from one: a change made
    after the call that ran before it and before the host admits this one."""
    real = live.host.evidence
    calls: list[int] = []

    @contextmanager
    def evidence() -> Iterator[Any]:
        calls.append(len(calls) + 1)
        if len(calls) == at:
            edit()
        with real() as view:
            yield view

    live.host.evidence = evidence  # type: ignore[method-assign]


@pytest.mark.parametrize(
    "edit_before", [2, 3], ids=["after the preview", "between the apply's plan and the step's admission"]
)
def test_setup_never_builds_or_reports_done_a_launch_the_user_did_not_consent_to(
    tmp_path: Path, wheels: Path, fake_uv: FakeUv, edit_before: int
) -> None:
    """PR #1804 review r1 (P1): the user previews setup with beta's environment missing, then a valid edit pins
    beta another lock at another path. The step's id and destination stay, so only its launch changed. Applied
    with the preview's digest, setup builds nothing for the new lock and reports no step done: an edit after the
    preview changes the plan digest, which binds the launch, and an edit between the apply's plan and the step's
    admission fails the step, whose admitted launch is no longer the planned one. The r0 code bound only the
    step's shown fields, and built and reported done the new lock under the old consent."""
    live, lock = _live(tmp_path, wheels, fake_uv)
    home = tmp_path / "home"
    root = home / "projects" / "lamp"
    root.mkdir(parents=True)
    warm = warm_provider(live.host.discover, lambda only: live.warmer.start(only), live.host.check_inputs)
    planner = SetupPlanner([ProviderEnvironmentSource(live.host, warm, live.cache)], home)
    _evidence_then(live, edit_before, lambda: _pin(live, lock + "# another lock\n", "lock-b.txt"))
    try:
        reviewed = planner.plan(root)
        assert [step.id for step in reviewed.result.steps] == ["provider.environment.beta"]
        applied = planner.call(
            root, SetupInput(apply=True, plan_sha256=reviewed.result.plan_sha256, consent=True)
        )
        adopted = live.host.check_inputs() is None and (live.user / "beta" / "lock-b.txt").exists()
    finally:
        live.host.close()
    assert adopted  # the host took the edit live
    assert "done" not in {step.state.value for step in applied.result.steps}, applied.result.steps
    assert live.requested == [] and fake_uv.commands() == []  # nothing was built, for either lock
    if edit_before == 2:
        assert applied.refusal == "setup.plan_changed"
    else:
        assert applied.refusal is None
        (step,) = applied.result.steps
        assert step.state.value == "failed" and step.fix is not None and "setup again" in step.fix
