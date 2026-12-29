# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The compare route of the read API, ``GET /api/diff/<A>-<B>`` (design-v8.8-m6 §M6.1 Compare; bead bhn-bn3w.9.2).

The body is ``serve/diff``'s ``ServeCompare``: ``version.diff``'s entity diff from A to B, read at the
commits the sides pinned (:func:`~benchhand_core.project.version_diff.diff_tags`), merged with the geometry
of the two kept builds, one row per part of either saved tree's manifest, by part number.

- A part only one tree holds is ``added`` or ``removed``.
- A part whose side has no kept build, or whose build has no STEP of it that reads as its receipt lists it, is
  ``unknown`` with ``diff.no_geometry``.
- A part whose STEP data sections hash equal is ``unchanged`` by ``hash``, as ``model.diff``'s fast path settles it
  (:func:`~benchhand_core.kernel.geometry_diff.fast_rows`).
- Every other part goes to the kernel's exact partition in one ``kernel/inspect`` ``diff`` request under the budget
  in force, ``model.diff``'s (:func:`~benchhand_core.kernel.diffing.budget_after`). With no budget left nothing is
  sent, and each such part is ``unknown`` with ``diff.budget_exceeded``; a part the kernel reached no answer for
  within it (``model.diff``'s approximate or budget rows) is the same. A host with no kernel, a reply that fails or
  gives no usable row is ``unknown`` with ``diff.provider_failed``. A part with no answer is never ``unchanged``.

A complete body of two kept builds is cached at ``.benchhand/cache/serve/diff/<buildA>-<buildB>.json`` and given
again while its sides and its budget are the request's and its rows still account for every part of the two pinned
manifests once, with their presence and none unknown; its stored ``complete`` is never trusted. A cached file that
doesn't read, doesn't fit the contract, names other sides or leaves a part out is ignored and replaced, and a cache that can't be written only loses the cache: deleting the
folder changes nothing else, and the next request computes the same body again.

What a request reads is bounded by the receipts, not by the build. A side's build is checked by its receipt alone
(:func:`~benchhand_core.kernel.attach.attached_receipt`: its ref, parent, receipt, checks and tree inventory), so no
output is read to answer a cache hit or a part with no STEP. A STEP is read and hashed in memory only once its
receipt row's size fits what is left of :data:`READ_MAX_BYTES` for the request, both sides together, and a part past
that is ``unknown`` with ``diff.budget_exceeded`` with nothing of its STEP read (bead bhn-asfud).

What a request writes is two things, each in the project folder and neither of the record. The complete body is the
cache file above, whatever the budget or the kernel, since the hashes alone can settle every part; it is written and read
with each folder of its path opened from the project with no link followed, and a link or a file at one of them is no
cache and no error. The pairs the kernel's partition gets, when it runs, are written below a request root of
``.benchhand/work/kernel/``, since the provider reads its inputs beneath the project; a work folder that is a link
or not a folder is ``serve.read_failed`` and nothing is written or sent. The request root is removed when the
request ends, by the same ``finally`` that ends it; a host killed past that leaves the root behind, which nothing here
collects, and a later request makes its own. A miss with no budget and no kernel that no hash settles writes nothing.
No lock is taken."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any, Final

from benchhand_contracts import Finding
from benchhand_contracts.models.serve.diff_schema import ServeCompare
from pydantic import ValidationError

from benchhand_core.kernel import diffing
from benchhand_core.kernel.attach import AttachedBuild, attached_output, attached_receipt
from benchhand_core.kernel.drift import STEP_CAP
from benchhand_core.kernel.geometry_diff import PartStep, data_sha256, fast_rows, merged_rows, step_role
from benchhand_core.kernel.link import KernelLink, WorkRefusedError, request_root
from benchhand_core.middleware import CallState
from benchhand_core.preview.api_reply import BAD_REQUEST, NOT_FOUND, READ_FAILED, ApiError, Reply, json_reply
from benchhand_core.preview.api_saved import RECORD_MAX_BYTES, Saved, open_saved
from benchhand_core.preview.kept import KeptBuilds
from benchhand_core.project.version_diff import diff_payload, diff_tags
from benchhand_core.storage.atomic import make_dirs, write_atomic_at
from benchhand_core.storage.inside import LinkedFolderError, open_folder_below, read_regular_below
from benchhand_core.storage.layout import ProjectLayout

__all__ = ["CACHE", "Kernel", "compare"]

CACHE: Final = (".benchhand", "cache", "serve", "diff")
"""The compare cache below the project folder, which is evictable and never part of the record."""
_NO_GEOMETRY: Final = "diff.no_geometry"
_BUDGET: Final = "diff.budget_exceeded"
_PROVIDER: Final = "diff.provider_failed"
_REASONS: Final = {"budget": _BUDGET, "provider_failed": _PROVIDER}
"""``model.diff``'s unknown reasons, as the compare's."""
READ_MAX_BYTES: Final = 256 * 1024 * 1024
"""The most STEP bytes one compare reads from the two kept builds together, checked against each receipt row's size
before its read; a part past it is ``unknown`` with ``diff.budget_exceeded``. An estimate: room for a project's
STEP on both sides, and a bound on the memory and hashing one request takes."""


@dataclass(frozen=True)
class Kernel:
    """The kernel the compare's exact partition runs on: the link to its provider, and the maker of a call state for
    each request, whose start the link's deadline counts from."""

    link: KernelLink
    call: Callable[[], CallState]


@dataclass(frozen=True)
class _Side:
    saved: Saved
    build: AttachedBuild | None

    def model(self) -> dict[str, Any]:
        return {
            "version": self.saved.version,
            "version_commit": str(self.saved.commit),
            "build_commit": None if self.build is None else str(self.build.commit),
        }


def compare(kept: KeptBuilds, named: str, kernel: Kernel | None) -> Reply:
    """The compare of the two saved versions ``named``, ``<A>-<B>``."""
    first, second = _names(kept, named)
    a, b = _side(kept, first), _side(kept, second)
    budget = diffing.budget_after(0.0)
    cache = _cache_file(kept, a, b)
    cached = None if cache is None else _cached(kept.opened.folder, cache, a, b, budget)
    if cached is not None:
        return json_reply(cached)
    body = ServeCompare.model_validate(
        {
            "a": a.model(),
            "b": b.model(),
            "entities": _entities(a, b),
            "parts": (parts := _parts(kept, (a, b), budget, kernel)),
            "budget_s": budget,
            "complete": not any(row["state"] in ("unknown", "error") for row in parts),
        }
    )
    if cache is not None and body.complete:
        _keep(kept.opened.folder, cache, body)
    return json_reply(body)


def _names(kept: KeptBuilds, named: str) -> tuple[str, str]:
    """The two saved versions ``<A>-<B>`` names: the one split at a ``-`` whose sides both name a saved version. None
    is 404, and more than one, as a pre-release name can give, is 400."""
    store = kept.store()
    if isinstance(store, Finding):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, [store])
    versions = {tag.version for tag in kept.tags(store)}
    splits = [
        (named[:at], named[at + 1 :])
        for at, character in enumerate(named)
        if character == "-" and named[:at] in versions and named[at + 1 :] in versions
    ]
    if not splits:
        message = f"{named} names no two saved versions as <A>-<B>"
        raise ApiError.api_refusal(HTTPStatus.NOT_FOUND, NOT_FOUND, message, named)
    if len(splits) > 1:
        message = f"{named} splits into two saved versions in {len(splits)} ways, so it names no one compare"
        raise ApiError.api_refusal(HTTPStatus.BAD_REQUEST, BAD_REQUEST, message, named)
    return splits[0]


