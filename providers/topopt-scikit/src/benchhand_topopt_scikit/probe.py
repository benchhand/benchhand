# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The ``probe`` subcommand of topopt-scikit: ``benchhand topopt-scikit probe`` (bead bhn-sdf1k).

The answer is a ``ProviderProbeReport`` (``provider/probe``). The provider needs scikit-topt and the libraries its
run reads a mesh and solves with: numpy, scipy and meshio. Beside importing each, the probe imports the run itself
(``benchhand_topopt_scikit.run``), which imports every scikit-topt module the optimiser uses, so a scikit-topt that
imports but lacks one of them is ``missing`` its ``topopt:run-imports``, never ``found``. The probe starts no
optimisation and reads and writes no file: a density run needs a mesh, and the provider's tests hold the cantilever
that runs one."""

from __future__ import annotations

import importlib

from benchhand_contracts.models.provider.probe_schema import ProbeFinding, ProbeNeed
from benchhand_contracts.models.provider.protocol_schema import CliRunParams
from benchhand_provider import Context, HookResultBase
from benchhand_provider import probe as reporting

RUN_NEED = "topopt:run-imports"
RUN_MODULE = "benchhand_topopt_scikit.run"
FIX = "Rebuild the provider's environment: run benchhand doctor --warm."
LIBRARIES = (("sktopt", "scikit-topt"), ("numpy", "numpy"), ("scipy", "scipy"), ("meshio", "meshio"))


def run_imports() -> ProbeNeed:
    """``topopt:run-imports``: found when the provider's own run module, with all its scikit-topt imports, loads."""
    try:
        importlib.import_module(RUN_MODULE)
    except Exception:  # noqa: BLE001 - whatever the import raises, the provider can't run an optimisation
        return reporting.missing(RUN_NEED)
    return reporting.found(RUN_NEED)


def checked() -> tuple[list[ProbeNeed], list[ProbeFinding]]:
    """The needs of this provider, each with what the probe found, and the findings of those it didn't."""
    needs = [reporting.python_module(name, distribution) for name, distribution in LIBRARIES]
    findings = [
        reporting.named(
            f"topopt.{need.name.removeprefix(reporting.MODULE_NEED)}_missing",
            f"{need.name.removeprefix(reporting.MODULE_NEED)} isn't importable in this provider's environment.",
            FIX,
        )
        for need in needs
        if need.state.value != "found"
    ]
    if findings:
        return [*needs, reporting.missing(RUN_NEED)], findings
    run = run_imports()
    if run.state.value != "found":
        findings.append(
            reporting.named(
                "topopt.run_imports_failed",
                "scikit-topt imports, and the provider's run module can't load the parts of it that it needs.",
                FIX,
            )
        )
    return [*needs, run], findings


def probe(params: CliRunParams, _ctx: Context) -> HookResultBase:
    """The subcommand's body."""
    reporting.no_arguments(params)
    needs, findings = checked()
    return reporting.probe_result("topopt-scikit", needs, findings)
