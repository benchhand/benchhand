# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The host's check of a `solver/render` call's input (design-v8.8 §M6.8; M6.8b, bead bhn-bn3w.9.23).

The hook's params are the open hook-base shape, and the protocol publishes what goes inside them as
`SolverRenderInput`, so the wire check leaves `input` unread. This reads it before the request is sent, as
`density.py` does for `solver/density`: the input must hold to `SolverRenderInput`, and its `image` must be a plain path
beneath `outDir`, by the rule `verify_artifacts` holds an artifact to, and not the input's `results`, its solve's
`mesh` or `groupMap`, or a path inside one, since the provider writes the picture there.

A refused input is `provider.invalid_params`, as the wire check's refusal is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from benchhand_provider import contract

from benchhand_core.providers import sinks
from benchhand_core.providers.artifacts import relative_parts
from benchhand_core.providers.density import overlaps
from benchhand_core.providers.diagnostics import ProviderFailure, provider_failure

if TYPE_CHECKING:
    from benchhand_core.providers.connection import HookRequest

RENDER_HOOK = ("solver", "render")
INPUT_DEFINITION = "SolverRenderInput"
SOURCES = (("results",), ("solve", "mesh"), ("solve", "groupMap"))
"""The input fields, by path, that name a file the provider reads, which its `image` must not be or lie inside."""


def input_refusal(request: HookRequest) -> ProviderFailure | None:
    """The refusal of a `solver/render` request whose `input` breaks `SolverRenderInput`, or whose `image` isn't a
    plain path beneath `outDir` or is a file the render reads, or None. Other hooks get None."""
    if (request.kind, request.hook_id) != RENDER_HOOK:
        return None
    found = contract.check(INPUT_DEFINITION, request.params.get("input"))
    if not found:
        return _image_refusal(request.params)
    first = found[0]
    return provider_failure(
        "invalid-params",
        f"the input of the solver/render request breaks {INPUT_DEFINITION} at {first.pointer or '/'}: "
        f"{sinks.cap(first.message, sinks.EXCERPT_BYTES)}",
        schema_path=first.schema_path,
        pointer=f"/input{first.pointer}",
    )


def _image_refusal(params: dict[str, Any]) -> ProviderFailure | None:
    out_dir = params.get("outDir")
    if not isinstance(out_dir, str):
        return provider_failure(
            "invalid-params", "the solver/render request has no outDir for its image", pointer="/outDir"
        )
    render_input = params["input"]
    image = render_input["image"]
    shown = sinks.cap(image, sinks.EXCERPT_BYTES)
    try:
        relative_parts(out_dir, image)
    except ProviderFailure:
        return provider_failure(
            "invalid-params",
            f"the solver/render input image {shown} is not a plain path beneath the request's outDir",
            pointer="/input/image",
        )
    for path in SOURCES:
        source = _at(render_input, path)
        if isinstance(source, str) and overlaps(image, source):
            return provider_failure(
                "invalid-params",
                f"the solver/render input image {shown} is the input's {'.'.join(path)} or lies inside it, so "
                "writing the picture would replace a file the render reads",
                pointer="/input/image",
            )
    return None


def _at(body: dict[str, Any], path: tuple[str, ...]) -> object:
    found: object = body
    for key in path:
        found = found.get(key) if isinstance(found, dict) else None
    return found