def _side(kept: KeptBuilds, version: str) -> _Side:
    saved = open_saved(kept, version)
    found = attached_receipt(saved.store, saved.project_id, saved.commit)
    return _Side(saved, found if isinstance(found, AttachedBuild) else None)


def _entities(a: _Side, b: _Side) -> dict[str, Any]:
    """The entity diff of the two sides, read at the commits the sides pinned, never at the version names read
    again, so a tag moved between the reads can't pair one commit's geometry with another's entities."""
    diff = diff_tags(a.saved.store.repo, (a.saved.tag, b.saved.tag))
    if isinstance(diff, Finding):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, [diff])
    payload = diff_payload(diff)
    return {name: value for name, value in payload.items() if name not in ("from", "to")}


@dataclass
class _Allowance:
    """What is left of the STEP bytes one compare reads, :data:`READ_MAX_BYTES`, both sides' together."""

    left: int = 0


@dataclass(frozen=True)
class _Read:
    """A side's STEP of one part: its bytes, None when the build holds none that reads as its receipt lists it, or
    ``over`` when the compare's read allowance ran out before it."""

    data: bytes | None
    over: bool = False


def _parts(
    kept: KeptBuilds, sides: tuple[_Side, _Side], budget: float, kernel: Kernel | None
) -> list[dict[str, Any]]:
    """One row per part of either manifest. Each part both manifests hold has both sides' STEP read, pair by pair
    in part-number order, within :data:`READ_MAX_BYTES` together, and hashed in memory; nothing is written for the
    fast path or for a part with no answer. Only the parts left for the kernel's partition, when one runs, are
    staged, in a request root below ``.benchhand/work/kernel/`` the provider reads beneath the project, removed at
    the request's end (bead bhn-5p0q7)."""
    a, b = sides
    first, second = a.saved.manifest.parts.keys(), b.saved.manifest.parts.keys()
    rows: dict[str, dict[str, Any]] = {pn: {"pn": pn, "state": "removed"} for pn in first - second}
    rows |= {pn: {"pn": pn, "state": "added"} for pn in second - first}
    allowance = _Allowance(READ_MAX_BYTES)
    held: dict[str, tuple[bytes, bytes]] = {}
    for pn in sorted(first & second):
        reads = _read(a, pn, allowance), _read(b, pn, allowance)
        missing = [
            side for side, read in zip(sides, reads, strict=True) if read.data is None and not read.over
        ]
        if missing:
            rows[pn] = _unknown(pn, _NO_GEOMETRY, _no_geometry(pn, missing[0]))
        elif reads[0].data is None or reads[1].data is None:
            message = f"the compare's {READ_MAX_BYTES // 2**20} MiB of STEP ran out before {pn}'s"
            rows[pn] = _unknown(pn, _BUDGET, message)
        else:
            held[pn] = (reads[0].data, reads[1].data)
    settled, pending = fast_rows(*(_hashed(held, side) for side in (0, 1)))
    rows |= settled
    if pending:
        rows |= _partitioned(kept, {pn: held[pn] for pn in pending}, budget, kernel)
    return [rows[pn] for pn in sorted(rows)]


