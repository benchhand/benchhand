# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The FreeCAD provider on benchhand-provider (spec 015, FR-026, FR-043, FR-056).

It declares what the shipped manifest declares: the kind ``cli`` with its ``probe`` entry, and the kind ``cad-app``
with the hook ``document-export`` (design-v8.7 §22, O26), and the provider isn't resident (FR-043). Until the probe's
body lands (spec 015, T018), ``probe`` answers coverage ``unknown`` with that reason, never a pass.

``make_provider(runtime, environment)`` runs the hook's FreeCAD jobs in the selected ``freecad`` environment
``environment``. Without one the hook answers ``unknown`` and starts no job.

``make_provider(runtime)`` sends ``runtime``, the process's runtime report (FreeCAD's version and its addons' commits,
``runtime_report.py``), in its ``initialize`` reply. Spec 010's host keeps it for the process and spec 011's
provenance step copies it into the stamp's provider entry (FR-033, FR-050, FR-058).

Its exit runs the job runner's ``end_jobs`` first, so a host that goes away mid-request leaves no FreeCAD job and no
scratch folder behind (FR-047, FR-068).
"""

from __future__ import annotations

from importlib.metadata import version
from pathlib import Path

from benchhand_contracts.models.common.runtime_schema import RuntimeReport
from benchhand_contracts.models.provider.protocol_schema import Status
from benchhand_provider import (
    CliRunParams,
    Context,
    Coverage,
    HookResultBase,
    Needs,
    Provider,
    ProviderOptions,
)

from benchhand_cad_app_freecad.hooks import document_export
from benchhand_cad_app_freecad.runner import end_jobs

NAME = "freecad"
PROBE = "probe"
CODE_ROOT = Path(__file__).resolve().parent
"""What the code digest covers: this package. ``freecadcmd -c`` runs the entry with no ``__main__`` file, so the
runtime's default, the entry module's package, names nothing."""


def probe(_params: CliRunParams, _ctx: Context) -> HookResultBase:
    reason = "the FreeCAD probe isn't built yet, so nothing was checked"
    return HookResultBase(coverage=Coverage(status=Status.unknown, reason=reason), artifacts=[])


def make_provider(runtime: RuntimeReport | None = None, environment: Path | None = None) -> Provider:
    """The provider with its ``probe`` entry and its ``document-export`` hook registered, as the manifest lists them,
    whose ``initialize`` reply sends ``runtime``; ``main()`` gives it the process's report and the selected
    ``freecad`` environment."""
    provider = Provider(
        NAME,
        version("benchhand-freecad"),
        ProviderOptions(needs=Needs(freecad=True, chromium=False, network=False), max_in_flight=1),
        code_roots=[CODE_ROOT],
        runtime=runtime,
    )
    # The hook first: a client that tries one hook, such as the conformance kit's cancel and timeout cases, tries it.
    provider.hook("cad-app", document_export.ID)(document_export.document_export(environment))
    provider.cli(PROBE)(probe)
    provider.at_exit(end_jobs)
    return provider
