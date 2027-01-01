# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel providers' ``probe`` subcommand: ``benchhand kernel-build123d probe`` and ``benchhand kernel-cadquery
probe`` (bead bhn-sdf1k).

The answer is a ``ProviderProbeReport`` (``provider/probe``) that says what the environment holds and whether the
kernel works: the kernel's own version, the OCP it sits on, and a box that the kernel builds, exports as STEP and reads
back with the volume it was built with. A need the probe imports or runs is ``found``; one that isn't there is
``missing``, and a report with a missing need names it. The kernel-build123d environment adds what its manifest pins
beyond the kernel: ``bd_warehouse``, ``bd_materials``, ``fcl`` (the collision model), ``pinocchio`` (the joint
kinematics), ``lib3mf`` and ``trimesh`` (the print-file readback). Nothing is written but the box's STEP, in the
request's ``outDir``, which the host removes.
"""

from __future__ import annotations

import importlib.metadata
import tempfile
from collections.abc import Callable
from pathlib import Path

from benchhand_contracts.models.provider.probe_schema import ProbeFinding, ProbeNeed
from benchhand_contracts.models.provider.protocol_schema import CliRunParams, KernelIdentity, KernelName
from benchhand_provider import Context, HookResultBase
from benchhand_provider import probe as reporting
from benchhand_provider.probe import MODULE_NEED

BOX = (10.0, 20.0, 30.0)
VOLUME = BOX[0] * BOX[1] * BOX[2]
TOLERANCE = 1e-6
ROUND_TRIP = "kernel:box-step-round-trip"
OCP_DISTRIBUTIONS = {KernelName.build123d: "cadquery-ocp-novtk", KernelName.cadquery: "cadquery-ocp"}
EXTRAS = (
    ("bd_warehouse", "bd_warehouse"),
    ("bd_materials", "bd_materials"),
    ("fcl", "python-fcl"),
    ("pinocchio", "pin"),
    ("trimesh", "trimesh"),
)
"""What kernel-build123d's manifest pins beyond build123d itself, each as its import name and its distribution. The
3D Manufacturing Format reader, ``lib3mf`` (``py-lib3mf`` on Linux arm64), is checked apart: two distributions give it."""

Probe = Callable[[CliRunParams, Context], HookResultBase]


def probe(kernel: KernelIdentity, name: str) -> Probe:
    """The subcommand's body for provider ``name`` on ``kernel``."""

    def run(params: CliRunParams, _ctx: Context) -> HookResultBase:
        reporting.no_arguments(params)
        needs, findings = checked(kernel, Path(params.out_dir))
        return reporting.probe_result(name, needs, findings)

    return run


def checked(kernel: KernelIdentity, out_dir: Path) -> tuple[list[ProbeNeed], list[ProbeFinding]]:
    """The needs of ``kernel``'s environment, each with what the probe found, and the findings of those it didn't."""
    module = kernel.name.value
    needs = [
        reporting.python_module(module, module),
        reporting.python_module("OCP", OCP_DISTRIBUTIONS[kernel.name]),
    ]
    if kernel.name is KernelName.build123d:
        needs += [reporting.python_module(importable, distribution) for importable, distribution in EXTRAS]
        needs.append(_lib3mf())
    needs.append(_round_trip(kernel, out_dir))
    return needs, [_finding(module, need) for need in needs if need.state.value != "found"]


def _lib3mf() -> ProbeNeed:
    """``lib3mf``: the binding of ``lib3mf`` or of ``py-lib3mf``, whichever the lock gives this machine."""
    for distribution in ("lib3mf", "py-lib3mf"):
        try:
            version = importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError:
            continue
        try:
            from lib3mf import Lib3MF  # noqa: F401, PLC0415 - whichever distribution the lock gives this machine
        except (ImportError, OSError, AttributeError):
            break
        return reporting.found(f"{MODULE_NEED}lib3mf", version=version)
    return reporting.missing(f"{MODULE_NEED}lib3mf")


def _round_trip(kernel: KernelIdentity, out_dir: Path) -> ProbeNeed:
    """Build a box, export it as STEP and read it back: found when the volume comes back, else missing."""
    try:
        with tempfile.TemporaryDirectory(dir=out_dir) as folder:
            volume = _box_volume(kernel.name, Path(folder) / "box.step")
    except Exception:  # noqa: BLE001 - whatever the kernel raises, it can't build a part
        return reporting.missing(ROUND_TRIP)
    if abs(volume - VOLUME) > TOLERANCE * VOLUME:
        return reporting.missing(ROUND_TRIP)
    return reporting.found(ROUND_TRIP)


def _box_volume(name: KernelName, target: Path) -> float:
    """The volume of the box read back from the STEP the kernel wrote."""
    if name is KernelName.build123d:
        import build123d as bd  # noqa: PLC0415 - only this environment holds it

        bd.export_step(bd.Box(*BOX), str(target))
        return float(bd.import_step(str(target)).volume)
    import cadquery as cq  # noqa: PLC0415 - only this environment holds it

    cq.exporters.export(cq.Workplane("XY").box(*BOX), str(target))
    return float(cq.importers.importStep(str(target)).val().Volume())


def _finding(module: str, need: ProbeNeed) -> ProbeFinding:
    """The named finding of a need that isn't ``found``."""
    if need.name == ROUND_TRIP:
        return reporting.named(
            "kernel.round_trip_failed",
            f"{module} could not build a box, export it as STEP and read it back with its volume.",
            "Rebuild the provider's environment: run benchhand doctor --warm.",
        )
    short = need.name.removeprefix(MODULE_NEED).replace("-", "_")
    return reporting.named(
        f"kernel.{short.lower()}_missing",
        f"{need.name.removeprefix(MODULE_NEED)} isn't importable in this provider's environment.",
        "Rebuild the provider's environment: run benchhand doctor --warm.",
    )
