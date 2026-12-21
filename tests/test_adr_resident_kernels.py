# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""What an implementer of ADR-0028 relies on: the index states the ADR's acceptance as the ADR does.
Behavioural conformance of resident kernels (the retry rule, job-worker crash isolation) belongs to bead bhn-6t0's
runtime tests."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ADR_NAME = "0028-resident-kernels-fork-a-worker-per-job.md"
ADR = (ROOT / "docs/adr" / ADR_NAME).read_text(encoding="utf-8")
INDEX = (ROOT / "docs/adr/README.md").read_text(encoding="utf-8")


def test_the_index_gives_the_adr_status_and_date() -> None:
    status = re.search(r"^Status: accepted (\d{4}-\d\d-\d\d)", ADR, re.MULTILINE)
    assert status is not None
    entry = next(line for line in INDEX.splitlines() if f"({ADR_NAME})" in line)
    assert f"accepted {status.group(1)}" in entry
