# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FDM checks that read the machine and the material: ``fdm.fits_build_volume``, ``fdm.material_supported``,
``fdm.temperatures`` and ``fdm.enclosure`` (design-v8.7 §6 FDM).

A check that needs a machine, a material or a measurement the project or the build lacks records ``unknown`` with
the code that says which, and never a pass. A field the machine omits is unknown too, unless the table gives a rule
for it."""

from __future__ import annotations

from collections.abc import Sequence

from benchhand_contracts.models.process.check_result_schema import CheckResult, CheckResultStatus
from benchhand_contracts.models.process.fdm_schema import FdmCelsius, FdmMachine, FdmMaterial

from benchhand_core.checks.mass import LIMIT_MISSING, MEASUREMENT_MISSING
from benchhand_core.process.fdm import measured
from benchhand_core.process.fdm.inputs import Inputs
from benchhand_core.process.fdm.orientation import oriented_extent
from benchhand_core.process.outcome import MACHINE_MISSING, Step, finish, ok, unknown

__all__ = [
    "ENCLOSURE",
    "ENCLOSURE_NOT_REQUIRED",
    "FITS_BUILD_VOLUME",
    "MATERIAL_MISSING",
    "MATERIAL_SUPPORTED",
    "TEMPERATURES",
    "enclosure",
    "enclosure_applies",
    "fits_build_volume",
    "material_supported",
    "temperatures",
]

FITS_BUILD_VOLUME = "fdm.fits_build_volume"
MATERIAL_SUPPORTED = "fdm.material_supported"
TEMPERATURES = "fdm.temperatures"
ENCLOSURE = "fdm.enclosure"
MATERIAL_MISSING = "material.missing"
ORIENTATION_UNEXACT = "orientation.unexact"
ENCLOSURE_NOT_REQUIRED = "enclosure.not_required"

# Millimetres of float noise that never make a part too big.
_EPSILON_MM = 1e-6
# Degrees Celsius of overlap below which a material's range barely meets the machine's.
_OVERLAP_C = 10.0
_AXES = ("x", "y", "z")


def _no_machine(i: Inputs, check: str) -> CheckResult:
    message = (
        f"{check} can't judge {i.part.pn}: the project names no FDM machine. Name one under [machines] in "
        "benchhand.toml"
    )
    return finish(i.part.pn, check, [unknown(message, MACHINE_MISSING)])


def _no_material(i: Inputs, check: str) -> CheckResult:
    named = i.part.file.material or "no material"
    message = f"{check} can't judge {i.part.pn}: its material, {named}, has no [fdm] settings in materials.toml. Add them"
    return finish(i.part.pn, check, [unknown(message, MATERIAL_MISSING)])


def fits_build_volume(i: Inputs) -> CheckResult:
    """Pass when the part, lying as its orientation hint says, fits the build volume on each axis; fail when it
    exceeds it. A rotation that isn't a whole number of quarter turns about a coordinate axis gives the bounds of the
    rotated box, an upper bound: a part within it surely fits, and one outside it is unknown. A rotation no one can
    apply is unknown: no extent stands in for it."""
    machine = i.machine
    if machine is None:
        return _no_machine(i, FITS_BUILD_VOLUME)
    box = measured.bounds(i.measured)
    if box is None:
        message = (
            f"{i.part.pn}'s size wasn't measured, so it isn't known to fit the build volume. Build again"
        )
        return finish(i.part.pn, FITS_BUILD_VOLUME, [unknown(message, MEASUREMENT_MISSING)])
    extent = oriented_extent(box, i.hints.orientation if i.hints is not None else None)
    if extent is None:
        message = (
            f"{i.part.pn}'s [hints.fdm] orientation isn't a rotation that can be applied, so its size as printed "
            "is unknown. Fix the orientation"
        )
        return finish(i.part.pn, FITS_BUILD_VOLUME, [unknown(message, ORIENTATION_UNEXACT)])
    return finish(i.part.pn, FITS_BUILD_VOLUME, [_fit(i.part.pn, extent.mm, extent.exact, machine)])


def _fit(pn: str, extent: Sequence[float], exact: bool, machine: FdmMachine) -> Step:
    volume = [axis.root for axis in machine.build_volume_mm]
    shown = " x ".join(f"{each:g}" for each in extent)
    over = [
        f"{axis} {size:g} mm over {limit:g} mm"
        for axis, size, limit in zip(_AXES, extent, volume, strict=True)
        if size > limit + _EPSILON_MM
    ]
    if not over:
        return ok(
            f"{pn} is {shown} mm and fits the {' x '.join(f'{each:g}' for each in volume)} mm build volume"
        )
    if exact:
        return Step(
            CheckResultStatus.fail, f"{pn} is {shown} mm and exceeds the build volume: {', '.join(over)}"
        )
    message = (
        f"{pn} may not fit the build volume ({', '.join(over)}): its orientation isn't a quarter turn about an axis, "
        "so only an upper bound of its printed size is known. Turn it by quarter turns to get an exact size"
    )
    return unknown(message, ORIENTATION_UNEXACT)


def material_supported(i: Inputs) -> CheckResult:
    """Fail when the machine lists ``materials`` without the part's material, warn when it lists none, else pass."""
    machine, name = i.machine, i.part.file.material
    if machine is None:
        return _no_machine(i, MATERIAL_SUPPORTED)
    if name is None:
        return _no_material(i, MATERIAL_SUPPORTED)
    if machine.materials is None:
        message = f"the machine lists no materials, so whether it prints {name} isn't known; only the temperatures are checked"
        return finish(i.part.pn, MATERIAL_SUPPORTED, [Step(CheckResultStatus.warn, message)])
    if name in machine.materials:
        return finish(i.part.pn, MATERIAL_SUPPORTED, [ok(f"the machine lists {name} among its materials")])
    message = f"the machine lists {', '.join(machine.materials)} and not {name}"
    return finish(i.part.pn, MATERIAL_SUPPORTED, [Step(CheckResultStatus.fail, message)])


