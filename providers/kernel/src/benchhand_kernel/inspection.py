# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The operations of ``kernel/inspect`` except ``diff`` (spec 016, FR-034 to FR-038, FR-070; IR-125, IR-201). The
``diff`` is ``benchhand_kernel.diff``'s, which reads its input files with this module's helpers.

``serve_inspect`` answers one request with one operation's exact values from OCCT (``benchhand_kernel.measure``), or
with one finding and no value. It measures and never judges: no output holds a verdict over the record, and the
strict Boolean argument check is a report in the values, never a gate.

- **Geometry.** Every operation but ``step_query`` reads its shapes from ``input.geometry``, which the host resolved
  from the version's snapshot (FR-065). The provider never reads a project file, so an edit to the working tree
  after the version was sealed changes nothing here (FR-037). A shape is read once, on first use, and each
  measurement of it is made once and kept for the request. Two parts that name the same file and digest share one
  read and one set of measurements.
- **Input files.** A file with a digest is read once, as at most 1 GiB, and its bytes are hashed. It is opened from
  the project root down one name at a time without following a link, so a path outside the root, or a link on it, is
  never read. The verified bytes go to a folder under ``outDir/scratch``, which is made only when ``outDir`` lies
  beneath the project root, and OCCT reads that copy, never the path it was given (FR-070). A file that is missing,
  unreadable, a link or outside the root, not a regular file, over 1 GiB or different from its digest gives
  ``kernel.input_missing``, ``kernel.input_unreadable``, ``kernel.input_too_large`` or ``kernel.geometry_mismatch``.
- **A malformed query** gives ``kernel.query_invalid``: a part, occurrence or face the request names that doesn't
  exist, a zero plane normal or a placement that isn't one (FR-035). So does a measurement OCCT can't finish, such
  as a distance it stops.
- **Section drawing.** Written only when the host negotiated ``artifacts``, through ``Context.write_artifact`` with its
  path relative to ``outDir``, so it can't land outside it (FR-055). Without the feature the provider writes nothing:
  the result keeps the section's measurements, and its coverage is ``unknown`` with the reason.
- **Coverage.** ``pass`` for an answered request, with a reason where a part's strict Boolean check didn't apply or
  the request didn't ask for it;
  ``unknown`` for a section whose drawing wasn't written, a wall sample that is indeterminate and a tool reach left
  ``unknown``; ``fail`` for a refused one, with the finding's message. None
  judges the record.

The provider writes only the section drawing the host named under ``outDir``, and a scratch folder it removes before it
answers (FR-055). It never writes the record."""

from __future__ import annotations

import contextlib
import errno
import functools
import hashlib
import itertools
import json
import os
import shutil
import stat
import tempfile
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchhand_contracts.models.provider.protocol_schema import (
    Artifact,
    Coverage,
    KernelFaceRef,
    KernelFileRef,
    KernelIdentity,
    KernelInspectOutput,
    KernelInspectPartsInput,
    KernelInterferenceInput,
    KernelJointSweepInput,
    KernelMassPropsInput,
    KernelMeasureInput,
    KernelMountDistanceInput,
    KernelPointRef,
    KernelSectionInput,
    KernelStepBounds,
    KernelStepFace,
    KernelStepFaceList,
    KernelStepFaces,
    KernelStepFeatures,
    KernelStepQueryInput,
    KernelSupportMapInput,
    KernelToolReachInput,
    KernelWallThicknessInput,
    PartGeometry,
    Status,
)
from benchhand_contracts.models.store.features_schema import FeaturesDocument
from benchhand_contracts.schema_ids import contract_id
from benchhand_contracts.validation import violations
from benchhand_provider import Context, HookParamsBase, HookResultBase, framing

from benchhand_kernel import (
    collision,
    fit_surface,
    measure,
    mount,
    reach,
    skins,
    step,
    step_faces,
    supports,
    sweep,
)

MAX_INPUT_BYTES = 1 << 30
"""The most a provider reads of one input file, 1 GiB (FR-070)."""
QUERY_INVALID = "kernel.query_invalid"
SVG_MEDIA_TYPE = "image/svg+xml"
NO_ARTIFACTS = "the section drawing was not written: the host did not negotiate the artifacts feature"
MAX_PAIRS = 10_000
"""The most pairs the result lists."""
MAX_COMPONENTS = 256
"""The most components one pair lists."""
REPLY_ENVELOPE_BYTES = 4096
"""What a reply keeps of the negotiated maxMessageBytes for its JSON-RPC envelope, its coverage, its operation and
its kernel's name and version, a few hundred bytes; an operation's values get the rest, so even the protocol's least
limit, 64 KiB, carries values that fit it."""


class Refusal(Exception):
    """A request the provider answers with one finding and no value."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Outcome:
    """An operation's values, the drawing to write as ``(path, text)``, and why a check didn't apply."""

    values: dict[str, Any]
    drawing: tuple[str, str] | None = None
    reason: str | None = None
    status: Status = Status.pass_


_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
UNREADABLE = "kernel.input_unreadable"


@dataclass(frozen=True)
class Work:
    """A request's scratch ``folder``, the project ``root`` that every input file and ``outDir`` lie beneath, the
    ``max_message_bytes`` initialize negotiated, which a reply must fit, and the optional ``features`` it negotiated."""

    folder: Path
    root: Path
    max_message_bytes: int = framing.DEFAULT_MAX_MESSAGE_BYTES
    features: frozenset[str] = frozenset()

    @property
    def reply_budget(self) -> int:
        """What an operation's values may take as JSON: the negotiated limit less ``REPLY_ENVELOPE_BYTES``."""
        return self.max_message_bytes - REPLY_ENVELOPE_BYTES


