# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The flow engine's bounds (spec 001, FR-063; research R18, R19; ADR-0024).

A flow, policy or contribution file over the fixed text-read cap, or nested deeper than the fixed YAML depth, is
refused with one `flow.load.limit_exceeded` finding that names the bound, before it is parsed. Both are the record
store's constants, `MAX_TEXT_BYTES` and `MAX_YAML_DEPTH` (ADR-0026). One with an alias to a collection is
refused with one `flow.load.alias_not_allowed` finding, since a shallow file of such aliases can expand without
bound, or cycle, when it is built. `file_bound` is the check each loader runs on the bytes it was given. One load
reports at most its issue bound, then one `flow.load.too_many_issues` finding with the count of the rest
(`capped`). A finding's excerpt is cut to its character bound around the column (`bounded_excerpt`).

No finding quotes the file's text: each message names the bound and its value only.
"""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
from types import MappingProxyType

import yaml
from benchhand_contracts.models.config.benchhand_schema import FlowSettings
from benchhand_contracts.models.config.limits_schema import LimitUnit

from benchhand_core.config.limits import LimitEntry, ResolvedLimits
from benchhand_core.flow.definition import LoadIssue
from benchhand_core.flow.findings import (
    ALIAS_NOT_ALLOWED,
    LIMIT_EXCEEDED,
    TOO_MANY_ISSUES,
)
from benchhand_core.record.formats import MAX_TEXT_BYTES, MAX_YAML_DEPTH

OWNER = "001"

LIMITS: tuple[LimitEntry, ...] = (
    LimitEntry("flow.max_issues", OWNER, FlowSettings, LimitUnit.entries),
    LimitEntry("flow.excerpt_max_chars", OWNER, FlowSettings, LimitUnit.chars),
    LimitEntry("flow.escalate_after_attempts", OWNER, FlowSettings, LimitUnit.attempts),
    LimitEntry("flow.max_view_packets", OWNER, FlowSettings, LimitUnit.entries),
)
"""Research R19's entries that stay settings, in its order. Each default and minimum comes from the `flow` table's
generated field, and each ceiling is derived (ADR-0024, decision 7). Each layer overrides the ones below it within
that range (ADR-0026). The file-size and YAML-depth bounds are fixed (security cut S23)."""

ENTRIES = MappingProxyType({entry.name: entry for entry in LIMITS})
"""Each entry by its name."""
_BY_FIELD = MappingProxyType({entry.key_path[1]: entry for entry in LIMITS})
"""Each entry by its field in the `flow` table, a field of `FlowLimits`."""


@dataclass(frozen=True)
class FlowLimits:
    """FR-063's issue bound, FR-064's excerpt bound, FR-070's escalation bound and FR-067's packet bound. Each value
    is an estimate that a project and the CLI tune, up to its ceiling (ADR-0024, ADR-0026). A field is the limit
    `flow.<field>`."""

    max_issues: int = ENTRIES["flow.max_issues"].default
    escalate_after_attempts: int = ENTRIES["flow.escalate_after_attempts"].default
    """K of FR-070: a finding goes to chat for the owner once it has this many attempts in a row
    (`flow/routing.py`)."""
    excerpt_max_chars: int = ENTRIES["flow.excerpt_max_chars"].default
    """The most characters of a finding's excerpt: a longer source line is cut to this many around the column
    (`bounded_excerpt`)."""
    max_view_packets: int = ENTRIES["flow.max_view_packets"].default
    """The most packets the issue view holds. A version with more refuses the view and names the bound, and never
    drops a packet. flow/view's PacketsView.packets takes at most the ceiling, the most a user may tune it to."""

    def __post_init__(self) -> None:
        for name in (item.name for item in fields(self)):
            value, ceiling = getattr(self, name), self.ceiling(name)
            if type(value) is not int or not 1 <= value <= ceiling:
                raise ValueError(f"flow.{name} must be from 1 to {ceiling}")

    @classmethod
    def ceiling(cls, name: str) -> int:
        """The ceiling of the limit `flow.<name>`, from its registry entry (ADR-0024, decision 7)."""
        return _BY_FIELD[name].ceiling

    @classmethod
    def of(cls, resolved: ResolvedLimits) -> FlowLimits:
        """The flow limits `resolved` gives (spec 009's `resolve_limits`): the user's file, the project's file or
        ``--limit`` over each default. A limit it doesn't hold keeps its default."""
        values = {
            name: resolved.values[entry.name].value
            for name, entry in _BY_FIELD.items()
            if entry.name in resolved.values
        }
        return cls(**values)


DEFAULT_LIMITS = FlowLimits()
"""Every bound at its default."""


def _whole_file(code: str, file: str, message: str) -> LoadIssue:
    return LoadIssue(code, file, "", None, None, None, "", message)


def _alias_issue(file: str, alias: yaml.AliasEvent) -> LoadIssue:
    line, column = alias.start_mark.line + 1, alias.start_mark.column + 1
    message = "this file uses an alias to a collection here; an alias may name only a scalar, so the file isn't parsed"
    return LoadIssue(ALIAS_NOT_ALLOWED, file, "", line, column, None, "", message)


