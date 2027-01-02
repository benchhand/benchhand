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

from benchhand_contracts.models.common.quantity_schema import Units
from benchhand_contracts.models.process.check_result_schema import (
    CheckResult,
    CheckResultBasis,
    CheckResultLimit,
    CheckResultMeasured,
    CheckResultStatus,
)
from benchhand_contracts.models.process.fdm_schema import FdmMachine

from benchhand_core.checks.limits import at_least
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
# The quantity fdm.min_feature measures: the thinnest sampled wall.
WALL_THICKNESS = "wall_thickness"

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
# A declared crush rib is one extruded line, and a nozzle lays a line down to about 0.75 of its diameter: Cura's
# Minimum Wall Line Width defaults to 0.3 mm for its 0.4 mm nozzle (bead bhn-gaqnh; docs/phases/rc-12-ribbed-bore.md).
_RIB_NOZZLES = 0.75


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


def _rib_limit(i: Inputs) -> Limit | None:
    """The limit a declared rib must reach to not fail: the machine's calibrated ``min_rib_mm``, else 0.75 of the
    nozzle with basis ``generic``; None when neither is known."""
    machine, nozzle = i.machine, _nozzle(i)
    if machine is None:
        return None
    calibrated = machine.calibrated.min_rib_mm if machine.calibrated is not None else None
    if calibrated is not None:
        return Limit(mm(calibrated), _CALIBRATED)
    return Limit(mm(_RIB_NOZZLES * nozzle), _GENERIC) if nozzle is not None else None


def _rib_step(i: Inputs, ribs: measured.Ribs | None) -> tuple[Step | None, dict[str, object] | None]:
    """The fail of the thinnest rib ray when it is under the rib limit, or unknown when no source gives that limit,
    else None, with the ribs' report. A rib only adds a fail: one over its limit is no evidence about the walls."""
    if ribs is None:
        return None, None
    limit = _rib_limit(i)
    report: dict[str, object] = {
        "features": list(ribs.features),
        "rays": ribs.rays,
        "sampled_min_mm": ribs.min_mm,
        "limit_mm": limit.quantity.value if limit is not None else None,
        "limit_basis": limit.basis.value if limit is not None else None,
    }
    if ribs.unresolved:
        report["unresolved"] = list(ribs.unresolved)
    if ribs.min_mm is None:
        return None, report
    if limit is None:
        return unknown(
            f"{i.part.pn}'s crush ribs aren't judged: no nozzle is known, from nozzle_mm in [hints.fdm] or a "
            "machine with one nozzle, and the machine states no calibrated min_rib_mm",
            LIMIT_MISSING,
        ), report
    under = _below(ribs.min_mm, limit)
    if isinstance(under, Unknown):
        return unknown_of(under, "the crush rib thickness can't be judged"), report
    if not under:
        return None, report
    message = f"a crush rib measures {ribs.min_mm:g} mm, under the {limit.quantity.value:g} mm set as the least rib this machine prints"
    return Step(CheckResultStatus.fail, message, limit.basis), report


def _below(figure_mm: float, limit: Limit | None) -> bool | Unknown:
    found = standing(mm(figure_mm), limit)
    return found if isinstance(found, Unknown) else found is Ordering.less


def _thin(wall_mm: float, fail: Limit | None, warn: Limit | None) -> tuple[Step | None, Limit | None]:
    """The fail or warn a sampled wall of ``wall_mm`` earns, else None, with the limit the wall was judged by: the
    one it is under, else the last it was compared with and cleared, None when it was compared with none."""
    cleared: Limit | None = None
    for limit, status, word in (
        (fail, CheckResultStatus.fail, "under the {limit} mm set as the least feature this machine prints"),
        (
            warn,
            CheckResultStatus.warn,
            "under {limit} mm (two nozzle widths), so it may print with fewer than two perimeters",
        ),
    ):
        under = _below(wall_mm, limit)
        if isinstance(under, Unknown):
            return unknown_of(under, "the wall thickness can't be judged"), cleared
        if under and limit is not None:
            message = f"a wall measures {wall_mm:g} mm, " + word.format(limit=f"{limit.quantity.value:g}")
            return Step(status, message, limit.basis), limit
        cleared = limit
    return None, cleared


