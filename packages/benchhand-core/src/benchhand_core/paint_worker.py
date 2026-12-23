# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The painter's child process: ``python -m benchhand_core.paint_worker``.

This module sits outside the ``drawing`` package on purpose. Python runs a package's ``__init__`` before a module in
it, and ``drawing``'s imports Typst, so a worker inside the package would load Typst before it could limit itself. This
module imports nothing heavy at its top: ``main`` limits the address space and the CPU time first, and only then imports
the painter's stages (``drawing.paint.render``).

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


def main() -> int:
    _limit(resource.RLIMIT_AS, int(os.environ[MEMORY_ENV]))
    _limit(resource.RLIMIT_CPU, int(os.environ[CPU_ENV]))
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
