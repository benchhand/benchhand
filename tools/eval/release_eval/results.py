# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The round manifest's digest and the result lines that carry it (spec 017 FR-004). The suites import these
from their scratch copy, which holds this package and nothing else of the checkout (research R2)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def manifest_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def result_line(digest: str, result: Mapping[str, Any]) -> str:
    """One ``results.jsonl`` line: the result with the manifest's digest, which the report checks (FR-004)."""
    return json.dumps({**result, "manifest": digest}, sort_keys=True)
