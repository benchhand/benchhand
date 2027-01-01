# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's own diagnostics (protocol section 10, FR-018) and the typed failure that carries one.

The eight names below are raised by the host and put in no protocol message: a provider never sees them, and
the schema's error codes don't list them. A failure reaches the calling tool as a value (FR-065): its `code`
is the envelope finding code, which can't be the section 10 name itself (spec 008's pattern), so a start or
transport failure is `infra.provider.<name>` and a provider's own error or another UNKNOWN reason is
`provider.<name>`, with the name's hyphens written as underscores.
"""

from __future__ import annotations

from typing import Any

PROVIDER_TIMEOUT = "provider-timeout"
PROVIDER_EXITED = "provider-exited"
PROVIDER_PROTOCOL_VIOLATION = "provider-protocol-violation"
PROVIDER_OUTPUT_INVALID = "provider-output-invalid"
PROVIDER_SPAWN_FAILED = "provider-spawn-failed"
PROVIDER_DECLARATION_MISMATCH = "provider-declaration-mismatch"
PROVIDER_ENVIRONMENT_FAILED = "provider-environment-failed"
PROVIDER_BUSY = "provider-busy"

HOST_DIAGNOSTICS: frozenset[str] = frozenset({
    PROVIDER_TIMEOUT,
    PROVIDER_EXITED,
    PROVIDER_PROTOCOL_VIOLATION,
    PROVIDER_OUTPUT_INVALID,
    PROVIDER_SPAWN_FAILED,
    PROVIDER_DECLARATION_MISMATCH,
    PROVIDER_ENVIRONMENT_FAILED,
    PROVIDER_BUSY,
})  # fmt: skip
"""Every name the host raises on its own. No frame the host sends holds one of them (FR-018)."""

# The host's own refusal of a platform. Protocol section 10 doesn't list it: it comes before any provider exists.
PLATFORM_UNSUPPORTED = "provider-platform-unsupported"
CONTAINER_FIX = "benchhand mcp --container"

# The names of a provider's own errors and of the host's other UNKNOWN reasons, which give `provider.<name>`.
HOOK_MISSING = "hook-missing"
INPUT_UNSUPPORTED = "input-unsupported"
EXTERNAL_MISSING = "external-missing"
REQUEST_CANCELLED = "request-cancelled"
PROVIDER_UNAVAILABLE = "unavailable"  # a resident provider that crashed twice in the session (FR-027)
INTERNAL_ERROR = "internal-error"
FREECAD_UNLISTED = (
    "freecad-unlisted"  # the verdicts of a FreeCAD not known to be supported or deprecated (FR-077)
)

# The refusals of the provider CLI mount's tool body, which give `provider.<name>` and a status `error` (FR-039, FR-053).
CLI_ACCESS_MISMATCH = "cli-access-mismatch"  # a `cli` entry whose declared access isn't the tool's
CLI_ADMIN_SHARED_ENV = "cli-admin-shared-env"  # an `admin` entry on an environment the host builds (FR-039)
CLI_OUT_DIR_KEPT = "cli-out-dir-kept"  # a warning: part of a call's `outDir` couldn't be removed after it
# The host's refusal of a `<cache>/cli` folder outside the cache or inside the project: `infra.provider.out_dir_refused`.
OUT_DIR_REFUSED = "out-dir-refused"

INFRA_PREFIX = "infra.provider."
PROVIDER_PREFIX = "provider."


def finding_code(name: str, *, infra: bool) -> str:
    """The finding code of a diagnostic or protocol error name: `infra.provider.protocol_violation` for
    `provider-protocol-violation` with `infra`, and `provider.hook_missing` for `hook-missing` without it."""
    short = name.removeprefix("provider-").replace("-", "_")
    return (INFRA_PREFIX if infra else PROVIDER_PREFIX) + short


def qualified_hook(provider: str, kind: str, hook_id: str) -> str:
    """A hook as diagnostics name it: `<provider>:<kind>/<id>` (FR-008)."""
    return f"{provider}:{kind}/{hook_id}"


class ProviderFailure(Exception):
    """A host diagnostic or a provider's error as a value the calling tool turns into a finding (FR-065).

    `diagnostic` is the section 10 name or the protocol error name, `code` the finding code. `schema_path` and
    `pointer` say where a message broke the contract (FR-009), `detail` carries what the reason needs (both
    version ranges, the missing features) and `stderr_tail` the last bytes of the provider's standard error
    (FR-003, FR-023), shown as it is (ADR-0026)."""

    def __init__(  # noqa: PLR0913 - one value of named fields, read by name
        self,
        diagnostic: str,
        code: str,
        message: str,
        *,
        schema_path: str | None = None,
        pointer: str | None = None,
        detail: dict[str, Any] | None = None,
        stderr_tail: bytes = b"",
    ) -> None:
        super().__init__(message)
        self.diagnostic = diagnostic
        self.code = code
        self.message = message
        self.schema_path = schema_path
        self.pointer = pointer
        self.detail = detail
        self.stderr_tail = stderr_tail

    @property
    def fix(self) -> str | None:
        """What to do about it, when the provider said (`data.fix` of `external-missing`)."""
        return (self.detail or {}).get("fix")

    @property
    def infrastructure(self) -> bool:
        """Whether this is a start or transport failure, which a tool reports as `error` and the CLI as exit 2,
        and not a coverage reason (FR-054, FR-065)."""
        return self.code.startswith(INFRA_PREFIX)

    def __str__(self) -> str:
        where = f" (schema path {self.schema_path})" if self.schema_path else ""
        return f"{self.code}: {self.message}{where}"


DISPLACED_BY = "displaced_by"
"""The ``detail`` key of a ``provider-exited`` failure whose request ran fine until the host killed its provider
for another request's timeout or cancel (FR-023): its value is that request's id (bead bhn-y8hlu)."""


def displaced(failure: ProviderFailure) -> bool:
    """Whether ``failure`` ended a request only because the host killed its provider for another request: the
    request's own work never failed, so its caller may send it again."""
    return DISPLACED_BY in (failure.detail or {})


def host_failure(diagnostic: str, message: str, **fields: Any) -> ProviderFailure:
    """A start or transport failure: `infra.provider.<name>` (FR-065)."""
    return ProviderFailure(diagnostic, finding_code(diagnostic, infra=True), message, **fields)


def provider_failure(name: str, message: str, **fields: Any) -> ProviderFailure:
    """A provider's own error, or a host UNKNOWN reason: `provider.<name>` (FR-065)."""
    return ProviderFailure(name, finding_code(name, infra=False), message, **fields)
