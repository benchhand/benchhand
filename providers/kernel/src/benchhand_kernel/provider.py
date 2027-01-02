# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The kernel providers' hooks on benchhand-provider (spec 016, FR-004 to FR-007).

One module serves both providers. Which one a process is comes from its environment: exactly one kernel
distribution, ``cadquery`` or ``build123d``, is installed beside this package, and the provider is named after it,
``kernel-cadquery`` or ``kernel-build123d``. Its version is read from the installed distribution's metadata, so
nothing imports a kernel to name it. An environment with neither kernel, or with both, starts no provider.

Each hook reads its ``input`` as a receiver reads it (unknown properties dropped, protocol section 9) against its
contract, ``KernelBuildInput``, ``KernelExportInput`` or ``KernelInspectInput``, and refuses one that breaks it with
``invalid-params``. A valid request this provider doesn't serve answers coverage ``unknown`` with a reason that names
the provider, its kernel and that kernel's version, never a pass (FR-004). It carries no ``output``: every output of
the protocol is the served stage's or operation's, so none fits a request that wasn't served. Only the ``parts`` and
``assemble`` stages of ``kernel/build`` (``benchhand_kernel.build``, ``benchhand_kernel.assemble``), ``kernel/export``
(``benchhand_kernel.export``), the operations of ``kernel/inspect`` (``benchhand_kernel.inspection``), its ``diff``
(``benchhand_kernel.diff``) and, on kernel-build123d only, its ``draw_sheet`` (``benchhand_kernel.drawing``) are served
so far;
each later K4 to K7 task serves its own. A diff's budget runs from the moment the handler reads the request. The kernel
and its version also go in the ``initialize`` reply's runtime report. The pinned distributions of FR-005 come from the host's resolved environment (FR-072), so the
provider reports none.
"""

from __future__ import annotations

import importlib.metadata
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from benchhand_contracts import kernel_tree_bounds
from benchhand_contracts.models.common.runtime_schema import RuntimeReport
from benchhand_contracts.models.provider.protocol_schema import (
    KernelBuildAssembleInput,
    KernelBuildInput,
    KernelBuildPartsInput,
    KernelDiffInput,
    KernelDrawSheetInput,
    KernelExportInput,
    KernelIdentity,
    KernelInspectInput,
    KernelName,
    Status,
)
from benchhand_provider import (
    Context,
    Coverage,
    HookParamsBase,
    HookResultBase,
    Needs,
    ProtocolError,
    Provider,
    ProviderOptions,
    contract,
)

from . import __version__, sweep
from .assemble import serve_assemble
from .build import serve_parts
from .diff import serve_diff
from .drawing.fits import FIT_DIAMETER
from .drawing.intent import MULTI_SHEET
from .export import serve_export
from .inspection import OPERATIONS, serve_inspect
from .probe import probe

INTEGER_PARAMETERS = "integer-parameters"
STEP_IMPORT = "step-import"
"""The feature this provider lists: it hands its model a part.toml integer as an ``int`` (protocol section 3)."""
REACH_ENGAGEMENT = "reach-engagement"
"""The feature this provider lists: its ``tool_reach`` holds the operated part and its unit as obstacles past the
engagement tolerance, and no deeper than it within it (schema 2.26.0), so a host sends it a tool reach."""
REACH_INSERTION = "reach-insertion"
"""The feature this provider lists: its ``tool_reach`` reads a reach's ``unit_travels`` (schema 2.36.0), so a host
sends it a part's own insertion path (bead bhn-i1lhf)."""
SWEEP_REUSE = "sweep-reuse"
"""The feature this provider lists where it can sweep: its ``joint_sweep`` honours ``sweep`` and gives each side's
``moving``, ``engaged`` and ``envelope`` (schema 2.38.0), so a host may reuse a side (bead bhn-0oqbd)."""
OPTIONAL_FEATURES: tuple[str, ...] = (
    "progress",
    "artifacts",
    "cancel",
    "project-root",
    INTEGER_PARAMETERS,
    STEP_IMPORT,
    REACH_ENGAGEMENT,
    REACH_INSERTION,
    FIT_DIAMETER,
    MULTI_SHEET,
    *((SWEEP_REUSE,) if sweep.AVAILABLE else ()),
)
"""The features this provider lists, all optional. ``fit-diameter``: its sheet adds the diameter of a fitted feature
no size dimension gives, followed by its fit (schema 2.30.0), only when the host offers it. ``multi-sheet``: its sheet
honours a view's ``sheet`` and ``multi_sheet = true`` and replies with every sheet (schema 2.37.0), only when the host
offers it. ``sweep-reuse``: only an environment with python-fcl and pin, which sweeps at all, lists it."""
KERNELS = {KernelName.cadquery: "cadquery", KernelName.build123d: "build123d"}
PROBE = "probe"
"""The name of the ``cli`` entry both manifests declare."""
"""Each kernel and the distribution whose installed metadata names it and its version."""


