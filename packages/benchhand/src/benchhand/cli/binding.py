# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The settings a binding publishes (spec 009, FR-072, FR-073; spec 014, FR-038, FR-040, FR-056; bead bhn-04j49).

A run that starts on a project, and any command, resolves the limits of the user's file, the project's file and
``--limit`` once at start. A server that starts with no project reads a project's settings when it binds, through
``project.open`` or the root discovery, and keeps them as the binding's one snapshot (``ProjectLimits.read``): the
loaded configuration, the limits with the run's ``--limit`` values on top, and the loader's findings and file reads.
The chain, the job service, the provider host and the request bound of that project all read this one snapshot, and
an edit of the file after the bind changes none of them.

A candidate whose file gave no layer, or sets a limit to a value that can't be applied, is refused before anything
binds, with the loader's or the resolver's own findings, and nothing is held: the session stays unbound and a fixed
file binds on the next try (FR-040). A warning, such as ``settings.retired_key``, binds and stays among the
snapshot's findings, which ``env.doctor`` reports.

Two checks join the values of the snapshot to the start's (FR-040): ``server.max_request_bytes`` never rises above
its start value, as the transport reads at most that, and the request bound stays at least the chain's argument
bound plus the margin of FR-038. A project value that fails that cross-check is ignored for that limit alone, with a
``settings.limit_out_of_range`` warning, and the binding goes ahead."""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable, Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path

from benchhand_contracts import Finding
from benchhand_contracts.models.common.finding_schema import Severity
from benchhand_contracts.models.config.benchhand_schema import BenchhandConfig
from benchhand_core.config import SETTINGS_LIMIT_OUT_OF_RANGE
from benchhand_core.config.in_force import SettingsInForce
from benchhand_core.config.limits import REGISTRY, LimitValue, ResolvedLimits, limit_refusals, resolve_limits
from benchhand_core.config.load import CONFIG_FILE, ConfigPaths, LoadedConfig, load_config
from benchhand_core.middleware import LimitsRefused

log = logging.getLogger("benchhand.server")

REQUEST_BOUND = "server.max_request_bytes"
ARGUMENT_BOUND = "chain.max_arguments_bytes"
REQUEST_MARGIN_BYTES = 64 * 1024
"""How much the request bound exceeds the chain's argument bound at least, so that arguments between the two get the
chain's audited refusal (spec 014, FR-038)."""


@dataclass(frozen=True)
class Bound:
    """One binding's snapshot: the settings in force for its calls and the configuration they were loaded from."""

    settings: SettingsInForce
    loaded: LoadedConfig[BenchhandConfig]
    ignored: tuple[Finding, ...] = ()
    """The warnings of the project values the cross-check ignored, which the binding went ahead without."""

    @property
    def limits(self) -> ResolvedLimits:
        return self.settings.limits


@dataclass(frozen=True)
class _Admitted:
    """The snapshot one call was admitted under (``ProjectLimits.admitted``): its project and that project's settings,
    or the refusal of settings that can't be known."""

    limits: ProjectLimits
    root: Path | None
    found: Bound | LimitsRefused


_ADMITTED: ContextVar[_Admitted | None] = ContextVar("benchhand_admitted_limits", default=None)