def _lowest(wall: measured.Wall) -> str:
    count = f"{wall.samples} sample points" if wall.samples is not None else "its sample points"
    if wall.min_mm is None:
        return f"no opposite wall was found from {count}"
    return f"the thinnest wall measured is {wall.min_mm:g} mm, over {count}"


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
    """The fail of the thinnest of the part's horizontal skins when it holds fewer whole layers than a skin needs, else
    None. Every skin has the same limit, so the thinnest decides. A skin only adds a fail: one with enough layers, or
    a part with no layer height, hinted or of its machine, leaves the walls' step to stand alone, as a skin is no
    evidence about the walls around it."""
    layer = _layer(i)
    if not skins or layer is None:
        return None
    thinnest = skins[0].thickness_mm
    layers = _layers(thinnest, layer[0])
    required, basis = _skin_layers(i)
    if layers is None or layers >= required:
        return None
    # In full, as the layers were counted: 0.74999999975 mm holds 2 layers of 0.25 mm, where ``:g`` would print 0.75.
    message = f"the thinnest horizontal skin is {thinnest!r} mm, {layers} layers of {layer[1]}"
    return Step(
        CheckResultStatus.fail,
        f"{message}, fewer than the {required} layers set as the least a skin needs to print solid",
        basis,
    )


def _wall_step(i: Inputs, wall: measured.Wall) -> tuple[Step, Limit | None]:
    """The step of the sampled walls over every ray, a skin's own too: the limit missing; a fail or warn for the
    shortest ray; otherwise unknown, never pass. With it, the limit the shortest ray was judged by, if any."""
    fail, warn = _wall_limits(i)
    if fail is None:
        return unknown(
            f"{i.part.pn}'s walls aren't judged: no nozzle is known, from nozzle_mm in [hints.fdm] or a machine with "
            "one nozzle, and the machine states no calibrated min_feature_mm",
            LIMIT_MISSING,
        ), None
    step, limit = _thin(wall.min_mm, fail, warn) if wall.min_mm is not None else (None, None)
    if step is None:
        step = unknown(
            f"no thin wall was found ({_lowest(wall)}), but walls between the sample points weren't measured, so "
            "a thin wall isn't ruled out. Check the thin areas in your slicer's preview, and waive "
            "fdm.min_feature at release only if they print as intended",
            WALL_SAMPLED,
        )
    return step, limit


def _judged(
    wall: measured.Wall, limit: Limit | None
) -> tuple[CheckResultMeasured, CheckResultLimit | None] | None:
    """The sampled minimum as ``measured``, with the wall limit it was judged by, typed; None with no ray hit."""
    if wall.min_mm is None:
        return None
    figure = CheckResultMeasured(quantity=WALL_THICKNESS, value=wall.min_mm, unit=Units.mm)
    bound = limit.quantity.value if limit is not None else None
    typed = (
        at_least(WALL_THICKNESS, bound, Units(limit.quantity.units.value))
        if limit and bound is not None
        else None
    )
    return figure, typed


