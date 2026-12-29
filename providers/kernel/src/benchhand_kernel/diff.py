# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``diff`` operation of ``kernel/inspect`` (spec 016, FR-039 to FR-041, FR-067; research R13; IR-201).

The host's fast path settles each part whose STEP data sections hash equal, and sends the rest as ``input.pairs``
with ``input.budget_s``, the budget in force. ``serve_diff`` answers with one ``DiffRow`` per pair, in part-number
order, and nothing else: the host merges them with its own rows into the ``VersionDiffResult``.

- **Added and removed.** A pair with only ``b`` is ``added``, one with only ``a`` ``removed``; nothing is compared.
- **The exact partition.** Each pair with both versions runs in a worker of the pool (``benchhand_kernel.pool``), one
  part per worker at a time, never on the request's thread: ``compare``, in the worker, reads both STEP files from
  their verified bytes and gives the common and the two cuts (``measure.partition``). No volume only one version holds
  is ``unchanged`` by ``exact``; any other result is ``changed`` with its three volumes.
- **The budget.** It runs from the moment the provider read the request, so transport time comes out of the host's
  headroom. When it runs out, each worker still on a part is killed at once and its part is ``unknown`` with the
  reason ``budget``; its partial result is dropped. Each part no worker reached is ``unknown`` with the reason
  ``budget`` too: this provider runs no voxel fallback, so no part is ever ``approximate`` (FR-040 allows a part the
  budget doesn't reach to be reported unknown, and FR-067's fallback cap has nothing to bound). Every row a worker
  returned before the deadline is kept.
- **A failure** on one part, an input file it can't use, a Boolean OCCT reports failed or a worker that dies, is an
  ``error`` row for that part with method ``exact`` and the failure's text, and the diff goes on with the others.

The coverage is ``pass`` when every row is decided, and ``unknown`` with a reason that counts the rows that aren't
when one is ``unknown`` or ``error``. No output holds a verdict (IR-201). The provider writes only a private folder it makes
under ``outDir/scratch`` (``inspection.scratch``, which refuses a link there) for the pool's scratch, and removes it
before it answers."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import (
    Coverage,
    KernelDiffInput,
    KernelFileRef,
    KernelIdentity,
    KernelInspectOutput,
    Status,
)
from benchhand_provider import Context, HookParamsBase, HookResultBase

from benchhand_kernel import measure, quiet
from benchhand_kernel.build import run_pool
from benchhand_kernel.capture import Forwarder
from benchhand_kernel.inspection import (
    QUERY_INVALID,
    Refusal,
    Work,
    read_copy,
    refused,
    scratch,
    verified_copy,
)
from benchhand_kernel.pool import PART_STOPPED, PART_UNREACHED, PartJob, PartOutcome, Pool

WORK = "benchhand_kernel.diff:compare"
"""The work function each diff worker runs on one pair."""
MAX_MESSAGE = 4000
BUDGET_CODES = frozenset({PART_STOPPED, PART_UNREACHED})
"""The pool's codes for a part the budget stopped or didn't reach: each is ``unknown`` with the reason ``budget``."""


def _shape(verified: Path, what: str) -> Any:
    shapes = read_copy(verified, what)
    if len(shapes) != 1:
        raise Refusal("kernel.input_unreadable", f"{what} holds {len(shapes)} shapes, not one")
    return shapes[0]


def compare(request: dict[str, Any]) -> dict[str, Any]:
    """The worker's half: the row of one part from its two STEP files, ``request['a']`` and ``request['b']``, each a
    ``KernelFileRef``, read in the part's scratch folder, the working directory. Both files are verified before OCCT
    is loaded. An input the provider can't use is an ``error`` value; anything else that goes wrong raises, and the
    pool reports it."""
    pn = request["pn"]
    what = {side: f"the STEP of {pn} in version {side}" for side in ("a", "b")}
    try:
        copies = {
            side: verified_copy(
                KernelFileRef.model_validate(request[side]),
                Work(Path.cwd(), Path(request["root"])),
                what[side],
            )
            for side in ("a", "b")
        }
        quiet.install()
        a, b = (_shape(copies[side], what[side]) for side in ("a", "b"))
    except Refusal as refusal:
        return {"error": f"{refusal.code}: {refusal.message}", "logs": quiet.drain()}
    shared, a_only, b_only = measure.partition(a, b)
    logs = quiet.drain()
    if a_only == 0.0 and b_only == 0.0:
        return {"row": {"pn": pn, "state": "unchanged", "method": "exact"}, "logs": logs}
    volumes = {"shared_mm3": shared, "a_only_mm3": a_only, "b_only_mm3": b_only}
    return {"row": {"pn": pn, "state": "changed", "method": "exact", **volumes}, "logs": logs}


