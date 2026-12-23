# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What the breaking-change check reports (``BreakingChange``, ``ContractReport``), the ``Scope`` that resolves
``$ref``s, and the version rule that decides whether a report is allowed."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .breaking_schema import MAX_REF_DEPTH, _pointer_target, _ref_target


@dataclass(frozen=True)
class BreakingChange:
    pointer: str
    """JSON pointer into the schema where the change is."""
    rule: str
    detail: str


@dataclass(frozen=True)
class ContractReport:
    rel_path: str
    old_version: str | None
    new_version: str | None
    changes: tuple[BreakingChange, ...]
    equivalent: bool = False
    """The change is proven to accept the same instances: at most annotations, the order of a ``required``
    list, or an equivalent ``$ref`` alias differ (``_equivalent``)."""

    @property
    def allowed(self) -> bool:
        """No breaking change, or an ``x-version`` bump that announces them (``_announces_break``)."""
        if not self.changes:
            return True
        return _announces_break(self.old_version, self.new_version)


class GitError(Exception):
    """git failed while reading the release tag."""


@dataclass(frozen=True)
class Scope:
    """The new contracts and the path of the one being walked, for resolving ``$ref``s."""

    contracts: dict[str, Any]
    rel_path: str
    base: dict[str, Any] = field(default_factory=dict)
    """The contracts at the base, to tell whether the target of an alias changed (``_alias_targets_unchanged``)."""

    def resolve(self, schema: Any) -> tuple[Any, Scope]:
        """Follow ``$ref``s from ``schema`` to a schema that has none, or that can't be resolved.

        The target alone is a superset of a ``$ref`` with sibling keywords, which is what the disjointness
        proof needs.
        """
        scope = self
        for _ in range(MAX_REF_DEPTH):
            if not (isinstance(schema, dict) and isinstance(schema.get("$ref"), str)):
                break
            target_path, fragment = _ref_target(scope.rel_path, schema["$ref"])
            target = _pointer_target(scope.contracts.get(target_path), fragment)
            if target is None:
                break
            schema, scope = target, Scope(scope.contracts, target_path, scope.base)
        return schema, scope


_NO_SCOPE = Scope({}, "")


def _announces_break(old: str | None, new: str | None) -> bool:
    """Whether going from ``old`` to ``new`` announces a breaking change: a higher major, or, while both are
    0.x, a higher minor (semver §4; ADR-0026, cut 13). A missing version is below every version."""
    old_major, old_minor = _major_minor(old)
    new_major, new_minor = _major_minor(new)
    if new_major != old_major:
        return new_major > old_major
    return new_major == 0 and new_minor > old_minor


def _major_minor(version: str | None) -> tuple[int, int]:
    if not version:
        return -1, -1
    major, _, rest = version.partition(".")
    return int(major), int(rest.split(".", 1)[0])
