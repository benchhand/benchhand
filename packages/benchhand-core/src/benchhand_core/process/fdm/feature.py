# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FDM checks that judge a figure against a limit with a source: ``fdm.min_feature`` and ``fdm.nozzle_layer``
(design-v8.7 §6 FDM, §14 M3.6; INV-6).

Each limit carries the ``basis`` of its source (:mod:`benchhand_core.process.fdm.judge`): ``calibrated`` for the
machine's measured ``min_feature_mm``, ``machine`` for its own fields, ``generic`` for a rule of thumb. A limit no
source gives, or a figure that can't be ordered against its limit, is unknown."""

from __future__ import annotations

import math
from fractions import Fraction

from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultBasis,
    CheckResultStatus,
)
from benchhand_contracts.models.process.fdm_schema import FdmMachine

from benchhand_core.checks.mass import LIMIT_MISSING, MEASUREMENT_MISSING
from benchhand_core.process.fdm import measured
from benchhand_core.process.fdm.inputs import Inputs
from benchhand_core.process.fdm.judge import Limit, mm, standing
from benchhand_core.process.outcome import MACHINE_MISSING, Step, finish, ok, unknown, unknown_of
from benchhand_core.record.units import Ordering, Unknown

__all__ = [
    "HINT_MISSING",
    "MIN_FEATURE",
    "NOZZLE_LAYER",
    "WALL_INDETERMINATE",
    "WALL_SAMPLED",
    "min_feature",
    "nozzle_layer",
]

MIN_FEATURE = "fdm.min_feature"
NOZZLE_LAYER = "fdm.nozzle_layer"
WALL_SAMPLED = "wall.sampled"
WALL_INDETERMINATE = "wall.indeterminate"
HINT_MISSING = "hint.missing"

_MACHINE = CheckResultBasis.machine
_GENERIC = CheckResultBasis.generic
_CALIBRATED = CheckResultBasis.calibrated
# A layer is at most this share of the nozzle, and at least a third of that: the usual rule of thumb, 0.25 to 0.75.
_LAYER_MAX = 0.75
_LAYER_MIN = 0.25
# A wall of fewer than two nozzle widths holds fewer than two perimeters.
_WALL_WARN_NOZZLES = 2
# A horizontal skin of fewer layers than this prints with holes or sags, where the machine's calibration gives none.
_SKIN_LAYERS = 3


def _nozzle(i: Inputs) -> float | None:
    """The nozzle the part prints with: its hint, else the machine's only nozzle. A machine with several nozzles and
    no hint gives none, so the figures that need one have no source."""
    hinted = i.hints.nozzle_mm if i.hints is not None else None
    if hinted is not None:
        return hinted
    machine = i.machine
    return machine.nozzle_mm[0].root if machine is not None and len(machine.nozzle_mm) == 1 else None


def _wall_limits(i: Inputs) -> tuple[Limit | None, Limit | None]:
    """The limit a wall must reach to pass without a warning, and the one it must reach to not fail. The calibrated
    ``min_feature_mm`` replaces the nozzle for the second, and the machine's nozzle is the first's source."""
    machine, nozzle = i.machine, _nozzle(i)
    if machine is None:
        return None, None
    calibrated = machine.calibrated.min_feature_mm if machine.calibrated is not None else None
    if calibrated is not None:
        fail: Limit | None = Limit(mm(calibrated), _CALIBRATED)
    else:
        fail = Limit(mm(nozzle), _MACHINE) if nozzle is not None else None
    warn = Limit(mm(_WALL_WARN_NOZZLES * nozzle), _MACHINE) if nozzle is not None else None
    return fail, warn


def _below(figure_mm: float, limit: Limit | None) -> bool | Unknown:
    found = standing(mm(figure_mm), limit)
    return found if isinstance(found, Unknown) else found is Ordering.less


