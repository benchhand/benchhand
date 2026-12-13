# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""ADR-0028 (resident kernels fork a worker per job) is accepted and listed in the ADR index. Behavioural
conformance of resident kernels belongs to bead bhn-6t0, not to this test."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADR = (ROOT / "docs/adr/0028-resident-kernels-fork-a-worker-per-job.md").read_text(encoding="utf-8")
INDEX = (ROOT / "docs/adr/README.md").read_text(encoding="utf-8")


def test_the_adr_is_accepted_and_indexed() -> None:
    assert ADR.split("\n\n# ")[1].startswith(
        "ADR-0028: Kernel providers stay resident and fork a worker per job"
    )
    assert re.search(r"^Status: accepted 2026-\d\d-\d\d", ADR, re.MULTILINE)
    assert "(0028-resident-kernels-fork-a-worker-per-job.md)" in INDEX
