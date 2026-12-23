# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The finding codes of chain: the middleware chain every tool call runs through (spec 011).

The summaries were written from the messages at the emission sites, and no owner has reviewed them."""

from __future__ import annotations

from collections.abc import Mapping

CODES: Mapping[str, str] = {
    "chain.arguments_changed": "a step changed the validated arguments in place, so the tool didn't run",
    "chain.audit.not_written": "a call's audit entry isn't written",
    "chain.cache.failed": "the cache step failed, so nothing is stored",
    "chain.dispatch.admin_refused": "an admin command was called as a tool",
    "chain.dispatch.unknown_tool": "the call names no tool that is registered",
    "chain.job.mismatch": "a finished job's tool or arguments digest isn't that of the call that started it",
    "chain.job.not_succeeded": "a job failed or was cancelled, so its output is used only as a failure report",
    "chain.job.output_invalid": "a finished job has no output, or output that isn't the tool's result",
    "chain.policy.failed": "the policy step failed",
    "chain.policy.stage_unknown": "no stage check is available, so a tool with a stage-gate class can't run",
    "chain.provenance.field_invalid": "a stamp field fails its contract and is left out of the stamp",
    "chain.provenance.input_outside_roots": "an input path lies outside the roots a call may read",
    "chain.provenance.not_stamped": "the result carries no provenance stamp",
    "chain.telemetry.failed": "the telemetry step failed",
    "chain.tool.failed": "a tool body raised, so the call ends with status error",
    "chain.validation.argument_invalid": "a call's arguments break the tool's input contract",
    "chain.validation.argument_not_json": "a call's arguments aren't JSON",
    "chain.validation.arguments_too_large": "a call's arguments are past the size or depth limit",
    "chain.validation.failed": "the validation step failed",
    "chain.validation.result_invalid": "a tool's result breaks its output contract and can't be repaired",
}