def min_feature(i: Inputs) -> CheckResult:
    """Fail on a sampled wall under the calibrated ``min_feature_mm`` or, without it, under one nozzle; warn under two
    nozzles; otherwise unknown, never pass: a sample is a lower-bound witness, and a region between samples can be
    thinner than any of them. The wall is judged over every sampled ray, a horizontal skin's own too. A skin can only
    add a fail: the thinnest listed skin fails when it holds fewer whole layers than the calibrated
    ``min_skin_layers``, else 3 with basis ``generic``, counted in the hinted ``layer_height_mm`` or the machine's
    ``layer_max_mm``; the result is the worst of the two. A part whose ``ribbed_bore`` rib sets set rays apart (bead
    bhn-gaqnh) has its walls judged without them, and its rib rays held to the rib limit instead: the calibrated
    ``min_rib_mm``, else 0.75 of the nozzle with basis ``generic``; a rib under it fails, and one over it adds
    nothing. An undeclared thin wall keeps the wall limit. An indeterminate measurement is unknown with
    ``wall.indeterminate`` before any limit is judged, so it blocks until waived; its report still holds the
    sample."""
    pn = i.part.pn
    wall = measured.wall(i.measured)
    if wall is None:
        return finish(
            pn,
            MIN_FEATURE,
            [unknown(f"{pn}'s wall thickness wasn't measured. Build again", MEASUREMENT_MISSING)],
        )
    report: dict[str, object] = {
        "sampled_min_mm": wall.min_mm,
        "samples": wall.samples,
        "coverage": wall.coverage,
        "sampled": wall.sampled,
    }
    if not wall.sampled:
        message = (
            f"the wall thickness couldn't be measured reliably ({_lowest(wall)}): a face got no sample point, or "
            "under 95 % of them found an opposite wall. Check the thin areas in your slicer's preview, and waive "
            "fdm.min_feature at release only if they print as intended"
        )
        return finish(pn, MIN_FEATURE, [unknown(message, WALL_INDETERMINATE)], report)
    if wall.skins:
        report["skins"] = {"count": len(wall.skins), "thinnest_mm": wall.skins[0].thickness_mm}
    skin = _skin_step(i, wall.skins)
    rib, ribbed = _rib_step(i, wall.ribs)
    if ribbed is not None:
        report["ribs"] = ribbed
    step, limit = _wall_step(i, wall)
    steps = [each for each in (skin, rib) if each is not None] + [step]
    return finish(pn, MIN_FEATURE, steps, report, _judged(wall, limit))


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
        return unknown(
            f"the layer height isn't judged against {name}: the machine doesn't state it, and no nozzle is known to "
            "estimate it from",
            LIMIT_MISSING,
        )
    found = standing(mm(layer), limit)
    if isinstance(found, Unknown):
        return unknown_of(found, f"the layer height can't be judged against {name}")
    if found is bad:
        status = CheckResultStatus.fail if limit.basis is _MACHINE else CheckResultStatus.warn
        message = f"the {layer:g} mm layer height is {word} the {limit.quantity.value:g} mm {name}"
        return Step(status, message, limit.basis)
    return ok(f"the {layer:g} mm layer height is within {name}", limit.basis)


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
        message = "the layer height isn't checked against the nozzle: no nozzle is known. Set nozzle_mm in [hints.fdm]"
        steps.append(unknown(message, LIMIT_MISSING, _GENERIC))
    elif layer > _LAYER_MAX * nozzle:
        message = f"the {layer:g} mm layer height is over {_LAYER_MAX:g} of the {nozzle:g} mm nozzle"
        steps.append(Step(CheckResultStatus.warn, message, _GENERIC))
    return steps


def _on_machine(machine: FdmMachine, nozzle: float) -> Step:
    on = any(abs(each.root - nozzle) < 1e-9 for each in machine.nozzle_mm)
    if on:
        return ok(f"the machine has the {nozzle:g} mm nozzle", _MACHINE)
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
            [
                unknown(
                    f"{pn}'s print hints aren't judged: the project names no FDM machine. Name one under [machines] "
                    "in benchhand.toml",
                    MACHINE_MISSING,
                )
            ],
        )
    if layer is None and hinted is None:
        return finish(
            pn,
            NOZZLE_LAYER,
            [unknown(f"{pn}'s [hints.fdm] sets no nozzle_mm or layer_height_mm to judge", HINT_MISSING)],
        )
    steps = [_on_machine(machine, hinted)] if hinted is not None else []
    if layer is not None:
        steps.extend(_range_steps(machine, layer, _nozzle(i)))
    return finish(pn, NOZZLE_LAYER, steps)
