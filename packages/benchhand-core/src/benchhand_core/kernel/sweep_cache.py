# SPDX-FileCopyrightText: 2027 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""Joint sweep sides through the result cache (result cache design §2, §4, §5 and §8, slice 6; bead bhn-tzdnd).

Each side of each revolute or prismatic joint is one entry, ``benchhand.sweep-side-key/1``. The caches hold raw
kernel output only: :func:`~benchhand_core.checks.sweep.sweep_results` judges a reused side again with the current
record, so its status, findings and ``measured`` come out as a fresh run's.

- **Key** (:func:`side_documents`). Each side's key document is projected from the ``joint_sweep`` request the build
  would send: the joint's whole row and the side, the nominal world placement of its parent occurrence, the
  ``topology`` digest of every joint's id, type, parent and child, the ``chain`` of each joint at or below it
  without its range, the ``moving`` occurrences (:func:`moving_sets`, the kernel's rule: an occurrence rides on the
  nearest joint whose child is it or holds it, a fixed joint's child on what its parent rides on), each fit with an
  end among them, each static occurrence those fits name (``fit_ends``), the digest of each features entry their
  surfaces name, the sweep provider's runtime key and launch digest, and the core's version. A side missing any of
  them, or whose table the rule can't read, has no key and is swept and stored under none.
- **Near set and envelope** (:func:`near_of`). A static occurrence is read by its part's build-record
  ``bounds_mm`` placed at its nominal placement, the box round the eight placed corners, as the kernel reads it. It
  is near a side when that box meets one of the side's envelope boxes grown by :data:`MARGIN_MM`. An entry is reused
  only when the near set of its envelope in the current scene is exactly the one it was stored with: a near
  occurrence that changed, or a far one whose new box meets the envelope, is a miss. A static occurrence with no
  bounds makes every side a miss, and stores none.
- **Lookup** (:func:`looked_up`). Each keyed side is looked up before the request is sent; a build that is
  ``fresh`` looks up none. A miss, a damaged entry included, is swept. The request then names only the joints with a
  side to sweep (:func:`subset`), and none is sent when every side is a hit; a provider that didn't negotiate
  ``sweep-reuse`` is sent the whole table and its subjects stand.
- **Merge** (:func:`merged`). Each side's subject is the reply's when it gave one, else its hit's, in the table's
  order; a fixed joint is ``not_applicable`` when no request went out. Each result judged from a hit is marked
  ``source: reused`` with ``reused_from`` (:func:`marked`), and the receipt lists each hit (:func:`receipt_rows`).
- **Store** (:func:`store_swept`). Only from a reply whose coverage is ``pass``, as
  :func:`~benchhand_core.kernel.result_cache.store_sweep_sides` checks first; only a ``pass`` or ``fail`` side with
  its ``moving``, ``engaged`` and ``envelope``. The store-time guard (design §5.6): a side is stored only when the
  kernel's ``moving`` is the core's and its ``engaged`` lies within the near set of its envelope; a mismatch is a
  bug, so the side is stored under no key and the reason is logged. A store that fails or finds a conflict warns,
  and the build goes on."""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from benchhand_contracts import Finding, fit_region
from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultReusedFrom
from benchhand_contracts.models.provider.protocol_schema import (
    KernelJointSweepInput,
    KernelSweepFail,
    KernelSweepFixed,
    KernelSweepJoint,
    KernelSweepPass,
)
from benchhand_contracts.models.store.result_cache_entry_schema import ResultCacheSweepPayload
from benchhand_contracts.models.store.result_key_schema import ResultKeyOccurrence, SweepSideKeyDocument
from pydantic import ValidationError

from benchhand_core.checks.expected import SWEEP_SIDES, sweep_subject
from benchhand_core.checks.sweep import SweepSubject
from benchhand_core.kernel.part_cache import PartCache
from benchhand_core.kernel.part_key import typed
from benchhand_core.kernel.result_cache import (
    RESULT_CACHE_DIR,
    Hit,
    ResultCache,
    lookup_sweep,
    result_key,
    store_sweep_sides,
)
from benchhand_core.middleware.digest import canonical_sha256
from benchhand_core.providers.calls import HookOutcome
from benchhand_core.record.finding import warning

__all__ = [
    "MARGIN_MM",
    "SWEEP_PRODUCER_PREFIX",
    "Side",
    "SweepHits",
    "SweepIdentity",
    "SweepScene",
    "features_digests",
    "looked_up",
    "marked",
    "merged",
    "moving_sets",
    "near_of",
    "producer_of",
    "receipt_rows",
    "reply_gap",
    "result_cache_of",
    "side_documents",
    "store_swept",
    "subset",
]

log = logging.getLogger(__name__)

type Side = tuple[str, str]
"""A sweep side by its joint and side, ``low`` or ``high``."""

KEY_SCHEMA: Final = "benchhand.sweep-side-key/1"
SWEEP_PRODUCER_PREFIX: Final = "result-cache/sweep/"
BOUNDS_PAD_MM: Final = 0.1
"""The pad for the gap between a build record's ``bounds_mm`` and the kernel's own box of the part (design §5.6)."""
MARGIN_MM: Final = 2 * fit_region.REGION_TOLERANCE_MM + BOUNDS_PAD_MM
"""What a side's envelope is grown by before a static box is read against it: the kernel's ``CUT_INSET_MM``, twice
the region tolerance, and :data:`BOUNDS_PAD_MM` (design §5.6). The envelope already holds the motion bound."""
STORE_FAILED: Final = "cache.store_failed"
STORE_CONFLICT: Final = "cache.store_conflict"
_MOVING: Final = frozenset({"revolute", "prismatic"})
_MESSAGE_MAX: Final = 2000


@dataclass(frozen=True)
class SweepIdentity:
    """What a side's key names of the sweep provider and the core: the provider's name, its runtime key, its launch
    digest and the core's version; each None when the build can't know it, and then no side has a key."""

    provider: str
    runtime_key: str | None
    launch: str | None
    benchhand_version: str | None


@dataclass(frozen=True)
class SweepScene:
    """What the keys and near sets are read from: the ``joint_sweep`` request the build sends, each part's build-record
    ``bounds_mm`` by part number, and the digest of each part's features entry the request's features file holds."""

    request: KernelJointSweepInput
    bounds: Mapping[str, Any]
    features: Mapping[str, str] = field(default_factory=dict)


@dataclass
class SweepHits:
    """The result cache's hits of a build's sweep sides, by side, in lookup order, and the findings the lookups gave,
    such as ``cache.entry_damaged``."""

    hits: dict[Side, Hit] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)

    def subject(self, side: Side) -> KernelSweepPass | KernelSweepFail | None:
        hit = self.hits.get(side)
        if hit is None or not isinstance(hit.payload, ResultCacheSweepPayload):
            return None
        return hit.payload.subject


def result_cache_of(cache: PartCache) -> ResultCache:
    """The result cache beside ``cache``, the build's part cache, in the same project store."""
    return ResultCache(cache.common_dir, cache.project_id, cache.folder.parent / RESULT_CACHE_DIR)


def producer_of(key: str) -> str:
    """The entry a reused side names: ``result-cache/sweep/<key>``."""
    return f"{SWEEP_PRODUCER_PREFIX}{key}"


def features_digests(document: Mapping[str, Any] | None) -> dict[str, str]:
    """The digest of each part's entry of a ``store/features`` document, the request's features file: the sha256 of
    the RFC 8785 bytes of its typed form, by part number. None gives none."""
    parts = (document or {}).get("parts") or {}
    return {pn: canonical_sha256(typed(entry)) for pn, entry in parts.items()}


# the kernel's moving sets


class _Unreadable(ValueError):
    """A joint table the kernel's rule of what moves can't read: an end that names no occurrence, or a loop."""


def moving_sets(request: KernelJointSweepInput) -> dict[str, frozenset[str]] | None:
    """The occurrences that move with each revolute or prismatic joint of ``request``: those that ride on it or on a
    joint below it, by the kernel's rule (``benchhand_kernel.kinematics``). None when the table can't be read so."""
    paths = [each.occurrence for each in request.occurrences]
    joints = {each.joint: each for each in request.joints}
    try:
        if any(end not in paths for each in joints.values() for end in (each.parent, each.child)):
            raise _Unreadable("an end names no occurrence")
        carriers = {path: _ride(joints, path, frozenset()) for path in paths}
        supports = {ident: _support(joints, carriers, ident) for ident in joints if _moves(joints[ident])}
    except _Unreadable:
        return None
    return {
        ident: frozenset(path for path, carrier in carriers.items() if carrier and ident in supports[carrier])
        for ident in supports
    }


def _moves(joint: KernelSweepJoint) -> bool:
    return joint.type.value in _MOVING


def _ride(joints: Mapping[str, KernelSweepJoint], path: str, seen: frozenset[str]) -> str | None:
    """The moving joint ``path`` rides on: the nearest joint whose child is it or holds it, or what a fixed one's
    parent rides on; None for the world."""
    found = [
        (len(each.child), ident)
        for ident, each in joints.items()
        if path == each.child or path.startswith(f"{each.child}/")
    ]
    if not found:
        return None
    ident = max(found)[1]
    if ident in seen:
        raise _Unreadable(f"the joints loop through joint {ident}")
    joint = joints[ident]
    return ident if _moves(joint) else _ride(joints, joint.parent, seen | {ident})


def _support(
    joints: Mapping[str, KernelSweepJoint], carriers: Mapping[str, str | None], ident: str
) -> set[str]:
    """The moving joint ``ident`` and each it rides on, up to the world."""
    found: set[str] = set()
    at: str | None = ident
    while at is not None:
        if at in found:
            raise _Unreadable(f"the joints loop through joint {at}")
        found.add(at)
        at = carriers[joints[at].parent]
    return found


# keys


def side_documents(scene: SweepScene, identity: SweepIdentity) -> dict[Side, SweepSideKeyDocument]:
    """The key document of each side of each revolute or prismatic joint of the scene's request that has one, by
    side, in the table's order, each with no ``near``: a lookup reads the near set of the entry's envelope, and a store
    the one of the reply's."""
    runtime, launch, version = identity.runtime_key, identity.launch, identity.benchhand_version
    request = scene.request
    sets = moving_sets(request)
    steps = {each.pn: each.step.sha256 for each in request.geometry}
    if runtime is None or launch is None or version is None or sets is None:
        return {}
    if any(each.pn not in steps for each in request.occurrences):
        return {}
    topology = canonical_sha256(
        typed(
            [
                {"joint": each.joint, "type": each.type.value, "parent": each.parent, "child": each.child}
                for each in request.joints
            ]
        )
    )
    common = {
        "schema": KEY_SCHEMA,
        "kind": "sweep",
        "topology": topology,
        "near": [],
        "provider": {"name": identity.provider, "runtime_key": runtime, "launch": launch},
        "benchhand_version": version,
    }
    found: dict[Side, SweepSideKeyDocument] = {}
    for joint in request.joints:
        moving = sets.get(joint.joint)
        if not moving:
            continue
        keyed = {**common, **_joint_fields(scene, joint, moving, steps)}
        for side in SWEEP_SIDES:
            document = _document({**keyed, "side": side})
            if document is not None:
                found[(joint.joint, side)] = document
    return found


def _joint_fields(
    scene: SweepScene, joint: KernelSweepJoint, moving: frozenset[str], steps: Mapping[str, str]
) -> dict[str, Any]:
    """The fields of the joint's key documents its sides share."""
    request = scene.request
    placed = {each.occurrence: each for each in request.occurrences}
    chain = [joint, *(each for each in request.joints if each.joint != joint.joint and each.child in moving)]
    fits = [each for each in request.fits or () if each.a in moving or each.b in moving]
    ends = {end for each in fits for end in (each.a, each.b) if end not in moving}
    pressed = {placed[end].pn for each in fits if each.surfaces is not None for end in (each.a, each.b)}
    return {
        "joint": _dumped(joint),
        "parent_frame": list(placed[joint.parent].placement),
        "chain": [{key: value for key, value in _dumped(each).items() if key != "range"} for each in chain],
        "moving": [_occurrence(each, steps) for each in request.occurrences if each.occurrence in moving],
        "fits": [_dumped(each) for each in fits],
        "fit_ends": [_occurrence(each, steps) for each in request.occurrences if each.occurrence in ends],
        "features": {pn: scene.features[pn] for pn in sorted(pressed) if pn in scene.features},
    }


def _dumped(value: Any) -> dict[str, Any]:
    return value.model_dump(mode="python", by_alias=True, exclude_none=True)


def _occurrence(each: Any, steps: Mapping[str, str]) -> dict[str, Any]:
    return {
        "occurrence": each.occurrence,
        "pn": each.pn,
        "placement": list(each.placement),
        "step_sha256": steps[each.pn],
    }


def _document(value: Mapping[str, Any]) -> SweepSideKeyDocument | None:
    try:
        document = SweepSideKeyDocument.model_validate(value)
        result_key(document)
    except (ValidationError, ValueError):
        return None
    return document


# the envelope test


def near_of(
    scene: SweepScene, moving: Iterable[str]
) -> Callable[[Sequence[Any]], list[ResultKeyOccurrence] | None]:
    """The near test of a side that moves ``moving``: given its envelope, each static occurrence of the scene whose
    placed record box meets one of its boxes grown by :data:`MARGIN_MM`, in the request's order; None when the
    envelope is empty or a static occurrence has no bounds, or a box isn't finite."""
    request = scene.request
    moved = frozenset(moving)
    steps = {each.pn: each.step.sha256 for each in request.geometry}

    def near(envelope: Sequence[Any]) -> list[ResultKeyOccurrence] | None:
        boxes = [_box_of(each) for each in envelope]
        if not boxes or any(each is None for each in boxes):
            return None
        found = []
        for each in request.occurrences:
            if each.occurrence in moved:
                continue
            placed = _placed(scene.bounds.get(each.pn), each.placement)
            if placed is None or each.pn not in steps:
                return None
            if any(_meets(placed, box) for box in boxes if box is not None):
                found.append(ResultKeyOccurrence.model_validate(_occurrence(each, steps)))
        return found

    return near


type _Box = tuple[tuple[float, ...], tuple[float, ...]]


def _box_of(value: Any) -> _Box | None:
    """An envelope box, a ``{min, max}`` model or mapping, as two finite points; None otherwise."""
    low = value.get("min") if isinstance(value, Mapping) else getattr(value, "min", None)
    high = value.get("max") if isinstance(value, Mapping) else getattr(value, "max", None)
    return _points(low, high)


def _points(low: Any, high: Any) -> _Box | None:
    try:
        box = tuple(float(each) for each in low), tuple(float(each) for each in high)
    except (TypeError, ValueError):
        return None
    if len(box[0]) != 3 or len(box[1]) != 3 or not all(math.isfinite(each) for each in (*box[0], *box[1])):
        return None
    return box if all(one <= other for one, other in zip(*box, strict=True)) else None


def _placed(bounds: Any, matrix: Sequence[float]) -> _Box | None:
    """The world box round the eight corners of ``bounds``, a part's ``{min, max}`` in its frame, placed by
    ``matrix``, a 4x4 row-major placement; None when either isn't whole and finite."""
    box = _points(bounds.get("min"), bounds.get("max")) if isinstance(bounds, Mapping) else None
    if box is None or len(matrix) != 16:
        return None
    corners = [
        tuple(
            matrix[4 * row] * x + matrix[4 * row + 1] * y + matrix[4 * row + 2] * z + matrix[4 * row + 3]
            for row in range(3)
        )
        for x in (box[0][0], box[1][0])
        for y in (box[0][1], box[1][1])
        for z in (box[0][2], box[1][2])
    ]
    low = tuple(min(each[axis] for each in corners) for axis in range(3))
    high = tuple(max(each[axis] for each in corners) for axis in range(3))
    return _points(low, high)


def _meets(placed: _Box, box: _Box) -> bool:
    """Whether ``placed`` meets ``box`` grown by :data:`MARGIN_MM` on every side; touching meets."""
    return all(
        placed[0][axis] <= box[1][axis] + MARGIN_MM and placed[1][axis] >= box[0][axis] - MARGIN_MM
        for axis in range(3)
    )


# lookup, request and merge


def looked_up(
    cache: ResultCache, documents: Mapping[Side, SweepSideKeyDocument], scene: SweepScene
) -> SweepHits:
    """The verified entry of each side of ``documents`` the cache holds one of whose near set is still the one it
    was stored with. A lookup never raises, and one whose entry doesn't verify is a miss, with its
    ``cache.entry_damaged``."""
    found = SweepHits()
    for side, document in documents.items():
        moving = [each.occurrence for each in document.moving]
        hit = lookup_sweep(cache, document, near_of(scene, moving))
        if isinstance(hit, Hit):
            found.hits[side] = hit
            if found.subject(side) is None:  # the lookup reads only a pass or fail side
                del found.hits[side]
        elif hit.finding is not None:
            found.findings.append(hit.finding)
    return found


def subset(request: KernelJointSweepInput, hits: SweepHits) -> KernelJointSweepInput | None:
    """The request to send once ``hits`` stand in: ``request`` itself with no hit; with some, the same whole table with
    ``sweep`` naming each joint that still has a side to sweep, and each fixed joint, so the kernel gives its subject;
    None when every moving joint's sides are hits, and nothing is sent."""
    if not hits.hits:
        return request
    left = [
        each.joint
        for each in request.joints
        if not _moves(each) or any((each.joint, side) not in hits.hits for side in SWEEP_SIDES)
    ]
    if all(not _moves(each) for each in request.joints if each.joint in left):
        return None
    return request.model_copy(update={"sweep": left})


def reply_gap(asked: KernelJointSweepInput, subjects: Sequence[SweepSubject]) -> str | None:
    """Why ``subjects``, a reply whose coverage is ``pass``, don't answer ``asked``, the request sent: a subject given
    twice, or a joint the request's ``sweep`` names, each of the table's without one, with no subject, or a moving
    one with a side missing; None when they answer it. A provider sent the whole table answers more, which stands."""
    seen: set[tuple[str, str | None]] = set()
    for each in subjects:
        side = _side_of(each)
        if (each.joint, side) in seen:
            return f"it gave {_label(each.joint, side)} twice"
        seen.add((each.joint, side))
    named = None if asked.sweep is None else frozenset(asked.sweep)
    for joint in asked.joints:
        if named is not None and joint.joint not in named:
            continue
        wanted = [(joint.joint, side) for side in SWEEP_SIDES] if _moves(joint) else [(joint.joint, None)]
        missing = next((each for each in wanted if each not in seen), None)
        if missing is not None:
            return f"it gave no subject for {_label(*missing)}"
    return None


def _label(joint: str, side: str | None) -> str:
    return joint if side is None else f"{joint}/{side}"


def _side_of(subject: SweepSubject) -> str | None:
    return getattr(getattr(subject, "side", None), "value", None)


def merged(
    request: KernelJointSweepInput, fresh: Sequence[SweepSubject] | None, hits: SweepHits
) -> tuple[list[SweepSubject], dict[Side, Hit]]:
    """Each subject in the table's order, the reply's ``fresh`` one where it gave one, else the hit's; each fixed
    joint ``not_applicable`` when no request went out (``fresh`` None). The fresh subjects of no joint of the table
    follow, so the judge reads them too. Also the hits the subjects came from."""
    given = {(each.joint, _side_of(each)): each for each in fresh or ()}
    subjects: list[SweepSubject] = []
    used: dict[Side, Hit] = {}
    for joint in request.joints:
        if _moves(joint):
            subjects.extend(_sides_of(joint.joint, given, hits, used))
            continue
        fixed = given.pop((joint.joint, None), None)
        if fixed is None and fresh is None:
            fixed = KernelSweepFixed(joint=joint.joint, status="not_applicable", reason="fixed_joint")
        if fixed is not None:
            subjects.append(fixed)
    subjects.extend(given.values())
    return subjects, used


def _sides_of(
    joint: str, given: dict[tuple[str, str | None], SweepSubject], hits: SweepHits, used: dict[Side, Hit]
) -> list[SweepSubject]:
    """The subject of each side of the moving ``joint``: the reply's, taken out of ``given``, else its hit's, which
    goes into ``used``."""
    found: list[SweepSubject] = []
    for side in SWEEP_SIDES:
        subject = given.pop((joint, side), None)
        if subject is None and (cached := hits.subject((joint, side))) is not None:
            subject = cached
            used[(joint, side)] = hits.hits[(joint, side)]
        if subject is not None:
            found.append(subject)
    return found


def _reused_from(hit: Hit) -> CheckResultReusedFrom:
    produced = hit.entry.produced
    return CheckResultReusedFrom(
        version=produced.version, version_commit=produced.version_commit, job=produced.job
    )


def marked(results: Sequence[CheckResult], used: Mapping[Side, Hit]) -> list[CheckResult]:
    """``results`` with each judged from a hit marked ``source: reused``, naming the build that swept it."""
    subjects = {sweep_subject(*side): hit for side, hit in used.items()}
    found = []
    for each in results:
        hit = subjects.get(each.subject)
        if hit is not None:
            each = each.model_copy(update={"source": "reused", "reused_from": _reused_from(hit)})
        found.append(each)
    return found


def receipt_rows(used: Mapping[Side, Hit]) -> list[dict[str, Any]]:
    """The receipt's ``reused_results`` row of each hit a result was judged from, in the table's order."""
    rows = []
    for hit in used.values():
        entry = hit.entry
        rows.append(
            {
                "kind": "sweep",
                "key": entry.key,
                "key_document": entry.key_document.model_dump(mode="json", by_alias=True, exclude_none=True),
                "entry": producer_of(entry.key),
                "payload_sha256": entry.payload_sha256,
                "reused_from": _reused_from(hit).model_dump(mode="json", exclude_none=True),
            }
        )
    return rows


# store


def store_swept(
    cache: ResultCache,
    reply: HookOutcome,
    scene: SweepScene,
    documents: Mapping[Side, SweepSideKeyDocument],
    produced: CheckResultReusedFrom,
) -> list[Finding]:
    """Store each side of ``reply``, the ``joint_sweep`` hook's whole reply, that ``documents`` keys and the
    store-time guard passes (design §5.6), with the near set of its envelope; the store itself checks the reply's
    coverage first. The warnings of the stores that failed or found a conflict."""
    keyed: dict[Side, SweepSideKeyDocument] = {}
    for subject in _raw_subjects(reply):
        document = documents.get((subject.get("joint"), subject.get("side")))  # type: ignore[arg-type]
        if document is not None and subject.get("status") in ("pass", "fail"):
            near = _guarded(scene, document, subject)
            if near is not None:
                keyed[(document.joint.joint, document.side.value)] = document.model_copy(
                    update={"near": near}
                )
    findings = []
    for done in store_sweep_sides(cache, reply, keyed, produced):
        if done.outcome == "failed":
            findings.append(warning(STORE_FAILED, producer_of(done.key), _FAILED_MESSAGE))
        elif done.outcome == "conflict":
            findings.append(warning(STORE_CONFLICT, producer_of(done.key), _CONFLICT_MESSAGE))
    return findings


_FAILED_MESSAGE: Final = (
    "a joint sweep side couldn't be stored in the result cache, so the next build sweeps it again"
)
_CONFLICT_MESSAGE: Final = (
    "a joint sweep side's result-cache entry holds another sweep of the same inputs, so it is marked not reusable "
    "and the next build sweeps it again"
)


def _raw_subjects(reply: HookOutcome) -> list[dict[str, Any]]:
    """The subjects of ``reply``'s raw output, each an object, for the store-time guard to read."""
    output = (reply.result or {}).get("output")
    values = output.get("values") if isinstance(output, dict) else None
    subjects = values.get("subjects") if isinstance(values, dict) else None
    return [each for each in subjects if isinstance(each, dict)] if isinstance(subjects, list) else []


def _guarded(
    scene: SweepScene, document: SweepSideKeyDocument, subject: Mapping[str, Any]
) -> list[ResultKeyOccurrence] | None:
    """The near set of the side ``subject`` when it may be stored: its ``moving`` is the core's, and its ``engaged``
    lies within the near set of its ``envelope``; None, with the reason logged when the kernel's report disagrees,
    otherwise. A side with no reuse fields, from a provider that didn't negotiate them, is stored under no key."""
    name = f"{document.joint.joint}/{document.side.value}"
    moving, engaged, envelope = subject.get("moving"), subject.get("engaged"), subject.get("envelope")
    if not isinstance(moving, list) or not isinstance(engaged, list) or not isinstance(envelope, list):
        return None
    core = {each.occurrence for each in document.moving}
    if set(moving) != core:
        log.warning(
            "the sweep of %s isn't stored: the kernel moved %s and the core's rule moves %s",
            name,
            sorted(moving),
            sorted(core),
        )
        return None
    near = near_of(scene, core)(envelope)
    if near is None:
        log.info(
            "the sweep of %s isn't stored: a static occurrence has no bounds, or its envelope none", name
        )
        return None
    stray = sorted(set(engaged) - {each.occurrence for each in near})
    if stray:
        log.warning(
            "the sweep of %s isn't stored: the kernel engaged %s, which the core reads as clear of its envelope",
            name,
            stray,
        )
        return None
    return near