def _read(side: _Side, pn: str, allowance: _Allowance) -> _Read:
    """The side's STEP of ``pn`` from its kept build, read once the receipt's size fits what is left of
    ``allowance``, which it then takes."""
    build = side.build
    if build is None:
        return _Read(None)
    role = step_role(build.receipt["outputs"], pn)
    sizes = [row["size"] for row in build.receipt["outputs"] if row["role"] == role]
    if role is None or len(sizes) != 1 or sizes[0] > STEP_CAP:
        return _Read(None)
    if sizes[0] > allowance.left:
        return _Read(None, over=True)
    allowance.left -= sizes[0]  # a read that fails has read the row's size too
    data = attached_output(side.saved.store, side.saved.project_id, build, role, STEP_CAP)
    return _Read(data) if isinstance(data, bytes) else _Read(None)


def _hashed(held: Mapping[str, tuple[bytes, bytes]], side: int) -> dict[str, PartStep]:
    """Each held part's STEP of one side as the fast path compares it, by its hashes; its path is named, not yet
    written, since only a part left for the kernel is staged."""
    return {
        pn: PartStep(pn, Path(f"{pn}.step"), hashlib.sha256(data[side]).hexdigest(), data_sha256(data[side]))
        for pn, data in held.items()
    }


def _staged(out_dir: Path, pn: str, data: tuple[bytes, bytes]) -> tuple[PartStep, PartStep]:
    steps = []
    for name, each in zip(("a", "b"), data, strict=True):
        path = out_dir / name / f"{pn}.step"
        make_dirs(path.parent)
        path.write_bytes(each)
        steps.append(PartStep(pn, path, hashlib.sha256(each).hexdigest(), data_sha256(each)))
    return steps[0], steps[1]


def _no_geometry(pn: str, side: _Side) -> str:
    version = side.saved.version
    if side.build is None:
        return f"{version} has no kept build, so {pn} has no geometry to compare"
    return f"the kept build of {version} has no STEP of {pn} that reads as its receipt lists it"


def _partitioned(
    kept: KeptBuilds, pending: Mapping[str, tuple[bytes, bytes]], budget: float, kernel: Kernel | None
) -> dict[str, dict[str, Any]]:
    """The rows of the parts whose STEP data differ: the kernel's exact partition, run under ``budget``. With no
    budget or no kernel nothing is staged."""
    pns = sorted(pending)
    if budget <= 0:
        return {
            pn: _unknown(pn, _BUDGET, f"the 0 s budget ran out before {pn}'s exact partition") for pn in pns
        }
    if kernel is None:
        message = "serve runs with no kernel provider, so {pn}'s exact partition didn't run"
        return {pn: _unknown(pn, _PROVIDER, message.format(pn=pn)) for pn in pns}
    try:
        with request_root(ProjectLayout(kept.opened.folder)) as out_dir:
            pairs = [_staged(out_dir, pn, pending[pn]) for pn in pns]
            answer = diffing.partition(kernel.call(), kernel.link, pairs, budget, out_dir)
    except WorkRefusedError as refused:
        message = f"the compare's scratch folder can't be made, so nothing was staged or sent: {refused}"
        raise ApiError.api_refusal(
            HTTPStatus.INTERNAL_SERVER_ERROR, READ_FAILED, message[:4000], "."
        ) from None
    return {row["pn"]: _compared(row, budget) for row in merged_rows({}, pns, answer.rows)}


