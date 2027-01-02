# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's timers: where a hook's deadline comes from, and the one thread that fires them (spec 010, FR-019 to
FR-021, FR-064, FR-075; research R6; critique C2; security review S6).

A hook's deadline comes from the first of these that names it (``DeadlinePolicy.hook_seconds``):

1. the ``benchhand.toml`` ``providers.timeouts`` key ``<provider>:<method>``;
2. the ``providers.timeouts`` key ``<method>``, both merged from the user's file and the project's, the project's
   over the user's (ADR-0026, spec 009 FR-074);
3. the manifest's ``timeouts`` for the method;
4. the class default: ``providers.long_hook_timeout_s`` for ``solver/solve``, ``collision/sweep`` and
   ``cad-app/*``, and ``providers.hook_timeout_s`` for every other hook.

A value over its class entry's ceiling, from any source, is refused with ``settings.limit_out_of_range``. An
override the loader refused, one over its ceiling, one for a hook kind no provider has, or a file that gave no
layer, refuses the call with the finding, before any deadline is picked: it never falls back to the class default
(spec 009 FR-073, owner ruling REFUSE of 2026-12-05). The refusal is a ``SettingsRefused``, a ``ProviderFailure``
that carries the findings, so a call that raises it has sent nothing.

The cancel grace (5 s) and the wait after ``exit`` (2 s) are the protocol's (sections 2 and 8): constants, not
settings. The ``initialize`` timer and the ``shutdown`` reply timer are registry entries.

``Deadlines`` owns the policy and one timer thread on the monotonic clock. The thread only watches the clock: it
runs each expiry's action on a thread of its own, so an action that blocks, on a write to a provider that stopped
reading or on a callback of the caller's, never holds off another timer or a kill (S6). Every wait is bounded. A
connection reads the same clock through ``now()`` to check a deadline itself before a request's first byte, so a
timer whose action runs late can't let an expired request onto the wire. A test may give its own clock, and calls
``wake()`` when it moves it on.

Whoever creates a ``Deadlines`` owns its thread and closes it: the host's ``ManagedProvider`` once its connections are
closed, and a ``Connection`` that was given none at the end of its own close. No scheduler is shared by the process,
so none outlives the host that used it.
"""

from __future__ import annotations

import heapq
import itertools
import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from benchhand_contracts import Finding
from benchhand_contracts.models.provider.protocol_schema import HookKind

from benchhand_core.config import SETTINGS_INVALID_VALUE, SETTINGS_LIMIT_OUT_OF_RANGE, limit_refusals
from benchhand_core.config.limits import LimitEntry, ResolvedLimits
from benchhand_core.config.lines import KeyPath
from benchhand_core.config.load import ConfigLayer
from benchhand_core.config.provider_limits import ENTRIES
from benchhand_core.providers.diagnostics import PROVIDER_TIMEOUT, ProviderFailure
from benchhand_core.record.finding import Severity

log = logging.getLogger("benchhand.providers")

CANCEL_GRACE_SECONDS = 5.0  # protocol section 8: after `$/cancelRequest`, before the group is killed; fixed
EXIT_SECONDS = 2.0  # protocol section 2: the wait after `exit` before the group is killed; fixed

HOOK_ENTRY = ENTRIES["providers.hook_timeout_s"]
LONG_HOOK_ENTRY = ENTRIES["providers.long_hook_timeout_s"]
INITIALIZE_ENTRY = ENTRIES["providers.initialize_timeout_s"]
SHUTDOWN_ENTRY = ENTRIES["providers.shutdown_timeout_s"]
QUEUE_ENTRY = ENTRIES["providers.request_queue_length"]
_TABLE, _KEY = "providers", "timeouts"
TIMEOUTS: KeyPath = (_TABLE, _KEY)
"""Where ``benchhand.toml`` holds the deadline overrides."""
LONG_HOOKS = frozenset({"solver/solve", "collision/sweep"})
LONG_KINDS = frozenset({"cad-app"})
HOOK_KINDS = frozenset(kind.value for kind in HookKind)


def is_long_hook(method: str) -> bool:
    """Whether a hook method, ``<kind>/<id>``, takes the long class deadline (FR-019)."""
    return method in LONG_HOOKS or method.partition("/")[0] in LONG_KINDS


def _class_entry(method: str) -> LimitEntry:
    return LONG_HOOK_ENTRY if is_long_hook(method) else HOOK_ENTRY


DEADLINE_KEY = "deadline_s"
"""The ``detail`` of a ``provider-timeout`` that is a hook's deadline: the seconds it was given."""


def passed_deadline(failure: ProviderFailure | None) -> float | None:
    """The seconds of the hook deadline whose passing ``failure`` is, as the host's timer gives it, else None."""
    if failure is None or failure.diagnostic != PROVIDER_TIMEOUT:
        return None
    seconds = (failure.detail or {}).get(DEADLINE_KEY)
    return float(seconds) if isinstance(seconds, int | float) and not isinstance(seconds, bool) else None


def deadline_advice(provider: str, method: str, seconds: float, operation: str | None = None) -> str:
    """What to do when ``method``, ``<kind>/<id>``, on ``provider`` passed its deadline of ``seconds``: the
    ``benchhand.toml`` key that sets it, as :meth:`DeadlinePolicy.hook_seconds` reads it first, and the most it may
    be. With ``operation``, the request it asked, such as a ``kernel/inspect`` ``wall_thickness``, is named first."""
    key = f"{provider}:{method}"
    what = f"the hook {key}" if operation is None else f"the {operation} request of {key}"
    return (
        f"{what} passed its deadline of {seconds:g} s; to allow longer, set "
        f'[providers.timeouts] "{key}" = <seconds> in benchhand.toml, at most {_class_entry(method).ceiling}'
    )


class SettingsRefused(ProviderFailure):
    """A deadline setting that can't be applied: the call is refused, with nothing sent. ``findings`` are the
    loader's or the resolver's own, which name the file and the key and never quote a value."""

    def __init__(self, findings: Sequence[Finding]) -> None:
        first = findings[0]
        super().__init__(first.code, first.code, "; ".join(finding.message for finding in findings))
        self.findings = tuple(findings)


def _refusal(code: str, message: str) -> Finding:
    return Finding(code=code, severity=Severity.error, message=message, subject="benchhand.toml")


@dataclass(frozen=True)
class DeadlinePolicy:
    """The deadlines of one host: the class defaults, the ``providers.timeouts`` overrides by key, and the
    findings that refuse every deadline. Built by ``from_config``, or ``defaults()`` with no files."""

    hook_s: int = HOOK_ENTRY.default
    long_hook_s: int = LONG_HOOK_ENTRY.default
    initialize_s: int = INITIALIZE_ENTRY.default
    shutdown_s: int = SHUTDOWN_ENTRY.default
    """The wait for a provider's reply to ``shutdown`` and for the requests in flight, at close (FR-022)."""
    request_queue_length: int = QUEUE_ENTRY.default
    """The requests one connection holds in flight and waiting (FR-075)."""
    overrides: Mapping[str, int] = field(default_factory=dict)
    refusals: tuple[Finding, ...] = ()

    def initialize_seconds(self) -> float:
        """The ``initialize`` reply timer (FR-064). Raises ``SettingsRefused`` when a setting is refused."""
        self._refuse_if_bad()
        return float(self.initialize_s)

    def hook_seconds(
        self, provider: str, kind: str, hook_id: str, manifest_timeouts: Mapping[str, int] | None = None
    ) -> float:
        """The deadline of ``<kind>/<hook_id>`` on ``provider``, from the first source that names it (FR-019).
        Raises ``SettingsRefused`` before picking one when a setting is refused or the value is over its class
        ceiling."""
        self._refuse_if_bad()
        method = f"{kind}/{hook_id}"
        for source, value in (
            ("providers.timeouts", self.overrides.get(f"{provider}:{method}")),
            ("providers.timeouts", self.overrides.get(method)),
            ("the provider's manifest timeouts", (manifest_timeouts or {}).get(method)),
        ):
            if value is not None:
                return float(self._within_ceiling(method, value, source))
        return float(self.long_hook_s if is_long_hook(method) else self.hook_s)

    def _refuse_if_bad(self) -> None:
        if self.refusals:
            raise SettingsRefused(self.refusals)

    @staticmethod
    def _within_ceiling(method: str, value: int, source: str) -> int:
        entry = _class_entry(method)
        if not 1 <= value <= entry.ceiling:
            what = f"{source}: a deadline is out of range: it must be 1 to {entry.ceiling} seconds"
            raise SettingsRefused([_refusal(SETTINGS_LIMIT_OUT_OF_RANGE, what)])
        return value

    @classmethod
    def from_config(
        cls, layers: Sequence[ConfigLayer], resolved: ResolvedLimits, unusable: Sequence[Finding] = ()
    ) -> DeadlinePolicy:
        """The policy of the loaded files (``LoadedConfig.layers`` and ``unusable``) and their resolved limits.
        A policy that holds ``refusals`` refuses every deadline: a file that gave no layer may have set an
        override, the loader refused an override or the table that holds it, a class default or the initialize
        timer is out of range, or an override is over its ceiling or names no hook kind."""
        overrides, named = _merged_overrides(layers)
        found = [
            *unusable,
            *limit_refusals(
                layers,
                resolved,
                (
                    HOOK_ENTRY.name,
                    LONG_HOOK_ENTRY.name,
                    INITIALIZE_ENTRY.name,
                    SHUTDOWN_ENTRY.name,
                    QUEUE_ENTRY.name,
                ),
            ),
            *(finding for layer in layers for parts, finding in layer.refusals if _touches_timeouts(parts)),
            *_override_findings(overrides, named),
        ]
        values = resolved.values
        return cls(
            hook_s=values[HOOK_ENTRY.name].value,
            long_hook_s=values[LONG_HOOK_ENTRY.name].value,
            initialize_s=values[INITIALIZE_ENTRY.name].value,
            shutdown_s=values[SHUTDOWN_ENTRY.name].value,
            request_queue_length=values[QUEUE_ENTRY.name].value,
            overrides=overrides,
            refusals=_distinct(found),
        )


def _touches_timeouts(parts: KeyPath) -> bool:
    """Whether the loader's refusal at ``parts`` leaves the overrides unknown: the table, anything below it, or an
    ancestor of it."""
    return TIMEOUTS[: len(parts)] == parts or parts[: len(TIMEOUTS)] == TIMEOUTS


def _distinct(found: Sequence[Finding]) -> tuple[Finding, ...]:
    kept: list[Finding] = []
    for finding in found:
        if not any(finding is other for other in kept):
            kept.append(finding)
    return tuple(kept)


def _merged_overrides(layers: Sequence[ConfigLayer]) -> tuple[dict[str, int], dict[str, ConfigLayer]]:
    """The overrides of every layer, user file first, so a key the project's file sets wins (ADR-0026), and the
    layer each merged key came from."""
    merged: dict[str, int] = {}
    named: dict[str, ConfigLayer] = {}
    for layer in layers:
        table = layer.values.get(_TABLE)
        timeouts = table.get(_KEY) if isinstance(table, dict) else None
        for key, value in (timeouts if isinstance(timeouts, dict) else {}).items():
            if isinstance(key, str) and type(value) is int:
                merged[key] = value
                named[key] = layer
    return merged, named


def _override_findings(overrides: Mapping[str, int], named: Mapping[str, ConfigLayer]) -> list[Finding]:
    """A finding for the overrides that can't apply: over the ceiling of their class, or for a kind that no
    provider has. Each names the file and ``providers.timeouts`` only, never the key or the value."""
    found: list[Finding] = []
    for key, value in overrides.items():
        method = key.rpartition(":")[2]
        if method.partition("/")[0] not in HOOK_KINDS:
            what = "providers.timeouts names a hook kind that no provider has"
            found.append(named[key].finding(SETTINGS_INVALID_VALUE, Severity.error, TIMEOUTS, what))
            continue
        entry = _class_entry(method)
        if not 1 <= value <= entry.ceiling:
            what = f"providers.timeouts is out of range: a deadline must be 1 to {entry.ceiling} seconds"
            found.append(named[key].finding(SETTINGS_LIMIT_OUT_OF_RANGE, Severity.error, TIMEOUTS, what))
    return found


class Timer:
    """One scheduled action, which ``cancel()`` withdraws."""

    def __init__(self, due: float, action: Callable[[], None]) -> None:
        self.due = due
        self._action = action
        self._cancelled = False

    def cancel(self) -> None:
        """Withdraw the action. One that has started already runs on."""
        self._cancelled = True

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def run(self) -> None:
        if self._cancelled:
            return
        try:
            self._action()
        except Exception:
            log.exception("a deadline's action raised")


class Deadlines:
    """The host's deadline policy and its one timer thread. ``schedule()`` runs an action after a number of
    seconds on the monotonic clock, on a thread of its own, so no action holds off another. Its creator closes it."""

    def __init__(
        self, policy: DeadlinePolicy | None = None, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.policy = policy or DeadlinePolicy()
        self._clock = clock
        self._wake = threading.Condition()
        self._queue: list[tuple[float, int, Timer]] = []
        self._counter = itertools.count()
        self._closed = False
        self._thread = threading.Thread(target=self._watch, name="provider-deadlines", daemon=True)
        self._thread.start()

    @property
    def running(self) -> bool:
        """Whether the timer thread is still alive."""
        return self._thread.is_alive()

    def schedule(self, seconds: float, action: Callable[[], None]) -> Timer:
        """Run ``action`` once ``seconds`` have passed, unless the returned timer is cancelled first. The action
        may block: it has a thread of its own."""
        timer = Timer(self._clock() + max(0.0, seconds), action)
        with self._wake:
            if self._closed:
                timer.cancel()
                return timer
            heapq.heappush(self._queue, (timer.due, next(self._counter), timer))
            self._wake.notify()
        return timer

    def now(self) -> float:
        """The time on the clock the timers run on, in seconds."""
        return self._clock()

    def wake(self) -> None:
        """Look at the clock again at once: for a clock that was moved on by hand."""
        with self._wake:
            self._wake.notify()

    def close(self, timeout: float = 2.0) -> None:
        """Stop the thread; no timer fires after this. Waits up to `timeout` seconds, at most 2, for the thread
        to end. Idempotent."""
        with self._wake:
            self._closed = True
            self._queue.clear()
            self._wake.notify()
        if threading.current_thread() is not self._thread:
            self._thread.join(min(timeout, 2.0))

    def _watch(self) -> None:
        while True:
            timer = self._next_due()
            if timer is None:
                return
            self._fire(timer)

    def _next_due(self) -> Timer | None:
        """Wait for the earliest live timer to fall due and take it; None once closed."""
        with self._wake:
            while not self._closed:
                if not self._queue:
                    self._wake.wait()
                    continue
                due, _, timer = self._queue[0]
                if timer.cancelled:
                    heapq.heappop(self._queue)
                    continue
                remaining = due - self._clock()
                if remaining > 0:
                    self._wake.wait(remaining)
                    continue
                heapq.heappop(self._queue)
                return timer
        return None

    @staticmethod
    def _fire(timer: Timer) -> None:
        try:
            threading.Thread(target=timer.run, name="provider-deadline", daemon=True).start()
        except RuntimeError:
            log.exception("no thread for a deadline's action: it runs on the timer thread")
            timer.run()