def _beneath(path: Path, root: Path, label: str) -> tuple[str, ...]:
    """The names that lead from ``root`` to ``path``, taken as written, so a link on the way is found, not
    resolved. ``Refusal`` for a path that isn't beneath ``root`` or that steps up with ``..``."""
    for base in (root, root.resolve()):
        try:
            names = path.relative_to(base).parts
        except ValueError:
            continue
        if names and ".." not in names:
            return names
        break
    raise Refusal(UNREADABLE, f"{label} isn't beneath the project root")


def _step_in(parent: int, name: str, flags: int, label: str) -> int:
    """A descriptor for ``name`` in the folder ``parent`` that never follows a link: the link, a missing name or
    an unreadable one is a ``Refusal``."""
    try:
        return os.open(name, flags, dir_fd=parent)
    except FileNotFoundError:
        raise Refusal("kernel.input_missing", f"{label} doesn't exist") from None
    except OSError as failure:
        if failure.errno in (errno.ELOOP, errno.ENOTDIR) and stat.S_ISLNK(
            os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode
        ):
            raise Refusal(
                UNREADABLE, f"{label} is, or lies behind, a symbolic link, which isn't followed"
            ) from None
        raise Refusal(UNREADABLE, f"{label} can't be read: {failure.strerror}") from None


def open_beneath(path: Path, root: Path, label: str) -> int:
    """A descriptor for the file ``path``, found by opening each name from ``root`` down without following a link,
    so an input is read only where the project holds it. ``Refusal`` when ``path`` is beneath ``root`` by no route,
    is or lies behind a symbolic link, is missing or can't be opened."""
    names = _beneath(path, root, label)
    try:
        folder = os.open(root.resolve(), _FOLDER)
    except OSError as failure:
        raise Refusal(
            UNREADABLE, f"{label} can't be read: the project root can't be opened ({failure.strerror})"
        ) from None
    try:
        for name in names[:-1]:
            folder, parent = _step_in(folder, name, _FOLDER, label), folder
            os.close(parent)
        return _step_in(folder, names[-1], _FILE, label)
    finally:
        os.close(folder)


def _read_regular(descriptor: int, label: str) -> bytes:
    """At most ``MAX_INPUT_BYTES`` of the open regular file; the descriptor is closed."""
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise Refusal(UNREADABLE, f"{label} is not a regular file")
        if info.st_size > MAX_INPUT_BYTES:
            raise Refusal("kernel.input_too_large", f"{label} is over {MAX_INPUT_BYTES} bytes")
        with os.fdopen(descriptor, "rb", closefd=False) as handle:
            data = handle.read(MAX_INPUT_BYTES + 1)
    except OSError as failure:
        raise Refusal(UNREADABLE, f"{label} can't be read: {failure.strerror}") from None
    finally:
        os.close(descriptor)
    if len(data) > MAX_INPUT_BYTES:
        raise Refusal("kernel.input_too_large", f"{label} is over {MAX_INPUT_BYTES} bytes")
    return data


def read_verified(ref: KernelFileRef, what: str, root: Path) -> bytes:
    """The bytes of the file ``ref`` names, read once, at most ``MAX_INPUT_BYTES``, and checked against its sha256.
    The file is opened from ``root`` down without following a link (``open_beneath``)."""
    file = Path(ref.path)
    label = f"{what} ({file.name})"
    data = _read_regular(open_beneath(file, root, label), label)
    if hashlib.sha256(data).hexdigest() != ref.sha256:
        raise Refusal("kernel.geometry_mismatch", f"{label} differs from its sha256")
    return data


FEATURES_SCHEMA = contract_id("store/features.schema.json")


def _constant(name: str) -> float:
    raise ValueError(f"{name} is not JSON")


def read_features(ref: KernelFileRef, pn: str, root: Path) -> dict[str, Any]:
    """The features of ``pn`` by id, from the features file ``ref`` names; none when the file holds no entry for it.
    The file's JSON is held to ``store/features`` as it is, so a ``false`` is never read as 0 nor a ``null`` dropped,
    and a file that breaks it is refused with ``kernel.input_unreadable``."""
    data = read_verified(ref, "features.json", root)
    try:
        raw = json.loads(data, parse_constant=_constant)
    except (ValueError, UnicodeDecodeError) as failure:
        raise Refusal("kernel.input_unreadable", f"features.json is not JSON: {failure}") from None
    found = violations(FEATURES_SCHEMA, raw)
    if found:
        first = found[0]
        where = first.pointer or "/"
        raise Refusal(
            "kernel.input_unreadable",
            f"features.json breaks store/features at {where}: {first.message}"[:4000],
        )
    entry = FeaturesDocument.model_validate(raw).parts.get(pn)
    if entry is None:
        return {}
    return {
        name: feature.model_dump(mode="json", exclude_none=True) for name, feature in entry.features.items()
    }


def check_out_dir(out_dir: Path, root: Path) -> None:
    """``Refusal`` when ``out_dir`` steps up with ``..`` or, with its links resolved, isn't beneath ``root``. A
    ``..`` is refused as written because scratch is made under the path as spelt, and a name that is missing
    when it is resolved would be made wherever the ``..`` then leads."""
    if ".." in out_dir.parts:
        raise Refusal(UNREADABLE, "outDir steps up with '..', which isn't followed")
    if not out_dir.resolve().is_relative_to(root.resolve()):
        raise Refusal(UNREADABLE, "outDir isn't beneath the project root")


