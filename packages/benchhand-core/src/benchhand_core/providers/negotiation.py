# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The `initialize` exchange: what the host proposes, and what it accepts of the reply (FR-005 to FR-007).

The reply is already validated against `InitializeResult` when it gets here. This module judges it against
what the host offered and against the manifest the host registered (protocol section 3), and a refusal is a
`ProviderFailure` that stops the load.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_provider import contract

from benchhand_core.providers.diagnostics import (
    PROVIDER_DECLARATION_MISMATCH,
    PROVIDER_PROTOCOL_VIOLATION,
    ProviderFailure,
    host_failure,
)

HOST_NAME = "benchhand"
MIN_PROTOCOL_VERSION = 1
HOST_FEATURES: tuple[str, ...] = ("project-root",)
"""The features the connection implements today (protocol section 3). `progress`, `artifacts` and `cancel` join
the list with the code that honours them: offering one the host drops would be a promise it doesn't keep."""
MAX_IN_FLIGHT_CAP = 16  # protocol section 8


@dataclass(frozen=True)
class Negotiated:
    """What the host holds of a provider after a good `initialize` (data-model: Connection)."""

    protocol_version: int
    provider_name: str
    provider_version: str
    code_digest: str | None
    hooks: frozenset[tuple[str, str]]
    max_message_bytes: int
    max_in_flight: int


def initialize_params(
    manifest: ProviderManifest, project_root: Path, host_version: str, max_message_bytes: int
) -> dict[str, Any]:
    """The `initialize` params: the host's version range, the hook kinds it can call (the manifest's), its
    features and its limits (FR-005)."""
    return {
        "protocolVersion": contract.protocol_version(),
        "minProtocolVersion": MIN_PROTOCOL_VERSION,
        "host": {"name": HOST_NAME, "version": host_version},
        "capabilities": {
            "hooks": sorted({kind.value for kind in manifest.kinds}),
            "features": list(HOST_FEATURES),
        },
        "limits": {"maxMessageBytes": max_message_bytes, "maxInFlight": MAX_IN_FLIGHT_CAP},
        "projectRoot": str(project_root),
    }


def version_failure(
    host_min: int, host_max: int, provider_range: dict[str, int] | None, chosen: int | None
) -> ProviderFailure:
    """`protocol-version-unsupported` with both ranges, as FR-006 asks."""
    provider = (
        f"{provider_range['min']} to {provider_range['max']}" if provider_range else f"version {chosen} only"
    )
    return host_failure(
        "protocol-version-unsupported",
        f"the host speaks protocol versions {host_min} to {host_max}, the provider {provider}",
        detail={"host": {"min": host_min, "max": host_max}, "provider": provider_range or {"chosen": chosen}},
    )


def refusal_of_error(error: dict[str, Any]) -> ProviderFailure:
    """The failure of an error reply to `initialize`: the two refusals FR-006 names, and anything else as a
    violation, because a provider has no other reason to fail it."""
    data = error["data"]
    code = data["code"]
    if code == "protocol-version-unsupported":
        supported = data.get("supported")
        return version_failure(MIN_PROTOCOL_VERSION, contract.protocol_version(), supported, None)
    if code == "required-feature-missing":
        return host_failure(
            code, f"the provider requires a feature the host lacks: {error['message']}", detail=data
        )
    return host_failure(
        PROVIDER_PROTOCOL_VIOLATION, f"the provider answered initialize with {code}: {error['message']}"
    )


def _declared(reply: dict[str, Any]) -> frozenset[tuple[str, str]]:
    return frozenset((hook["kind"], hook["id"]) for hook in reply["hooks"])


def _mismatch(manifest: ProviderManifest, reply: dict[str, Any]) -> str | None:
    """What the reply declares that the manifest doesn't (protocol section 3), or None."""
    listed = {(hook.kind.value, hook.id) for hook in manifest.hooks}
    unlisted = sorted(f"{kind}/{hook_id}" for kind, hook_id in _declared(reply) - listed)
    if unlisted:
        return f"the provider declares hooks the manifest doesn't list: {', '.join(unlisted)}"
    kinds = {kind for kind, _ in _declared(reply)}
    if kinds != {kind.value for kind in manifest.kinds}:
        return f"the provider declares the kinds {sorted(kinds)}, the manifest {sorted(k.value for k in manifest.kinds)}"
    needs = manifest.needs.model_dump(by_alias=True)
    if reply["needs"] != needs:
        return f"the provider declares the needs {reply['needs']}, the manifest {needs}"
    return None


def accept_reply(manifest: ProviderManifest, reply: dict[str, Any], proposed_bytes: int) -> Negotiated:
    """The reply to `initialize`, or the refusal that stops the load (FR-006, FR-007)."""
    version = reply["protocolVersion"]
    if not MIN_PROTOCOL_VERSION <= version <= contract.protocol_version():
        raise version_failure(MIN_PROTOCOL_VERSION, contract.protocol_version(), None, version)
    missing = [name for name in reply["features"]["required"] if name not in HOST_FEATURES]
    if missing:
        raise host_failure(
            "required-feature-missing",
            f"the provider requires features the host lacks: {', '.join(missing)}",
            detail={"features": missing},
        )
    problem = _mismatch(manifest, reply)
    if problem is not None:
        raise host_failure(PROVIDER_DECLARATION_MISMATCH, problem)
    limits = reply["limits"]
    message_bytes = limits.get("maxMessageBytes", proposed_bytes)
    if message_bytes > proposed_bytes:
        raise host_failure(
            PROVIDER_PROTOCOL_VIOLATION, "the provider raised maxMessageBytes, which it may only lower"
        )
    provider = reply["provider"]
    return Negotiated(
        protocol_version=version,
        provider_name=manifest.name,
        provider_version=manifest.version,
        code_digest=provider.get("codeDigest"),
        hooks=_declared(reply),
        max_message_bytes=message_bytes,
        max_in_flight=min(limits.get("maxInFlight", 1), MAX_IN_FLIGHT_CAP),
    )
