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
- A flat pattern with no warnings, whose DXF reads back as the pattern (``readback.py``), is ``pass``.
- A DXF whose readback disagrees is ``fail``. One over ``MAX_DXF_BYTES`` is neither read back nor published, and one
  over the readback's entity, point or pair budget isn't published either (``OVER_LIMIT``): a DXF the provider
  couldn't compare with the pattern isn't handed over.

Each phase, flatmat's unfold and check, the DXF's write and its readback, runs under ``cancellable``, and the cancel
flag is looked at once more before the DXF is published, so a cancelled call writes no artifact.

The request is refused with ``invalid-params``, before flatmat or OCP sees anything, when:

- its input breaks ``CadAppUnfoldInput``, read as a receiver reads it (unknown properties dropped);
- it asks for a ``flatStep``: flatmat 0.2.1 writes no flat STEP, and this provider doesn't extrude one yet;
- ``dxf`` isn't a plain path beneath ``outDir``, or passes through a symbolic link on the way, which the host
  wouldn't follow when it reads the artifact;
- ``step`` isn't a readable regular file of at most ``MAX_STEP_BYTES``: a link, a pipe or a device is refused.

The provider requires the ``artifacts`` feature, since every flat pattern it makes is a DXF artifact. It lists
``rich-unfold`` as optional: it takes the K table, DIN 6935 and the check block, and a host that offers the feature
sends them (design-v8.7 §6 Sheet metal, C-24). It needs nothing from a host that doesn't: an older host sends a
scalar K, which this provider unfolds as before. A request with ``kTable``, ``kStandard`` or ``check`` on a session
whose host didn't offer ``rich-unfold`` is refused with ``invalid-params`` before flatmat sees it: such a host can't
read the bend ids, the check or the readback, so a reply would hand it evidence it can't judge. It takes one request at a time, because OCP's STEP reader keeps
global state.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path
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

from benchhand_flatmat.cancel import cancellable
from benchhand_flatmat.check import checked_spec, rounded, run_check
from benchhand_flatmat.kmodel import k_model
from benchhand_flatmat.probe import probe
from benchhand_flatmat.readback import OVER_BUDGET, read_back
from benchhand_flatmat.refusals import invalid

NAME = "sheet-flatmat"
RICH_UNFOLD = "rich-unfold"
"""The feature that says this provider's ``cad-app/unfold`` takes the richer input (protocol section 3)."""
RICH_FIELDS = ("kTable", "kStandard", "check")
"""The input fields only a session that negotiated ``rich-unfold`` may send."""
VERSION = "1.1.0"
INPUT_DEFINITION = "CadAppUnfoldInput"
OUTPUT_DEFINITION = "CadAppUnfoldOutput"
DXF_MEDIA_TYPE = "image/vnd.dxf"
MAX_STEP_BYTES = 256 * 1024**2
"""The largest STEP the provider hands to OCP: a fixed read cap (ADR-0026), far above a sheet-metal part's size."""
MAX_DXF_BYTES = 64 * 1024**2
"""The largest DXF the provider reads back and publishes: a fixed read cap, far above one flat pattern's."""
TOO_LARGE = "too-large"
OVER_LIMIT = frozenset({TOO_LARGE, OVER_BUDGET})
"""The readback problems of a DXF over a limit, which isn't published (``CadAppUnfoldReadback``)."""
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
    ProviderOptions(
        needs=Needs(freecad=False, chromium=False, network=False),
        required_features=("artifacts",),
        optional_features=("progress", "cancel", "project-root", RICH_UNFOLD),
        max_in_flight=1,
    ),
)


