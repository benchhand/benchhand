# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The sheet-flatmat provider: ``cad-app/unfold`` with flatmat 0.2.1 (CAD-libraries D-44, amended 2026-12-16).

One request unfolds one folded sheet-metal part. The input is ``CadAppUnfoldInput``: the part's STEP, the
K-factor and where the DXF goes. The result's ``output`` is ``CadAppUnfoldOutput``, with every number rounded to
6 decimal places. The DXF is an artifact with role ``dxf``, written with ezdxf's fixed metadata and its CLASSES
section in a canonical order (``canonical_dxf``), so the same part gives the same bytes.

- A part flatmat refuses, such as one that isn't sheet metal, is ``fail`` with the refusal's code, and has no
  ``output``.
- A flat pattern flatmat warns about is ``unknown``. It carries its output, its warnings and its DXF, so a reviewer
  can see them, but it isn't a pass.
- A flat pattern with no warnings is ``pass``.

The request is refused with ``invalid-params`` when its input breaks ``CadAppUnfoldInput``, when ``dxf`` isn't a
plain path beneath ``outDir``, and when it asks for a ``flatStep``: flatmat 0.2.1 writes no flat STEP, and this
provider doesn't extrude one yet. It takes one request at a time, because OCP's STEP reader keeps global state.
"""

from __future__ import annotations

from typing import Any

import flatmat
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

NAME = "sheet-flatmat"
VERSION = "1.0.0"
INPUT_DEFINITION = "CadAppUnfoldInput"
OUTPUT_DEFINITION = "CadAppUnfoldOutput"
DXF_MEDIA_TYPE = "image/vnd.dxf"
DECIMALS = 6
"""Every number of the output is rounded to this many decimal places, as ``CadAppUnfoldOutput`` states."""
CLASSES_START = "  0\nSECTION\n  2\nCLASSES\n"
SECTION_END = "  0\nENDSEC\n"
CLASS_START = "  0\nCLASS\n"
NO_FLAT_STEP = (
    "this provider writes no flat STEP: flatmat 0.2.1 has no flat STEP export, and the extrusion of the pattern's "
    "outline and holes isn't built yet; leave flatStep out"
)

provider = Provider(
    NAME,
    VERSION,
    ProviderOptions(needs=Needs(freecad=False, chromium=False, network=False), max_in_flight=1),
)


def _invalid(message: str) -> ProtocolError:
    return ProtocolError("invalid-params", message)


def checked_input(params: HookParamsBase) -> dict[str, Any]:
    """The request's ``input``, refused with ``invalid-params`` when it breaks ``CadAppUnfoldInput`` or asks for a
    flat STEP."""
    found = contract.check(INPUT_DEFINITION, params.input)
    if found:
        first = found[0]
        raise _invalid(f"the input breaks {INPUT_DEFINITION} at {first.pointer or '/'}: {first.message}")
    if "flatStep" in params.input:
        raise _invalid(NO_FLAT_STEP)
    return params.input


def destination(out_dir: str, path: str) -> str:
    """The name of ``path`` beneath ``out_dir``, by the rule the host holds an artifact to: a plain path with no
    empty, ``.`` or ``..`` part. Refused with ``invalid-params`` otherwise."""
    prefix = out_dir.rstrip("/") + "/"
    name = path[len(prefix) :] if path.startswith(prefix) else ""
    if not name or "\0" in name or any(part in {"", ".", ".."} for part in name.split("/")):
        raise _invalid("the input's dxf is not a plain path beneath the request's outDir")
    return name


def rounded(value: float) -> float:
    """``value`` to 6 decimal places, with no negative zero."""
    return round(value, DECIMALS) + 0.0


def _maybe_rounded(value: float | None) -> float | None:
    return None if value is None else rounded(value)


def bend_row(bend: Any) -> dict[str, Any]:
    """One row of the bend table, from a bend of flatmat's flat pattern."""
    return {
        "kind": bend.kind,
        "direction": bend.direction,
        "angle": rounded(bend.angle_deg),
        "innerRadius": rounded(bend.r_in),
        "kFactor": rounded(bend.k),
        "bendAllowance": rounded(bend.ba),
        "bendDeduction": _maybe_rounded(bend.bd),
        "outsideSetback": _maybe_rounded(bend.ossb),
    }


