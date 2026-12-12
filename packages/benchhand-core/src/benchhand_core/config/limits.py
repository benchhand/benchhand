# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The registry of named limits (spec 009, FR-071 to FR-073; ADR-0024; ADR-0026; research R16).

Every tunable limit is a ``LimitEntry`` that its owner declares in its own module, in a ``LIMITS`` tuple. The
registry loads the owners that ``benchhand_core.config.limit_owners`` lists before its first read. The owner's
generated settings model gives the entry's default and its minimum (ADR-0017); the entry adds
its ceiling and its unit. ``resolve_limits()`` walks the default, the user's file, the project's file and the
``--limit`` values, in that order, each overriding the ones before it within the entry's minimum and ceiling
(ADR-0026, which replaces ADR-0024 decision 5). It gives each limit's value and the source that set it, with a
finding for each value it refused. A finding never copies a refused value."""

from __future__ import annotations

import importlib
import re
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from benchhand_contracts import Finding
from benchhand_contracts.base import ContractModel
from benchhand_contracts.models.config.limits_schema import LimitSource, LimitUnit

from benchhand_core.config.limit_owners import LIMIT_OWNERS
from benchhand_core.config.lines import KeyPath
from benchhand_core.config.load import ConfigLayer
from benchhand_core.record.finding import Severity

RECORD_TABLE = "record"
"""The table whose every key a refusal leaves its limits unknown (``_leaves_unknown``)."""

DEFAULT_CEILING_FACTOR = 16
"""An entry's ceiling is this many times its default unless it states its own (ADR-0024, decision 7)."""
DEPTH_CEILING = 256
"""A nesting depth's ceiling unless it states its own, well under Python's default recursion limit of 1,000
(ADR-0024, decision 7)."""

SETTINGS_LIMIT_OUT_OF_RANGE = "settings.limit_out_of_range"
"""A limit's value above its ceiling or below its minimum, at any layer. A command that reads the limit refuses with
it (``limit_refusals``); the layer below gives only the value a reporter shows."""
SETTINGS_LIMIT_UNKNOWN = "settings.limit_unknown"
"""A ``--limit`` naming no entry."""
# STUB(bhn-ut5o): each consumer still reads its entry's default, so the CLI edge refuses a command whose value in
# force for a limit isn't its default, with this code, until each one reads its resolved value.
SETTINGS_LIMIT_NOT_APPLIED = "settings.limit_not_applied"
"""A limit whose value in force isn't its default, which benchhand can't apply yet. Its message names the limit,
never a value or a path."""

CLI_DISPLAY = "--limit"
"""How a finding names the command line as a source."""

