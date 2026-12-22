# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A kernel provider for the host's tests (spec 016): ``python fake_kernel_provider.py``. It serves ``kernel/inspect``
and answers a ``measure`` with a distance of 12.5 mm, and a ``kernel/export`` with one mesh of one triangle per
destination the request names: a binary STL whose header, or a 3MF whose model part's metadata, says ``<format> of
<pn>``. It reads no geometry: what a test checks is that the request reached it as the host built it, so it echoes the
request's geometry paths in its ``$/log``-free reply as the value's digest-free part numbers."""

from __future__ import annotations

import hashlib
import io
import struct
import zipfile
from pathlib import Path

from benchhand_contracts.models.provider.protocol_schema import Status
from benchhand_provider import (
    Context,
    Coverage,
    HookParamsBase,
    HookResultBase,
    Needs,
    Provider,
    ProviderOptions,
)

KERNEL = {"name": "build123d", "version": "0.13.0"}
_MODEL = (
    '<model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"><metadata name="fake">{text}</metadata>'
    '<resources><object id="1"><mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/>'
    '<vertex x="0" y="1" z="0"/></vertices><triangles><triangle v1="0" v2="1" v3="2"/></triangles></mesh></object>'
    "</resources></model>"
)


def _mesh(fmt: str, text: str) -> bytes:
    if fmt == "stl":
        triangle = struct.pack("<12fH", 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0)
        return text.encode().ljust(80, b" ")[:80] + struct.pack("<I", 1) + triangle
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as package:
        package.writestr(zipfile.ZipInfo("3D/3dmodel.model", (2026, 1, 1, 0, 0, 0)), _MODEL.format(text=text))
    return buffer.getvalue()


provider = Provider(
    "kernel-build123d",
    "1.0.0",
    ProviderOptions(needs=Needs(freecad=False, chromium=False, network=False), max_in_flight=1),
)


@provider.hook("kernel", "inspect")
def inspect(params: HookParamsBase, ctx: Context) -> HookResultBase:
    assert isinstance(params.input, dict) and params.input["operation"] == "measure"
    values = {"distance_mm": 12.5, "method": "exact"}
    output = {"operation": "measure", "kernel": KERNEL, "values": values}
    return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=[], output=output)


@provider.hook("kernel", "export")
def export(params: HookParamsBase, ctx: Context) -> HookResultBase:
    assert isinstance(params.input, dict)
    files, checks, artifacts = [], [], []
    for output in params.input["outputs"]:
        data = _mesh(output["format"], f"{output['format']} of {output['pn']}")
        name = Path(output["path"]).relative_to(ctx.out_dir).as_posix()
        artifact = ctx.write_artifact(name, data, f"model/{output['format']}", f"export-{output['format']}")
        artifacts.append(artifact)
        files.append(
            {
                "pn": output["pn"],
                "format": output["format"],
                "path": output["path"],
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            }
        )
        checks.append({"pn": output["pn"], "format": output["format"], "closed": True, "outward": True})
    result = {"kernel": KERNEL, "files": files, "checks": checks}
    return HookResultBase(coverage=Coverage(status=Status.pass_), artifacts=artifacts, output=result)


if __name__ == "__main__":
    provider.run()