def _celsius(found: Sequence[FdmCelsius]) -> tuple[float, float]:
    return found[0].root, found[1].root


def _range_step(what: str, wanted: tuple[float, float], highest: float | None, machine_name: str) -> Step:
    """One temperature: fail when the material's minimum is above the machine's maximum, warn when the two ranges
    overlap by under 10 degrees, unknown when the machine omits the maximum."""
    low, high = wanted
    if highest is None:
        return unknown(
            f"the {what} temperature isn't checked: the machine doesn't state {machine_name}. Add it to the machine",
            LIMIT_MISSING,
        )
    if low > highest:
        return Step(
            CheckResultStatus.fail,
            f"the material needs a {what} of at least {low:g} C, and the machine reaches only {highest:g} C",
        )
    usable = min(high, highest) - low
    if usable < _OVERLAP_C:
        message = (
            f"the material's {what} range fits the machine's by only {usable:g} C, which leaves little margin"
        )
        return Step(CheckResultStatus.warn, message)
    return ok(
        f"the material's {what} range of {low:g} to {high:g} C is within the machine's {highest:g} C maximum"
    )


def temperatures(i: Inputs) -> CheckResult:
    """Judge the material's nozzle, bed and chamber ranges against the machine's maxima. A material that declares a
    chamber range has it judged, so a machine that omits ``chamber_max_c`` leaves the result unknown."""
    machine, material = i.machine, i.material
    if machine is None:
        return _no_machine(i, TEMPERATURES)
    if material is None:
        return _no_material(i, TEMPERATURES)
    steps = [
        _range_step("nozzle", _celsius(material.nozzle_c), machine.hotend_max_c, "hotend_max_c"),
        _range_step("bed", _celsius(material.bed_c), machine.bed_max_c, "bed_max_c"),
    ]
    if material.chamber_c is not None:
        steps.append(
            _range_step("chamber", _celsius(material.chamber_c), machine.chamber_max_c, "chamber_max_c")
        )
    return finish(i.part.pn, TEMPERATURES, steps)


def _need(material: FdmMaterial, machine: FdmMachine) -> Step:
    """The enclosure the material's ``enclosure`` asks of ``machine``."""
    need = material.enclosure.value
    if need == "heated":
        return _heated(machine)
    if need == "required":
        return _required(machine)
    return _recommended(machine)


def _heated(machine: FdmMachine) -> Step:
    if machine.heated_chamber is None:
        return unknown(
            "the material needs a heated chamber, and the machine doesn't state heated_chamber. Add it to the machine",
            LIMIT_MISSING,
        )
    if machine.heated_chamber:
        return ok("the machine has the heated chamber the material needs")
    return Step(CheckResultStatus.fail, "the material needs a heated chamber and the machine has none")


def _required(machine: FdmMachine) -> Step:
    if machine.enclosed or machine.vented:
        return ok("the machine is enclosed or vented, as the material needs")
    if machine.enclosed is None:
        return unknown(
            "the material needs an enclosure, and the machine doesn't state enclosed. Add it to the machine",
            LIMIT_MISSING,
        )
    return Step(
        CheckResultStatus.fail,
        "the material needs an enclosure, and the machine is neither enclosed nor vented",
    )


def _recommended(machine: FdmMachine) -> Step:
    if machine.enclosed:
        return ok("the machine is enclosed, as the material recommends")
    if machine.enclosed is None:
        return unknown(
            "the material recommends an enclosure, and the machine doesn't state enclosed. Add it to the machine",
            LIMIT_MISSING,
        )
    return Step(CheckResultStatus.warn, "the material recommends an enclosure, and the machine is open")


def enclosure_applies(material: FdmMaterial | None) -> bool:
    """Whether ``fdm.enclosure`` applies to a part of ``material``: not when the resolved material needs no enclosure.
    An unresolved material isn't known to need none, so the check applies."""
    return material is None or material.enclosure.value != "none"


def enclosure(i: Inputs) -> CheckResult:
    """Judge the machine's enclosure against the material's need. A material that needs none is ``not_applicable``
    with ``enclosure.not_required``, with a machine or without one: the plugin declares that pair inapplicable to the
    check registry before dispatch, from the same resolved material (:meth:`FdmPlugin.inapplicable`)."""
    if not enclosure_applies(i.material):
        message = f"{i.part.pn}'s material needs no enclosure"
        step = Step(CheckResultStatus.not_applicable, message, code=ENCLOSURE_NOT_REQUIRED)
        return finish(i.part.pn, ENCLOSURE, [step])
    if i.machine is None:
        return _no_machine(i, ENCLOSURE)
    if i.material is None:
        return _no_material(i, ENCLOSURE)
    return finish(i.part.pn, ENCLOSURE, [_need(i.material, i.machine)])
