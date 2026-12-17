# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's checks of a `cad-app/unfold` call's bodies (CAD-libraries D-44, amended 2026-12-16).

Provider protocol 1.3.0 keeps the hook's params and result as the open hook-base shapes and publishes what goes
inside them as `CadAppUnfoldInput` and `CadAppUnfoldOutput`, so the wire check leaves `input` and `output` unread.
These checks read them: the input before the request is sent, the output as the result arrives. Two rules join
`coverage` and `output`, so no schema of `output` can hold them, and they are checked here:

- a `pass` has an `output`: a pass with no flat pattern isn't one;
- a `pass` has no warnings: flatmat unfolds some parts it isn't sure of, such as a sharp bend with an assumed
  radius, and such a flat isn't a verified one.

A refused input is `provider.invalid_params`, as the wire check's refusal is; a refused output is
`infra.provider.output_invalid`, which makes the call's coverage UNKNOWN (`calls.py`).
"""

from __future__ import annotations

from typing import Any

from benchhand_provider import contract

from benchhand_core.providers import sinks
from benchhand_core.providers.diagnostics import (
    PROVIDER_OUTPUT_INVALID,
    ProviderFailure,
    host_failure,
    provider_failure,
)

UNFOLD_HOOK = ("cad-app", "unfold")
INPUT_DEFINITION = "CadAppUnfoldInput"
OUTPUT_DEFINITION = "CadAppUnfoldOutput"
PASS_WITHOUT_OUTPUT = "a cad-app/unfold pass has no output"
PASS_WITH_WARNINGS = "a cad-app/unfold pass has flatmat warnings"


def input_refusal(kind: str, hook_id: str, params: dict[str, Any]) -> ProviderFailure | None:
    """The refusal of a `cad-app/unfold` request whose `input` breaks `CadAppUnfoldInput`, or None. Other hooks
    get None."""
    if (kind, hook_id) != UNFOLD_HOOK:
        return None
    found = contract.check(INPUT_DEFINITION, params.get("input"))
    if not found:
        return None
    first = found[0]
    return provider_failure(
        "invalid-params",
        f"the input of the cad-app/unfold request breaks {INPUT_DEFINITION} at {first.pointer or '/'}: "
        f"{sinks.cap(first.message, sinks.EXCERPT_BYTES)}",
        schema_path=first.schema_path,
        pointer=f"/input{first.pointer}",
    )


def checked_result(kind: str, hook_id: str, result: dict[str, Any]) -> dict[str, Any]:
    """`result` with its `output` read as `CadAppUnfoldOutput` reads it (unknown fields dropped), for a
    `cad-app/unfold` call; other hooks' results unchanged. Raises `provider-output-invalid` for an output that
    breaks the definition, a pass without an output and a pass with warnings."""
    if (kind, hook_id) != UNFOLD_HOOK:
        return result
    passed = result["coverage"]["status"] == "pass"
    if "output" not in result:
        if passed:
            raise host_failure(PROVIDER_OUTPUT_INVALID, PASS_WITHOUT_OUTPUT)
        return result
    output, found = contract.receive(OUTPUT_DEFINITION, result["output"])
    if found:
        first = found[0]
        raise host_failure(
            PROVIDER_OUTPUT_INVALID,
            f"the output of the cad-app/unfold result breaks {OUTPUT_DEFINITION} at {first.pointer or '/'}: "
            f"{sinks.cap(first.message, sinks.EXCERPT_BYTES)}",
            schema_path=first.schema_path,
            pointer=f"/output{first.pointer}",
        )
    if passed and output["warnings"]:
        codes = ", ".join(each["code"] for each in output["warnings"])
        raise host_failure(
            PROVIDER_OUTPUT_INVALID, f"{PASS_WITH_WARNINGS}: {sinks.cap(codes, sinks.EXCERPT_BYTES)}"
        )
    return {**result, "output": output}
