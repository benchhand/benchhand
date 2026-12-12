# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The body of `flow.migrate` (spec 001, FR-075), which the descriptor in contracts/flow/migration.tsp declares.

It runs `migration_surface.run_migration` on the validated arguments and the call's project root, and returns its
result as the envelope's payload. A preview is `ok`, with a next action that applies it once the user agrees; it
holds the preview's own findings. An apply that makes the move, or finds the record already under the hybrid
profile, is `ok`. Any other apply is `refused`, with the engine's findings, the new preview, and a next action that
previews again. A call with no project root, or where the edge can't load the hybrid profile, is an `error` with one
fixed finding.

Limits: the hybrid profile can't be loaded outside the tests yet. `load_flow` without a CEL host adapter refuses it
with `flow.load.cel_unavailable`, and its rule lists are unverified, so `hybrid_target` answers None and every call
fails closed with `flow.migration.profile_unavailable`. The call's provenance lists no inputs, because the engine
opens the record itself rather than through `open_input` (spec 011, FR-051)."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from pathlib import Path
from typing import Any

from benchhand_contracts import Finding

from benchhand_core.flow.findings import NO_PROJECT
from benchhand_core.flow.migration_surface import (
    MigrationArguments,
    MigrationCall,
    MigrationTarget,
    profile_unavailable,
    run_migration,
)
from benchhand_core.middleware import CallState, Envelope, ToolBody
from benchhand_core.middleware.step import NO_PROVIDER_RAN
from benchhand_core.record import documents
from benchhand_core.record.finding import error

__all__ = ["NO_PROJECT", "TOOL", "flow_migrate_body", "hybrid_target"]

TOOL = "flow.migrate"

_NO_PROJECT = "the call names no project, so the migration has nothing to preview"
_APPLY = "Make the move once the user agrees to this preview"
_AGAIN = "Preview the move again and show it to the user"
_REFUSED = "The move wasn't made; the findings say why"


def _envelope(status: str, findings: tuple[Finding, ...], **fields: Any) -> Envelope:
    wire = {
        "status": status,
        "warm": True,
        "warm_reason": NO_PROVIDER_RAN,
        "findings": [finding.to_wire() for finding in findings],
        "next_actions": [],
        **fields,
    }
    return Envelope.model_validate(wire)


def _next(arguments: dict[str, Any], reason: str, *, needs_user: bool) -> dict[str, Any]:
    return {"tool": TOOL, "arguments": arguments, "reason": reason, "needs_user": needs_user}


def _of(migrated: MigrationCall) -> Envelope:
    """The envelope of one call: ok for a preview or a made move, refused for an apply that wasn't made. What the
    call's settle of a record journal found follows the call's own findings (PR #184 review r5, medium); the payload's
    preview, and so its digest, never holds it."""
    payload = migrated.result.to_wire()
    findings = (*migrated.findings, *migrated.records)
    if migrated.refused:
        again = _next({}, _AGAIN, needs_user=False)
        return _envelope("refused", findings, payload=payload, reason=_REFUSED, next_actions=[again])
    shown = migrated.result.preview
    actions = []
    if not migrated.result.applied and shown.status.value == "ready":
        apply = {"apply": True, "preview_sha256": shown.preview_sha256}
        actions.append(_next(apply, _APPLY, needs_user=True))
    return _envelope("ok", findings, payload=payload, next_actions=actions)


def hybrid_target() -> MigrationTarget | None:
    """The loaded hybrid profile and the preview's facts, or None where they can't be loaded.

    STUB(bhn-fl87): no CEL host adapter or verified rule lists exist yet to load the hybrid profile with, so it
    answers None and the tool fails closed with `flow.migration.profile_unavailable`."""
    return None


def flow_migrate_body(
    target: Callable[[], MigrationTarget | None] = hybrid_target,
    today: Callable[[], datetime.date] = datetime.date.today,
) -> ToolBody:
    """The body of `flow.migrate` over `target`, which gives the loaded hybrid profile and its facts or None where
    the edge can't load it, dated by `today`."""

    def body(call: CallState) -> Envelope:
        arguments = call.input
        if not isinstance(arguments, MigrationArguments):
            raise TypeError("flow.migrate runs only on its validated arguments")
        root: Path | None = call.context.project_root
        if root is None:
            return _envelope("error", (error(NO_PROJECT, documents.PRODUCT.path, _NO_PROJECT),))
        loaded = target()
        if loaded is None:
            return _envelope("error", (profile_unavailable(),))
        return _of(run_migration(root, arguments, loaded, today=today()))

    return body