_NAME = re.compile(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")
"""``<table>.<field>``, the limit's place in ``benchhand.toml``."""


class DuplicateLimitError(ValueError):
    """A name that two declared entries share."""


class LimitRegistryError(RuntimeError):
    """A registry read made on the thread that is importing the owners, before they are all collected."""


@dataclass(frozen=True)
class LimitEntry:
    """One registered limit (FR-071). ``settings`` is the owner's generated settings model; its field named by
    the part of ``name`` after the dot gives the default and the minimum. ``stated_ceiling`` is set only where
    the owner gives a ceiling other than the derived one, with its reason beside the entry."""

    name: str
    owner: str
    settings: type[ContractModel]
    unit: LimitUnit
    stated_ceiling: int | None = None

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError(f"limit name {self.name!r} isn't <table>.<field>")
        field_name = self.key_path[1]
        if field_name not in self.settings.model_fields:
            raise ValueError(f"limit {self.name}: {self.settings.__name__} has no field {field_name}")
        if not self.minimum <= self.default <= self.ceiling:
            raise ValueError(f"limit {self.name}: needs minimum <= default <= ceiling")

    @property
    def key_path(self) -> tuple[str, str]:
        """The limit's table and field in ``benchhand.toml``."""
        table, _, field_name = self.name.partition(".")
        return table, field_name

    @property
    def default(self) -> int:
        """The default of the owner's generated field."""
        value = self.settings.model_fields[self.key_path[1]].default
        if type(value) is not int:
            raise ValueError(f"limit {self.name}: the settings field's default isn't an integer")
        return value

    @property
    def minimum(self) -> int:
        """The lower bound of the owner's generated field, from its contract (ADR-0017)."""
        for bound in self.settings.model_fields[self.key_path[1]].metadata:
            # pydantic keeps Field(ge=...) and Field(gt=...) as annotated_types' Ge and Gt.
            ge, gt = getattr(bound, "ge", None), getattr(bound, "gt", None)
            if type(ge) is int:
                return ge
            if type(gt) is int:
                return gt + 1
        raise ValueError(f"limit {self.name}: the settings field has no integer minimum in its contract")

    @property
    def ceiling(self) -> int:
        """The stated ceiling, else ``DEPTH_CEILING`` for a depth and ``DEFAULT_CEILING_FACTOR`` times the
        default for any other limit. Read on each use, so a change to either constant moves every derived
        ceiling."""
        if self.stated_ceiling is not None:
            return self.stated_ceiling
        if self.unit is LimitUnit.levels:
            return DEPTH_CEILING
        return self.default * DEFAULT_CEILING_FACTOR

    def allows(self, value: int) -> bool:
        return self.minimum <= value <= self.ceiling


@dataclass(frozen=True)
class LimitValue:
    """A limit's value for one command, and the source that set it (FR-072). ``file`` names the file for the
    ``user`` and ``project`` sources, as a finding shows it (FR-065)."""

    name: str
    value: int
    source: LimitSource
    file: str | None = None


@dataclass(frozen=True)
class ResolvedLimits:
    """Each registered limit's value by name, and a finding for each value refused."""

    values: Mapping[str, LimitValue]
    findings: tuple[Finding, ...]
    by_limit: Mapping[str, tuple[Finding, ...]] = field(default_factory=dict)
    """The findings of ``findings`` about each registered limit, by its name, so a consumer can tell a refused
    value of one limit by name, never by a finding's text."""


class LimitRegistry:
    """The limits its owners declare, by name. Each owner module exports ``LIMITS``, a tuple of ``LimitEntry``,
    and registers nothing when it is imported.

    The first read imports the ``owners`` with no lock held, collects every ``LIMITS`` and checks them, then
    publishes them all at once under the lock. A failed import, a missing or malformed ``LIMITS`` or a name
    declared twice makes the read raise and publishes nothing, so the next read starts again from a clean state.
    A reader therefore sees every owner's entries or an exception, never part of them. An owner that reads the
    registry during its own import, on the collecting thread, gets ``LimitRegistryError`` and nothing is published.

    Tests build a registry over owners of their own; the module's ``REGISTRY`` is built over ``LIMIT_OWNERS``."""

    def __init__(self, owners: Sequence[str] = ()) -> None:
        self._owners = tuple(owners)
        self._entries: Mapping[str, LimitEntry] | None = None
        self._lock = threading.Lock()
        self._local = threading.local()

    def entries(self) -> tuple[LimitEntry, ...]:
        """Every entry, sorted by name, once the owners' entries are published."""
        published = self._published()
        return tuple(published[name] for name in sorted(published))

    def key_paths(self) -> frozenset[KeyPath]:
        """Each entry's place in ``benchhand.toml``, for the loader's minimum rule (``load_config``)."""
        return frozenset(entry.key_path for entry in self.entries())

    def _published(self) -> Mapping[str, LimitEntry]:
        published = self._entries
        if published is not None:
            return published
        if getattr(self._local, "collecting", False):
            raise LimitRegistryError("the limit registry was read while its owners were being imported")
        self._local.collecting = True
        try:
            collected = _collect(self._owners)
        finally:
            self._local.collecting = False
        with self._lock:
            if self._entries is None:
                self._entries = collected
            return self._entries


def _collect(owners: Sequence[str]) -> Mapping[str, LimitEntry]:
    """Every owner's ``LIMITS`` by name, importing each owner. Raises, with nothing kept, on a failed import, a
    missing or malformed ``LIMITS``, or a name declared twice."""
    declared: list[LimitEntry] = []
    for owner in owners:
        limits = getattr(importlib.import_module(owner), "LIMITS", None)
        if (
            not isinstance(limits, tuple)
            or not limits
            or not all(isinstance(entry, LimitEntry) for entry in limits)
        ):
            raise TypeError(f"limit owner {owner} doesn't export LIMITS, a non-empty tuple of LimitEntry")
        declared.extend(limits)
    names = [entry.name for entry in declared]
    taken = sorted({name for name in names if names.count(name) > 1})
    if taken:
        raise DuplicateLimitError(f"limit declared twice: {', '.join(taken)}")
    return MappingProxyType({entry.name: entry for entry in declared})


REGISTRY = LimitRegistry(LIMIT_OWNERS)
"""The one registry of every tunable limit, built over the owners ``LIMIT_OWNERS`` lists."""


def resolve_limits(
    layers: Sequence[ConfigLayer],
    cli: Mapping[str, int] | None = None,
    *,
    registry: LimitRegistry = REGISTRY,
) -> ResolvedLimits:
    """Each registered limit's value from its default, the user's file, the project's file and ``cli``, the
    ``--limit`` values by name (FR-072). ``layers`` are ``LoadedConfig.layers``, each already checked against
    its contract. A value out of range is refused with a finding, and the layer below gives the value a reporter
    shows; a command that reads the limit refuses through ``limit_refusals`` (FR-073)."""
    cli = dict(cli or {})
    user = [layer for layer in layers if not layer.in_project]
    project = [layer for layer in layers if layer.in_project]
    values: dict[str, LimitValue] = {}
    findings: list[Finding] = []
    by_limit: dict[str, tuple[Finding, ...]] = {}
    entries = registry.entries()
    for entry in entries:
        walk = _Walk(entry)
        walk.files(user, LimitSource.user)
        walk.files(project, LimitSource.project)
        if entry.name in cli:
            walk.cli(cli[entry.name])
        values[entry.name] = walk.current
        findings.extend(walk.findings)
        by_limit[entry.name] = tuple(walk.findings)
    known = {entry.name for entry in entries}
    findings.extend(_unknown(name) for name in cli if name not in known)
    return ResolvedLimits(values=values, findings=tuple(findings), by_limit=by_limit)


class _Walk:
    """One entry's value as each layer is applied over the ones below it."""

    def __init__(self, entry: LimitEntry) -> None:
        self.entry = entry
        self.current = LimitValue(entry.name, entry.default, LimitSource.default)
        self.findings: list[Finding] = []

    def files(self, layers: Iterable[ConfigLayer], source: LimitSource) -> None:
        for layer in layers:
            value = _value_at(layer.values, self.entry.key_path)
            if type(value) is not int:
                continue
            if not self.entry.allows(value):
                self.findings.append(
                    layer.finding(
                        SETTINGS_LIMIT_OUT_OF_RANGE, Severity.error, self.entry.key_path, self._range()
                    )
                )
            else:
                self.current = LimitValue(self.entry.name, value, source, layer.display)

    def cli(self, value: int) -> None:
        if self.entry.allows(value):
            self.current = LimitValue(self.entry.name, value, LimitSource.cli)
            return
        self.findings.append(
            Finding(
                code=SETTINGS_LIMIT_OUT_OF_RANGE,
                severity=Severity.error,
                message=f"{CLI_DISPLAY}: {self._range()}",
                subject=CLI_DISPLAY,
            )
        )

    def _range(self) -> str:
        entry = self.entry
        return f"{entry.name} is out of range: it must be {entry.minimum} to {entry.ceiling} {entry.unit}"


def _unknown(name: str) -> Finding:
    shown = name if _NAME.fullmatch(name) else "the name given"
    return Finding(
        code=SETTINGS_LIMIT_UNKNOWN,
        severity=Severity.error,
        message=f"{CLI_DISPLAY}: {shown} is not a limit",
        subject=CLI_DISPLAY,
    )


def _value_at(values: Mapping[str, Any], key_path: tuple[str, str]) -> Any:
    table = values.get(key_path[0])
    return table.get(key_path[1]) if isinstance(table, dict) else None


def limit_refusals(
    layers: Iterable[ConfigLayer],
    resolved: ResolvedLimits,
    reads: Iterable[str],
    *,
    registry: LimitRegistry = REGISTRY,
) -> tuple[Finding, ...]:
    """The one rule for a registered limit that a file which was read sets to a value that can't be applied, for
    every reader alike: today the CLI edge, which reads every limit (spec 009, FR-073, owner ruling REFUSE of
    2026-12-05). ``reads`` names the limits the reader reads. Each refusal is the loader's or the resolver's own finding, which names the file and the key and
    never quotes the value:

    - a value or key the loader refused at the limit or below it, at the table or document that holds it, or
      anywhere in the ``[record]`` table for a limit of that table, quoted, wrong-typed, malformed or misspelt
      (PR #184 review r3), from ``ConfigLayer.refusals`` (``_leaves_unknown``);
    - a value the resolver refused as out of the limit's range, from ``ResolvedLimits.by_limit``.

    Each is matched by its key path or limit name, never by a finding's text. A reader that gets a finding refuses; only a reporter, ``doctor``,
    goes on. A file that exists and gave no layer is the reader's own check (``LoadedConfig.unusable``)."""
    names = frozenset(reads)
    entries = [entry for entry in registry.entries() if entry.name in names]
    pruned = [
        finding
        for layer in layers
        for parts, finding in layer.refusals
        if any(_leaves_unknown(parts, entry.key_path) for entry in entries)
    ]
    out_of_range = [
        finding
        for entry in entries
        for finding in resolved.by_limit.get(entry.name, ())
        if finding.severity is Severity.error
    ]
    return (*pruned, *out_of_range)


def _leaves_unknown(parts: KeyPath, key_path: tuple[str, str]) -> bool:
    """Whether the loader's refusal of the value or key at ``parts`` leaves the limit at ``key_path`` unknown
    (spec 009, FR-063, FR-073; PR #184 review r3; PR #210 review r1). It does when ``parts`` is

    - the limit itself, or anything below it;
    - an ancestor of the limit: the table that holds it, or the whole document;
    - anything in the ``[record]`` table when the limit is one of its own, since a key of it that the contract
      doesn't declare may be a bound spelt wrong.

    Another table's refusal is the limit's only when it is at the limit's own path. A key there that is no limit,
    such as a misspelt ``providers.manifests``, or the ``providers.timeouts`` overrides, leaves every limit known,
    however it is malformed; the loader's finding reports it and the command runs."""
    if key_path[: len(parts)] == parts or parts[: len(key_path)] == key_path:
        return True
    return key_path[0] == RECORD_TABLE and parts[:1] == key_path[:1]