@contextmanager
def scratch(
    out_dir: Path,
    root: Path,
    max_message_bytes: int = framing.DEFAULT_MAX_MESSAGE_BYTES,
    features: frozenset[str] = frozenset(),
) -> Iterator[Work]:
    """A new folder under ``outDir/scratch``, removed on exit with its parent when that is empty. ``Refusal`` when
    ``out_dir`` doesn't resolve beneath ``root`` or ``outDir/scratch`` is a link, so nothing is made elsewhere."""
    check_out_dir(out_dir, root)
    parent = out_dir / "scratch"
    if parent.is_symlink():
        raise Refusal(UNREADABLE, "outDir/scratch is a symbolic link, which isn't followed")
    parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="inspect-", dir=parent))
    try:
        yield Work(folder, root, max_message_bytes, features)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        with contextlib.suppress(OSError):
            parent.rmdir()


def verified_copy(ref: KernelFileRef, work: Work, what: str) -> Path:
    """The verified bytes of the file ``ref`` names, written to ``work`` for OCCT to read."""
    verified = work.folder / f"{ref.sha256}.step"
    verified.write_bytes(read_verified(ref, what, work.root))
    return verified


def read_copy(verified: Path, what: str) -> list[Any]:
    """The top-level shapes of a verified copy."""
    try:
        return [shape for _, shape in step.read_shapes(verified)]
    except step.StepError as failure:
        raise Refusal("kernel.input_unreadable", f"{what}: {failure}") from None


def load_step(ref: KernelFileRef, work: Work, what: str) -> list[Any]:
    """The top-level shapes of the STEP file ``ref`` names, read from its verified bytes."""
    return read_copy(verified_copy(ref, work, what), what)


class Parts:
    """The parts of a request's geometry, each read and measured at most once."""

    def __init__(self, geometry: Sequence[PartGeometry], work: Work) -> None:
        self._geometry = {each.pn: each for each in geometry}
        if len(self._geometry) != len(geometry):
            raise Refusal(QUERY_INVALID, "the geometry names a part number twice")
        self._work = work
        self._shapes: dict[tuple[str, str], Any] = {}
        self._bounds: dict[tuple[str, str], measure.Bounds] = {}
        self._mass: dict[tuple[str, str], measure.Mass] = {}
        self._static: dict[tuple[str, str, bool], dict[str, Any]] = {}

    def select(self, wanted: Sequence[str] | None) -> list[str]:
        """The part numbers of ``wanted``, each once, in order, or every part when None."""
        names = list(self._geometry) if wanted is None else list(dict.fromkeys(wanted))
        for pn in names:
            self._need(pn)
        return names

    def _need(self, pn: str) -> PartGeometry:
        if pn not in self._geometry:
            raise Refusal(QUERY_INVALID, f"the request has no geometry for {pn}")
        return self._geometry[pn]

    def _key(self, pn: str) -> tuple[str, str]:
        """The verified file a part's shape comes from, as ``(path, sha256)``: the key of its read and measurements."""
        ref = self._need(pn).step
        return ref.path, ref.sha256

    def shape(self, pn: str) -> Any:
        key = self._key(pn)
        if key not in self._shapes:
            shapes = load_step(self._need(pn).step, self._work, f"the STEP of {pn}")
            if len(shapes) != 1:
                raise Refusal(
                    "kernel.input_unreadable", f"the STEP of {pn} holds {len(shapes)} shapes, not one"
                )
            self._shapes[key] = shapes[0]
        return self._shapes[key]

    def bounds(self, pn: str) -> measure.Bounds:
        key = self._key(pn)
        if key not in self._bounds:
            self._bounds[key] = measure.bounds_of(self.shape(pn))
        return self._bounds[key]

    def mass(self, pn: str) -> measure.Mass:
        key = self._key(pn)
        if key not in self._mass:
            self._mass[key] = measure.mass_of(self.shape(pn))
        return self._mass[key]

    def static(self, pn: str, *, strict: bool = True) -> dict[str, Any]:
        """The static checks of a part's shape: validity, solid and face counts and, with ``strict``, the strict
        Boolean; without it the check is ``not_run`` and OCCT never runs it."""
        key = (*self._key(pn), strict)
        if key not in self._static:
            shape = self.shape(pn)
            solids = measure.count_solids(shape)
            status, failures = measure.strict_boolean(shape, solids) if strict else ("not_run", [])
            self._static[key] = {
                "valid": measure.is_valid(shape),
                "solids": solids,
                "faces": measure.count_faces(shape),
                "strict_boolean": {"status": status, "failures": failures},
            }
        return self._static[key]


def _face(shape: Any, index: int, what: str) -> Any:
    found = measure.face_at(shape, index)
    if found is None:
        raise Refusal(QUERY_INVALID, f"{what} has no face {index}, it has {measure.count_faces(shape)}")
    return found


def _bounds_value(bounds: measure.Bounds) -> dict[str, list[float]]:
    return {"min": list(bounds[0]), "max": list(bounds[1])}


def _measure_end(ref: Any, parts: Parts) -> Any:
    if isinstance(ref, KernelPointRef):
        return measure.vertex(ref.point)
    shape = parts.shape(ref.pn)
    return _face(shape, ref.face, ref.pn) if isinstance(ref, KernelFaceRef) else shape


