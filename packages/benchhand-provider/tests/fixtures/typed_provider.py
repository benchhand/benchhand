# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A provider on the runtime that serves ``kernel/inspect`` for the ``measure`` operation, whose contract types
its ``input`` and ``output`` (``KernelInspectInput``, ``KernelInspectOutput``), for the kit's ``call`` tests.
``python typed_provider.py <mode>``: ``ok`` answers 5 mm, and every other mode is a defect the envelope alone
doesn't show, in the first or the second call of a pair. ``section`` writes ``section.svg`` as an artifact and
``empty-section`` writes it with no bytes. Every result says ``nondeterministic``, so the kit
never compares the two and only the checks on each reply can fail one."""

from __future__ import annotations

import sys
from typing import Any

from benchhand_provider import (
    Context,
    Coverage,
    HookParamsBase,
    HookResultBase,
    Needs,
    Provider,
    ProviderOptions,
)

MODE = sys.argv[1]
CALLS = {"count": 0}

provider = Provider(
    "typed", "0.0.0", ProviderOptions(needs=Needs(freecad=False, chromium=False, network=False))
)


def _output(distance: float) -> dict[str, Any]:
    return {
        "operation": "measure",
        "kernel": {"name": "cadquery", "version": "1"},
        "values": {"distance_mm": distance, "method": "exact"},
    }


def _answer(second: bool) -> dict[str, Any] | None:
    """The ``output`` of this call, or ``None`` for none."""
    if MODE == "no-output" or (MODE == "second-no-output" and second):
        return None
    if MODE == "invalid-output":
        return {"operation": "measure"}
    wrong = MODE == "wrong-distance" or (MODE == "second-wrong-distance" and second)
    return _output(9.0 if wrong else 5.0)


@provider.hook("kernel", "inspect")
def inspect(params: HookParamsBase, ctx: Context) -> HookResultBase:
    CALLS["count"] += 1
    second = CALLS["count"] % 2 == 0
    if MODE == "second-errors" and second:
        raise RuntimeError("the second call fails")
    artifacts = []
    if MODE in ("section", "empty-section"):
        drawing = b"" if MODE == "empty-section" else b"<svg/>"
        artifacts.append(ctx.write_artifact("section.svg", drawing, "image/svg+xml", "section"))
    return HookResultBase(
        coverage=Coverage.model_validate({"status": "pass"}),
        artifacts=artifacts,
        nondeterministic=True,
        output=_answer(second),
    )


if __name__ == "__main__":
    provider.run()