def output_of(pattern: Any) -> dict[str, Any]:
    """The ``CadAppUnfoldOutput`` of a flat pattern. Every diagnostic flatmat gave with it is a warning."""
    width, height = pattern.size
    return {
        "thickness": rounded(pattern.thickness),
        "flatSize": {"x": rounded(width), "y": rounded(height)},
        "flatArea": rounded(pattern.area),
        "bends": [bend_row(bend) for bend in pattern.bends],
        "warnings": [{"code": d.code.value, "message": d.message} for d in pattern.diagnostics],
    }


def coverage_of(output: dict[str, Any]) -> Coverage:
    if not output["warnings"]:
        return Coverage.model_validate({"status": "pass"})
    codes = ", ".join(warning["code"] for warning in output["warnings"])
    return Coverage.model_validate(
        {"status": "unknown", "reason": f"flatmat warned about the flat pattern: {codes}"}
    )


def _checked_output(output: dict[str, Any]) -> dict[str, Any]:
    """``output``, or ``internal-error`` when it breaks ``CadAppUnfoldOutput``: never a result the host refuses."""
    found = contract.check(OUTPUT_DEFINITION, output)
    if found:
        first = found[0]
        raise ProtocolError(
            "internal-error",
            f"flatmat's flat pattern gave an output that breaks {OUTPUT_DEFINITION} at {first.pointer or '/'}: "
            f"{first.message}",
        )
    return output


def canonical_dxf(text: str) -> str:
    """``text``, a DXF ezdxf wrote, with the records of its CLASSES section sorted.

    ezdxf 1.4 lists the classes in the order of a set of entity types, which changes with Python's hash seed from one
    process to the next. Nothing in a DXF refers to a class by its position, so sorting them changes no meaning.
    Everything else ezdxf writes in a fixed order, once ``write_dxf`` is given ``deterministic=True``."""
    start = text.find(CLASSES_START)
    if start < 0:
        return text
    start += len(CLASSES_START)
    end = text.index(SECTION_END, start)
    lead, *records = text[start:end].split(CLASS_START)
    if lead:
        raise ValueError("the DXF's CLASSES section holds something before its first CLASS")
    return text[:start] + "".join(CLASS_START + record for record in sorted(records)) + text[end:]


@provider.hook("cad-app", "unfold")
def unfold(params: HookParamsBase, ctx: Context) -> HookResultBase:
    request = checked_input(params)
    dxf = destination(params.out_dir, request["dxf"])
    if not ctx.artifacts:
        raise _invalid("cad-app/unfold writes its DXF as an artifact, and the host didn't offer artifacts")
    try:
        pattern = flatmat.unfold_step(request["step"], k=request["kFactor"])
    except flatmat.FlatmatError as refusal:
        found = refusal.diagnostic
        reason = f"flatmat refused the part: {found.code.value}: {found.message}"
        return HookResultBase(
            coverage=Coverage.model_validate({"status": "fail", "reason": reason}), artifacts=[]
        )
    ctx.raise_if_cancelled()
    output = _checked_output(output_of(pattern))
    ctx.open_out(dxf).close()  # refuses a name that resolves outside outDir, and makes its folder
    written = ctx.out_path(dxf)
    flatmat.write_dxf(pattern, written, deterministic=True)
    body = canonical_dxf(written.read_text(encoding="utf-8")).encode()
    artifact = ctx.write_artifact(dxf, body, DXF_MEDIA_TYPE, "dxf")
    return HookResultBase(coverage=coverage_of(output), artifacts=[artifact], output=output)