def checked_input(params: HookParamsBase, features: frozenset[str]) -> dict[str, Any]:
    """The request's ``input`` as a receiver reads it, with the properties ``CadAppUnfoldInput`` doesn't define
    dropped (protocol section 9). Refused with ``invalid-params`` when what is left breaks the definition, with the
    violation's schema path in ``data.detail.schemaPath``; when it sends a richer field on a session whose
    negotiated ``features`` lack ``rich-unfold`` (``refuse_unnegotiated``), before any of that field's own checks;
    or when it asks for a flat STEP."""
    received, found = contract.receive(INPUT_DEFINITION, params.input)
    if found:
        first = found[0]
        raise ProtocolError(
            "invalid-params",
            f"the input breaks {INPUT_DEFINITION} at {first.pointer or '/'}: {first.message}",
            detail={"pointer": f"/input{first.pointer}", "schemaPath": first.schema_path},
        )
    refuse_unnegotiated(received, features)
    if "flatStep" in received:
        raise invalid(NO_FLAT_STEP)
    k_model(received)
    checked_spec(received.get("check", {}))
    return received


def refuse_unnegotiated(request: dict[str, Any], features: frozenset[str]) -> None:
    """Refuse with ``invalid-params`` a request that sends a field of ``RICH_FIELDS`` on a session whose negotiated
    ``features`` lack ``rich-unfold``, naming each such field."""
    if RICH_UNFOLD in features:
        return
    sent = [name for name in RICH_FIELDS if name in request]
    if sent:
        raise invalid(
            f"the input's {', '.join(sent)} needs the feature {RICH_UNFOLD}, which this session's host didn't offer"
        )


def destination(out_dir: str, path: str) -> str:
    """The name of ``path`` beneath ``out_dir``, by the rule the host holds an artifact to: a plain path with no
    empty, ``.`` or ``..`` part. Refused with ``invalid-params`` otherwise."""
    prefix = out_dir.rstrip("/") + "/"
    name = path[len(prefix) :] if path.startswith(prefix) else ""
    if not name or "\0" in name or any(part in {"", ".", ".."} for part in name.split("/")):
        raise invalid("the input's dxf is not a plain path beneath the request's outDir")
    return name


def refuse_links(out_dir: str, name: str) -> None:
    """Refuse with ``invalid-params`` when a part of ``name`` beneath ``out_dir`` that exists is a symbolic link,
    wherever it points: the host opens an artifact one part at a time without following a link (protocol section
    6). ``out_dir`` itself is the host's folder and may be reached through one."""
    path = Path(out_dir)
    for part in name.split("/"):
        path = path / part
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            return
        if stat.S_ISLNK(mode):
            raise invalid("the input's dxf passes through a symbolic link beneath the request's outDir")


def check_step(path: str) -> None:
    """Refuse with ``invalid-params`` a ``step`` that isn't a readable regular file of at most ``MAX_STEP_BYTES``.
    The path's own entry is looked at, so a link is refused, not followed."""
    try:
        found = os.lstat(path)
    except OSError:
        raise invalid("the input's step doesn't exist") from None
    if not stat.S_ISREG(found.st_mode):
        raise invalid("the input's step is not a regular file: a link, a pipe or a device is refused")
    if found.st_size > MAX_STEP_BYTES:
        raise invalid(f"the input's step is {found.st_size} bytes, over the limit of {MAX_STEP_BYTES}")
    if not os.access(path, os.R_OK):
        raise invalid("the input's step can't be read")


def _write_dxf(pattern: Any, path: str) -> None:
    flatmat.write_dxf(pattern, path, deterministic=True)


def rendered_dxf(pattern: Any, out_dir: str, ctx: Context | None = None) -> bytes | None:
    """The flat pattern's DXF, canonical, or None when it is over ``MAX_DXF_BYTES``. flatmat writes only to a
    path, so it writes to a fresh name under ``out_dir``, made with ``O_EXCL``, which is read back, at most one byte
    over the cap, and removed. With ``ctx``, a cancel stops flatmat's write, and the fresh name is still removed:
    only the write runs under ``cancellable``, never the removal."""
    handle, scratch = tempfile.mkstemp(prefix=".sheet-flatmat-", suffix=".dxf", dir=out_dir)
    try:
        os.close(handle)
        if ctx is None:
            _write_dxf(pattern, scratch)
        else:
            cancellable(ctx, _write_dxf, pattern, scratch)
        with Path(scratch).open("rb") as stream:
            data = stream.read(MAX_DXF_BYTES + 1)
    finally:
        Path(scratch).unlink(missing_ok=True)
    return None if len(data) > MAX_DXF_BYTES else canonical_dxf(data.decode()).encode()


