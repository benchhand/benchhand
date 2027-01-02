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

from benchhand_contracts.models.common.runtime_schema import RuntimeReport
from benchhand_contracts.provider_manifest import ProviderManifest
from benchhand_provider import contract

from benchhand_core.providers import sinks
from benchhand_core.providers.diagnostics import (
    PROVIDER_DECLARATION_MISMATCH,
    PROVIDER_PROTOCOL_VIOLATION,
    ProviderFailure,
    host_failure,
    qualified_hook,
)

HOST_NAME = "benchhand"
MIN_PROTOCOL_VERSION = 1
HOST_FEATURES: tuple[str, ...] = (
    "project-root",
    "progress",
    "cancel",
    "artifacts",
    "rich-unfold",
    "integer-parameters",
    "step-import",
    "reach-engagement",
    "reach-insertion",
    "fit-diameter",
    "multi-sheet",
    "deadline",
)
"""The features the connection implements (protocol section 3). `artifacts` is honoured by `calls.outcome_of`, which
copies and verifies every listed file and refuses one under `outDir` that isn't listed (`artifacts.py`).
`rich-unfold` says the host may send `cad-app/unfold` the K table, DIN 6935 and the check block, and reads the
output's bend ids, check and readback (`unfold.py`). `integer-parameters` says the host may send a `kernel/build`
part an integer parameter, and `step-import` a part imported as STEP (`kernel_parameters.py`). `reach-engagement` says
the host may send `kernel/inspect` a `tool_reach` request and reads its result with schema 2.26.0's meaning
(`kernel_parameters.py`), and `reach-insertion` that it may send a reach with schema 2.36.0's `unit_travels`, a
part's own insertion path. `fit-diameter` says the host checks a fit painted on the diameter a sheet adds to a fitted
feature no size dimension gives, bound to that feature by the reply's annotation model, and expects its stated
limits' `drawing.limit_source` (schema 2.30.0, `kernel/sheet_stage.py`). `multi-sheet` says the host reads a
`draw_sheet` reply of several sheets, `drawing/sheet` 0.5.0's `sheets`, and paints and checks each sheet (schema 2.37.0,
`drawing/guard.py`). `deadline` says the host writes the seconds left on a hook request's deadline into its
`deadlineSeconds` as the request goes out (schema 2.41.0, `connection_waiters._budgeted`)."""
RICH_UNFOLD = "rich-unfold"
"""The feature a provider lists, required or optional, when its `cad-app/unfold` takes the richer input: a provider
that doesn't list it gets only scalar-K calls (design-v8.7 §6 Sheet metal, C-24)."""
INTEGER_PARAMETERS = "integer-parameters"
"""The feature a kernel provider lists, required or optional, when it hands its model an integer parameter as an
integer (provider protocol schema 2.9.0, bead bhn-ni4ib.43): a provider that doesn't list it is sent no part that
holds one."""
STEP_IMPORT = "step-import"
"""The feature a kernel provider lists, required or optional, when it builds a part whose `modelFormat` is `step`
from its STEP file (provider protocol schema 2.24.0, bead bhn-jathi): a provider that doesn't list it is sent no
such part, as one that predates `modelFormat` would drop the field and run the file as a model."""
REACH_ENGAGEMENT = "reach-engagement"
"""The feature a kernel provider lists, required or optional, when its `tool_reach` holds the operated part and its
unit as obstacles past the engagement tolerance, and no deeper than it within it (provider protocol schema 2.26.0,
bead bhn-bn3w.9.21; PR #1441 review r2, P0): a provider that doesn't list it is sent no `tool_reach` request, as one
before 2.26.0 exempts the unit over the whole travel and could pass a reach that collides with it."""
REACH_INSERTION = "reach-insertion"
"""The feature a kernel provider lists, required or optional, when its `tool_reach` reads a reach's `unit_travels`, a
part's own insertion path whose unit travels with the envelope (provider protocol schema 2.36.0, bead bhn-i1lhf): a
provider that doesn't list it is sent no such reach, as one before 2.36.0 drops the field and meets the unit as an
obstacle."""
FIT_DIAMETER = "fit-diameter"
"""The feature a kernel provider lists when its `draw_sheet` adds the diameter of a fitted feature no size dimension
gives (provider protocol schema 2.30.0, bead bhn-hdcaj.36): a sheet that adds one under a connection without it is
refused, `kernel.reply_invalid` (`kernel/sheet_stage.py`)."""
MULTI_SHEET = "multi-sheet"
"""The feature a kernel provider lists when its `draw_sheet` honours a view's `sheet` and `multi_sheet = true` and
replies with every sheet (provider protocol schema 2.37.0, bead bhn-ap1t7): a reply of several sheets under a
connection without it is refused, `kernel.reply_invalid` (`kernel/sheet_stage.py`)."""
MAX_IN_FLIGHT_CAP = 16  # protocol section 8
DEADLINE = "deadline"
"""The feature a provider lists, required or optional, to be sent each hook request's remaining deadline in
`deadlineSeconds` (provider protocol schema 2.41.0; ADR-0036): a provider that doesn't list it is sent none, as one
that predates the field."""


