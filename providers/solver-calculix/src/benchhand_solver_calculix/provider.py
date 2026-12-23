# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The solver-calculix provider: static analysis with gmsh and CalculiX, run as separate processes (design-v8.7 §6
Static analysis; M3.14).

What this provider does so far:

- It finds gmsh and ccx, in the pinned FreeCAD install that ``benchhand setup`` manages or on ``PATH``, and accepts only the
  versions of ``catalogue`` (``locate``). It keys its environment over both binaries' bytes and versions (``key``).
- Its ``probe`` entry reports both versions, the environment key and the GPL notice. It is never ``pass`` yet: a
  version is what a program prints about itself, and nothing has asked either tool to mesh or solve. With both tools
  there in an accepted version it is ``unknown`` with ``fea.solver_unverified``, and it says each version is
  self-reported. With a tool missing or refused it is ``unknown`` with ``fea.solver_missing`` or, for a version read
  that passed its bound, ``fea.timeout``.
- Its ``solver/solve`` hook is ``unknown`` and never a number. With a tool missing the reason is
  ``fea.solver_missing``. With both there, the meshing, the deck and the results aren't built yet.

Every run of a tool goes through ``runs.run_tool``: bounded in time and output, single-threaded, its process group
ended. A run past its time bound is ``fea.timeout``.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from benchhand_provider import (
    CliRunParams,
    Context,
    Coverage,
    HookParamsBase,
    HookResultBase,
    Needs,
    Provider,
    ProviderOptions,
)

from benchhand_solver_calculix import __version__
from benchhand_solver_calculix.key import environment_key
from benchhand_solver_calculix.locate import Located, locate
from benchhand_solver_calculix.notice import NOTICE

NAME = "solver-calculix"
PROBE = "probe"
NOT_BUILT = "the static solve isn't built in this provider yet: it has no meshing, deck or results, so no value is given"

provider = Provider(
    NAME,
    __version__,
    ProviderOptions(
        needs=Needs(freecad=False, chromium=False, network=False),
        optional_features=("progress", "cancel", "project-root"),
        max_in_flight=1,
    ),
)


def _unknown(reason: str, output: dict[str, Any] | None = None) -> HookResultBase:
    coverage = Coverage.model_validate({"status": "unknown", "reason": reason})
    return HookResultBase(coverage=coverage, artifacts=[], output=output)


def _located(environ: Mapping[str, str], out_dir: str, ctx: Context) -> Located:
    """The tools, looked up with the request's ``outDir`` as the working folder of each version read."""
    return locate(environ, Path(out_dir), check=ctx.raise_if_cancelled)


def report(located: Located) -> dict[str, Any]:
    """What ``probe`` says: each tool found with its version, the sha256 of its bytes and where it came from, each
    one missing with why, each FreeCAD install folder skipped with why, the environment key when both are there,
    and the notice."""
    tools = {
        found.tool.name: {
            "reportedVersion": found.version,
            "versionSource": "self-reported",
            "sha256": found.sha256,
            "place": found.place.value,
            "path": str(found.executable),
        }
        for found in located.found
    }
    body: dict[str, Any] = {
        "tools": tools,
        "missing": {item.tool.name: {"code": item.code, "reason": item.reason} for item in located.missing},
        "skippedInstalls": [{"folder": str(item.folder), "reason": item.reason} for item in located.skipped],
        "verified": False,
        "notice": NOTICE,
    }
    if located.ready:
        body["environmentKey"] = environment_key(located)
    return body


@provider.cli(PROBE)
def probe(params: CliRunParams, ctx: Context) -> HookResultBase:
    located = _located(os.environ, params.out_dir, ctx)
    output = report(located)
    return _unknown(located.reason() if not located.ready else located.unverified(), output)


@provider.hook("solver", "solve")
def solve(params: HookParamsBase, ctx: Context) -> HookResultBase:
    located = _located(os.environ, params.out_dir, ctx)
    # STUB(bhn-ni4ib.16): meshing, the deck writer and the result parser are M3.15 and M3.16. Until they are
    # built the hook gives no value, and so no credit.
    return _unknown(NOT_BUILT if located.ready else located.reason())
