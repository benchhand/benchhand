# SPDX-FileCopyrightText: 2026 Sjors Robroek
#
# SPDX-License-Identifier: MPL-2.0

"""The byte limit of each sink that carries text a provider supplied (FR-073; ADR-0026, cut 9).

Text a provider wrote is cut at the limit of the sink it goes to, before it gets there, and is otherwise shown as
it was written: nothing is scanned, masked or replaced. The sinks and their limits:

| sink                                                        | limit                                      |
| ----------------------------------------------------------- | ------------------------------------------ |
| the stderr tail of a failure (a finding's message, the host log) | `providers.stderr_tail_bytes`, 4 KiB by default, enforced by `StderrRing.tail()` |
| `$/log` text (the host log and the MCP log notification)    | `LOG_BYTES`                                |
| `$/progress` `message` (the caller's callback)              | `PROGRESS_MESSAGE_BYTES`                   |
| a provider's error `message` (a `ProviderFailure`, a finding), an `initialize` error's, a coverage `reason` | `ERROR_MESSAGE_BYTES` |
| a provider's error `data.fix` (a finding's `action`)        | `FIX_BYTES`                                |
| a provider's error `data.detail`, serialised                | `DETAIL_BYTES`, dropped with a note when over |
| provider text a host diagnostic quotes (an artifact path, a parser error, an unknown method) | `EXCERPT_BYTES` |

The schema bounds `$/log` text at 4000 characters and `$/progress` messages at 500, which is more bytes than
these limits when the text isn't ASCII. Build output and the build progress line are capped where the builder
reports them (T020), and the CLI's output where the terminal gets it (T031).
"""

from __future__ import annotations

import json
from typing import Any

LOG_BYTES = 4096
PROGRESS_MESSAGE_BYTES = 512
ERROR_MESSAGE_BYTES = 4096
FIX_BYTES = 512
DETAIL_BYTES = 4096
EXCERPT_BYTES = 512


def cap(text: str, limit: int, *, keep_end: bool = False) -> str:
    """`text` cut to at most `limit` UTF-8 bytes, on a character boundary. It keeps the start, or the end with
    `keep_end`, which is what a tail wants."""
    raw = text.encode("utf-8", "surrogatepass")
    if len(raw) <= limit:
        return text
    kept = raw[len(raw) - limit :] if keep_end else raw[:limit]
    return kept.decode("utf-8", "ignore")


def stderr_tail(raw: bytes, limit: int) -> bytes:
    """The tail of a provider's standard error as valid UTF-8 of at most `limit` bytes: decoded first, so a
    cut through a character or an invalid byte can't grow it, then cut at the end on a character boundary."""
    return cap(raw.decode("utf-8", "replace"), limit, keep_end=True).encode("utf-8")


def error_extras(data: dict[str, Any]) -> dict[str, Any] | None:
    """What a provider's error `data` adds to a failure: its `supported` range, its `fix` cut at `FIX_BYTES`
    and its `detail`, which is dropped with a note when it serialises to more than `DETAIL_BYTES`."""
    extras: dict[str, Any] = {}
    if "supported" in data:
        extras["supported"] = data["supported"]
    if "fix" in data:
        extras["fix"] = cap(data["fix"], FIX_BYTES)
    if "detail" in data:
        size = byte_count(json.dumps(data["detail"], ensure_ascii=False))
        extras["detail"] = (
            data["detail"]
            if size <= DETAIL_BYTES
            else f"dropped: the detail was {size} bytes, over {DETAIL_BYTES}"
        )
    return extras or None


def byte_count(text: str) -> int:
    """The size of `text` in UTF-8 bytes."""
    return len(text.encode("utf-8", "surrogatepass"))