@dataclass(frozen=True)
class Negotiated:
    """What the host holds of a provider after a good `initialize` (data-model: Connection). The provider's name
    and version are the registered manifest's, never the reply's (FR-066), so they aren't kept here."""

    protocol_version: int
    code_digest: str | None
    runtime: RuntimeReport | None
    hooks: frozenset[tuple[str, str]]
    max_message_bytes: int
    max_in_flight: int
    features: frozenset[str] = frozenset()
    """The features both sides use: those the host offered that the provider listed, required or optional."""
    idempotent: frozenset[tuple[str, str]] = frozenset()
    """The hooks, as `(kind, id)`, that both the registered manifest and the `initialize` reply declare `idempotent`
    (ADR-0028 decision 5, ADR-0036). It fails closed: a hook either leaves out, or declares false, isn't idempotent,
    so nothing may replay it."""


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


def registered_range(manifest: ProviderManifest) -> dict[str, int]:
    """The protocol versions the manifest registers for the provider."""
    return {"min": manifest.protocol.min, "max": manifest.protocol.max}


def version_failure(provider_range: dict[str, int], chosen: int | None = None) -> ProviderFailure:
    """`protocol-version-unsupported` with both ranges, as FR-006 asks, and the version a reply chose."""
    host_min, host_max = MIN_PROTOCOL_VERSION, contract.protocol_version()
    message = (
        f"the host speaks protocol versions {host_min} to {host_max}, "
        f"the provider {provider_range['min']} to {provider_range['max']}"
    )
    detail: dict[str, Any] = {"host": {"min": host_min, "max": host_max}, "provider": dict(provider_range)}
    if chosen is not None:
        message += f", and its reply chose {chosen}"
        detail["chosen"] = chosen
    return host_failure("protocol-version-unsupported", message, detail=detail)


def _shown(error: dict[str, Any]) -> str:
    """The error's message, cut at the limit of a provider's error message."""
    return sinks.cap(error["message"], sinks.ERROR_MESSAGE_BYTES)


def refusal_of_error(manifest: ProviderManifest, error: dict[str, Any]) -> ProviderFailure:
    """The failure of an error reply to `initialize`: the two refusals FR-006 names, and anything else as a
    violation, because a provider has no other reason to fail it. A version refusal that leaves out the range
    the provider supports is reported with the range its manifest registers."""
    data = error["data"]
    code = data["code"]
    if code == "protocol-version-unsupported":
        return version_failure(data.get("supported") or registered_range(manifest))
    if code == "required-feature-missing":
        return host_failure(
            code,
            f"the provider requires a feature the host lacks: {_shown(error)}",
            detail={"code": code, **(sinks.error_extras(data) or {})},
        )
    return host_failure(
        PROVIDER_PROTOCOL_VIOLATION, f"the provider answered initialize with {code}: {_shown(error)}"
    )


def _declared(reply: dict[str, Any]) -> frozenset[tuple[str, str]]:
    return frozenset((hook["kind"], hook["id"]) for hook in reply["hooks"])


def _mismatch(manifest: ProviderManifest, reply: dict[str, Any]) -> str | None:
    """What the reply declares that the manifest doesn't (protocol section 3), or None."""
    listed = {(hook.kind.value, hook.id) for hook in manifest.hooks}
    unlisted = sorted(
        qualified_hook(manifest.name, kind, hook_id) for kind, hook_id in _declared(reply) - listed
    )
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
    """The reply to `initialize`, or the refusal that stops the load (FR-006, FR-007). The version it chose must
    be in the host's range and in the one the manifest registers."""
    version = reply["protocolVersion"]
    registered = registered_range(manifest)
    if not (
        MIN_PROTOCOL_VERSION <= version <= contract.protocol_version()
        and registered["min"] <= version <= registered["max"]
    ):
        raise version_failure(registered, version)
    missing = [name for name in reply["features"]["required"] if name not in HOST_FEATURES]
    if missing:
        raise host_failure(
            "required-feature-missing",
            f"the provider requires features the host lacks: {sinks.cap(', '.join(missing), sinks.EXCERPT_BYTES)}",
            detail={"features": missing},
        )
    problem = _mismatch(manifest, reply)
    if problem is not None:
        raise host_failure(PROVIDER_DECLARATION_MISMATCH, sinks.cap(problem, sinks.ERROR_MESSAGE_BYTES))
    limits = reply["limits"]
    message_bytes = limits.get("maxMessageBytes", proposed_bytes)
    if message_bytes > proposed_bytes:
        raise host_failure(
            PROVIDER_PROTOCOL_VIOLATION, "the provider raised maxMessageBytes, which it may only lower"
        )
    provider = reply["provider"]
    return Negotiated(
        protocol_version=version,
        code_digest=provider.get("codeDigest"),
        runtime=None if reply.get("runtime") is None else RuntimeReport.model_validate(reply["runtime"]),
        hooks=_declared(reply),
        max_message_bytes=message_bytes,
        max_in_flight=min(limits.get("maxInFlight", 1), MAX_IN_FLIGHT_CAP),
        features=frozenset(
            name
            for name in (*reply["features"]["required"], *reply["features"]["optional"])
            if name in HOST_FEATURES
        ),
        idempotent=_idempotent(manifest, reply),
    )


def _idempotent(manifest: ProviderManifest, reply: dict[str, Any]) -> frozenset[tuple[str, str]]:
    """The hooks that the manifest and the reply both declare `idempotent` true."""
    listed = {(hook.kind.value, hook.id) for hook in manifest.hooks if hook.idempotent is True}
    declared = {(hook["kind"], hook["id"]) for hook in reply["hooks"] if hook.get("idempotent") is True}
    return frozenset(listed & declared)
