# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The painter's child process: ``python -m benchhand_core.drawing.worker``.

The sheet's text comes on stdin. The child limits its own address space and CPU time first, before it imports Typst,
then runs the painter's stages (``paint.render``) and writes one JSON object on stdout: ``{"pdf": <base64>}`` or
``{"findings": [{"code", "message"}]}``. The parent (``paint.paint_sheet``) owns the deadline and kills the child's
process group when it passes."""

from __future__ import annotations

import base64
import json
import resource
import sys

MEMORY_ENV = "BENCHHAND_PAINT_MEMORY_BYTES"
CPU_ENV = "BENCHHAND_PAINT_CPU_SECONDS"


def _limit(kind: int, value: int) -> None:
    _, hard = resource.getrlimit(kind)
    resource.setrlimit(kind, (value if hard == resource.RLIM_INFINITY else min(value, hard), hard))


def main(argv: list[str]) -> int:
    import os

    _limit(resource.RLIMIT_AS, int(os.environ[MEMORY_ENV]))
    _limit(resource.RLIMIT_CPU, int(os.environ[CPU_ENV]))
    from benchhand_core.drawing.paint import SheetRefusedError, render

    text = sys.stdin.buffer.read().decode("utf-8")
    try:
        reply: dict[str, object] = {"pdf": base64.b64encode(render(text)).decode("ascii")}
    except SheetRefusedError as refused:
        reply = {"findings": [f.model_dump(mode="json") for f in refused.findings]}
    sys.stdout.write(json.dumps(reply))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