def _depth_issue(file: str) -> LoadIssue:
    message = f"this file nests deeper than the fixed YAML depth, {MAX_YAML_DEPTH} levels, so it isn't parsed"
    return _whole_file(LIMIT_EXCEEDED, file, message)


def _event_scan(file: str, text: str) -> LoadIssue | None:
    """One pass over the YAML events of `text`, building no node and recursing nowhere: the first collection
    deeper than `MAX_YAML_DEPTH`, or the first alias to a collection, open or closed, gives the one issue. The
    top-level collection of a file is level 1, and each collection inside it adds a level; since an alias to a
    collection is refused, the levels written are the levels there are. An alias to a scalar stays allowed: it
    can't nest or repeat a collection, so it can't multiply the work."""
    depth = 0
    scalar_anchor: dict[str, bool] = {}
    """Each anchor seen so far, by whether its latest node is a scalar; a later anchor of one name replaces it."""
    try:
        for event in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(event, yaml.CollectionStartEvent):
                depth += 1
                if depth > MAX_YAML_DEPTH:
                    return _depth_issue(file)
            elif isinstance(event, yaml.CollectionEndEvent):
                depth -= 1
            elif isinstance(event, yaml.AliasEvent) and scalar_anchor.get(event.anchor) is False:
                return _alias_issue(file, event)
            if isinstance(event, yaml.NodeEvent) and event.anchor is not None:
                scalar_anchor[event.anchor] = isinstance(event, yaml.ScalarEvent)
    except (yaml.YAMLError, ValueError):
        # Text that isn't YAML (an undefined alias, or a %YAML directive PyYAML can't read, included) gets its structural finding from the parse after.
        return None
    return None


def over_byte_bound(file: str) -> LoadIssue:
    """The one `flow.load.limit_exceeded` issue of `file`, a flow, policy or contribution file over the fixed
    text-read cap, `MAX_TEXT_BYTES`, which isn't parsed. A caller whose confined read stops at the cap gives this."""
    message = f"this file is over the fixed text-read cap, {MAX_TEXT_BYTES} bytes, so it isn't parsed"
    return _whole_file(LIMIT_EXCEEDED, file, message)


def file_bound(file: str, raw: bytes) -> LoadIssue | None:
    """The one issue for the bytes `raw` of `file`, a flow, policy or contribution file, that keeps it from being
    parsed; else None. Bytes over `MAX_TEXT_BYTES`, or nesting deeper than `MAX_YAML_DEPTH`, give
    `flow.load.limit_exceeded`, and an alias to a collection gives `flow.load.alias_not_allowed`. Nothing is
    parsed into nodes, and text that isn't UTF-8 is left to the parse that follows."""
    if len(raw) > MAX_TEXT_BYTES:
        return over_byte_bound(file)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return _event_scan(file, text)


def too_many(rest: int, file: str, limits: FlowLimits) -> LoadIssue:
    """The one `flow.load.too_many_issues` issue about `file` that follows the first `flow.max_issues`, with the
    count `rest` of the issues it doesn't report."""
    message = (
        f"{rest} more issues aren't reported: one load reports at most flow.max_issues, {limits.max_issues}"
    )
    return _whole_file(TOO_MANY_ISSUES, file, message)


def capped(issues: tuple[LoadIssue, ...], file: str, limits: FlowLimits) -> tuple[LoadIssue, ...]:
    """The first `flow.max_issues` of `issues`, then one `flow.load.too_many_issues` issue about `file` with the
    count of the rest."""
    rest = len(issues) - limits.max_issues
    if rest <= 0:
        return issues
    return (*issues[: limits.max_issues], too_many(rest, file, limits))


def bounded_excerpt(issue: LoadIssue, limits: FlowLimits) -> LoadIssue:
    """`issue` with its excerpt cut to `flow.excerpt_max_chars` characters around its column, and its caret moved
    with the cut so it marks the same character (FR-064). The caret line is bounded with the excerpt: it is never
    longer than the excerpt's bound plus one, for an error at the end of an expression. A column past the excerpt's
    end, as at the end of an expression whose trailing spaces the excerpt drops, puts the caret just after the
    excerpt's last character rather than padding out to it; the issue's column stays the absolute one. The
    excerpt's literals are elided before the cut, so the cut can't show any of their content. An issue without an
    excerpt carries no caret: nothing renders it, and its column on a long line would be unbounded."""
    if issue.excerpt is None:
        return replace(issue, caret="")
    width = limits.excerpt_max_chars
    at = (issue.column or 1) - 1
    start = min(max(at - width // 2, 0), max(len(issue.excerpt) - width, 0))
    excerpt = issue.excerpt[start : start + width].rstrip()
    return replace(issue, excerpt=excerpt, caret=" " * min(at - start, len(excerpt)) + "^")