class KernelMissing(RuntimeError):
    """The environment holds no kernel distribution, or both, so no provider can say which kernel it runs."""


def installed_kernel() -> KernelIdentity:
    """The one kernel installed in this environment, with its distribution's version. Raises
    :class:`KernelMissing` when neither or both are installed."""
    found: list[KernelIdentity] = []
    for name, distribution in KERNELS.items():
        try:
            found.append(KernelIdentity(name=name, version=importlib.metadata.version(distribution)))
        except importlib.metadata.PackageNotFoundError:
            continue
    if len(found) != 1:
        held = ", ".join(kernel.name.value for kernel in found) or "neither"
        raise KernelMissing(
            f"a kernel provider's environment holds exactly one of cadquery and build123d, this one holds {held}"
        )
    return found[0]


def provider_name(kernel: KernelIdentity) -> str:
    return f"kernel-{kernel.name.value}"


@dataclass(frozen=True)
class _Hook:
    """A hook's input contract and what a request names as the work it asks for."""

    method: str
    definition: str
    model: Any
    asked: Callable[[Any], str]


def _build_asked(value: KernelBuildInput) -> str:
    return f"the {value.root.stage} stage of kernel/build"


def _export_asked(_value: KernelExportInput) -> str:
    return "kernel/export"


def _inspect_asked(value: KernelInspectInput) -> str:
    return f"the {value.root.operation} operation of kernel/inspect"


HOOKS = (
    _Hook("kernel/build", "KernelBuildInput", KernelBuildInput, _build_asked),
    _Hook("kernel/export", "KernelExportInput", KernelExportInput, _export_asked),
    _Hook("kernel/inspect", "KernelInspectInput", KernelInspectInput, _inspect_asked),
)


def _tree_bounds_refusal(hook: _Hook, raw: Any) -> ProtocolError | None:
    """The refusal of a ``kernel/build`` ``assemble`` request that holds a tree past the protocol's depth or node
    bound, or None. Only that stage's trees are looked at, each of its two roots, and the tree's shape is the
    schema's to judge. Another hook's input defines no ``stage`` or ``trees``, so its receiver drops both unread."""
    assembles = hook.method == "kernel/build" and isinstance(raw, dict) and raw.get("stage") == "assemble"
    trees = raw.get("trees") if assembles else None
    for number, tree in enumerate(trees if isinstance(trees, list) else []):
        for side in ("product", "scene"):
            reason = kernel_tree_bounds(tree.get(side)) if isinstance(tree, dict) else None
            if reason is not None:
                return ProtocolError(
                    "invalid-params",
                    f"the input breaks ExportTreeNode at /trees/{number}/{side}: {reason}",
                    detail={
                        "pointer": f"/input/trees/{number}/{side}",
                        "schemaPath": "#/$defs/ExportTreeNode",
                    },
                )
    return None


