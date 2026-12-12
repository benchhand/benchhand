# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A policy change needs the decision that names it (spec 012, FR-052).

A policy change is a design decision whose `policy` scope holds the sha256 of design/policy.yaml before and after
the change. Validate reads the record as it stands, so it judges the change from the decisions and the file:

- the scope of each approving policy decision begins where the previous one ended: its `before` equals the previous
  decision's `after`, by decision number. A break is a change no decision names;
- the latest decision's `after` equals the sha256 of the file now. A mismatch is a hand edit made after the latest
  recorded change.

Both give `decision.policy_scope`, and so does a policy scope that isn't two sha256 digests (a record read through
the schema never holds one). A record with no approving policy decision, and a project with no policy file that can
be read, give no finding at all: a policy written by hand before any change was recorded is not flagged.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from benchhand_contracts.models.record.decision_schema import DesignDecision, PolicyScope

from benchhand_core.flow.files import FileOverBoundError, FlowFileError, read_confined
from benchhand_core.record import documents
from benchhand_core.record.errors import RecordTooLargeError
from benchhand_core.record.finding import Finding, error, pointer
from benchhand_core.record.formats import MAX_TEXT_BYTES
from benchhand_core.record.model import Decision
from benchhand_core.record.store import RecordRead

_DIGEST = re.compile(r"[0-9a-f]{64}")
UNREADABLE = (
    AttributeError,
    TypeError,
    ValueError,
    KeyError,
)  # what reading a scope built around the schema raises


@dataclass(frozen=True)
class _PolicyDecision:
    """An approving design decision that carries a `policy` value; `scope` is None when the value isn't a readable
    scope: not the generated `PolicyScope`, or a `before` or `after` that isn't a sha256 digest."""

    decision: Decision
    scope: PolicyScope | None


def _readable(scope: object) -> PolicyScope | None:
    """`scope`, when it is the generated `PolicyScope` and both its digests are 64 lowercase hex characters. A
    record read through the schema always is; a value built around it may not, and may raise when read."""
    if not isinstance(scope, PolicyScope):
        return None
    return scope if all(_DIGEST.fullmatch(digest) for digest in (scope.before, scope.after)) else None


def _policy_decision(decision: Decision) -> _PolicyDecision | None:
    """The approving design decision that carries a `policy` value, or None for any other. Reading it may raise when
    it was built around the schema: its scope is then one that can't be read, and the next decision is judged."""
    try:
        front = decision.front
        if not isinstance(front, DesignDecision) or front.policy is None or not decision.approves:
            return None
        return _PolicyDecision(decision, _readable(front.policy))
    except UNREADABLE:
        return _PolicyDecision(decision, None)


def _policy_decisions(read: RecordRead) -> list[_PolicyDecision]:
    """The approving design decisions that carry a `policy` value, by decision number."""
    found = [item for decision in read.decisions.values() if (item := _policy_decision(decision)) is not None]
    return sorted(found, key=lambda item: item.decision.id)


def _file_sha256(root: Path) -> str | None:
    """The sha256 of design/policy.yaml as it stands, read as the policy loader reads it (the confined read and the
    text bound), or None when it is absent or can't be read (the record store reports that on its own)."""
    try:
        data = read_confined(root, documents.POLICY.path, max_bytes=MAX_TEXT_BYTES)
    except (FlowFileError, RecordTooLargeError, FileOverBoundError, OSError):
        return None
    return None if data is None else hashlib.sha256(data).hexdigest()


def _unreadable(found: _PolicyDecision) -> Finding:
    decision = found.decision
    message = f"{decision.id}'s policy scope cannot be read as a before and after sha256; it names no change"
    return error(
        "decision.policy_scope",
        documents.decision_path(decision.file_name),
        message,
        pointer=pointer("policy"),
        subject=decision.id,
    )


def _chain(decisions: list[_PolicyDecision]) -> Iterator[Finding]:
    for earlier, later in zip(decisions, decisions[1:], strict=False):
        if earlier.scope is None or later.scope is None or later.scope.before == earlier.scope.after:
            continue
        decision = later.decision
        message = (
            f"{decision.id} changes the policy from a state that {earlier.decision.id} did not leave: its "
            f"before is not {earlier.decision.id}'s after, so a change between them has no decision that names it"
        )
        yield error(
            "decision.policy_scope",
            documents.decision_path(decision.file_name),
            message,
            pointer=pointer("policy", "before"),
            subject=decision.id,
        )


def _current(now: str, latest: _PolicyDecision) -> Iterator[Finding]:
    if latest.scope is None or now == latest.scope.after:
        return
    message = (
        f"{documents.POLICY.path} differs from the state {latest.decision.id} recorded, the latest decision of a "
        "policy change, so a later change has no decision that names it"
    )
    yield error("decision.policy_scope", documents.POLICY.path, message, subject=latest.decision.id)


def check(root: Path, read: RecordRead) -> list[Finding]:
    """The `decision.policy_scope` findings of the record at `root`. With no policy file that can be read there are
    none, whatever the decisions hold. A scope that can't be read is one finding and takes no part in either
    comparison."""
    if documents.POLICY.path in read.refused_paths:
        return []
    now = _file_sha256(root)
    if now is None:
        return []
    decisions = _policy_decisions(read)
    if not decisions:
        return []
    unreadable = [_unreadable(found) for found in decisions if found.scope is None]
    return [*unreadable, *_chain(decisions), *_current(now, decisions[-1])]