def _error(pn: str, message: str) -> dict[str, Any]:
    return {
        "pn": pn,
        "state": "error",
        "method": "exact",
        "message": (message or "the comparison failed")[:MAX_MESSAGE],
    }


def row_of(outcome: PartOutcome) -> dict[str, Any]:
    """The ``DiffRow`` of one pool outcome."""
    pn, failure = outcome.pn, outcome.error
    if failure is not None and failure.code in BUDGET_CODES:
        return {"pn": pn, "state": "unknown", "method": "unknown", "reason": "budget"}
    if failure is not None:
        return _error(pn, failure.message or failure.type)
    value = outcome.value if isinstance(outcome.value, dict) else {}
    if isinstance(value.get("row"), dict):
        return value["row"]
    return _error(pn, str(value.get("error", "")))


def _presence(pn: str, a: Any, b: Any) -> dict[str, Any] | None:
    """The row of a part only one version has, or None when both have it."""
    if a is None:
        return {"pn": pn, "state": "added"}
    if b is None:
        return {"pn": pn, "state": "removed"}
    return None


def _coverage(rows: Sequence[dict[str, Any]]) -> Coverage:
    undecided = [row["pn"] for row in rows if row["state"] in ("unknown", "error")]
    if not undecided:
        return Coverage(status=Status.pass_)
    listed = ", ".join(undecided[:5]) + (f" and {len(undecided) - 5} more" if len(undecided) > 5 else "")
    return Coverage(
        status=Status.unknown,
        reason=f"{len(undecided)} of {len(rows)} parts have no comparison: {listed}",
    )


def serve_diff(  # noqa: PLR0913 - the request, its context and when it was read; the work function for a test
    request: KernelDiffInput,
    params: HookParamsBase,
    ctx: Context,
    kernel: KernelIdentity,
    started: float,
    work: str = WORK,
    sys_path: Sequence[str] = (),
) -> HookResultBase:
    """Answer a ``diff`` request read at ``started``, a ``time.monotonic()`` value, within ``request.budget_s`` of
    it. ``work`` and ``sys_path`` name the pool's work function, ``compare`` unless a test gives its own."""
    names = [pair.pn for pair in request.pairs]
    if len(set(names)) != len(names):
        return refused("diff", Refusal(QUERY_INVALID, "the pairs name a part number twice"), kernel)
    try:
        with scratch(Path(params.out_dir), Path(params.project_root)) as private:
            rows = _rows(request, params, ctx, started, private.folder, work, sys_path)
    except Refusal as refusal:
        return refused("diff", refusal, kernel)
    ordered = [rows[pn] for pn in sorted(rows)]
    output = KernelInspectOutput.model_validate(
        {"operation": "diff", "kernel": kernel.model_dump(mode="json"), "rows": ordered}
    )
    return HookResultBase(
        coverage=_coverage(ordered),
        artifacts=[],
        output=output.model_dump(mode="json", by_alias=True, exclude_none=True),
    )


def _rows(  # noqa: PLR0913 - what serve_diff holds, and the pool's private folder
    request: KernelDiffInput,
    params: HookParamsBase,
    ctx: Context,
    started: float,
    folder: Path,
    work: str,
    sys_path: Sequence[str],
) -> dict[str, dict[str, Any]]:
    """The row of each pair by part number. The pool runs in ``folder``, a folder made for this request, so its
    scratch is never a path the project holds."""
    rows: dict[str, dict[str, Any]] = {}
    jobs: list[PartJob] = []
    for pair in request.pairs:
        presence = _presence(pair.pn, pair.a, pair.b)
        if presence is not None:
            rows[pair.pn] = presence
            continue
        refs = {
            side: geometry.step.model_dump(mode="json") for side, geometry in (("a", pair.a), ("b", pair.b))
        }
        jobs.append(PartJob(pair.pn, {"pn": pair.pn, "root": params.project_root, **refs}))
    if jobs:
        pool = Pool(folder, work, sys_path=sys_path, on_done=Forwarder(ctx).outcome)
        for outcome in run_pool(pool, jobs, ctx, started + request.budget_s):
            rows[outcome.pn] = row_of(outcome)
    return rows
