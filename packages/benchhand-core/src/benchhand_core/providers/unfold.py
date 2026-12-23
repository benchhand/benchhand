# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's checks of a `cad-app/unfold` call's bodies (CAD-libraries D-44, amended 2026-12-16).

Provider protocol 1.3.0 keeps the hook's params and result as the open hook-base shapes and publishes what goes
inside them as `CadAppUnfoldInput` and `CadAppUnfoldOutput`, so the wire check leaves `input` and `output` unread.
These checks read them: the input before the request is sent, the output as the result arrives. The input's
`dxf` and `flatStep` destinations must be plain paths beneath `outDir`, by the rule `verify_artifacts` holds an
artifact to, and it names exactly one K model (`kFactor`, `kTable` or `kStandard`), which a schema that drops
unknown properties can't say. The rules below join `coverage` with `output`, the input and the artifacts, so no
schema of `output` can hold them, and they are checked here:

- a `pass` has an `output`: a pass with no flat pattern isn't one;
- a `pass` has no warnings: flatmat unfolds some parts it isn't sure of, such as a sharp bend with an assumed
  radius, and such a flat isn't a verified one;
- a `pass` has a verified artifact at each destination the input names, with its role: `dxf` for the DXF and
  `flat-step` for the flat STEP;
- a `readback` agrees exactly when it lists no problem, and a `pass` has none that disagrees;
- an `output` has the `check` its input asked for: a provider that ignored it, such as an older scalar-only one,
  returns no evidence for the rules it was asked to run;
- that `check` has a bend plan (`sequence`) only when its input named the press brake's `tooling`: a plan against
  tools the caller never named is no evidence about the machine (design-v8.7 §6, `bend.tooling_missing`);
- and it has either a plan or `DFM_TOOL_COLLISION` in `notRun`, never both and never neither: an input with
  `sequence` and `tooling` gets one of them, and so does any other, so a missing plan never reads as a search
  without collisions.

A `pass` without a `readback` is an older provider's reply, and stays valid, but its DXF is unchecked: it is handed
over as UNKNOWN with `UNCHECKED_DXF`, never as a pass.

The richer input, the K table, DIN 6935 and the check block, goes only to a provider that lists the feature
`rich-unfold` in its `initialize` reply (design-v8.7 §6 Sheet metal, C-24). An older provider would drop the
fields it doesn't know, unfold with no K at all or a K of its own, and return no evidence for the rules it was
asked to run, so such a request isn't sent: it is UNKNOWN with `sheet.provider_outdated`, naming each field that
needs the feature. A scalar-K request without a check goes to any provider.

A refused input is `provider.invalid_params`, as the wire check's refusal is; a refused output is
`infra.provider.output_invalid`, which makes the call's coverage UNKNOWN (`calls.py`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from benchhand_provider import contract

from benchhand_core.providers import sinks
from benchhand_core.providers.artifacts import VerifiedArtifact, relative_parts
from benchhand_core.providers.diagnostics import (
    PROVIDER_OUTPUT_INVALID,
    ProviderFailure,
    host_failure,
    provider_failure,
)
from benchhand_core.providers.negotiation import RICH_UNFOLD

if TYPE_CHECKING:
    from benchhand_core.providers.connection import HookRequest

