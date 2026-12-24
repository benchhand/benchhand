# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The two solver providers of a topology run, for the core's tests (design-v8.7 §6 Topology optimisation; M3.21):
``python fake_solver_provider.py <name> <mode> <log>``. As ``solver-calculix`` it serves ``solver/mesh``, and as
``topopt-scikit`` ``solver/density``. Neither runs a solver: the mesh is a fixed MSH 4.1 file, ``topopt_support.MESH``,
of 4 tetrahedra on 5 nodes, whose volumes are 1, 1, 4 and 1.5 sixths of a cubic mm, and each requested group holds
nodes 1 to 3 and elements 1 and 2; the field has one value for each of the 4 elements, with elements 1 and 2, the kept
ones, at 1, and element 3 at 0.25, so it keeps 0.4 of the volume, the fraction the reply says. A run converges after 7
iterations, with a last compliance change of 0.001 %.

The density hook reads the mesh file and the group map it is sent, refuses a mesh whose sha256 isn't the one named,
and writes the field. Each hook appends a line of JSON to ``<log>``: its hook, its mesh path and its out dir, and for
``solver/mesh`` the STEP's path and the sha256 of its bytes, so a test can tell which files each provider was sent.
``<mode>`` is one way the hook is wrong or refuses, or ``ok``:

- ``refuse-mesh``: ``solver/mesh`` is a ``fail`` with ``fea.feature_unknown``;
- ``stale-map``: the group map names another mesh's digest;
- ``swapped-groups``: the group map lists its groups in the other order;
- ``miscount``: the mesh output counts one node fewer in each group than the map holds;
- ``second-order``: the mesh output says it is second order;
- ``empty-keep``: the keep group's faces are owned by no tetrahedron: it holds nodes 1 to 3 and no element, and the
  mesh output counts the same;
- ``no-support``: ``solver/density`` is a ``fail`` with ``topopt.no_support``, and no field;
- ``not-converged``: the run stopped after 7 iterations, with ``topopt.not_converged`` and its field;
- ``coverage-fail``: a converged run with its figures and field, under a ``fail`` coverage;
- ``short-history``: a converged run of 7 iterations with 6 compliance values;
- ``unconverged-history``: a converged run whose last compliance change is 0.14 %, over the 0.1 % criterion;
- ``out-of-range``: the field holds a density of 1.5;
- ``short``: the field holds 3 values, not 4;
- ``keep-soft``: kept element 2 has a density of 0.5;
- ``id-missing``: the field's element ids leave out the kept element 2, with 4 values still;
- ``id-duplicate``: the field lists element 1 twice and element 2 not at all;
- ``foreign-id``: the field's ids are 1, 2, 3 and 5, with the kept 1 and 2 at 1: element 4 of the mesh is missing,
  and 5 isn't the mesh's;
- ``all-solid``: every density is 1, so the field keeps all of the volume, but the reply still says 0.4;
- ``other-field``: a converged run whose field holds other densities than ``ok``'s, keeping 0.4 of the volume too;
- ``huge-field``: the field is padded past the host's 64 MiB cap on a density field."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from benchhand_contracts.models.provider.protocol_schema import Status
from benchhand_provider import (
    Context,
    Coverage,
    HookParamsBase,
    HookResultBase,
    Needs,
    Provider,
    ProviderOptions,
)
from topopt_support import MESH, vtu

NAME, MODE, LOG = sys.argv[1], sys.argv[2], Path(sys.argv[3])
ELEMENTS = 4
provider = Provider(
    NAME,
    "1.0.0",
    ProviderOptions(
        needs=Needs(freecad=False, chromium=False, network=False),
        max_in_flight=1,
        optional_features=("progress", "artifacts", "cancel", "project-root"),
    ),
)


def _log(hook: str, params: HookParamsBase, ctx: Context) -> None:
    assert isinstance(params.input, dict)
    line = {"hook": hook, "mesh": params.input["mesh"], "outDir": str(ctx.out_dir)}
    if hook == "mesh":
        step = params.input["step"]
        line |= {"step": step, "stepSha256": hashlib.sha256(Path(step).read_bytes()).hexdigest()}
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


def _name(ctx: Context, path: str) -> str:
    return Path(path).relative_to(ctx.out_dir).as_posix()


