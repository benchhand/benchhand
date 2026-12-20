# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""A fake exact operation for ``test_diff_budget.py``: the pool's work function in place of
``benchhand_kernel.diff:compare``, so the diff's budget runs with no kernel. A part whose number starts with ``SLW``
writes its worker's pid beside its ``a`` file and blocks; ``ERR`` raises; any other returns a changed row whose
volumes come from its part number."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any


class Opaque(Exception):
    """An exception with no text."""


def compare(request: dict[str, Any]) -> dict[str, Any]:
    pn = request["pn"]
    if pn.startswith("SLW"):
        (Path(request["a"]["path"]).parent / f"{pn}.pid").write_text(str(os.getpid()))
        time.sleep(600)
    if pn.startswith("ERR"):
        raise Opaque
    number = int(pn.rsplit("-", 1)[1])
    volumes = {"shared_mm3": 100.0 * number, "a_only_mm3": 10.0 * number, "b_only_mm3": float(number)}
    return {"row": {"pn": pn, "state": "changed", "method": "exact", **volumes}}
