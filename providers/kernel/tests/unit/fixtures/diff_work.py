# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A fake exact operation for ``test_diff_budget.py``: the pool's work function in place of
``benchhand_kernel.diff:compare``, so the diff's budget runs with no kernel. A part whose number starts with ``SLW``
records each catchable signal it gets in ``<pn>.signals`` and goes on blocking, so only SIGKILL ends it, writes its
worker's pid and process group to ``<pn>.pid`` beside its ``a`` file and blocks; ``ERR`` raises; any other writes ``<pn>.done`` beside its ``a``
file and returns a changed row whose volumes come from its part number."""

from __future__ import annotations

import os
import signal
import time
from pathlib import Path
from types import FrameType
from typing import Any

CAUGHT = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


class Opaque(Exception):
    """An exception with no text."""


def _record_signals(log: Path) -> None:
    def record(number: int, _frame: FrameType | None) -> None:
        with log.open("a") as out:
            out.write(f"{signal.Signals(number).name}\n")

    for each in CAUGHT:
        signal.signal(each, record)


def compare(request: dict[str, Any]) -> dict[str, Any]:
    pn = request["pn"]
    folder = Path(request["a"]["path"]).parent
    if pn.startswith("SLW"):
        _record_signals(folder / f"{pn}.signals")
        (folder / f"{pn}.pid").write_text(f"{os.getpid()} {os.getpgrp()}")
        time.sleep(600)
    if pn.startswith("ERR"):
        raise Opaque
    number = int(pn.rsplit("-", 1)[1])
    (folder / f"{pn}.done").write_text(str(os.getpid()))
    volumes = {"shared_mm3": 100.0 * number, "a_only_mm3": 10.0 * number, "b_only_mm3": float(number)}
    return {"row": {"pn": pn, "state": "changed", "method": "exact", **volumes}}
