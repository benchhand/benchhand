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
folder changes nothing else, and the next request computes the same body again. The STEP files go below a request
root of ``.benchhand/work/kernel/``, removed after the request. Nothing of the record is written and no lock is
taken."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any, Final

from benchhand_contracts import Finding
from benchhand_contracts.models.serve.diff_schema import ServeCompare
from pydantic import ValidationError

from benchhand_core.kernel import diffing
from benchhand_core.kernel.attach import AttachedBuild, attached_output
from benchhand_core.kernel.drift import STEP_CAP
from benchhand_core.kernel.geometry_diff import PartStep, data_sha256, fast_rows, merged_rows, step_role
from benchhand_core.kernel.link import KernelLink, request_root
from benchhand_core.middleware import CallState
from benchhand_core.preview.api_reply import BAD_REQUEST, NOT_FOUND, ApiError, Reply, json_reply
from benchhand_core.preview.api_saved import RECORD_MAX_BYTES, Saved, find_attached, open_saved
from benchhand_core.preview.kept import KeptBuilds
from benchhand_core.project.version_diff import diff_payload, diff_tags
from benchhand_core.storage.atomic import make_dirs, write_atomic
from benchhand_core.storage.inside import read_regular
from benchhand_core.storage.layout import ProjectLayout

__all__ = ["CACHE", "Kernel", "compare"]

CACHE: Final = (".benchhand", "cache", "serve", "diff")
"""The compare cache below the project folder, which is evictable and never part of the record."""
_NO_GEOMETRY: Final = "diff.no_geometry"
_BUDGET: Final = "diff.budget_exceeded"
_PROVIDER: Final = "diff.provider_failed"
_REASONS: Final = {"budget": _BUDGET, "provider_failed": _PROVIDER}
"""``model.diff``'s unknown reasons, as the compare's."""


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
    cached = None if cache is None else _cached(cache, a, b, budget)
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
        _keep(cache, body)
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
    found = find_attached(saved)
    return _Side(saved, found if isinstance(found, AttachedBuild) else None)


def _entities(a: _Side, b: _Side) -> dict[str, Any]:
    """The entity diff of the two sides, read at the commits the sides pinned, never at the version names read
    again, so a tag moved between the reads can't pair one commit's geometry with another's entities."""
    diff = diff_tags(a.saved.store.repo, (a.saved.tag, b.saved.tag))
    if isinstance(diff, Finding):
        raise ApiError(HTTPStatus.INTERNAL_SERVER_ERROR, [diff])
    payload = diff_payload(diff)
    return {name: value for name, value in payload.items() if name not in ("from", "to")}


def _parts(
    kept: KeptBuilds, sides: tuple[_Side, _Side], budget: float, kernel: Kernel | None
) -> list[dict[str, Any]]:
    a, b = sides
    with request_root(ProjectLayout(kept.opened.folder)) as out_dir:
        steps = _steps(a, out_dir / "a"), _steps(b, out_dir / "b")
        rows = _presence(sides, steps)
        both = {pn for pn in steps[0].keys() & steps[1].keys() if pn not in rows}
        settled, pending = fast_rows(
            {pn: step for pn, step in steps[0].items() if pn in both and step is not None},
            {pn: step for pn, step in steps[1].items() if pn in both and step is not None},
        )
        rows |= settled
        if pending:
            pairs = [(_held(steps[0], pn), _held(steps[1], pn)) for pn in pending]
            rows |= _partitioned(pairs, budget, kernel, out_dir)
    return [rows[pn] for pn in sorted(rows)]


def _held(steps: Mapping[str, PartStep | None], pn: str) -> PartStep:
    step = steps[pn]
    assert step is not None  # a pending part has a STEP on both sides
    return step