class ProjectLimits:
    """The binding snapshot of each project a run's calls are on (``ChainSlots.limits_for``). ``start`` is the run's
    own, for no project and the start's; every other project's is read once, at its bind, and held."""

    def __init__(
        self,
        start: LoadedConfig[BenchhandConfig],
        limits: ResolvedLimits,
        start_root: Path | None,
        paths: ConfigPaths,
        cli: Mapping[str, int] | None,
    ) -> None:
        self.start = Bound(SettingsInForce(limits), start)
        self._start_root = start_root
        self._paths = paths
        self.cli = dict(cli or {})
        """The ``--limit`` values of the run, by name."""
        self._lock = threading.Lock()
        self._held: dict[Path, Bound] = {}
        self._published: set[Path] = set()
        """The roots whose ignored values were logged, once their binding was published."""
        self.discovery_refusal: Callable[[], tuple[Finding, ...]] = tuple
        """The findings of the root discovery's latest refusal while the session is unbound, or none."""

    def __call__(self, root: Path | None) -> SettingsInForce:
        """The settings in force for a call on ``root``; raises ``LimitsRefused`` when they can't be known."""
        return self.bound(root).settings

    def read(self, root: Path) -> tuple[tuple[Finding, ...], Callable[[], None] | None]:
        """Read ``root``'s settings as the snapshot of its binding: the findings that refuse it, with nothing to hold,
        or none, with the function that holds the snapshot. The caller runs it once its binding is the one that
        won, so a read that lost the bind never replaces what the winner holds. The start's project is never read
        again."""
        if root == self._start_root:
            return (), None
        found = self._read(root)
        if isinstance(found, tuple):
            return found, None
        return (), lambda: self._hold(root, found)

    def _hold(self, root: Path, found: Bound) -> None:
        with self._lock:
            self._held[root] = found

    def published(self, root: Path | None) -> None:
        """Log, once, each project value the snapshot of ``root``, the binding now published, ignored: the stderr line
        of a value the binding went ahead without. A candidate that never bound, such as one whose open was refused
        after its settings were read, logs nothing."""
        with self._lock:
            held = None if root is None or root in self._published else self._held.get(root)
            if held is None or root is None:
                return
            self._published.add(root)
        for finding in held.ignored:
            log.warning("%s: %s", finding.code, finding.message)

    def ignored_of(self, root: Path) -> tuple[Finding, ...]:
        """The warnings of the project values the snapshot held for ``root`` ignored, or none."""
        with self._lock:
            held = self._held.get(root)
        return () if held is None else held.ignored

    def bound(self, root: Path | None) -> Bound:
        """The snapshot of ``root``: the one the call was admitted under (``admitted``), the start's, the one its bind
        held or, for a binding made without one, read now and held. Raises ``LimitsRefused`` when that read is
        refused, holding nothing, so a fixed file is read by the next call."""
        admitted = _ADMITTED.get()
        if admitted is not None and admitted.limits is self and admitted.root == root:
            if isinstance(admitted.found, LimitsRefused):
                raise LimitsRefused(admitted.found.findings)
            return admitted.found
        return self._bound(root)

    @contextlib.contextmanager
    def admitted(self, root: Path | None) -> Iterator[Bound | LimitsRefused]:
        """Read the snapshot of ``root`` once, as one call is admitted on it, and give it to every read of ``root``'s
        settings in the block, so the call's chain, ``env.doctor`` and its tool read one snapshot throughout (spec
        014, FR-040). Only the block's context holds it."""
        try:
            found: Bound | LimitsRefused = self._bound(root)
        except LimitsRefused as refused:
            found = refused
        token = _ADMITTED.set(_Admitted(self, root, found))
        try:
            yield found
        finally:
            _ADMITTED.reset(token)

    def _bound(self, root: Path | None) -> Bound:
        if root is None:
            return self._unbound()
        if root == self._start_root:
            return self.start
        with self._lock:
            held = self._held.get(root)
        if held is not None:
            return held
        found = self._read(root)
        if isinstance(found, tuple):
            raise LimitsRefused(found)
        with self._lock:
            return self._held.setdefault(root, found)

    def _unbound(self) -> Bound:
        """The snapshot of a call with no project bound: the start's, with the latest refusal of the root discovery
        among its findings, so ``env.doctor`` doesn't report a clean configuration for a root whose file the
        discovery refused (spec 014, FR-040)."""
        refused = self.discovery_refusal()
        if not refused:
            return self.start
        findings = (*self.start.loaded.findings, *refused)
        return replace(self.start, settings=replace(self.start.settings, findings=findings))

    def request_bound(self, root: Path | None) -> int:
        """The request bound the transport reads the next request under while ``root`` is bound: the snapshot's,
        never above the start's (FR-040). A project whose settings can't be known has the start's: its calls are
        refused by the chain."""
        start = self.start.limits.values[REQUEST_BOUND].value
        try:
            held = self.bound(root).limits.values[REQUEST_BOUND].value
        except LimitsRefused:
            return start
        return min(start, held)

    def load(self, root: Path) -> LoadedConfig[BenchhandConfig]:
        """A load of ``root``'s file with the user's, as the snapshot of its binding loads it: the files a host made
        from that snapshot read, at the paths it read them."""
        paths = replace(self._paths, project_file=root / CONFIG_FILE)
        return load_config(paths, limit_paths=REGISTRY.key_paths())

    def _read(self, root: Path) -> Bound | tuple[Finding, ...]:
        """The snapshot of ``root``'s file with the user's and ``--limit``'s, or the findings that refuse it."""
        loaded = self.load(root)
        resolved = resolve_limits(loaded.layers, self.cli)
        refusals = (*loaded.unusable[:1], *limit_refusals(loaded.layers, resolved, resolved.values))
        if refusals:
            return refusals
        checked, ignored = cross_checked(loaded, resolved, self.start.limits)
        findings = (*loaded.findings, *ignored)
        return Bound(SettingsInForce(checked, findings=findings, reads=loaded.reads), loaded, ignored)


def cross_checked(
    loaded: LoadedConfig[BenchhandConfig], resolved: ResolvedLimits, start: ResolvedLimits
) -> tuple[ResolvedLimits, tuple[Finding, ...]]:
    """``resolved`` with the request bound at most the start's and at least the argument bound plus the margin
    (FR-038, FR-040), and a warning for each project value the cross-check ignored. The pair is checked again after
    each value falls back to the start's, the request bound first: a project that raised the argument bound and
    lowered the request bound has both ignored when the start's request bound alone can't carry its argument bound."""
    values = dict(resolved.values)
    if values[REQUEST_BOUND].value > start.values[REQUEST_BOUND].value:
        values[REQUEST_BOUND] = start.values[REQUEST_BOUND]
    found: list[Finding] = []
    for name in (REQUEST_BOUND, ARGUMENT_BOUND):
        if _consistent(values):
            break
        if values[name] == start.values[name]:
            continue  # the start's own value: nothing the bind set to ignore
        found.extend(_ignored(loaded, values[name]))
        values[name] = start.values[name]
    return replace(resolved, values=values), tuple(found)


def _consistent(values: Mapping[str, LimitValue]) -> bool:
    """Whether the request bound leaves the margin of FR-038 over the argument bound."""
    return values[REQUEST_BOUND].value >= values[ARGUMENT_BOUND].value + REQUEST_MARGIN_BYTES


def _ignored(loaded: LoadedConfig[BenchhandConfig], value: LimitValue) -> tuple[Finding, ...]:
    """The warning that the project's ``value`` fails the request bound's cross-check and is ignored, at its key in
    the file that set it; none when no project layer set it, as for a ``--limit`` value."""
    entry = next(each for each in REGISTRY.entries() if each.name == value.name)
    layer = next((each for each in loaded.layers if each.in_project and each.display == value.file), None)
    if layer is None:
        return ()
    what = (
        f"must leave {REQUEST_BOUND} at least {REQUEST_MARGIN_BYTES} bytes over {ARGUMENT_BOUND}, "
        f"so the value is ignored and the start's is used"
    )
    return (layer.finding(SETTINGS_LIMIT_OUT_OF_RANGE, Severity.warning, entry.key_path, what),)