def op_measure(request: KernelMeasureInput, work: Work) -> Outcome:
    parts = Parts(request.geometry, work)
    ends = [_measure_end(ref, parts) for ref in (request.from_, request.to)]
    return Outcome({"distance_mm": measure.distance(*ends), "method": "exact"})


def drawing(cut: measure.Section) -> str:
    """The section as an SVG: each cut edge a polyline, in mm, with y up."""
    points = [point for line in cut.polylines for point in line]
    if not points:
        box = (0.0, 0.0, 1.0, 1.0)
    else:
        xs, ys = [x for x, _ in points], [-y for _, y in points]
        box = (min(xs), min(ys), max(max(xs) - min(xs), 1e-3), max(max(ys) - min(ys), 1e-3))
    width = max(box[2], box[3]) / 200
    paths = "".join(
        '<path d="M' + " L".join(f"{x:.6g} {-y:.6g}" for x, y in line) + '"/>'
        for line in cut.polylines
        if line
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box[0]:.6g} {box[1]:.6g} {box[2]:.6g} {box[3]:.6g}" '
        f'fill="none" stroke="black" stroke-width="{width:.6g}">{paths}</svg>\n'
    )


def op_section(request: KernelSectionInput, work: Work) -> Outcome:
    parts = Parts(request.geometry, work)
    shapes = [parts.shape(pn) for pn in parts.select(request.parts)]
    try:
        cut = measure.section(shapes, request.plane.origin, request.plane.normal)
    except ValueError as failure:
        raise Refusal(QUERY_INVALID, str(failure)) from None
    outcome = Outcome({"area_mm2": cut.area_mm2, "perimeter_mm": cut.perimeter_mm})
    if request.svg is not None:
        outcome.drawing = (request.svg, drawing(cut))
    return outcome


def op_mass_props(request: KernelMassPropsInput, work: Work) -> Outcome:
    parts = Parts(request.geometry, work)
    density = {each.pn: each.g_per_cm3 for each in request.densities or []}
    rows = []
    for pn in parts.select(request.parts):
        mass = parts.mass(pn)
        row: dict[str, Any] = {"pn": pn, "volume_mm3": mass.volume_mm3, "centre_mm": list(mass.centre_mm)}
        if pn in density:
            per_mm3 = density[pn] / 1000
            row["mass_g"] = mass.volume_mm3 * per_mm3
            if request.inertia:
                row["inertia_g_mm2"] = [each * per_mm3 for each in mass.inertia_mm5]
        rows.append(row)
    return Outcome({"parts": rows})


def _pairs(request: KernelInterferenceInput, names: Sequence[str]) -> Iterable[tuple[str, str]]:
    """The request's pairs, or every pair of its occurrences, generated as they're read and never held whole."""
    if request.pairs is None:
        return itertools.combinations(names, 2)
    pairs = [(each.a, each.b) for each in request.pairs]
    for (one, other), each in zip(pairs, request.pairs, strict=True):
        for name in (one, other):
            if name not in names:
                raise Refusal(
                    QUERY_INVALID, f"a pair names the occurrence {name}, which the request doesn't hold"
                )
        if one == other:
            raise Refusal(QUERY_INVALID, f"a pair names the occurrence {one} twice")
        _check_fits(one, other, each.fits or [])
    return pairs


def _check_fits(one: str, other: str, fits: Sequence[Any]) -> None:
    """Refuse a pair's press fits when one names a hole outside the pair, or two share an id."""
    for fit in fits:
        if fit.hole not in (one, other):
            raise Refusal(
                QUERY_INVALID, f"the fit {fit.id} of {one} and {other} holds its hole in {fit.hole}"
            )
    if len({fit.id for fit in fits}) != len(fits):
        raise Refusal(QUERY_INVALID, f"the pair {one} and {other} names a fit twice")