UNFOLD_HOOK = ("cad-app", "unfold")
INPUT_DEFINITION = "CadAppUnfoldInput"
OUTPUT_DEFINITION = "CadAppUnfoldOutput"
DESTINATION_ROLES = (("dxf", "dxf"), ("flatStep", "flat-step"))
"""Each input field that names a file the provider writes, with the artifact role that file is listed under."""
PASS_WITHOUT_OUTPUT = "a cad-app/unfold pass has no output"
PASS_WITH_WARNINGS = "a cad-app/unfold pass has flatmat warnings"
PASS_WITHOUT_ARTIFACTS = "a cad-app/unfold pass lacks the artifacts its input names"
PASS_WITH_DISAGREEING_READBACK = (
    "a cad-app/unfold pass has a DXF readback that disagrees with the flat pattern"
)
CONTRADICTORY_READBACK = "a cad-app/unfold readback's agrees doesn't match its problems"
CHECK_MISSING = "a cad-app/unfold output lacks the check its input asked for"
PLAN_WITHOUT_TOOLING = "a cad-app/unfold check has a bend plan, but its input named no tooling"
COLLISION_UNACCOUNTED = (
    "a cad-app/unfold check has no bend plan and doesn't list DFM_TOOL_COLLISION as not run"
)
PLAN_NOT_RUN = "a cad-app/unfold check has a bend plan and lists DFM_TOOL_COLLISION as not run"
TOOL_COLLISION = "DFM_TOOL_COLLISION"
UNCHECKED_DXF = "the cad-app/unfold result has no readback, so its DXF is unchecked"
K_MODELS = ("kFactor", "kTable", "kStandard")
RICH_FIELDS = ("kTable", "kStandard", "check")
"""The input fields only a provider with `rich-unfold` reads."""
PROVIDER_OUTDATED = "sheet.provider_outdated"
OUTDATED = "provider-outdated"


def is_unfold(request: HookRequest) -> bool:
    return (request.kind, request.hook_id) == UNFOLD_HOOK


def outdated_refusal(request: HookRequest, features: frozenset[str]) -> ProviderFailure | None:
    """`sheet.provider_outdated` for a `cad-app/unfold` request with the richer input to a provider whose
    negotiated `features` lack `rich-unfold`, naming each field that needs it in `detail.needs`; None for any other
    request. The request isn't sent, so the call is UNKNOWN and never reads as a scalar unfold's pass."""
    if not is_unfold(request) or RICH_UNFOLD in features:
        return None
    needs = [field for field in RICH_FIELDS if field in request.params["input"]]
    if not needs:
        return None
    return ProviderFailure(
        OUTDATED,
        code=PROVIDER_OUTDATED,
        message=f"the provider doesn't list {RICH_UNFOLD}, so it can't take the cad-app/unfold input's "
        f"{', '.join(needs)}; the request isn't sent",
        detail={"needs": needs},
    )


def input_refusal(request: HookRequest) -> ProviderFailure | None:
    """The refusal of a `cad-app/unfold` request whose `input` breaks `CadAppUnfoldInput`, or names a destination
    that isn't a plain path beneath `outDir`, or None. Other hooks get None."""
    if not is_unfold(request):
        return None
    found = contract.check(INPUT_DEFINITION, request.params.get("input"))
    if not found:
        return _k_model_refusal(request.params["input"]) or _destination_refusal(request.params)
    first = found[0]
    return provider_failure(
        "invalid-params",
        f"the input of the cad-app/unfold request breaks {INPUT_DEFINITION} at {first.pointer or '/'}: "
        f"{sinks.cap(first.message, sinks.EXCERPT_BYTES)}",
        schema_path=first.schema_path,
        pointer=f"/input{first.pointer}",
    )


def _k_model_refusal(given: dict[str, Any]) -> ProviderFailure | None:
    """The refusal of a valid input that names no K model, or more than one, or None."""
    named = [field for field in K_MODELS if field in given]
    if len(named) == 1:
        return None
    return provider_failure(
        "invalid-params",
        f"the cad-app/unfold input must give exactly one of {', '.join(K_MODELS)}; it gives {len(named)}",
        pointer="/input",
    )


def _destination_refusal(params: dict[str, Any]) -> ProviderFailure | None:
    """The refusal of a valid input whose `dxf` or `flatStep` isn't a plain path beneath `outDir`, or None."""
    out_dir = params.get("outDir")
    if not isinstance(out_dir, str):
        return provider_failure(
            "invalid-params",
            "the cad-app/unfold request has no outDir for its destinations",
            pointer="/outDir",
        )
    for field, _ in DESTINATION_ROLES:
        path = params["input"].get(field)
        if path is None:
            continue
        try:
            relative_parts(out_dir, path)
        except ProviderFailure:
            return provider_failure(
                "invalid-params",
                f"the cad-app/unfold input {field} {sinks.cap(path, sinks.EXCERPT_BYTES)} is not a plain path "
                "beneath the request's outDir",
                pointer=f"/input/{field}",
            )
    return None