def checked_input(hook: _Hook, params: HookParamsBase) -> Any:
    """The request's ``input`` as the hook's generated model, read as a receiver reads it. Refused with
    ``invalid-params`` when it breaks the contract, with the violation's schema path in ``data.detail``. A
    ``kernel/build`` ``assemble`` tree past either bound is refused first, before the schema reads it (protocol,
    ``ExportTreeNode``)."""
    if (refusal := _tree_bounds_refusal(hook, params.input)) is not None:
        raise refusal
    received, found = contract.receive(hook.definition, params.input)
    if found:
        first = found[0]
        raise ProtocolError(
            "invalid-params",
            f"the input breaks {hook.definition} at {first.pointer or '/'}: {first.message}",
            detail={"pointer": f"/input{first.pointer}", "schemaPath": first.schema_path},
        )
    return hook.model.model_validate(received)


def unserved(kernel: KernelIdentity, asked: str) -> HookResultBase:
    """The result of a valid request this provider doesn't serve: coverage unknown, never a pass (FR-004)."""
    reason = f"{provider_name(kernel)} ({kernel.name.value} {kernel.version}) doesn't serve {asked} yet"
    return HookResultBase(coverage=Coverage(status=Status.unknown, reason=reason), artifacts=[])


def _handler(kernel: KernelIdentity, hook: _Hook) -> Callable[[HookParamsBase, Context], HookResultBase]:
    def handle(params: HookParamsBase, ctx: Context) -> HookResultBase:
        started = time.monotonic()
        value = checked_input(hook, params)
        if isinstance(value, KernelExportInput):
            return serve_export(value, params, ctx, kernel)
        if isinstance(getattr(value, "root", None), KernelBuildPartsInput):
            return serve_parts(value.root, params, ctx, kernel)
        if isinstance(getattr(value, "root", None), KernelDiffInput):
            return serve_diff(value.root, params, ctx, kernel, started)
        if isinstance(getattr(value, "root", None), KernelBuildAssembleInput):
            return serve_assemble(value.root, params, ctx, kernel)
        if (
            isinstance(getattr(value, "root", None), KernelDrawSheetInput)
            and kernel.name is KernelName.build123d
        ):
            from .drawing.serve import serve_draw_sheet  # noqa: PLC0415 (imports build123d)

            return serve_draw_sheet(value.root, params, ctx, kernel)
        if type(getattr(value, "root", None)) in OPERATIONS:
            return serve_inspect(value.root, params, ctx, kernel)
        return unserved(kernel, hook.asked(value))

    return handle


def make_provider(kernel: KernelIdentity) -> Provider:
    """The provider for ``kernel``, with ``kernel/build``, ``kernel/export`` and ``kernel/inspect`` registered, in
    the order the manifests list them. It lists ``integer-parameters``: its model gets a part.toml integer as an
    ``int`` (provider protocol schema 2.9.0), so a host sends it a part with one (bead bhn-ni4ib.43), and
    ``step-import``: it builds a part whose ``modelFormat`` is ``step`` from its STEP file (schema 2.24.0), so a host
    sends it a part imported as STEP (bead bhn-jathi), and ``reach-engagement``: its ``tool_reach`` has schema
    2.26.0's meaning, so a host sends it a tool reach (bead bhn-bn3w.9.21), and ``reach-insertion``: it reads a reach's
    ``unit_travels`` (schema 2.36.0), so a host sends it a part's own insertion path (bead bhn-i1lhf), and, where it can
    sweep, ``sweep-reuse``: its ``joint_sweep`` honours ``sweep`` and gives each side's ``moving``, ``engaged`` and
    ``envelope`` (schema 2.38.0)."""
    provider = Provider(
        provider_name(kernel),
        __version__,
        ProviderOptions(
            needs=Needs(freecad=False, chromium=False, network=False),
            max_in_flight=1,
            optional_features=OPTIONAL_FEATURES,
        ),
        runtime=RuntimeReport(name=kernel.name.value, version=kernel.version, addons=[]),
    )
    for hook in HOOKS:
        kind, _, hook_id = hook.method.partition("/")
        provider.hook(kind, hook_id)(_handler(kernel, hook))
    provider.cli(PROBE)(probe(kernel, provider_name(kernel)))
    return provider
