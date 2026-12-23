# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The provider's environment key over both binaries (design-v8.7 §6 Static analysis, §9).

The key is the sha256 of the canonical JSON of the bytes' sha256 and the version of each tool. A solve made with
another binary, or another version of one, has another key, so a cached result is never read as the solve of a
solver it wasn't made with. Every string in the document is ASCII, and the JSON is written with sorted keys and no
spaces, which is RFC 8785's form for such a document.
"""

from __future__ import annotations

import hashlib
import json

from benchhand_solver_calculix.locate import Located

FORMAT = 1


def environment_key(located: Located) -> str:
    """The key of the tools ``located`` found. Raises ``ValueError`` when one is missing: there is no key then."""
    if not located.ready:
        raise ValueError("a tool is missing, so the environment has no key")
    document = {
        "format": FORMAT,
        "provider": "solver-calculix",
        "tools": {
            found.tool.name: {"sha256": found.sha256, "version": found.version} for found in located.found
        },
    }
    body = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(body.encode("ascii")).hexdigest()
