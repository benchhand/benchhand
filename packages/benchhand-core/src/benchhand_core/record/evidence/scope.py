# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The service-class table and the scope judgement over it (IR-049; spec 007, FR-032 and FR-033).

The table is package data, data/service-scope.yaml, checked against contracts/record/service-scope.tsp
(Records.ServiceScope.ServiceScopeTable) each time it loads, and loaded once per process. It ports the
prototype's SERVICE_POLICY and `in_release_scope` (skills/cad-record/scripts/evidence.py at release.toml
reference_commit 412b5d9, lines 150-175 and 518-528). Every consumer takes its class list and dispositions
from here and keeps none of its own.

A table that does not read, breaks its contract, lacks one of the mandatory prefixes `requirement.` and `policy.`,
or names other classes than the record's service classes without `unknown` is refused with a named finding, never
an exception. Its text is fixed and quotes nothing of the table. A refused table gives no scope answer: it has no
classes, so every class reads as unknown and every obligation stays in scope. The refusal can only demand more, and
the finding names it.

The loaded table stays private to this module. `shipped()` hands out a detached copy, so no caller can change a
later answer. Each use tells the packaged-read observer the table's file and the sha256 of the bytes it was parsed
from, kept with the cached table, so a tool reports the bytes it judged by without reading the file again
(spec 007, FR-045).

Stated limit (bhn-dwdc): the shipped table is trusted as part of the installed package. A table that is corrupted
but still schema-valid can drop a class's families, and so take obligations out of scope, as long as it keeps every
key and both mandatory prefixes. It is not checked against a release digest. That check is bhn-dwdc, and production
wiring waits on it. Under the single-user model (spec 003 FR-063), changing installed package files is out of scope.
"""

from __future__ import annotations

import functools
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

from benchhand_contracts.models.record.common_schema import Obligation, ServiceClass
from benchhand_contracts.models.record.service_scope_schema import (
    ServiceClassPolicy,
    ServiceScopeTable,
)
from pydantic import ValidationError

from benchhand_core.record import contracts
from benchhand_core.record.finding import Finding, error
from benchhand_core.record.formats import FormatError, parse_yaml
from benchhand_core.storage.observed import note_packaged

__all__ = [
    "CONTRACT",
    "MANDATORY_PREFIXES",
    "REFUSAL",
    "TABLE_PATH",
    "TABLE_REFUSED",
    "ScopeTable",
    "in_scope",
    "policy",
    "read_table",
    "service_classes",
    "shipped",
    "table_resource",
]

CONTRACT = "service-scope"
TABLE_FILE = "service-scope.yaml"
# the path a refusal names: the table is package data, not a record file
TABLE_PATH = f"benchhand_core/record/evidence/data/{TABLE_FILE}"
TABLE_REFUSED = "evidence.scope_table_refused"
# the refusal's one text: fixed, so it quotes nothing of the table (FR-032)
REFUSAL = (
    "the shipped service-class table is malformed or unreadable, so it gives no scope answer and every obligation "
    "stays in scope"
)
# the families every class must resolve, which a table must name (FR-032)
MANDATORY_PREFIXES = ("requirement.", "policy.")

# the record's service classes in the contract's ascending order, every one but unknown (FR-032, FR-048)
_ORDER = tuple(member.value for member in ServiceClass if member is not ServiceClass.unknown)
# the record's service classes a table must key, exactly: every one but unknown (FR-032)
_CLASSES = frozenset(_ORDER)


@dataclass(frozen=True)
class ScopeTable:
    """A read service-class table: `table` when it was accepted, else None and the findings that refuse it."""

    table: ServiceScopeTable | None
    findings: tuple[Finding, ...] = ()
    # the file the table was read from and the sha256 of the bytes parsed, None for a table not read from a file
    source: tuple[Path, str] | None = field(default=None, compare=False)

    @property
    def classes(self) -> tuple[str, ...]:
        """The service classes the table keys, in its order; none for a refused table."""
        if self.table is None:
            return ()
        return tuple(_value(key) for key in self.table.classes)

    def policy(self, service_class: str | None) -> ServiceClassPolicy | None:
        """A copy of the policy of `service_class`; None for an unknown or absent class or a refused table."""
        if self.table is None or service_class not in _CLASSES:
            return None
        found = self.table.classes.get(ServiceClass(service_class))
        return None if found is None else found.model_copy(deep=True)

    def snapshot(self) -> ScopeTable:
        """A copy that shares nothing mutable with this table, its findings included."""
        table = None if self.table is None else self.table.model_copy(deep=True)
        return ScopeTable(table, tuple(finding.model_copy(deep=True) for finding in self.findings))

    def in_scope(self, family: str, level: str, service_class: str | None) -> bool:
        """Whether a release of `service_class` must resolve an obligation of `family` at `level`
        (evidence.py:518-528)."""
        always = MANDATORY_PREFIXES + (tuple(self.table.always_in_scope) if self.table is not None else ())
        if family.startswith(always):
            return True
        found = self.policy(service_class)
        if found is None or found.families == "all":
            return True
        return family.startswith(tuple(found.families)) and level in {_value(lv) for lv in found.levels}


def class_rank(service_class: str | None) -> int:
    """The place of `service_class` in the contract's ascending order of service classes, -1 for an unknown or
    absent class (FR-048)."""
    return _ORDER.index(service_class) if service_class in _CLASSES else -1


def _value(member: Enum | str) -> str:
    return member.value if isinstance(member, Enum) else member


def _refused(pointer: str | None = None) -> ScopeTable:
    return ScopeTable(None, (error(TABLE_REFUSED, TABLE_PATH, REFUSAL, pointer=pointer),))


def _keeps_classes(table: ServiceScopeTable) -> bool:
    return {_value(key) for key in table.classes} == _CLASSES


def _keeps_mandatory(table: ServiceScopeTable) -> bool:
    return set(MANDATORY_PREFIXES) <= set(table.always_in_scope)


def read_table(raw: bytes) -> ScopeTable:
    """The service-class table in `raw`, or a refusal with a named finding (FR-026): never an exception. It is
    parsed under the record reader's YAML bounds, so an alias that holds itself is refused before the schema walk."""
    try:
        data: Any = parse_yaml(raw.decode("utf-8"))
    except (UnicodeDecodeError, FormatError):
        return _refused()
    found = contracts.violations(CONTRACT, data)
    if found:
        # json_pointer writes a lone surrogate in a key as U+FFFD, so the pointer is I-JSON text
        return _refused(found[0].pointer or None)
    try:
        table = ServiceScopeTable.model_validate(data)
    except ValidationError:
        return _refused()
    if not _keeps_mandatory(table):
        return _refused("/always_in_scope")
    return ScopeTable(table) if _keeps_classes(table) else _refused("/classes")


