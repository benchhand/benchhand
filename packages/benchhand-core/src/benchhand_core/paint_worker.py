# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The painter's child process: ``python -m benchhand_core.paint_worker``.

This module sits outside the ``drawing`` package on purpose. Python runs a package's ``__init__`` before a module in
it, and ``drawing``'s imports Typst, so a worker inside the package would load Typst before it could limit itself. This
module imports nothing heavy at its top: ``main`` limits the address space and the CPU time first, and only then imports
the painter's stages (``drawing.paint.render``).

On macOS the child sets no address-space limit. Darwin's ``RLIMIT_AS`` caps the size of the whole map, the dyld shared
cache and reserved regions included, and the kernel refuses a limit below the map's current size
(``vm_map_set_size_limit``, ``EINVAL``), which Python raises as ``ValueError``: the child would end with code 1 before
it read the sheet (bhn-4x22w). There the parent holds the child's resident size to the same bound instead
(``drawing.paint``).

The sheet's text comes on stdin, at most ``MAX_SHEET_BYTES``. The child writes one JSON object on stdout: ``{"pdf":
<base64>}`` or ``{"findings": [{"code", "message"}]}``. The parent (``drawing.paint.paint_sheet``) owns the deadline
and kills the child's process group when it passes."""

from __future__ import annotations

import base64
import json
import os
import resource
import sys

MEMORY_ENV = "BENCHHAND_PAINT_MEMORY_BYTES"
CPU_ENV = "BENCHHAND_PAINT_CPU_SECONDS"


def _limit(kind: int, value: int) -> None:
    _, hard = resource.getrlimit(kind)
    resource.setrlimit(kind, (value if hard == resource.RLIM_INFINITY else min(value, hard), hard))


def limits_address_space(platform: str | None = None) -> bool:
    """Whether the child limits its own address space on ``platform`` (default: this one). On macOS it doesn't, and the
    parent watches its resident size instead."""
    return (sys.platform if platform is None else platform) != "darwin"


def apply_limits(memory_bytes: int, cpu_seconds: int, platform: str | None = None) -> None:
    """Limit this process: the address space where ``platform`` can hold one, then the CPU time."""
    if limits_address_space(platform):
        _limit(resource.RLIMIT_AS, memory_bytes)
    _limit(resource.RLIMIT_CPU, cpu_seconds)


def main() -> int:
    apply_limits(int(os.environ[MEMORY_ENV]), int(os.environ[CPU_ENV]))
    from benchhand_core.drawing.guard import MAX_SHEET_BYTES, OVER_BUDGET  # noqa: PLC0415 - after the limits
    from benchhand_core.drawing.paint import SheetRefusedError, render  # noqa: PLC0415

    reply: dict[str, object]
    try:
        raw = sys.stdin.buffer.read(MAX_SHEET_BYTES + 1)
        if len(raw) > MAX_SHEET_BYTES:
            raise SheetRefusedError.with_finding(
                OVER_BUDGET, f"the sheet's text is over {MAX_SHEET_BYTES} bytes"
            )
        reply = {"pdf": base64.b64encode(render(raw.decode("utf-8"))).decode("ascii")}
    except SheetRefusedError as refused:
        reply = {"findings": [f.model_dump(mode="json") for f in refused.findings]}
    sys.stdout.write(json.dumps(reply))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
