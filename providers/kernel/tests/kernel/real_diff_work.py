# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The diff's real work function with marks, for ``test_diff.py``'s deadline cases: the pool's work function in place
of ``benchhand_kernel.diff:compare``, so a test that holds the clock can tell when to move it. A part whose number
starts with ``SLW`` writes its worker's pid and process group to ``<pn>.pid`` beside its ``a`` file before it runs the
real comparison, which the test's kill then ends part way; any other part writes ``<pn>.done`` after the real
comparison returns. Each worker imports this module by name, so it sits beside the tests."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from benchhand_kernel import diff


def compare(request: dict[str, Any]) -> dict[str, Any]:
    pn = request["pn"]
    folder = Path(request["a"]["path"]).parent
    if pn.startswith("SLW"):
        (folder / f"{pn}.pid").write_text(f"{os.getpid()} {os.getpgrp()}")
        return diff.compare(request)
    result = diff.compare(request)
    (folder / f"{pn}.done").write_text(str(os.getpid()))
    return result