def _row(
    one: str,
    other: str,
    components: Sequence[measure.Component],
    measured: tuple[list[dict[str, Any]], list[list[dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """A pair's row; ``measured`` holds its press fits, resolved or not, and each component's readings of them."""
    rows = [{"volume_mm3": each.volume_mm3, "bbox": _bounds_value(each.bounds)} for each in components]
    row: dict[str, Any] = {
        "a": one,
        "b": other,
        "overlap_mm3": sum(each.volume_mm3 for each in components),
        "components": rows,
    }
    if measured is not None:
        fits, readings = measured
        row["fits"] = fits
        for entry, read in zip(rows, readings, strict=True):
            if read:
                entry["surfaces"] = read
    return row


class _Surfaces:
    """The press fits of an interference request, each resolved once by the parts and features it names, from the
    request's features file, read once for each part (:mod:`benchhand_kernel.fit_surface`)."""

    def __init__(self, request: KernelInterferenceInput, parts: Parts, work: Work) -> None:
        self._ref = request.features
        self._parts = parts
        self._root = work.root
        self._features: dict[str, dict[str, Any]] = {}
        self._resolved: dict[
            tuple[str, str, str, str, tuple[float, float] | None], fit_surface.Surfaces | str
        ] = {}

    def _of(self, pn: str) -> dict[str, Any]:
        if self._ref is None:
            return {}
        if pn not in self._features:
            self._features[pn] = read_features(self._ref, pn, self._root)
        return self._features[pn]

    def resolve(
        self,
        hole_pn: str,
        hole_feature: str,
        shaft_pn: str,
        shaft_feature: str,
        diameter: tuple[float, float] | None = None,
    ) -> fit_surface.Surfaces | str:
        """The fit's surfaces, with a ribbed bore's tips held to ``diameter``, or why they don't resolve."""
        key = (hole_pn, hole_feature, shaft_pn, shaft_feature, diameter)
        if key not in self._resolved:
            if self._ref is None:
                self._resolved[key] = "the request names no features file"
                return self._resolved[key]
            hole, shaft = self._of(hole_pn).get(hole_feature), self._of(shaft_pn).get(shaft_feature)
            try:
                self._resolved[key] = fit_surface.resolve(
                    self._parts.shape(hole_pn), hole, self._parts.shape(shaft_pn), shaft, diameter
                )
            except (fit_surface.Unresolved, measure.MeasureError) as failure:
                self._resolved[key] = str(failure)
        return self._resolved[key]


def diameter_of(fit: Any) -> tuple[float, float] | None:
    """The smallest and the largest hole diameter a request's press fit gives, None when it gives none."""
    stated = fit.hole_diameter_mm
    return None if stated is None else (stated.min, stated.max)


def _fit_row(ident: str, resolved: fit_surface.Surfaces) -> dict[str, Any]:
    """A resolved fit's row: a ribbed bore's with its rib count and its tip and seat diameters."""
    row: dict[str, Any] = {"id": ident, "resolved": True}
    ribs = resolved.bore.ribs
    if ribs is not None:
        row["ribbed"] = {
            "ribs": len(ribs.groups),
            "tip_diameter_mm": 2 * resolved.bore.radius,
            "seat_diameter_mm": 2 * ribs.seat_radius,
        }
    return row


def _readings(
    scene: _Scene, surfaces: _Surfaces, pair: tuple[str, str], fits: Sequence[Any], found: measure.Overlap
) -> tuple[list[dict[str, Any]], list[list[dict[str, Any]]]]:
    """Each press fit of ``pair``, resolved or with why not, and each component's reading of the resolved ones, in
    the request's order. A fit a component can't be read against is unresolved for the pair: nothing is credited on
    a reading that failed."""
    rows, readings = [], [[] for _ in found.components]
    for fit in fits:
        shaft = pair[1] if fit.hole == pair[0] else pair[0]
        resolved = surfaces.resolve(
            scene.leaves[fit.hole].pn,
            fit.hole_feature,
            scene.leaves[shaft].pn,
            fit.shaft_feature,
            diameter_of(fit),
        )
        if isinstance(resolved, str):
            rows.append({"id": fit.id, "resolved": False, "reason": resolved})
            continue
        try:
            read = [
                fit_surface.read(
                    each,
                    found,
                    (scene.shape(fit.hole), scene.shape(shaft)),
                    resolved,
                    scene.leaves[fit.hole].placement,
                )
                for each in found.components
            ]
        except measure.MeasureError as failure:
            rows.append({"id": fit.id, "resolved": False, "reason": f"a component can't be read: {failure}"})
            continue
        rows.append(_fit_row(fit.id, resolved))
        for entry, each in zip(readings, read, strict=True):
            value: dict[str, Any] = {"id": fit.id, "located": each.located}
            if each.depth_mm is not None:
                value["depth_mm"] = max(each.depth_mm, 0.0)
            if each.ribs:
                value["ribs"] = list(each.ribs)
            entry.append(value)
    return rows, readings


class _Scene:
    """The occurrences of an interference request, each placed once with its bounding box, and the collision model
    that orders the pairs whose boxes meet, nearest first (design-v8.7 §6, C-02). The order never decides a result:
    a pair whose boxes are apart has no overlap, and every other pair gets the Boolean (``measure.overlap``)."""

    def __init__(self, request: KernelInterferenceInput, work: Work) -> None:
        self.parts = Parts(request.geometry, work)
        self.leaves = {each.occurrence: each for each in request.occurrences}
        if len(self.leaves) != len(request.occurrences):
            raise Refusal(QUERY_INVALID, "the occurrences name an occurrence twice")
        self._shapes: dict[str, Any] = {}
        self._boxes: dict[str, Any] = {}
        self._model = collision.CollisionModel(self.parts.shape)

    def shape(self, name: str) -> Any:
        if name not in self._shapes:
            leaf = self.leaves[name]
            part = self.parts.shape(leaf.pn)
            if measure.count_solids(part) == 0:
                raise Refusal(
                    "kernel.input_unreadable",
                    f"the STEP of {leaf.pn} holds no solid, so {name} has no material to clear or overlap",
                )
            try:
                self._shapes[name] = measure.placed(part, leaf.placement)
            except ValueError as failure:
                raise Refusal(QUERY_INVALID, f"the placement of {name}: {failure}") from None
            self._boxes[name] = measure.box(self._shapes[name])
        return self._shapes[name]

    def meet(self, pair: tuple[str, str]) -> bool:
        """Whether the pair's bounding boxes meet, the only test that clears a pair without the Boolean. A placement
        OCCT refuses is refused here first, by name, in the request's order."""
        for name in pair:
            self.shape(name)
        one, other = pair
        return not self._boxes[one].IsOut(self._boxes[other])

    def apart(self, pair: tuple[str, str]) -> float:
        """The mesh distance of the pair, which orders it and clears nothing."""
        one, other = (self.leaves[name] for name in pair)
        return self._model.mesh_distance((one.pn, one.placement), (other.pn, other.placement))

    def components(self, pair: tuple[str, str]) -> measure.Overlap:
        one, other = pair
        found = measure.overlap(self.shape(one), self.shape(other))
        components = found.components
        if len(components) > MAX_COMPONENTS:
            raise Refusal(
                QUERY_INVALID,
                f"{one} and {other} overlap in {len(components)} components, more than the {MAX_COMPONENTS} a pair lists",
            )
        return found


def op_interference(request: KernelInterferenceInput, work: Work) -> Outcome:
    """Each pair's overlap components, listed in the request's order, so the result is the same with FCL as without
    it. Only the pairs whose boxes meet are held, checked nearest first by the collision model, and only the rows a
    result reports are kept: every listed pair's, and of the implicit pairs those that overlap. A listed pair that
    overlaps has each of its press fits read against each component (:mod:`benchhand_kernel.fit_surface`)."""
    scene = _Scene(request, work)
    surfaces = _Surfaces(request, scene.parts, work)
    listed = request.pairs is not None
    meeting = [
        (index, pair) for index, pair in enumerate(_pairs(request, list(scene.leaves))) if scene.meet(pair)
    ]
    found: dict[int, dict[str, Any]] = {}
    for index, pair in collision.nearest_first(meeting, lambda each: scene.apart(each[1])):
        overlap = scene.components(pair)
        fits = request.pairs[index].fits if request.pairs is not None else None
        measured = _readings(scene, surfaces, pair, fits, overlap) if fits and overlap.components else None
        if overlap.components or listed:
            found[index] = _row(*pair, overlap.components, measured)
    if request.pairs is None:
        rows = [found[index] for index in sorted(found)]
    else:
        rows = [found.get(index) or _row(each.a, each.b, []) for index, each in enumerate(request.pairs)]
    if len(rows) > MAX_PAIRS:
        raise Refusal(QUERY_INVALID, f"{len(rows)} pairs overlap, more than the {MAX_PAIRS} a result lists")
    return Outcome({"pairs": rows})


NO_SWEEP = "joint_sweep needs python-fcl and pin, which this kernel's environment doesn't hold"


def op_joint_sweep(request: KernelJointSweepInput, work: Work) -> Outcome:
    """Each revolute or prismatic joint of the scene moved through its range, one side of nominal at a time, and the
    results of its sides (``benchhand_kernel.sweep``). A fixed joint is ``not_applicable``. A host that negotiated
    ``sweep-reuse`` is also given each side's reuse fields, while the reply's budget holds them."""
    if not sweep.AVAILABLE:
        raise Refusal(QUERY_INVALID, NO_SWEEP)
    parts = Parts(request.geometry, work)
    ref = request.features
    features_of = None if ref is None else functools.cache(lambda pn: read_features(ref, pn, work.root))
    try:
        budget = work.reply_budget if sweep.REUSE in work.features else None
        return Outcome(sweep.joint_sweep(request, parts.shape, features_of, budget))
    except sweep.SweepError as failure:
        raise Refusal(QUERY_INVALID, str(failure)) from None


def op_tool_reach(request: KernelToolReachInput, work: Work) -> Outcome:
    """Each tool's envelope backed out along its approach from the engaged pose, against the occurrences in place at
    its step's state (``benchhand_kernel.reach``). A sourced envelope is read from its verified bytes. The coverage is
    ``unknown`` when a reach is, so a request whose reaches the budget stopped never reads as a pass."""
    parts = Parts(request.geometry, work)

    def sourced(ref: KernelFileRef) -> Any:
        return measure.compound(load_step(ref, work, f"the envelope {Path(ref.path).name}"))

    try:
        values = reach.tool_reach(request, parts.shape, sourced)
    except sweep.SweepError as failure:
        raise Refusal(QUERY_INVALID, str(failure)) from None
    why = reach.coverage(values)
    return Outcome(values) if why is None else Outcome(values, reason=why, status=Status.unknown)


def op_mount_distance(request: KernelMountDistanceInput, work: Work) -> Outcome:
    """Each mount's exact distance to the faces of its parent and of its child (``benchhand_kernel.mount``)."""
    parts = Parts(request.geometry, work)
    try:
        return Outcome(mount.mount_distances(request, parts.shape))
    except mount.MountError as failure:
        raise Refusal(QUERY_INVALID, str(failure)) from None


def op_inspect(request: KernelInspectPartsInput, work: Work) -> Outcome:
    """Each part's static checks and bounds. A request with ``strict_boolean`` false skips the strict Boolean check,
    whose self-intersection mode can take many minutes on a modelled thread (bead bhn-zoiar): every part's check is
    ``not_run``, and the reason says so."""
    parts = Parts(request.geometry, work)
    strict = request.strict_boolean is not False
    rows, skipped = [], []
    for pn in parts.select(request.parts):
        static = parts.static(pn, strict=strict)
        if strict and static["strict_boolean"]["status"] == "not_run":
            skipped.append(pn)
        rows.append({"pn": pn, **static, "bounds_mm": _bounds_value(parts.bounds(pn))})
    reason = None
    if not strict:
        reason = "the strict Boolean check was not run: the request didn't ask for it"
    elif skipped:
        reason = f"the strict Boolean check is not applicable to {', '.join(skipped)}: no solid to check"
    return Outcome({"parts": rows}, reason=reason)


def _turn(request: KernelWallThicknessInput) -> Any:
    """The request's print orientation as a matrix, None as modelled; an axis of no length is refused before any part
    is read or paired."""
    turn = request.rotation
    if turn is None:
        return None
    try:
        return skins.turn_of(list(turn.axis), turn.deg)
    except ValueError as refused:
        raise Refusal(QUERY_INVALID, str(refused)) from None


@dataclass(frozen=True)
class _RibSets:
    """A part's ``ribbed_bore`` features: the B-rep indices of each rib of each rib set that resolved on its shape, by
    feature id, and why each other didn't."""

    faces: dict[str, tuple[frozenset[int], ...]]
    unresolved: dict[str, str]

    def rib_of(self, shape: Any) -> measure.RibOf:
        """The rib a face of ``shape`` belongs to, by its feature id and its index in that rib set: a ray between two
        ribs of one set, across whatever joins them, is no rib ray."""
        index = measure.FaceIndex(shape)
        owners = {
            face: (name, rib)
            for name, ribs in self.faces.items()
            for rib, held in enumerate(ribs)
            for face in held
        }

        def owner(face: Any) -> tuple[str, int] | None:
            found = index.of(face)
            return None if found is None else owners.get(found)

        return owner

    def row(self, wall: measure.Wall) -> dict[str, Any]:
        rays = wall.ribs
        assert rays is not None  # a wall sampled with rib sets has its rib rays
        found: dict[str, Any] = {"features": sorted(self.faces), "rays": rays.rays}
        if self.unresolved:
            found["unresolved"] = [
                {"feature": name, "reason": reason[:4000]} for name, reason in sorted(self.unresolved.items())
            ]
        if rays.min_mm is not None:
            found["min_mm"] = rays.min_mm
        if rays.unribbed_min_mm is not None:
            found["unribbed_min_mm"] = rays.unribbed_min_mm
        return found


def _rib_sets(found: Mapping[str, Any], shape: Any) -> _RibSets | None:
    """The rib sets of a part's ``ribbed_bore`` features ``found`` on ``shape``, None when it has none. A rib set
    that doesn't resolve sets no ray apart."""
    ribbed = {name: each for name, each in found.items() if each.get("kind") == fit_surface.RIBBED}
    if not ribbed:
        return None
    faces: dict[str, tuple[frozenset[int], ...]] = {}
    unresolved: dict[str, str] = {}
    for name, feature in sorted(ribbed.items()):
        try:
            ribs = fit_surface.ribbed_bore_of(shape, feature).ribs
            assert ribs is not None  # a ribbed bore has its rib set
            faces[name] = ribs.groups
        except (fit_surface.Unresolved, measure.MeasureError) as failure:
            unresolved[name] = str(failure) or "its rib set doesn't resolve"
    return _RibSets(faces, unresolved)


def _wall_row(
    pn: str, shape: Any, turn: Any, ribs: _RibSets | None = None
) -> tuple[dict[str, Any], measure.Wall]:
    """One part's wall row: its sample and, when sampled, its horizontal skins with the rays apart from them, and
    with ``ribs``, its rib rays apart from the rest."""
    listed = skins.listing(shape, turn)
    wall = measure.wall_thickness(
        shape, listed.kind if listed is not None else None, ribs.rib_of(shape) if ribs is not None else None
    )
    row: dict[str, Any] = {
        "pn": pn,
        "status": wall.status,
        "samples": wall.samples,
        "coverage": wall.coverage,
    }
    if wall.min_mm is not None and wall.at is not None:
        row |= {"sampled_min_mm": wall.min_mm, "at": list(wall.at)}
    if wall.status == "sampled" and listed is not None and wall.apart is not None:
        row["skins"] = [
            {"lower_face": each.lower_face, "upper_face": each.upper_face, "thickness_mm": each.thickness_mm}
            for each in listed.skins
        ]
        row["rays_outside_skins"] = {"across": wall.apart.across, "up": wall.apart.up}
        if wall.apart.min_mm is not None:
            row["unskinned_min_mm"] = wall.apart.min_mm
    if wall.status == "sampled" and ribs is not None:
        row["ribs"] = ribs.row(wall)
    return row, wall


def op_wall_thickness(request: KernelWallThicknessInput, work: Work) -> Outcome:
    """Each part's wall sample, and for a sampled part its horizontal skins in the requested orientation with the
    rays apart from them. The coverage is ``unknown`` when any part's sample is indeterminate, so no sample is read as
    a pass."""
    turn = _turn(request)
    parts = Parts(request.geometry, work)
    rows, unread = [], []
    for pn in parts.select(request.parts):
        found = read_features(request.features, pn, work.root) if request.features is not None else {}
        shape = parts.shape(pn)
        row, wall = _wall_row(pn, shape, turn, _rib_sets(found, shape))
        if wall.problem is not None:
            unread.append(f"{pn} ({wall.problem})")
        rows.append(row)
    if not unread:
        return Outcome({"parts": rows})
    reason = f"the wall sample of {'; '.join(unread)} is indeterminate"
    return Outcome({"parts": rows}, reason=reason, status=Status.unknown)


def _orientation_turn(orientation: Any) -> Any:
    """The matrix of one requested orientation, None as modelled; an axis of no length is refused."""
    if isinstance(orientation, str):
        return None
    try:
        return skins.turn_of(list(orientation.axis), orientation.deg)
    except ValueError as refused:
        raise Refusal(QUERY_INVALID, str(refused)) from None


def op_support_map(request: KernelSupportMapInput, work: Work) -> Outcome:
    """Each part's support map in each requested orientation (``benchhand_kernel.supports``), with its ``protect``
    features resolved on its STEP. Every orientation is checked before any part is read."""
    turns = [_orientation_turn(each) for each in request.orientations]
    echoed = [
        each if isinstance(each, str) else each.model_dump(mode="json") for each in request.orientations
    ]
    parts = Parts(request.geometry, work)
    rows = []
    for pn in parts.select(request.parts):
        found = read_features(request.features, pn, work.root)
        row = supports.part_map(
            parts.shape(pn), found, list(request.protect), turns, request.overhang_max_deg
        )
        rows.append({"pn": pn, **row.values(echoed)})
    return Outcome({"parts": rows})


def _step_end(ref: Any, shape: Any) -> Any:
    if isinstance(ref, KernelStepFace):
        return _face(shape, ref.face, "the STEP file")
    return measure.vertex(ref.point)


def _step_authoring(copy: Path, select: KernelStepFaceList | KernelStepFeatures, work: Work) -> Outcome:
    """The ``face_list`` and ``features`` selects, on the shape a build of the file as an imported part checks its
    ``[features]`` table against (``step_faces.authored``). A file that build refuses, a table it would refuse and a
    table larger than the reply are ``kernel.query_invalid``."""
    try:
        shape = step_faces.authored(copy, work.folder / "read-back.step")
        if isinstance(select, KernelStepFaceList):
            page = select.limit or step_faces.DEFAULT_PAGE
            return Outcome(step_faces.listing(shape, select.first or 0, page, work.reply_budget))
        chosen = select.features.model_dump(mode="json", exclude_none=True)
        return Outcome({"toml": step_faces.table(shape, chosen, work.reply_budget)})
    except step_faces.StepFacesError as error:
        raise Refusal(QUERY_INVALID, str(error)) from None


def op_step_query(request: KernelStepQueryInput, work: Work) -> Outcome:
    select = request.select
    copy = verified_copy(request.step, work, "the STEP file")
    if isinstance(select, (KernelStepFaceList, KernelStepFeatures)):
        return _step_authoring(copy, select, work)
    shape = measure.compound(read_copy(copy, "the STEP file"))
    if isinstance(select, KernelStepFaces):
        return Outcome({"faces": measure.count_faces(shape)})
    if isinstance(select, KernelStepBounds):
        return Outcome({"bounds_mm": _bounds_value(measure.bounds_of(shape))})
    ends = [_step_end(ref, shape) for ref in (select.from_, select.to)]
    return Outcome({"distance_mm": measure.distance(*ends)})


OPERATIONS: dict[type, Callable[[Any, Work], Outcome]] = {
    KernelMeasureInput: op_measure,
    KernelSectionInput: op_section,
    KernelMassPropsInput: op_mass_props,
    KernelInterferenceInput: op_interference,
    KernelInspectPartsInput: op_inspect,
    KernelWallThicknessInput: op_wall_thickness,
    KernelSupportMapInput: op_support_map,
    KernelJointSweepInput: op_joint_sweep,
    KernelToolReachInput: op_tool_reach,
    KernelMountDistanceInput: op_mount_distance,
    KernelStepQueryInput: op_step_query,
}
"""The served operations by their input model. ``diff`` is not among them."""


def refused(operation: str, refusal: Refusal, kernel: KernelIdentity) -> HookResultBase:
    output = KernelInspectOutput.model_validate(
        {
            "operation": operation,
            "kernel": kernel.model_dump(mode="json"),
            "invalid": {"code": refusal.code, "message": refusal.message[:4000]},
        }
    )
    return HookResultBase(
        coverage=Coverage(status=Status.fail, reason=f"{refusal.code}: {refusal.message}"[:4000]),
        artifacts=[],
        output=output.model_dump(mode="json", by_alias=True, exclude_none=True),
    )


def _deliver(outcome: Outcome, ctx: Context) -> tuple[Coverage, list[Artifact]]:
    """Write the outcome's drawing through ``ctx`` when the host negotiated ``artifacts``, and the coverage that
    follows: ``unknown`` with the reason, and no ``svg`` value, when it didn't."""
    if outcome.drawing is None:
        return Coverage(status=outcome.status, reason=outcome.reason), []
    path, text = outcome.drawing
    if not ctx.artifacts:
        return Coverage(status=Status.unknown, reason=NO_ARTIFACTS), []
    try:
        name = Path(path).relative_to(ctx.out_dir).as_posix()
    except ValueError:
        raise Refusal(QUERY_INVALID, "the section drawing's path is not under outDir") from None
    artifact = ctx.write_artifact(name, text.encode("utf-8"), SVG_MEDIA_TYPE, "section")
    outcome.values["svg"] = path
    return Coverage(status=Status.pass_, reason=outcome.reason), [artifact]


def serve_inspect(
    request: Any, params: HookParamsBase, ctx: Context, kernel: KernelIdentity
) -> HookResultBase:
    """Answer the ``kernel/inspect`` request whose operation is ``request``, one of ``OPERATIONS``' inputs."""
    try:
        with scratch(
            Path(params.out_dir), Path(params.project_root), ctx.max_message_bytes, frozenset(ctx.features)
        ) as work:
            outcome = OPERATIONS[type(request)](request, work)
        coverage, artifacts = _deliver(outcome, ctx)
    except Refusal as refusal:
        return refused(request.operation, refusal, kernel)
    except measure.MeasureError as failure:
        return refused(request.operation, Refusal(QUERY_INVALID, str(failure)), kernel)
    output = KernelInspectOutput.model_validate(
        {
            "operation": request.operation,
            "kernel": kernel.model_dump(mode="json"),
            "values": outcome.values,
        }
    )
    return HookResultBase(
        coverage=coverage,
        artifacts=artifacts,
        output=output.model_dump(mode="json", by_alias=True, exclude_none=True),
    )
