# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's checks of a `solver/density` call's bodies (design-v8.7 §6 Topology optimisation, M3.21).

The hook's params and result are the open hook-base shapes, and the protocol publishes what goes inside them as
`SolverDensityInput` and `SolverDensityOutput`, so the wire check leaves `input` and `output` unread. These checks
read them, as `unfold.py` does for `cad-app/unfold`: the input before the request is sent, the output as the result
arrives.

The input must hold to `SolverDensityInput`, and its `field` must be a plain path beneath `outDir`, by the rule
`verify_artifacts` holds an artifact to. The provider writes the field by renaming a new file onto that name, so a
`field` that resolves to the input's `mesh` or `groupMap`, or lies inside one, is refused too: publishing the field
would replace the core's copy the run reads. It is compared by the resolved path, and by the file itself when both
exist, so a link or another spelling of one name on a case-insensitive file system doesn't get past.

Four rules join `coverage` with `output` and the artifacts, so no schema of `output` can hold them:

- a result has an `output`: a refusal carries its code there, and a run its figures;
- a result is never a `pass`: a density field is a suggestion, and FEA judges the part modelled from it;
- a result with run figures lists a verified artifact at the input's `field`, with role `density-field`;
- a refusal, with no figures, lists no `density-field`: a refusal writes no field.

A refused input is `provider.invalid_params`, as the wire check's refusal is; a refused output is
`infra.provider.output_invalid`, which makes the call's coverage UNKNOWN (`calls.py`).
"""

from __future__ import annotations

import os
from pathlib import Path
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

if TYPE_CHECKING:
    from benchhand_core.providers.connection import HookRequest

DENSITY_HOOK = ("solver", "density")
INPUT_DEFINITION = "SolverDensityInput"
OUTPUT_DEFINITION = "SolverDensityOutput"
FIELD_ROLE = "density-field"
SOURCES = ("mesh", "groupMap")
"""The input fields that name a file the provider reads, which its `field` must not replace."""
FIGURES = ("iterations", "compliance", "achievedVolumeFraction", "elements")
"""The run figures of `SolverDensityOutput`, which a run has and a refusal hasn't."""
WITHOUT_OUTPUT = "a solver/density result has no output"
AS_A_PASS = "a solver/density result is a pass, but a density field is a suggestion and never a check"
FIGURES_WITHOUT_FIELD = (
    "a solver/density result with run figures lacks its density-field at the input's field"
)
REFUSAL_WITH_FIELD = "a solver/density refusal lists a density-field, but a refusal writes no field"


def is_density(request: HookRequest) -> bool:
    return (request.kind, request.hook_id) == DENSITY_HOOK


def input_refusal(request: HookRequest) -> ProviderFailure | None:
    """The refusal of a `solver/density` request whose `input` breaks `SolverDensityInput`, or whose `field`
    isn't a plain path beneath `outDir` or resolves to an input it reads, or None. Other hooks get None."""
    if not is_density(request):
        return None
    found = contract.check(INPUT_DEFINITION, request.params.get("input"))
    if not found:
        return _field_refusal(request.params)
    first = found[0]
    return provider_failure(
        "invalid-params",
        f"the input of the solver/density request breaks {INPUT_DEFINITION} at {first.pointer or '/'}: "
        f"{sinks.cap(first.message, sinks.EXCERPT_BYTES)}",
        schema_path=first.schema_path,
        pointer=f"/input{first.pointer}",
    )


def _field_refusal(params: dict[str, Any]) -> ProviderFailure | None:
    """The refusal of a valid input whose `field` isn't a plain path beneath `outDir`, or names a file it reads,
    or None."""
    out_dir = params.get("outDir")
    if not isinstance(out_dir, str):
        return provider_failure(
            "invalid-params", "the solver/density request has no outDir for its field", pointer="/outDir"
        )
    density_input = params["input"]
    field = density_input["field"]
    shown = sinks.cap(field, sinks.EXCERPT_BYTES)
    try:
        relative_parts(out_dir, field)
    except ProviderFailure:
        return provider_failure(
            "invalid-params",
            f"the solver/density input field {shown} is not a plain path beneath the request's outDir",
            pointer="/input/field",
        )
    for source in SOURCES:
        if overlaps(field, density_input[source]):
            return provider_failure(
                "invalid-params",
                f"the solver/density input field {shown} is the input's {source} or lies inside it, so writing "
                "the field would replace a file the run reads",
                pointer="/input/field",
            )
    return None


def overlaps(destination: str, source: str) -> bool:
    """Whether `destination` resolves to `source` or to a path inside it, or is the same file."""
    target, read = Path(os.path.realpath(destination)), Path(os.path.realpath(source))
    if target == read or target.is_relative_to(read):
        return True
    try:
        return os.path.samefile(destination, source)
    except OSError:  # one of them doesn't exist, so they aren't one file
        return False


def checked_result(
    request: HookRequest, result: dict[str, Any], artifacts: tuple[VerifiedArtifact, ...]
) -> dict[str, Any]:
    """`result` with its `output` read as `SolverDensityOutput` reads it (unknown fields dropped), for a
    `solver/density` call; other hooks' results unchanged. `request` is the one sent, whose input passed
    `input_refusal`, and `artifacts` are the result's, verified. Raises `provider-output-invalid` for a result
    that breaks one of the rules above."""
    if not is_density(request):
        return result
    if "output" not in result:
        raise host_failure(PROVIDER_OUTPUT_INVALID, WITHOUT_OUTPUT)
    output, found = contract.receive(OUTPUT_DEFINITION, result["output"])
    if found:
        first = found[0]
        raise host_failure(
            PROVIDER_OUTPUT_INVALID,
            f"the output of the solver/density result breaks {OUTPUT_DEFINITION} at {first.pointer or '/'}: "
            f"{sinks.cap(first.message, sinks.EXCERPT_BYTES)}",
            schema_path=first.schema_path,
            pointer=f"/output{first.pointer}",
        )
    if result["coverage"]["status"] == "pass":
        raise host_failure(PROVIDER_OUTPUT_INVALID, AS_A_PASS)
    _check_field(request.params, output, artifacts)
    return {**result, "output": output}


def _check_field(
    params: dict[str, Any], output: dict[str, Any], artifacts: tuple[VerifiedArtifact, ...]
) -> None:
    """Raise `provider-output-invalid` for a run without its verified field at the input's `field`, with its
    role, and for a refusal that lists a field."""
    name = "/".join(relative_parts(params["outDir"], params["input"]["field"]))
    fields = [artifact.name for artifact in artifacts if artifact.role == FIELD_ROLE]
    if any(figure in output for figure in FIGURES):
        if name not in fields:
            raise host_failure(
                PROVIDER_OUTPUT_INVALID, f"{FIGURES_WITHOUT_FIELD}: {sinks.cap(name, sinks.EXCERPT_BYTES)}"
            )
    elif fields:
        raise host_failure(
            PROVIDER_OUTPUT_INVALID,
            f"{REFUSAL_WITH_FIELD}: {sinks.cap(', '.join(fields), sinks.EXCERPT_BYTES)}",
        )