def mesh(params: HookParamsBase, ctx: Context) -> HookResultBase:
    assert isinstance(params.input, dict)
    _log("mesh", params, ctx)
    if MODE == "refuse-mesh":
        reason = "fea.feature_unknown: feature load_strip of the part's features.json resolves to no face of the STEP"
        return HookResultBase(coverage=Coverage(status=Status.fail, reason=reason), artifacts=[])
    digest = "0" * 64 if MODE == "stale-map" else hashlib.sha256(MESH).hexdigest()
    groups = [
        {**each, "nodes": [1, 2, 3], "elements": [] if _empty(each) else [1, 2]}
        for each in params.input["groups"]
    ]
    if MODE == "swapped-groups":
        groups.reverse()
    group_map = json.dumps({"meshSha256": digest, "groups": groups}).encode()
    counts = [
        {"id": each["id"], "nodes": 2 if MODE == "miscount" else 3, "elements": 0 if _empty(each) else 2}
        for each in params.input["groups"]
    ]
    output = {
        "gmshVersion": "4.15.0",
        "order": 2 if MODE == "second-order" else 1,
        "nodes": 5,
        "elements": ELEMENTS,
        "groups": counts,
        "quality": {"worst": 0.5, "mean": 0.75},
    }
    artifacts = [
        ctx.write_artifact(_name(ctx, params.input["mesh"]), MESH, "text/x-gmsh-msh", "mesh"),
        ctx.write_artifact(_name(ctx, params.input["groupMap"]), group_map, "application/json", "group-map"),
    ]
    return HookResultBase(
        coverage=Coverage(status=Status.unknown, reason="meshed"), artifacts=artifacts, output=output
    )


def _empty(group: dict[str, object]) -> bool:
    return MODE == "empty-keep" and group["role"] == "keep"


def density(params: HookParamsBase, ctx: Context) -> HookResultBase:
    assert isinstance(params.input, dict)
    _log("density", params, ctx)
    sent = params.input
    assert hashlib.sha256(Path(sent["mesh"]).read_bytes()).hexdigest() == sent["meshSha256"]
    assert (
        json.loads(Path(sent["groupMap"]).read_bytes())["meshSha256"] == sent["meshSha256"]
        or MODE == "stale-map"
    )
    if MODE == "no-support":
        output = {"converged": False, "code": "topopt.no_support", "libraryVersion": "0.3.15"}
        reason = "topopt.no_support: a case holds no group"
        return HookResultBase(
            coverage=Coverage(status=Status.fail, reason=reason), artifacts=[], output=output
        )
    converged = MODE != "not-converged"
    output = {
        "converged": converged,
        **({} if converged else {"code": "topopt.not_converged"}),
        "iterations": 7,
        "compliance": COMPLIANCE.get(MODE, [9.0, 8.0, 7.5, 7.25, 7.2, 7.19, 7.1899]),
        "achievedVolumeFraction": 0.4,
        "elements": ELEMENTS,
        "libraryVersion": "0.3.15",
    }
    artifacts = [
        ctx.write_artifact(
            _name(ctx, sent["field"]), _field(), "application/vnd.kitware.vtu+xml", "density-field"
        )
    ]
    reason = (
        "a density field is a suggestion"
        if converged
        else "topopt.not_converged: a density field is a suggestion"
    )
    status = Status.fail if MODE == "coverage-fail" else Status.unknown
    return HookResultBase(coverage=Coverage(status=status, reason=reason), artifacts=artifacts, output=output)


COMPLIANCE = {
    "short-history": [9.0, 8.0, 7.5, 7.25, 7.2, 7.19],
    "unconverged-history": [9.0, 8.0, 7.5, 7.25, 7.2, 7.19, 7.18],
}
VALUES = {
    "out-of-range": [1.0, 1.0, 1.5, 0.0],
    "short": [1.0, 1.0, 0.0],
    "keep-soft": [1.0, 0.5, 0.25, 0.0],
    "other-field": [1.0, 1.0, 0.1, 0.4],
    "all-solid": [1.0, 1.0, 1.0, 1.0],
}
IDS = {"id-missing": [1, 3, 4, 5], "id-duplicate": [1, 1, 3, 4], "foreign-id": [1, 2, 3, 5]}


def _field() -> bytes:
    values = VALUES.get(MODE, [1.0, 1.0, 0.25, 0.0])
    data = vtu(values, ids=IDS.get(MODE))
    return data + b" " * (64 * 1024**2) if MODE == "huge-field" else data


provider.hook("solver", "mesh" if NAME == "solver-calculix" else "density")(
    mesh if NAME == "solver-calculix" else density
)

if __name__ == "__main__":
    provider.run()