def _steps(side: _Side, folder: Path) -> dict[str, PartStep | None]:
    """Each part of the side's manifest and its STEP from the kept build, copied into ``folder``, or None for a part
    the build holds no STEP of, or that doesn't read as its receipt lists it; every part's is None with no build."""
    build = side.build
    if build is None:
        return dict.fromkeys(side.saved.manifest.parts)
    make_dirs(folder)
    found: dict[str, PartStep | None] = {}
    for pn in sorted(side.saved.manifest.parts):
        role = step_role(build.receipt["outputs"], pn)
        data = (
            attached_output(side.saved.store, side.saved.project_id, build, role, STEP_CAP) if role else None
        )
        if not isinstance(data, bytes):
            found[pn] = None
            continue
        path = folder / f"{pn}.step"
        path.write_bytes(data)
        found[pn] = PartStep(pn, path, hashlib.sha256(data).hexdigest(), data_sha256(data))
    return found


def _presence(
    sides: tuple[_Side, _Side], steps: tuple[Mapping[str, PartStep | None], Mapping[str, PartStep | None]]
) -> dict[str, dict[str, Any]]:
    """The rows that need no geometry comparison: a part one tree holds alone, and a part both hold that one side
    has no STEP of."""
    rows: dict[str, dict[str, Any]] = {}
    for pn in sorted(steps[0].keys() | steps[1].keys()):
        if pn not in steps[1]:
            rows[pn] = {"pn": pn, "state": "removed"}
        elif pn not in steps[0]:
            rows[pn] = {"pn": pn, "state": "added"}
        else:
            missing = [side for side, held in zip(sides, steps, strict=True) if held[pn] is None]
            if missing:
                rows[pn] = _unknown(pn, _NO_GEOMETRY, _no_geometry(pn, missing[0]))
    return rows


def _no_geometry(pn: str, side: _Side) -> str:
    version = side.saved.version
    if side.build is None:
        return f"{version} has no kept build, so {pn} has no geometry to compare"
    return f"the kept build of {version} has no STEP of {pn} that reads as its receipt lists it"


def _partitioned(
    pairs: list[tuple[PartStep, PartStep]], budget: float, kernel: Kernel | None, out_dir: Path
) -> dict[str, dict[str, Any]]:
    """The rows of the parts whose STEP data differ: the kernel's exact partition, run under ``budget``."""
    pns = [a.pn for a, _ in pairs]
    if budget <= 0:
        return {
            pn: _unknown(pn, _BUDGET, f"the 0 s budget ran out before {pn}'s exact partition") for pn in pns
        }
    if kernel is None:
        message = "serve runs with no kernel provider, so {pn}'s exact partition didn't run"
        return {pn: _unknown(pn, _PROVIDER, message.format(pn=pn)) for pn in pns}
    answer = diffing.partition(kernel.call(), kernel.link, pairs, budget, out_dir)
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


def _cached(path: Path, a: _Side, b: _Side, budget: float) -> ServeCompare | None:
    """The cached body at ``path`` when it reads, fits the contract, is of these sides and this budget, and accounts
    for the pinned manifests' parts as a complete compare does (:func:`_accounts`). Its ``complete`` isn't trusted: a
    body that accounts for every part is complete, whatever bit was stored (bead bhn-nlklc)."""
    try:
        body = ServeCompare.model_validate_json(read_regular(path, RECORD_MAX_BYTES))
    except (OSError, ValueError, ValidationError):
        return None
    sides = body.model_dump(mode="json", include={"a", "b"})
    if sides != {"a": a.model(), "b": b.model()} or body.budget_s != budget:
        return None
    if not _accounts(body.model_dump(mode="json")["parts"], a, b):
        return None
    return body.model_copy(update={"complete": True})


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


def _keep(path: Path, body: ServeCompare) -> None:
    """Write ``body`` to the cache; a cache that can't be written loses only the cache."""
    try:
        make_dirs(path.parent)
        write_atomic(path, body.model_dump_json(by_alias=True, exclude_unset=True).encode())
    except OSError:
        return