def table_resource() -> Traversable:
    """The shipped table's file in the installed package, which a tool reports as its input (FR-045)."""
    return files("benchhand_core.record.evidence") / "data" / TABLE_FILE


@functools.cache
def _loaded() -> ScopeTable:
    """The shipped table, read and checked once per process, with the sha256 of the bytes it was parsed from;
    never handed out."""
    resource = table_resource()
    try:
        raw = resource.read_bytes()
    except OSError:
        return _refused()
    return replace(read_table(raw), source=(Path(str(resource)), hashlib.sha256(raw).hexdigest()))


def _table() -> ScopeTable:
    """The loaded table, its read told to the packaged-read observer on each use (FR-045): one read and one digest
    a process, the digest of the bytes the table was parsed from."""
    table = _loaded()
    if table.source is not None:
        note_packaged(*table.source)
    return table


def shipped() -> ScopeTable:
    """A detached copy of the shipped table, with its findings."""
    return _table().snapshot()


def service_classes() -> tuple[str, ...]:
    """The service classes of the shipped table: every consumer's class list (FR-033)."""
    return _table().classes


def policy(service_class: str | None) -> ServiceClassPolicy | None:
    """A copy of the shipped table's policy of `service_class`; None for an unknown or absent class."""
    return _table().policy(service_class)


def in_scope(obligation: Obligation | Mapping[str, Any], service_class: str | None) -> bool:
    """Whether a release of `service_class` must resolve `obligation` (the model or its schema form), by the
    shipped table. The requirement. and policy. families are always in scope; an unknown or absent class, or a
    refused table, keeps every obligation in scope (FR-032, FR-033)."""
    if isinstance(obligation, Obligation):
        family, level = obligation.family, _value(obligation.level)
    else:
        family, level = str(obligation["family"]), _value(obligation["level"])
    return _table().in_scope(family, level, service_class)