def _compared(row: dict[str, Any], budget: float) -> dict[str, Any]:
    """``model.diff``'s row as the compare's: an approximate row, or an unknown one, is the compare's unknown row."""
    pn = row["pn"]
    if row.get("method") == "approximate" or row.get("reason") == "budget":
        return _unknown(pn, _BUDGET, f"the {budget:g} s budget ran out before {pn}'s exact partition ended")
    if row["state"] == "unknown":
        reason = _REASONS.get(str(row.get("reason")), _PROVIDER)
        return _unknown(pn, reason, f"the kernel provider gave no exact partition of {pn}")
    return row


def _unknown(pn: str, reason: str, message: str) -> dict[str, Any]:
    return {"pn": pn, "state": "unknown", "method": "unknown", "reason": reason, "message": message[:4000]}


def _cache_file(kept: KeptBuilds, a: _Side, b: _Side) -> Path | None:
    """The cache file of the compare of two kept builds, None when a side has none."""
    if a.build is None or b.build is None:
        return None
    return kept.opened.folder.joinpath(*CACHE, f"{a.build.commit}-{b.build.commit}.json")


def _cached(folder: Path, path: Path, a: _Side, b: _Side, budget: float) -> ServeCompare | None:
    """The cached body at ``path`` below the project ``folder``, read with no link followed (a link at a folder of its
    way or at the file is no cache), when it reads, fits the contract, is of these sides and this budget, and accounts
    for the pinned manifests' parts as a complete compare does (:func:`_accounts`). Its ``complete`` isn't trusted: a
    body that accounts for every part is complete, whatever bit was stored (bead bhn-nlklc)."""
    try:
        body = ServeCompare.model_validate_json(
            read_regular_below(folder, path.relative_to(folder).parts, RECORD_MAX_BYTES)
        )
    except (OSError, ValueError, ValidationError):
        return None
    sides = body.model_dump(mode="json", include={"a", "b"})
    if sides != {"a": a.model(), "b": b.model()} or body.budget_s != budget:
        return None
    if not _accounts(body.model_dump(mode="json")["parts"], a, b) or not _steps_read(a, b):
        return None
    return body.model_copy(update={"complete": True})


def _steps_read(a: _Side, b: _Side) -> bool:
    """Whether the STEP of every part both manifests hold still reads on both sides as its receipt lists it (its file
    there, its size and sha256), within the request's :data:`READ_MAX_BYTES`: the files a cached body was credited
    from, and no other output. A body whose STEP is gone, changed or past the allowance isn't credited."""
    allowance = _Allowance(READ_MAX_BYTES)
    shared = sorted(a.saved.manifest.parts.keys() & b.saved.manifest.parts.keys())
    return all(_read(side, pn, allowance).data is not None for pn in shared for side in (a, b))


def _accounts(rows: list[dict[str, Any]], a: _Side, b: _Side) -> bool:
    """Whether ``rows`` name every part of the two sides' manifests exactly once, in part-number order, a part only
    A's manifest holds as ``removed``, one only B's holds as ``added``, one both hold as neither, and none as
    ``unknown`` or ``error``: what a complete compare of these sides gives."""
    first, second = a.saved.manifest.parts.keys(), b.saved.manifest.parts.keys()
    if [row["pn"] for row in rows] != sorted(first | second):
        return False
    for row in rows:
        pn, state = row["pn"], row["state"]
        presence = "removed" if pn not in second else "added" if pn not in first else None
        held = state if state in ("added", "removed") else None
        if state in ("unknown", "error") or held != presence:
            return False
    return True


def _keep(folder: Path, path: Path, body: ServeCompare) -> None:
    """Write ``body`` to the cache at ``path``, each folder of its way from ``folder`` opened with no link followed
    (a link or a file at one is no cache); a cache that can't be written loses only the cache."""
    try:
        fd = open_folder_below(folder, path.parent.relative_to(folder).parts, create=True)
        if fd is None:
            return
        try:
            write_atomic_at(fd, path.name, body.model_dump_json(by_alias=True, exclude_unset=True).encode())
        finally:
            os.close(fd)
    except (OSError, ValueError, LinkedFolderError):
        return
