# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A `ProviderFailure` as a spec 008 finding (R5; FR-065; lead decision 010-Q3).

The finding's `code` is the failure's (`infra.provider.<name>` or `provider.<name>`), its `subject` is the
provider, or the hook as `<provider>:<kind>/<id>`. A failure the host reports itself, with no provider behind it,
names the hook as `host:<kind>/<id>`. The finding names neither a `path` nor an `argument`: a provider failure is
about a machine and a hook, not a file of the project or an argument of the call. The provider's `data.fix` is the
finding's `action`.
"""

from __future__ import annotations

from collections.abc import Iterable

from benchhand_contracts import Finding

from benchhand_core.providers.diagnostics import ProviderFailure, qualified_hook

HOST_SUBJECT = "host"  # the subject of a failure the host reports itself, with no provider behind it
STDERR_LABEL = "the provider's standard error ended with"


def failure_subject(provider: str | None, kind: str | None = None, hook_id: str | None = None) -> str:
    """`<provider>`, or `<provider>:<kind>/<id>` for a hook. With no provider, the hook alone: `<kind>/<id>`."""
    if kind is None or hook_id is None:
        if provider is None:
            raise ValueError("a finding about a provider failure needs a provider or a hook")
        return provider
    return qualified_hook(provider or HOST_SUBJECT, kind, hook_id)


def failure_finding(
    failure: ProviderFailure, provider: str | None, kind: str | None = None, hook_id: str | None = None
) -> Finding:
    """The finding of `failure`, an error. Its message carries the schema path of a contract violation and the
    tail of the provider's standard error, as they are."""
    message = failure.message
    if failure.schema_path:
        message += f" (schema path {failure.schema_path})"
    if failure.stderr_tail:
        message += f"\n{STDERR_LABEL}:\n{failure.stderr_tail.decode('utf-8', 'replace')}"
    fields = {
        "code": failure.code,
        "severity": "error",
        "message": message,
        "subject": failure_subject(provider, kind, hook_id),
    }
    if failure.fix:
        fields["action"] = failure.fix
    return Finding.model_validate(fields)


def failure_findings(
    failures: Iterable[ProviderFailure],
    provider: str | None,
    kind: str | None = None,
    hook_id: str | None = None,
) -> list[Finding]:
    """The findings of `failures`, the start and transport failures first, so the first finding of a tool's
    envelope carries the `infra.` code that gives exit status 2 (FR-054, critique C3). The order within each
    group stays."""
    ordered = sorted(failures, key=lambda failure: not failure.infrastructure)
    return [failure_finding(failure, provider, kind, hook_id) for failure in ordered]