def _thin(wall_mm: float, fail: Limit | None, warn: Limit | None) -> Step | None:
    """The fail or warn a sampled wall of ``wall_mm`` earns, else None."""
    for limit, status, word in (
        (fail, CheckResultStatus.fail, "under"),
        (warn, CheckResultStatus.warn, "under"),
    ):
        under = _below(wall_mm, limit)
        if isinstance(under, Unknown):
            return unknown_of(under, "the wall can't be judged")
        if under and limit is not None:
            message = f"a sampled wall of {wall_mm:g} mm is {word} the {limit.quantity.value:g} mm limit"
            return Step(status, message, limit.basis)
    return None


def _lowest(wall: measured.Wall) -> str:
    count = f"{wall.samples} samples" if wall.samples is not None else "its samples"
    if wall.min_mm is None:
        return f"no ray hit over {count}"
    return f"the sampled minimum is {wall.min_mm:g} mm over {count}"


def _skin_layers(i: Inputs) -> tuple[int, CheckResultBasis]:
    """The fewest layers a skin needs and the basis of that figure: the machine's calibrated ``min_skin_layers``, else
    the generic rule."""
    machine = i.machine
    calibrated = machine.calibrated.min_skin_layers if machine is not None and machine.calibrated else None
    return (calibrated, _CALIBRATED) if calibrated is not None else (_SKIN_LAYERS, _GENERIC)


def _layer(i: Inputs) -> tuple[float, str] | None:
    """The layer height a skin is counted in, with what it is: the part's hinted ``layer_height_mm``, else the saved
    machine's ``layer_max_mm``, the coarsest it prints, which gives the fewest layers. None when neither gives one."""
    hints, machine = i.hints, i.machine
    hinted = hints.layer_height_mm if hints is not None else None
    if hinted is not None:
        return hinted, f"{hinted:g} mm"
    coarsest = machine.layer_max_mm if machine is not None else None
    return (coarsest, f"the machine's largest layer of {coarsest:g} mm") if coarsest is not None else None


def _layers(thickness_mm: float, layer_mm: float) -> int | None:
    """How many whole layers of ``layer_mm`` a skin of ``thickness_mm`` holds, in exact decimal arithmetic over the
    figures as written, so 0.6 mm holds 3 layers of 0.2 mm and a skin short of a layer by any amount holds one fewer.
    None for a figure that isn't a positive finite number."""
    if not (math.isfinite(thickness_mm) and math.isfinite(layer_mm)) or layer_mm <= 0.0:
        return None
    return math.floor(Fraction(repr(thickness_mm)) / Fraction(repr(layer_mm)))


def _skin_step(i: Inputs, skins: tuple[measured.Skin, ...]) -> Step | None:
    """The step for the thinnest of the part's horizontal skins, judged by its layers; None when it has none. The
    others need at least as many layers, and every skin has the same limit, so the thinnest decides. Its thickness is
    exact, never a sample, and a part with no layer height, hinted or of its machine, leaves it unknown."""
    if not skins:
        return None
    layer = _layer(i)
    thinnest = skins[0].thickness_mm
    layers = _layers(thinnest, layer[0]) if layer is not None else None
    if layer is None or layers is None:
        message = f"{i.part.pn} hints no layer height and its machine gives none, so its horizontal skin can't be judged"
        return unknown(message, HINT_MISSING)
    required, basis = _skin_layers(i)
    message = f"the thinnest horizontal skin is {thinnest:g} mm, {layers} layers of {layer[1]}"
    if layers < required:
        return Step(CheckResultStatus.fail, f"{message}, against the {required} layers a skin needs", basis)
    return ok(f"{message}, at least the {required} layers a skin needs", basis)


