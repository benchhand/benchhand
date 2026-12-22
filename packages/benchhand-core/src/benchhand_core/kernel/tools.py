# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel tools' bodies (spec 016). Each ``model.*`` body lands with its K-block: this module holds
``sdk.describe``'s and gives the five inspect tools' (``benchhand_core.kernel.inspecting``), which dispatch the
provider's ``kernel/inspect`` operations (FR-034, FR-035, FR-053), and ``model.export``'s
(``benchhand_core.kernel.exporting``), which dispatches ``kernel/export`` (FR-030 to FR-033, FR-065).

``sdk.describe`` (FR-049; research R15) returns the part SDK's signature listing, ``SdkDescription``: the installed
benchhand-sdk's version, read from its distribution, and each public function the listing ``describe.json``
names, package data the SDK ships. It reads that file and imports no SDK module but the package itself, so it
starts no provider and loads no kernel. Spec 011's chain validates the payload against the descriptor's output
schema and stamps it (FR-053). A listing that is missing or that the contract refuses raises, and the chain ends
the call in an error with no payload.
"""

from __future__ import annotations

import json
from importlib import metadata, resources

from benchhand_contracts.models.envelope.envelope_schema import EnvelopeStatus
from benchhand_contracts.models.sdk.describe_schema import SdkDescribeInput, SdkDescription

from benchhand_core.envelope.builder import ResultParts, build
from benchhand_core.kernel.exporting import export_body
from benchhand_core.kernel.inspecting import INSPECT_TOOLS, inspect_body
from benchhand_core.middleware import CallState, Envelope, ToolBody

__all__ = [
    "INSPECT_TOOLS",
    "SDK_DESCRIBE",
    "export_body",
    "inspect_body",
    "sdk_describe_body",
    "sdk_description",
]

SDK_DESCRIBE = "sdk.describe"
SDK_PACKAGE, SDK_DISTRIBUTION, LISTING = "benchhand_sdk", "benchhand-sdk", "describe.json"


def sdk_description() -> SdkDescription:
    """The installed SDK's description, from its listing and its distribution's version."""
    listed = json.loads(resources.files(SDK_PACKAGE).joinpath(LISTING).read_bytes())
    return SdkDescription.model_validate(
        {"sdk_version": metadata.version(SDK_DISTRIBUTION), "functions": listed["functions"]}
    )


def sdk_describe_body() -> ToolBody:
    """The body of ``sdk.describe``."""

    def body(call: CallState) -> Envelope:
        if not isinstance(call.input, SdkDescribeInput):
            raise TypeError("sdk.describe runs only on its validated arguments")
        payload = sdk_description().model_dump(mode="json")
        return build(ResultParts(status=EnvelopeStatus.ok, payload=payload))

    return body