def checked_result(
    request: HookRequest, result: dict[str, Any], artifacts: tuple[VerifiedArtifact, ...]
) -> dict[str, Any]:
    """`result` with its `output` read as `CadAppUnfoldOutput` reads it (unknown fields dropped), for a
    `cad-app/unfold` call; other hooks' results unchanged. `request` is the one sent, whose input passed
    `input_refusal`, and `artifacts` are the result's, verified. Raises `provider-output-invalid` for an output that
    breaks the definition, for a pass without an output, with warnings or without its artifacts, for a readback
    that contradicts itself or a pass whose readback disagrees, for an output without the check its input asked
    for, and for a check with a bend plan its input gave no tooling for, or with both or neither of a plan and
    `DFM_TOOL_COLLISION` in `notRun`. A pass without a readback comes back as UNKNOWN with `UNCHECKED_DXF`."""
    if not is_unfold(request):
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
    _check_evidence(request.params, output)
    if not passed:
        return {**result, "output": output}
    _check_pass(request.params, output, artifacts)
    if "readback" not in output:
        return {**result, "coverage": {"status": "unknown", "reason": UNCHECKED_DXF}, "output": output}
    return {**result, "output": output}


def _check_evidence(params: dict[str, Any], output: dict[str, Any]) -> None:
    """Raise `provider-output-invalid` for a readback whose `agrees` doesn't match its problems, for an output
    without the `check` its input asked for, and for a check whose bend plan the input doesn't account for."""
    readback = output.get("readback")
    if readback is not None and readback["agrees"] == bool(readback["problems"]):
        raise host_failure(
            PROVIDER_OUTPUT_INVALID,
            f"{CONTRADICTORY_READBACK}: agrees is {str(readback['agrees']).lower()} with "
            f"{len(readback['problems'])} problems",
        )
    if "check" not in params["input"]:
        return
    if "check" not in output:
        raise host_failure(PROVIDER_OUTPUT_INVALID, CHECK_MISSING)
    _check_plan(params["input"]["check"], output["check"])


def _check_plan(asked: dict[str, Any], check: dict[str, Any]) -> None:
    """Raise `provider-output-invalid` for a bend plan the input gave no tooling for, and for a check with both or
    neither of a plan and `DFM_TOOL_COLLISION` in `notRun`."""
    not_run = any(each["code"] == TOOL_COLLISION for each in check["notRun"])
    if "sequence" not in check:
        if not not_run:
            raise host_failure(PROVIDER_OUTPUT_INVALID, COLLISION_UNACCOUNTED)
        return
    if "tooling" not in asked:
        raise host_failure(PROVIDER_OUTPUT_INVALID, PLAN_WITHOUT_TOOLING)
    if not_run:
        raise host_failure(PROVIDER_OUTPUT_INVALID, PLAN_NOT_RUN)


def _check_pass(
    params: dict[str, Any], output: dict[str, Any], artifacts: tuple[VerifiedArtifact, ...]
) -> None:
    """Raise `provider-output-invalid` for a pass with flatmat warnings, with a readback that disagrees, or without
    a verified artifact, with its role, at each destination its input names."""
    if output["warnings"]:
        codes = ", ".join(each["code"] for each in output["warnings"])
        raise host_failure(
            PROVIDER_OUTPUT_INVALID, f"{PASS_WITH_WARNINGS}: {sinks.cap(codes, sinks.EXCERPT_BYTES)}"
        )
    if not output.get("readback", {"agrees": True})["agrees"]:
        raise host_failure(PROVIDER_OUTPUT_INVALID, PASS_WITH_DISAGREEING_READBACK)
    held = {(artifact.name, artifact.role) for artifact in artifacts}
    missing = []
    for field, role in DESTINATION_ROLES:
        if field not in params["input"]:
            continue
        name = "/".join(relative_parts(params["outDir"], params["input"][field]))
        if (name, role) not in held:
            missing.append(f"{role} {name}")
    if missing:
        raise host_failure(
            PROVIDER_OUTPUT_INVALID,
            f"{PASS_WITHOUT_ARTIFACTS}: {sinks.cap(', '.join(missing), sinks.EXCERPT_BYTES)}",
        )