def _unthin(wall: measured.Wall, figure: float | None) -> Step:
    """The step of walls none of whose rays is thin: a pass only when the kernel set the skins' rays apart, listed a
    skin, and every other ray lies in a listed skin, as a ray across a plate does; otherwise unknown, as a ray across
    an upright wall, between samples, can be thinner than any sample."""
    apart = wall.apart
    if apart is None or not wall.skins:
        return unknown(f"no sampled wall is thin, but sampling bounds nothing: {_lowest(wall)}", WALL_SAMPLED)
    if apart.across:
        message = f"{apart.across} sampled rays lie outside every horizontal skin, and sampling bounds nothing there"
        return unknown(message, WALL_SAMPLED)
    shortest = (
        f"the shortest other ray is {figure:g} mm" if figure is not None else "every ray is a skin's own"
    )
    return ok(f"every other sampled ray lies in a horizontal skin and none is thin: {shortest}")


def _wall_steps(i: Inputs, wall: measured.Wall) -> list[Step]:
    """The steps of the sampled walls, judged apart from the skins: the limit missing; a fail or warn for the shortest
    ray that isn't a listed skin's own; unknown for a ray that runs up or down outside every listed skin, as through a
    dome or a slope, which no layer count judges, even beside a warning; and :func:`_unthin` when no ray is thin. So a
    skin's pass never hides a wall, and a curved skin never passes."""
    fail, warn = _wall_limits(i)
    if fail is None:
        return [unknown(f"no machine nozzle or calibration gives {i.part.pn} a wall limit", LIMIT_MISSING)]
    apart = wall.apart
    figure = apart.min_mm if apart is not None else wall.min_mm
    thin = _thin(figure, fail, warn) if figure is not None else None
    steps = [thin] if thin is not None else [_unthin(wall, figure)]
    if apart is not None and apart.up:
        message = f"{apart.up} sampled rays cross a skin that isn't a pair of horizontal planar faces, which layers can't judge"
        steps.append(unknown(message, WALL_SAMPLED))
    return steps


def min_feature(i: Inputs) -> CheckResult:
    """Fail a horizontal skin under the layers it needs, and a sampled wall under the calibrated ``min_feature_mm`` or,
    without it, under one nozzle; warn a wall under two nozzles; otherwise unknown, never pass for a wall: a sample is a
    lower-bound witness, and a region between samples can be thinner than any of them. The result is the worst of the
    skin's and the walls' steps. A part whose kernel listed horizontal skins has the thinnest judged by its exact
    thickness in layers against the calibrated ``min_skin_layers``, else 3 with basis ``generic``, and its walls judged
    apart from the skins' own rays: the shortest other ray by the nozzle rule, and the rays that lie in no listed skin,
    as through a dome, a slope or an upright wall, as unknown with ``wall.sampled``. A part passes only when its
    skins pass and every other ray lies in a skin, as a ray across a plate does, and none is thin. A part with no
    listed skin, or whose kernel didn't set the skins' rays apart, has only the wall rule. An indeterminate
    measurement is unknown with ``wall.indeterminate`` before any limit is judged, so it blocks until waived; its
    report still holds the sample."""
    pn = i.part.pn
    wall = measured.wall(i.measured)
    if wall is None:
        return finish(pn, MIN_FEATURE, [unknown(f"{pn} has no wall measurement", MEASUREMENT_MISSING)])
    report: dict[str, object] = {
        "sampled_min_mm": wall.min_mm,
        "samples": wall.samples,
        "coverage": wall.coverage,
        "sampled": wall.sampled,
    }
    if not wall.sampled:
        message = f"the wall measurement is indeterminate, so no wall limit is judged: {_lowest(wall)}"
        return finish(pn, MIN_FEATURE, [unknown(message, WALL_INDETERMINATE)], report)
    skin = _skin_step(i, wall.skins)
    steps = ([skin] if skin is not None else []) + _wall_steps(i, wall)
    if wall.skins:
        report["skins"] = {"count": len(wall.skins), "thinnest_mm": wall.skins[0].thickness_mm}
    if wall.apart is not None:
        apart = wall.apart
        report["apart"] = {"unskinned_min_mm": apart.min_mm, "across": apart.across, "up": apart.up}
    return finish(pn, MIN_FEATURE, steps, report)


