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

DIGEST_VARIABLE = "BENCHHAND_EVAL_MANIFEST_DIGEST"
"""The manifest's digest, which the round names to each suite it runs, for the suite's evidence to carry."""


RETIRED_SKIP = "retired: "
"""The start of the skip reason of a case that stands for a cell ``coverage.uncovered`` retires. The round plugin
records such a skip as ``retired``, where any other skip is ``unrun``."""


def manifest_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def result_line(digest: str, result: Mapping[str, Any]) -> str:
    """One ``results.jsonl`` line: the result with the manifest's digest, which the report checks (FR-004)."""
    return json.dumps({**result, "manifest": digest}, sort_keys=True)


def bound_document(environ: Mapping[str, str], document: Mapping[str, Any]) -> str:
    """An evidence document a suite writes, a budget report or a flag observation, with the digest the round named:
    the report counts only one that carries its manifest's (FR-004)."""
    return (
        json.dumps({**document, "manifest": environ.get(DIGEST_VARIABLE, "")}, indent=2, sort_keys=True)
        + "\n"
    )