def checked_dxf(body: bytes | None, pattern: Any) -> list[dict[str, str]]:
    """The readback's problems with the DXF ``body``: one, ``too-large``, for a DXF over the cap."""
    if body is None:
        return [
            {"code": TOO_LARGE, "message": f"the DXF is over {MAX_DXF_BYTES} bytes, so it isn't read back"}
        ]
    return read_back(body.decode(), pattern)


def published(body: bytes | None, problems: list[dict[str, str]]) -> bytes | None:
    """The DXF to hand over: None for one over the read cap or the readback's budget, which wasn't compared."""
    if body is None or any(problem["code"] in OVER_LIMIT for problem in problems):
        return None
    return body


def _maybe_rounded(value: float | None) -> float | None:
    return None if value is None else rounded(value)


def bend_row(bend: Any) -> dict[str, Any]:
    """One row of the bend table, from a bend of flatmat's flat pattern."""
    return {
        "id": bend.id,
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
        "kModel": pattern.k_model,
    }


def coverage_of(output: dict[str, Any]) -> Coverage:
    """``fail`` when the DXF's readback disagrees with the flat pattern, else ``unknown`` when flatmat warned, else
    ``pass``: a DXF that isn't the flat pattern is never a pass, whatever flatmat said."""
    problems = output["readback"]["problems"]
    if problems:
        more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
        reason = f"the DXF's readback disagrees with the flat pattern: {problems[0]['message']}{more}"
        return Coverage.model_validate({"status": "fail", "reason": reason})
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


def _flattened(request: dict[str, Any]) -> tuple[Any, dict[str, Any] | None]:
    """The flat pattern of the request's part and, when asked, its ``check``: flatmat's work."""
    pattern = flatmat.unfold_step(request["step"], k=k_model(request))
    return pattern, run_check(pattern, request["check"]) if "check" in request else None


@provider.hook("cad-app", "unfold")
def unfold(params: HookParamsBase, ctx: Context) -> HookResultBase:
    """Each phase of flatmat's and the DXF's work runs under ``cancellable``, and a cancel is looked at once more
    before the DXF is published: a cancelled call writes no artifact."""
    request = checked_input(params, ctx.features)
    dxf = destination(params.out_dir, request["dxf"])
    refuse_links(params.out_dir, dxf)
    check_step(request["step"])
    try:
        pattern, check = cancellable(ctx, _flattened, request)
    except flatmat.FlatmatError as refusal:
        found = refusal.diagnostic
        reason = f"flatmat refused the part: {found.code.value}: {found.message}"
        return HookResultBase(
            coverage=Coverage.model_validate({"status": "fail", "reason": reason}), artifacts=[]
        )
    body = rendered_dxf(pattern, params.out_dir, ctx)
    problems = cancellable(ctx, checked_dxf, body, pattern)
    output = output_of(pattern) | {"readback": {"agrees": not problems, "problems": problems}}
    if check is not None:
        output["check"] = check
    output = _checked_output(output)
    ctx.raise_if_cancelled()
    body = published(body, problems)
    # A new O_EXCL file beside the destination, renamed onto it; described from these bytes, never reopened.
    artifacts = [] if body is None else [ctx.write_artifact(dxf, body, DXF_MEDIA_TYPE, "dxf")]
    return HookResultBase(coverage=coverage_of(output), artifacts=artifacts, output=output)


provider.cli("probe")(probe)