def _layer_end(machine: FdmMachine, name: str, nozzle: float | None) -> Limit | None:
    """One end of the layer range: the machine's, else the generic share of the nozzle."""
    given, share = (
        (machine.layer_min_mm, _LAYER_MIN) if name == "layer_min_mm" else (machine.layer_max_mm, _LAYER_MAX)
    )
    if given is not None:
        return Limit(mm(given), _MACHINE)
    return Limit(mm(share * nozzle), _GENERIC) if nozzle is not None else None


def _end_step(layer: float, name: str, limit: Limit | None, bad: Ordering, word: str) -> Step:
    if limit is None:
        return unknown(f"no source gives the layer height a {name} to be judged by", LIMIT_MISSING)
    found = standing(mm(layer), limit)
    if isinstance(found, Unknown):
        return unknown_of(found, f"the layer height can't be judged against {name}")
    if found is bad:
        status = CheckResultStatus.fail if limit.basis is _MACHINE else CheckResultStatus.warn
        message = f"the {layer:g} mm layer is {word} the {limit.quantity.value:g} mm {name}"
        return Step(status, message, limit.basis)
    return ok(f"the {layer:g} mm layer is within {name}", limit.basis)


def _range_steps(machine: FdmMachine, layer: float, nozzle: float | None) -> list[Step]:
    """The layer height against the machine's layer range, each end from the machine or else the generic rule, and
    against the generic 0.75 of the nozzle where the machine's range lets it past. With no nozzle known, that last
    limit has no source, so it is unknown; a layer outside the machine's range still fails."""
    steps = [
        _end_step(layer, "layer_min_mm", _layer_end(machine, "layer_min_mm", nozzle), Ordering.less, "below"),
        _end_step(
            layer, "layer_max_mm", _layer_end(machine, "layer_max_mm", nozzle), Ordering.greater, "above"
        ),
    ]
    if machine.layer_max_mm is None:
        return steps
    if nozzle is None:
        message = (
            f"no nozzle hint or single machine nozzle gives the {_LAYER_MAX:g} of the nozzle limit a source"
        )
        steps.append(unknown(message, LIMIT_MISSING, _GENERIC))
    elif layer > _LAYER_MAX * nozzle:
        message = f"the {layer:g} mm layer is over {_LAYER_MAX:g} of the {nozzle:g} mm nozzle"
        steps.append(Step(CheckResultStatus.warn, message, _GENERIC))
    return steps


def _on_machine(machine: FdmMachine, nozzle: float) -> Step:
    on = any(abs(each.root - nozzle) < 1e-9 for each in machine.nozzle_mm)
    if on:
        return ok(f"the machine takes the {nozzle:g} mm nozzle", _MACHINE)
    return Step(CheckResultStatus.fail, f"the machine has no {nozzle:g} mm nozzle", _MACHINE)


def nozzle_layer(i: Inputs) -> CheckResult:
    """Fail on a hinted nozzle the machine lacks, or a layer outside the machine's layer range. A machine without a
    layer range gives the generic 0.25 to 0.75 of the nozzle, whose basis is ``generic``, and which warns where the
    machine's range would fail."""
    pn, machine = i.part.pn, i.machine
    hints = i.hints
    layer = hints.layer_height_mm if hints is not None else None
    hinted = hints.nozzle_mm if hints is not None else None
    if machine is None:
        return finish(
            pn,
            NOZZLE_LAYER,
            [unknown(f"the project has no FDM machine to judge {pn}'s hints", MACHINE_MISSING)],
        )
    if layer is None and hinted is None:
        return finish(pn, NOZZLE_LAYER, [unknown(f"{pn} hints no nozzle and no layer height", HINT_MISSING)])
    steps = [_on_machine(machine, hinted)] if hinted is not None else []
    if layer is not None:
        steps.extend(_range_steps(machine, layer, _nozzle(i)))
    return finish(pn, NOZZLE_LAYER, steps)
