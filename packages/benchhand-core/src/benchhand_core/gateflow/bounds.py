# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The YAML bounds of the old flow, policy and contribution files (spec 001, FR-063; ADR-0026): a file nested deeper
than the fixed YAML depth, or with an alias to a collection, is refused with one finding, before it is parsed.

The TOML flow has no alias, and its depth is bounded by the project loader (`project/load.py`), so only the YAML
gate machinery of M5.7e (`flow/policy.py`, the record rule over the packaged flow.yaml) reads this module."""

from __future__ import annotations

import yaml

from benchhand_core.flow.definition import LoadIssue
from benchhand_core.flow.findings import ALIAS_NOT_ALLOWED, LIMIT_EXCEEDED
from benchhand_core.flow.limits import over_byte_bound
from benchhand_core.record.formats import MAX_TEXT_BYTES, MAX_YAML_DEPTH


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
